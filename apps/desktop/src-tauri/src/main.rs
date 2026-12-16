#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod automation;
mod jobs;
mod lrclib;
mod setup;
mod stems;
mod supervisor;
mod video;

use lyricsync_host::project::{self, ProjectStore};
use serde::Serialize;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::collections::HashMap;
use std::fs::{self, File, OpenOptions};
use std::io::Read;
use std::path::{Path, PathBuf};
use std::process::{Command, Output};
use std::sync::{atomic::AtomicBool, Arc, Mutex, OnceLock};
use tauri::{AppHandle, Manager, State};
use tauri_plugin_dialog::DialogExt;

type AppResult<T> = Result<T, String>;
const MAX_PROJECT_BYTES: u64 = 16 * 1024 * 1024;
static SETUP_ROOT: OnceLock<PathBuf> = OnceLock::new();

struct Studio {
    store: Mutex<ProjectStore>,
    sources: Mutex<HashMap<String, PathBuf>>,
    waveform_cache: PathBuf,
    job_root: PathBuf,
    active_job: Mutex<Option<(String, Arc<AtomicBool>)>>,
    publication: Mutex<lrclib::Publication>,
    _workspace_lock: File,
}

impl Studio {
    fn open(data: &Path) -> AppResult<Self> {
        let waveform_cache = data.join("waveforms");
        fs::create_dir_all(&waveform_cache).map_err(err)?;
        let job_root = data.join("jobs");
        fs::create_dir_all(&job_root).map_err(err)?;
        let workspace_lock = OpenOptions::new()
            .create(true)
            .truncate(false)
            .read(true)
            .write(true)
            .open(data.join("studio.lock"))
            .map_err(err)?;
        workspace_lock
            .try_lock()
            .map_err(|error| format!("Could not lock the project workspace. {error}"))?;
        let mut store = ProjectStore::open(&data.join("projects.sqlite3")).map_err(err)?;
        store.recover_interrupted_jobs().map_err(err)?;
        Ok(Self {
            store: Mutex::new(store),
            sources: Mutex::new(HashMap::new()),
            waveform_cache,
            job_root,
            active_job: Mutex::new(None),
            publication: Mutex::default(),
            _workspace_lock: workspace_lock,
        })
    }
}

#[derive(Serialize)]
struct Opened {
    snapshot: Value,
    media: Option<PathBuf>,
}

fn err(error: impl std::fmt::Display) -> String {
    error.to_string()
}

fn setup_root() -> AppResult<&'static Path> {
    SETUP_ROOT
        .get()
        .map(PathBuf::as_path)
        .ok_or_else(|| "Setup paths are not initialized.".into())
}

fn python() -> AppResult<PathBuf> {
    let path = std::env::var_os("LYRICSYNC_PYTHON")
        .map(PathBuf::from)
        .or_else(|| {
            setup_root()
                .ok()
                .map(|root| {
                    root.join(if cfg!(windows) {
                        ".venv/Scripts/python.exe"
                    } else {
                        ".venv/bin/python"
                    })
                })
                .filter(|path| path.is_file())
        })
        .or_else(|| {
            if !cfg!(debug_assertions) || std::env::var_os("LYRICSYNC_RUNTIME_DIR").is_some() {
                return None;
            }
            let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../..");
            Some(if cfg!(windows) {
                root.join(".venv/Scripts/python.exe")
            } else {
                root.join(".venv/bin/python")
            })
        })
        .ok_or("The local engine is missing. Open Setup in LyricSync Studio.")?;
    let path = path
        .canonicalize()
        .map_err(|_| "The local engine is missing. Open Setup in LyricSync Studio.".to_string())?;
    if !path.is_file() {
        return Err("Managed Python is not a file.".into());
    }
    Ok(path)
}

fn quiet_command(program: &Path) -> Command {
    let mut command = Command::new(program);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(0x0800_0000);
    }
    command
}

fn managed_python() -> AppResult<Command> {
    let mut command = quiet_command(&python()?);
    command.args(["-X", "utf8"]);
    command.env("LYRICSYNC_FFMPEG_DIR", setup_root()?.join("audio-tools"));
    Ok(command)
}

fn engine() -> AppResult<Command> {
    let mut command = managed_python()?;
    command.args(["-m", "lyric_sync.cli"]);
    Ok(command)
}

