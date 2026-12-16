use crate::{engine, err, get_snapshot, supervisor::ProcessGroup, AppResult, Studio};
use serde::Deserialize;
use std::fs::{self, File};
use std::io::{BufRead, BufReader};
use std::path::PathBuf;
use std::process::Stdio;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Duration;
use tauri::{ipc::Channel, AppHandle, Manager, State};
use tauri_plugin_dialog::DialogExt;

#[derive(Default)]
pub struct VideoState {
    active: Mutex<Option<Arc<AtomicBool>>>,
    preview: Mutex<Option<tempfile::TempDir>>,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct VideoOptions {
    layout: String,
    palette: String,
    karaoke: bool,
    show_visualizer: Option<bool>,
    use_artwork: Option<bool>,
    show_track_details: Option<bool>,
    long_pause_ms: Option<u32>,
    allow_partial: bool,
    preview_at_ms: Option<u64>,
}

#[tauri::command]
pub async fn render_music_video(
    app: AppHandle,
    id: String,
    options: VideoOptions,
    progress: Channel<f64>,
) -> AppResult<Option<PathBuf>> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<VideoState>();
        let cancelled = Arc::new(AtomicBool::new(false));
        {
            let mut active = state.active.lock().map_err(err)?;
            if active.is_some() {
                return Err("A music video is already rendering.".into());
            }
            *active = Some(cancelled.clone());
        }
        let result = render(&app, &id, options, &cancelled, progress);
        *state.active.lock().map_err(err)? = None;
        result
    })
    .await
    .map_err(err)?
}

#[tauri::command]
pub fn cancel_music_video(state: State<'_, VideoState>) -> AppResult<()> {
    if let Some(cancelled) = &*state.active.lock().map_err(err)? {
        cancelled.store(true, Ordering::Relaxed);
    }
    Ok(())
}

fn render(
    app: &AppHandle,
    id: &str,
    options: VideoOptions,
    cancelled: &AtomicBool,
    progress: Channel<f64>,
) -> AppResult<Option<PathBuf>> {
    let studio = app.state::<Studio>();
    let state = app.state::<VideoState>();
    let snapshot = get_snapshot(&studio, id)?;
    let source = studio
        .sources
        .lock()
        .map_err(err)?
        .get(id)
        .cloned()
        .ok_or("Link the original source audio first.")?;
    let duration = snapshot["audio"]["duration_ms"]
        .as_u64()
        .ok_or("Missing track duration.")?;
    let destination = if options.preview_at_ms.is_none() {
        let file = app
            .dialog()
            .file()
            .add_filter("MP4 video", &["mp4"])
            .set_file_name("lyric-video.mp4")
            .blocking_save_file();
        let Some(file) = file else { return Ok(None) };
        let path = file.into_path().map_err(err)?;
        if !path
            .extension()
            .and_then(|value| value.to_str())
            .is_some_and(|ext| ext.eq_ignore_ascii_case("mp4"))
            || path.symlink_metadata().is_ok()
        {
            return Err("Choose a new .mp4 filename.".into());
        }
        Some(path)
    } else {
        None
    };
    let folder = tempfile::tempdir_in(
        destination
            .as_ref()
            .and_then(|path| path.parent())
            .unwrap_or(&studio.job_root),
    )
    .map_err(err)?;
    let project = folder.path().join("project.json");
    let rendered = folder.path().join("video.mp4");
    let updates = folder.path().join("progress.txt");
    let diagnostics = folder.path().join("errors.txt");
    fs::write(&project, snapshot.to_string()).map_err(err)?;
    let mut command = engine()?;
    command
        .args(["render-video", "--project"])
        .arg(project)
        .arg("--audio")
        .arg(source)
        .arg("--out")
        .arg(&rendered)
        .args([
            "--layout",
            &options.layout,
            "--palette",
            &options.palette,
            "--progress",
        ])
        .stdin(Stdio::null())
        .stdout(File::create(&updates).map_err(err)?)
        .stderr(File::create(&diagnostics).map_err(err)?);
    let clip_duration = if let Some(start) = options.preview_at_ms {
        if start >= duration {
            return Err("The preview start must be inside the track.".into());
        }
        command.arg("--preview-at-ms").arg(start.to_string());
        (duration - start).min(12_000)
    } else {
        duration
    };
    if !options.karaoke {
        command.arg("--line-only");
    }
    if options.show_visualizer == Some(false) {
        command.arg("--no-visualizer");
    }
    if options.use_artwork == Some(false) {
        command.arg("--no-artwork");
    }
    if options.show_track_details == Some(false) {
        command.arg("--no-track-details");
    }
    if let Some(pause) = options.long_pause_ms {
        command.arg("--long-pause-ms").arg(pause.to_string());
    }
    if options.allow_partial {
        command.arg("--allow-partial");
    }
    let mut updates = BufReader::new(File::open(updates).map_err(err)?);
    let mut child = command.spawn().map_err(err)?;
    let group = match ProcessGroup::attach(&child) {
        Ok(group) => group,
        Err(error) => {
            let _ = child.kill();
            let _ = child.wait();
            return Err(error);
        }
    };
    let status = loop {
        if cancelled.load(Ordering::Relaxed) {
            drop(group);
            let _ = child.kill();
            let _ = child.wait();
            return Err("Video render cancelled.".into());
        }
        if let Some(status) = child.try_wait().map_err(err)? {
            break status;
        }
        let mut line = String::new();
        while updates.read_line(&mut line).map_err(err)? != 0 {
            if let Some(time) = line
                .trim_end()
                .strip_prefix("out_time_us=")
                .and_then(|value| value.parse::<f64>().ok())
            {
                let _ = progress.send((time / (clip_duration as f64 * 1000.0)).clamp(0.0, 0.99));
            }
            line.clear();
        }
        std::thread::sleep(Duration::from_millis(150));
    };
    drop(updates);
    if !status.success() {
        let detail = fs::read_to_string(diagnostics).unwrap_or_default();
        return Err(detail
            .lines()
            .last()
            .unwrap_or("The local video render failed.")
            .into());
    }
    if cancelled.load(Ordering::Relaxed) {
        return Err("Video render cancelled.".into());
    }
    let path = if let Some(path) = destination {
        tempfile::TempPath::from_path(rendered)
            .persist_noclobber(&path)
            .map_err(err)?;
        path
    } else {
        let mut preview = state.preview.lock().map_err(err)?;
        // Only the rendered file is served to the WebView. Keep it alive until
        // the next preview replaces it or the app exits.
        let rendered = dunce::canonicalize(rendered).map_err(err)?;
        fs::remove_file(folder.path().join("project.json")).map_err(err)?;
        app.asset_protocol_scope()
            .allow_file(&rendered)
            .map_err(err)?;
        if let Some(old) = preview.replace(folder) {
            let _ = app
                .asset_protocol_scope()
                .forbid_file(old.path().join("video.mp4"));
        }
        rendered
    };
    let _ = progress.send(1.0);
    Ok(Some(path))
}
