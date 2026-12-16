use super::{
    checked_output, engine, err, get_snapshot, media_hash, pick_audio, AppResult, Opened, Studio,
};
use serde_json::{json, Value};
use std::path::{Path, PathBuf};
use tauri::{AppHandle, Manager};

pub fn verified_path(snapshot: &Value) -> AppResult<PathBuf> {
    let stem = &snapshot["stem"];
    let path = stem["path"].as_str().ok_or("Link a vocal stem first.")?;
    if !Path::new(path).is_absolute() {
        return Err("Relink the vocal stem using the native picker.".into());
    }
    let path =
        dunce::canonicalize(path).map_err(|_| "The vocal stem is unavailable. Relink it.")?;
    if media_hash(&path).ok().as_deref() != stem["sha256"].as_str() {
        return Err("The vocal stem changed. Relink the original stem.".into());
    }
    Ok(path)
}

fn save_stem(
    studio: &Studio,
    id: &str,
    mut snapshot: Value,
    stem: Option<Value>,
) -> AppResult<Opened> {
    let revision = snapshot["revision"]
        .as_i64()
        .ok_or("Invalid project revision.")?;
    if let Some(asset) = stem {
        snapshot["stem"] = asset;
    } else {
        snapshot
            .as_object_mut()
            .ok_or("Invalid project data.")?
            .remove("stem");
    }
    snapshot["revision"] = json!(revision.checked_add(1).ok_or("Revision limit reached.")?);
    studio
        .store
        .lock()
        .map_err(err)?
        .save_revision(&snapshot, revision)
        .map_err(err)?;
    let media = studio.sources.lock().map_err(err)?.get(id).cloned();
    Ok(Opened { snapshot, media })
}

#[tauri::command]
pub async fn link_vocal_stem(app: AppHandle, id: String) -> AppResult<Option<Opened>> {
    tauri::async_runtime::spawn_blocking(move || {
        let studio = app.state::<Studio>();
        let snapshot = get_snapshot(&studio, &id)?;
        let Some(path) = pick_audio(&app)? else {
            return Ok(None);
        };
        let scratch = tempfile::tempdir_in(&studio.job_root).map_err(err)?;
        let text = scratch.path().join("reference.txt");
        std::fs::write(&text, []).map_err(err)?;
        let bytes = checked_output(
            engine()?
                .args(["draft", "--allow-empty", "--audio"])
                .arg(&path)
                .arg("--lyrics")
                .arg(text)
                .output()
                .map_err(err)?,
        )?;
        let inspected: Value = serde_json::from_slice(&bytes).map_err(err)?;
        let mut stem = inspected["audio"].clone();
        let same_stem = snapshot["stem"]["sha256"] == stem["sha256"];
        stem["offset_ms"] = if same_stem {
            snapshot["stem"]["offset_ms"].clone()
        } else {
            json!(0)
        };
        save_stem(&studio, &id, snapshot, Some(stem)).map(Some)
    })
    .await
    .map_err(err)?
}

#[tauri::command]
pub fn set_vocal_stem_offset(
    studio: tauri::State<'_, Studio>,
    id: String,
    offset_ms: i64,
) -> AppResult<Opened> {
    let snapshot = get_snapshot(&studio, &id)?;
    let mut stem = snapshot["stem"].clone();
    let length = stem["duration_ms"]
        .as_i64()
        .ok_or("Link a vocal stem first.")?;
    let master = snapshot["audio"]["duration_ms"]
        .as_i64()
        .ok_or("Missing master duration.")?;
    if !(-length < offset_ms && offset_ms < master) {
        return Err("The stem must overlap the recording at the chosen offset.".into());
    }
    stem["offset_ms"] = json!(offset_ms);
    save_stem(&studio, &id, snapshot, Some(stem))
}

#[tauri::command]
pub fn unlink_vocal_stem(studio: tauri::State<'_, Studio>, id: String) -> AppResult<Opened> {
    let snapshot = get_snapshot(&studio, &id)?;
    save_stem(&studio, &id, snapshot, None)
}

#[tauri::command]
pub async fn vocal_stem_preview(app: AppHandle, id: String) -> AppResult<PathBuf> {
    tauri::async_runtime::spawn_blocking(move || {
        let studio = app.state::<Studio>();
        let path = verified_path(&get_snapshot(&studio, &id)?)?;
        app.asset_protocol_scope().allow_file(&path).map_err(err)?;
        Ok(path)
    })
    .await
    .map_err(err)?
}