fn checked_output(output: Output) -> AppResult<Vec<u8>> {
    if output.status.success() {
        return Ok(output.stdout);
    }
    let message = String::from_utf8_lossy(&output.stderr);
    Err(message
        .lines()
        .last()
        .filter(|line| !line.is_empty())
        .unwrap_or("The local engine did not complete.")
        .into())
}

fn media_hash(path: &Path) -> AppResult<String> {
    let mut source = File::open(path).map_err(err)?;
    let mut sha256 = Sha256::new();
    let mut buffer = vec![0; 1024 * 1024];
    loop {
        let count = source.read(&mut buffer).map_err(err)?;
        if count == 0 {
            break;
        }
        sha256.update(&buffer[..count]);
    }
    Ok(format!("{:x}", sha256.finalize()))
}

fn get_snapshot(studio: &Studio, id: &str) -> AppResult<Value> {
    studio
        .store
        .lock()
        .map_err(err)?
        .open_current(id)
        .map_err(err)?
        .ok_or_else(|| "Project was not found.".into())
}

fn read_project(path: PathBuf) -> AppResult<Value> {
    let file = File::open(path).map_err(err)?;
    let mut buf = Vec::new();
    file.take(MAX_PROJECT_BYTES + 1)
        .read_to_end(&mut buf)
        .map_err(err)?;
    if buf.len() as u64 > MAX_PROJECT_BYTES {
        return Err("Project exceeds 16 MiB.".into());
    }
    let snapshot = serde_json::from_slice(buf.strip_prefix(&[0xef, 0xbb, 0xbf]).unwrap_or(&buf))
        .map_err(err)?;
    project::validate(&snapshot).map_err(err)?;
    Ok(snapshot)
}

fn draft_for_audio(audio: &Path, reference: &Path, allow_empty: bool) -> AppResult<Value> {
    let mut command = engine()?;
    command
        .args(["draft", "--audio"])
        .arg(audio)
        .arg("--lyrics")
        .arg(reference);
    if allow_empty {
        command.arg("--allow-empty");
    }
    let content = checked_output(command.output().map_err(err)?)?;
    serde_json::from_slice(&content).map_err(err)
}

fn permit_audio(
    app: &AppHandle,
    studio: &Studio,
    snapshot: &Value,
    path: PathBuf,
) -> AppResult<Opened> {
    let id = snapshot["project_id"]
        .as_str()
        .ok_or("Missing project ID.")?;
    app.asset_protocol_scope().allow_file(&path).map_err(err)?;
    let mut sources = studio.sources.lock().map_err(err)?;
    sources.insert(id.to_string(), path.clone());
    Ok(Opened {
        snapshot: snapshot.clone(),
        media: Some(path),
    })
}

fn pick_audio(app: &AppHandle) -> AppResult<Option<PathBuf>> {
    app.dialog()
        .file()
        .add_filter(
            "Audio",
            &["mp3", "wav", "flac", "m4a", "ogg", "opus", "aiff", "aac"],
        )
        .blocking_pick_file()
        .map(|path| path.into_path().map_err(err))
        .transpose()
}

#[tauri::command]
fn list_projects(studio: State<'_, Studio>) -> AppResult<Vec<Value>> {
    studio
        .store
        .lock()
        .map_err(err)?
        .list_projects()
        .map_err(err)
}

#[tauri::command]
async fn open_project(app: AppHandle, id: String) -> AppResult<Opened> {
    tauri::async_runtime::spawn_blocking(move || {
        let studio = app.state::<Studio>();
        let snapshot = get_snapshot(&studio, &id)?;
        let media = studio
            .sources
            .lock()
            .map_err(err)?
            .get(&id)
            .filter(|path| path.is_file())
            .cloned();
        if media.is_none() {
            if let Some(path) = snapshot["audio"]["path"]
                .as_str()
                .map(PathBuf::from)
                .filter(|path| path.is_absolute())
            {
                if path.is_file()
                    && media_hash(&path).ok().as_deref() == snapshot["audio"]["sha256"].as_str()
                {
                    return permit_audio(&app, &studio, &snapshot, path);
                }
            }
        }
        Ok(Opened { snapshot, media })
    })
    .await
    .map_err(err)?
}

