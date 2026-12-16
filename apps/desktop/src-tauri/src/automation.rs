//! Explicit file-based access to the desktop services without launching a window.

use crate::{
    checked_output, draft_for_audio, err, get_snapshot, jobs, managed_python, read_project,
    save_project_revision, AppResult, Studio, SETUP_ROOT,
};
use serde::Deserialize;
use serde_json::{json, Value};
use std::ffi::OsString;
use std::fs::{self, OpenOptions};
use std::io::Write;
use std::path::{Path, PathBuf};

#[derive(Deserialize)]
#[serde(tag = "action", rename_all = "snake_case", deny_unknown_fields)]
enum Request {
    Doctor,
    List,
    Create {
        audio: PathBuf,
        lyrics: PathBuf,
    },
    Import {
        file: PathBuf,
    },
    Inspect {
        project_id: String,
    },
    Save {
        file: PathBuf,
        expected_revision: i64,
    },
    Align {
        project_id: String,
        #[serde(default)]
        signal: jobs::AlignmentSignal,
        #[serde(default)]
        selection: Option<Value>,
    },
    Apply {
        project_id: String,
        candidate_id: String,
        #[serde(default)]
        lines: Option<Vec<String>>,
    },
}

pub fn run(arguments: Vec<OsString>) -> i32 {
    let [workspace, request, report] = arguments.as_slice() else {
        eprintln!(
            "Usage: lyricsync-desktop --automation <workspace> <request.json> <new-report.json>"
        );
        return 2;
    };
    let Ok(mut output) = OpenOptions::new().write(true).create_new(true).open(report) else {
        eprintln!("Could not create a new automation report.");
        return 2;
    };
    let workspace = Path::new(workspace);
    let runtime = std::env::var_os("LYRICSYNC_RUNTIME_DIR")
        .map(PathBuf::from)
        .or_else(|| {
            std::env::var_os("LOCALAPPDATA")
                .map(|local| PathBuf::from(local).join("com.lyricsync.studio/runtime"))
        })
        .unwrap_or_else(|| workspace.join("runtime"));
    let _ = SETUP_ROOT.set(runtime);
    let mut progress = Vec::new();
    let result = (|| -> AppResult<Value> {
        let request = fs::read(request).map_err(err)?;
        let request = serde_json::from_slice(
            request
                .strip_prefix(&[0xef, 0xbb, 0xbf])
                .unwrap_or(&request),
        )
        .map_err(err)?;
        dispatch(workspace, request, &mut progress)
    })();
    let report = match &result {
        Ok(value) => json!({"ok": true, "result": value, "progress": progress}),
        Err(message) => json!({"ok": false, "error": message, "progress": progress}),
    };
    if serde_json::to_writer_pretty(&mut output, &report).is_err() || writeln!(output).is_err() {
        eprintln!("Could not write the automation report.");
        return 2;
    }
    i32::from(result.is_err())
}

fn dispatch(workspace: &Path, request: Request, stages: &mut Vec<Value>) -> AppResult<Value> {
    if matches!(request, Request::Doctor) {
        let mut command = managed_python()?;
        let data = checked_output(
            command
                .args(["-m", "lyric_sync.desktop_setup", "status"])
                .output()
                .map_err(err)?,
        )?;
        let mut status: Value = serde_json::from_slice(&data).map_err(err)?;
        if status["version"].is_null() {
            let mut command = managed_python()?;
            let data = checked_output(
                command
                    .args(["-c", "from importlib.metadata import version; print(version('lyricsync-studio'))"])
                    .output()
                    .map_err(err)?,
            )?;
            let version = String::from_utf8(data).map_err(err)?;
            status["version"] = json!(version.trim());
        }
        return Ok(json!({
            "app_version": env!("CARGO_PKG_VERSION"),
            "runtime_matches_app": status["version"] == env!("CARGO_PKG_VERSION"),
            "engine": status,
        }));
    }
    let studio = Studio::open(workspace)?;
    match request {
        Request::Doctor => unreachable!(),
        Request::List => {
            let projects = studio
                .store
                .lock()
                .map_err(err)?
                .list_projects()
                .map_err(err)?;
            Ok(json!({ "projects": projects }))
        }
        Request::Create { audio, lyrics } => {
            let snapshot = draft_for_audio(&audio, &lyrics, false)?;
            studio
                .store
                .lock()
                .map_err(err)?
                .save_revision(&snapshot, 0)
                .map_err(err)?;
            Ok(json!({"project_id": snapshot["project_id"], "revision": snapshot["revision"]}))
        }
        Request::Import { file } => {
            let snapshot = read_project(file)?;
            let id = snapshot["project_id"]
                .as_str()
                .ok_or("Missing project ID.")?;
            let mut store = studio.store.lock().map_err(err)?;
            let active = if let Some(active) = store.open_current(id).map_err(err)? {
                active
            } else {
                store.save_revision(&snapshot, 0).map_err(err)?;
                snapshot
            };
            Ok(json!({"project_id": active["project_id"], "revision": active["revision"]}))
        }
        Request::Inspect { project_id } => {
            let snapshot = get_snapshot(&studio, &project_id)?;
            let passes = studio
                .store
                .lock()
                .map_err(err)?
                .list_alignment_passes(&project_id)
                .map_err(err)?;
            Ok(json!({"snapshot": snapshot, "passes": passes}))
        }
        Request::Save {
            file,
            expected_revision,
        } => {
            let snapshot = read_project(file)?;
            let result =
                json!({"project_id": snapshot["project_id"], "revision": snapshot["revision"]});
            save_project_revision(&studio, snapshot, expected_revision)?;
            Ok(result)
        }
        Request::Align {
            project_id,
            signal,
            selection,
        } => {
            let snapshot = get_snapshot(&studio, &project_id)?;
            let source = snapshot["audio"]["path"].as_str().map(PathBuf::from)
                .filter(|path| path.is_absolute() && path.is_file())
                .ok_or("The original source audio is unavailable. Relink or import the original recording.")?;
            studio
                .sources
                .lock()
                .map_err(err)?
                .insert(project_id.clone(), source);
            let candidate =
                jobs::run_alignment(&studio, &project_id, signal, selection, |message| {
                    let stage = json!({"stage": message["stage"], "fraction": message["fraction"]});
                    if let Some(last) = stages
                        .last_mut()
                        .filter(|last| last["stage"] == stage["stage"])
                    {
                        *last = stage;
                    } else {
                        stages.push(stage);
                    }
                })?;
            Ok(json!({"candidate_id": candidate, "base_revision": snapshot["revision"]}))
        }
        Request::Apply {
            project_id,
            candidate_id,
            lines,
        } => {
            let snapshot =
                jobs::apply_to_project(&studio, &project_id, &candidate_id, lines.as_deref())?;
            Ok(
                json!({"project_id": project_id, "revision": snapshot["revision"], "candidate": snapshot["candidate"]}),
            )
        }
    }
}