#[tauri::command]
async fn import_project(app: AppHandle) -> AppResult<Option<Opened>> {
    tauri::async_runtime::spawn_blocking(move || {
        let Some(chosen) = app
            .dialog()
            .file()
            .add_filter("LyricSync project", &["json"])
            .blocking_pick_file()
        else {
            return Ok(None);
        };
        let snapshot = read_project(chosen.into_path().map_err(err)?)?;
        let id = snapshot["project_id"].as_str().unwrap();
        let studio = app.state::<Studio>();
        let mut store = studio.store.lock().map_err(err)?;
        if let Some(current) = store.open_current(id).map_err(err)? {
            let media = studio
                .sources
                .lock()
                .map_err(err)?
                .get(id)
                .filter(|path| path.is_file())
                .cloned();
            return Ok(Some(Opened {
                snapshot: current,
                media,
            }));
        }
        store.save_revision(&snapshot, 0).map_err(err)?;
        Ok(Some(Opened {
            snapshot,
            media: None,
        }))
    })
    .await
    .map_err(err)?
}

#[tauri::command]
async fn create_project(
    app: AppHandle,
    lyrics: String,
    allow_empty: Option<bool>,
    record_id: Option<i64>,
    import_timings: Option<bool>,
) -> AppResult<Option<Opened>> {
    tauri::async_runtime::spawn_blocking(move || {
        if lyrics.len() > 2 * 1024 * 1024 {
            return Err("Lyrics exceed 2 MiB.".into());
        }
        let Some(audio) = pick_audio(&app)? else {
            return Ok(None);
        };
        let scratch = tempfile::tempdir().map_err(err)?;
        let reference = scratch.path().join("reference.txt");
        fs::write(&reference, lyrics.as_bytes()).map_err(err)?;
        let mut snapshot = draft_for_audio(
            &audio,
            &reference,
            allow_empty.unwrap_or_default() || record_id.is_some(),
        )?;
        let studio = app.state::<Studio>();
        if let Some(record_id) = record_id {
            snapshot = lrclib::import_discovered(
                &studio,
                snapshot,
                record_id,
                import_timings.unwrap_or_default(),
            )?;
        }
        studio
            .store
            .lock()
            .map_err(err)?
            .save_revision(&snapshot, 0)
            .map_err(err)?;
        permit_audio(&app, &studio, &snapshot, audio).map(Some)
    })
    .await
    .map_err(err)?
}

#[tauri::command]
async fn relink_audio(app: AppHandle, id: String) -> AppResult<Option<Opened>> {
    tauri::async_runtime::spawn_blocking(move || {
        let studio = app.state::<Studio>();
        let Some(audio) = pick_audio(&app)? else {
            return Ok(None);
        };
        let mut snapshot = get_snapshot(&studio, &id)?;
        let expected = snapshot["audio"]["sha256"]
            .as_str()
            .ok_or("Missing audio hash.")?;
        if media_hash(&audio)? != expected {
            return Err(
                "That file has a different audio fingerprint. Select the original recording."
                    .into(),
            );
        }
        let path = audio
            .to_str()
            .ok_or("The selected file name cannot be represented in JSON.")?;
        if snapshot["audio"]["path"].as_str() != Some(path) {
            let revision = snapshot["revision"].as_i64().ok_or("Invalid revision.")?;
            snapshot["audio"]["path"] = json!(path);
            snapshot["revision"] =
                json!(revision.checked_add(1).ok_or("Revision limit reached.")?);
            studio
                .store
                .lock()
                .map_err(err)?
                .save_revision(&snapshot, revision)
                .map_err(err)?;
        }
        permit_audio(&app, &studio, &snapshot, audio).map(Some)
    })
    .await
    .map_err(err)?
}

#[tauri::command]
fn save_revision(studio: State<'_, Studio>, snapshot: Value, expected: i64) -> AppResult<()> {
    save_project_revision(&studio, snapshot, expected)
}

fn save_project_revision(studio: &Studio, snapshot: Value, expected: i64) -> AppResult<()> {
    let id = snapshot["project_id"]
        .as_str()
        .ok_or("Missing project ID.")?;
    let mut db = studio.store.lock().map_err(err)?;
    let current = db
        .open_current(id)
        .map_err(err)?
        .ok_or("Project was not found.")?;
    if current["audio"] != snapshot["audio"] || current["stem"] != snapshot["stem"] {
        return Err("Use the native audio picker to change the project source.".into());
    }
    db.save_revision(&snapshot, expected).map_err(err)
}

#[tauri::command]
fn journal_draft(
    studio: State<'_, Studio>,
    snapshot: Value,
    expected: i64,
    sequence: i64,
) -> AppResult<()> {
    let id = snapshot["project_id"]
        .as_str()
        .ok_or("Missing project ID.")?;
    if snapshot.to_string().len() as u64 > MAX_PROJECT_BYTES {
        return Err("Project exceeds 16 MiB.".into());
    }
    let mut store = studio.store.lock().map_err(err)?;
    let current = store
        .open_current(id)
        .map_err(err)?
        .ok_or("Project was not found.")?;
    if current["revision"].as_i64() != Some(expected)
        || current["audio"] != snapshot["audio"]
        || current["stem"] != snapshot["stem"]
    {
        return Ok(());
    }
    let key = format!("draft/v1/{id}");
    if let Some(pending) = store.get_setting(&key).map_err(err)? {
        if pending["base"].as_i64() == Some(expected)
            && pending["sequence"]
                .as_i64()
                .is_some_and(|seen| seen >= sequence)
        {
            return Ok(());
        }
    }
    store
        .put_setting(
            &key,
            &json!({"base": expected, "sequence": sequence, "snapshot": snapshot}),
        )
        .map_err(err)
}

#[tauri::command]
fn recover_draft(studio: State<'_, Studio>, id: String) -> AppResult<Option<Value>> {
    let store = studio.store.lock().map_err(err)?;
    let current = store
        .open_current(&id)
        .map_err(err)?
        .ok_or("Project was not found.")?;
    let Some(pending) = store.get_setting(&format!("draft/v1/{id}")).map_err(err)? else {
        return Ok(None);
    };
    let draft = &pending["snapshot"];
    if pending["base"] != current["revision"]
        || draft["project_id"] != current["project_id"]
        || draft["audio"] != current["audio"]
        || draft["stem"] != current["stem"]
        || draft == &current
    {
        return Ok(None);
    }
    project::validate(draft).map_err(err)?;
    let mut draft = draft.clone();
    draft["revision"] = current["revision"].clone();
    Ok(Some(draft))
}

#[tauri::command]
async fn get_waveform(app: AppHandle, id: String) -> AppResult<Vec<f32>> {
    tauri::async_runtime::spawn_blocking(move || {
        let studio = app.state::<Studio>();
        let snapshot = get_snapshot(&studio, &id)?;
        let source = studio
            .sources
            .lock()
            .map_err(err)?
            .get(&id)
            .cloned()
            .ok_or("Choose the source audio first.")?;
        let hash = snapshot["audio"]["sha256"]
            .as_str()
            .ok_or("Missing audio hash.")?;
        let cache = studio
            .waveform_cache
            .join(format!("{hash}-mono16k-2400-v1.json"));
        if let Ok(content) = fs::read(&cache) {
            if let Ok(peaks) = serde_json::from_slice(&content) {
                return Ok(peaks);
            }
        }
        let output = checked_output(
            engine()?
                .args(["waveform", "--audio"])
                .arg(source)
                .output()
                .map_err(err)?,
        )?;
        let peaks = serde_json::from_slice::<Vec<f32>>(&output).map_err(err)?;
        if let Ok(mut pending) = tempfile::NamedTempFile::new_in(&studio.waveform_cache) {
            use std::io::Write;
            if pending.write_all(&output).is_ok() {
                let _ = pending.persist(cache);
            }
        }
        Ok(peaks)
    })
    .await
    .map_err(err)?
}

fn export_extension(format: &str) -> AppResult<&str> {
    match format {
        "enhanced-lrc" => Ok("lrc"),
        "json" | "txt" | "lrc" | "srt" | "vtt" | "ass" | "ttml" => Ok(format),
        _ => Err("Unknown export format.".into()),
    }
}

#[tauri::command]
async fn export_project(
    app: AppHandle,
    id: String,
    format: String,
    partial: bool,
) -> AppResult<bool> {
    let extension = export_extension(&format)?.to_string();
    tauri::async_runtime::spawn_blocking(move || {
        let studio = app.state::<Studio>();
        let snapshot = get_snapshot(&studio, &id)?;
        let menu = app
            .dialog()
            .file()
            .add_filter("Export", &[extension.as_str()])
            .set_file_name(format!("lyrics.{extension}"));
        let Some(destination) = menu.blocking_save_file() else {
            return Ok(false);
        };
        let temp = tempfile::tempdir().map_err(err)?;
        let project = temp.path().join("project.json");
        fs::write(&project, snapshot.to_string()).map_err(err)?;
        let mut command = engine()?;
        command
            .args(["export", "--project"])
            .arg(project)
            .args(["--format", &format, "--out"])
            .arg(destination.into_path().map_err(err)?);
        if partial && format == "lrc" {
            command.arg("--partial");
        }
        checked_output(command.output().map_err(err)?)?;
        Ok(true)
    })
    .await
    .map_err(err)?
}

#[tauri::command]
async fn edit_lyrics(
    app: AppHandle,
    id: String,
    lyrics: String,
    imported: Option<lrclib::ImportedLyrics>,
) -> AppResult<Opened> {
    tauri::async_runtime::spawn_blocking(move || {
        if lyrics.len() > 2 * 1024 * 1024 {
            return Err("Lyrics exceed 2 MiB.".into());
        }
        let studio = app.state::<Studio>();
        let snapshot = get_snapshot(&studio, &id)?;
        let expected = snapshot["revision"].as_i64().ok_or("Invalid revision.")?;
        let temp = tempfile::tempdir().map_err(err)?;
        let project = temp.path().join("project.json");
        let reference = temp.path().join("reference.txt");
        fs::write(&project, snapshot.to_string()).map_err(err)?;
        fs::write(&reference, lyrics.as_bytes()).map_err(err)?;
        let output = checked_output(
            engine()?
                .args(["edit-lyrics", "--project"])
                .arg(project)
                .arg("--lyrics")
                .arg(reference)
                .output()
                .map_err(err)?,
        )?;
        let mut updated: Value = serde_json::from_slice(&output).map_err(err)?;
        if let Some(imported) = imported {
            lrclib::apply_import(&studio, &snapshot, &mut updated, imported)?;
        }
        updated["revision"] = json!(expected.checked_add(1).ok_or("Revision limit reached.")?);
        studio
            .store
            .lock()
            .map_err(err)?
            .save_revision(&updated, expected)
            .map_err(err)?;
        let media = studio.sources.lock().map_err(err)?.get(&id).cloned();
        Ok(Opened {
            snapshot: updated,
            media,
        })
    })
    .await
    .map_err(err)?
}

#[tauri::command]
async fn preview_export(
    app: AppHandle,
    id: String,
    format: String,
    partial: bool,
) -> AppResult<String> {
    export_extension(&format)?;
    tauri::async_runtime::spawn_blocking(move || {
        let studio = app.state::<Studio>();
        let snapshot = get_snapshot(&studio, &id)?;
        let temp = tempfile::tempdir().map_err(err)?;
        let project = temp.path().join("project.json");
        fs::write(&project, snapshot.to_string()).map_err(err)?;
        let mut command = engine()?;
        command
            .args(["export", "--project"])
            .arg(project)
            .args(["--format", &format]);
        if partial && format == "lrc" {
            command.arg("--partial");
        }
        String::from_utf8(checked_output(command.output().map_err(err)?)?).map_err(err)
    })
    .await
    .map_err(err)?
}

fn main() {
    let mut arguments = std::env::args_os().skip(1);
    if arguments
        .next()
        .is_some_and(|argument| argument == "--automation")
    {
        std::process::exit(automation::run(arguments.collect()));
    }
    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .setup(|app| {
            let runtime = std::env::var_os("LYRICSYNC_RUNTIME_DIR").map(PathBuf::from);
            let _ =
                SETUP_ROOT.set(runtime.unwrap_or(app.path().app_local_data_dir()?.join("runtime")));
            let data = match std::env::var_os("LYRICSYNC_WORKSPACE") {
                Some(path) => PathBuf::from(path),
                None => app.path().app_local_data_dir()?,
            };
            app.manage(Studio::open(&data).map_err(std::io::Error::other)?);
            app.manage(video::VideoState::default());
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            list_projects,
            open_project,
            import_project,
            create_project,
            relink_audio,
            stems::link_vocal_stem,
            stems::set_vocal_stem_offset,
            stems::unlink_vocal_stem,
            stems::vocal_stem_preview,
            save_revision,
            journal_draft,
            recover_draft,
            get_waveform,
            export_project,
            video::render_music_video,
            video::cancel_music_video,
            preview_export,
            edit_lyrics,
            setup::setup_status,
            setup::install_components,
            jobs::start_job,
            jobs::cancel_job,
            jobs::apply_candidate,
            jobs::list_alignment_passes,
            lrclib::lrclib_lookup,
            lrclib::lrclib_search,
            lrclib::lrclib_import_timings,
            lrclib::lrclib_reference,
            lrclib::prepare_publish,
            lrclib::confirm_publish,
            lrclib::publication_status,
            lrclib::check_publish,
            lrclib::cancel_publish
        ])
        .run(tauri::generate_context!())
        .expect("LyricSync Studio desktop runtime");
}
