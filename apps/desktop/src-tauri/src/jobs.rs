use super::{err, get_snapshot, media_hash, read_project, supervisor, AppResult, Opened, Studio};
use serde_json::json;
use std::fs;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use tauri::{AppHandle, Emitter, Manager, State};

#[tauri::command]
pub async fn start_job(
    app: AppHandle,
    id: String,
    separate_vocals: Option<bool>,
    selection: Option<serde_json::Value>,
    use_stem: Option<bool>,
) -> AppResult<String> {
    tauri::async_runtime::spawn_blocking(move || {
        let separate_vocals = separate_vocals.unwrap_or_default();
        let studio = app.state::<Studio>();
        let snapshot = get_snapshot(&studio, &id)?;
        let stem = if use_stem.unwrap_or_default() {
            if separate_vocals {
                return Err("Choose either the vocal stem or automatic separation.".into());
            }
            Some(super::stems::verified_path(&snapshot)?)
        } else { None };
        let expected_signal = if stem.is_some() { "vocal_stem" } else if separate_vocals { "separated_vocals" } else { "mix" };
        let base = snapshot["revision"].as_i64().ok_or("Invalid project revision")?;
        let source = studio.sources.lock().map_err(err)?.get(&id).cloned()
            .ok_or("Link the source audio before aligning.")?;
        let cancelled = Arc::new(AtomicBool::new(false));
        {
            let mut active = studio.active_job.lock().map_err(err)?;
            if active.is_some() {
                return Err("An alignment job is already running.".into());
            }
            *active = Some((id.clone(), cancelled.clone()));
        }
        let run = (|| -> AppResult<String> {
            let expected = snapshot["audio"]["sha256"].as_str().ok_or("Missing audio fingerprint.")?;
            if media_hash(&source)? != expected {
                return Err("The audio changed after import. Relink the original file.".into());
            }
            let scratch = tempfile::tempdir_in(&studio.job_root).map_err(err)?;
            let root = dunce::canonicalize(scratch.path()).map_err(err)?;
            let job_id = uuid::Uuid::new_v4().to_string();
            let folder = root.join(&job_id);
            fs::create_dir(&folder).map_err(err)?;
            let reference = folder.join("reference.txt");
            let manifest = folder.join("manifest.json");
            let snapshot_path = folder.join("snapshot.json");
            fs::write(&reference, snapshot["raw_lyrics"].as_str().ok_or("Missing lyrics.")?).map_err(err)?;
            fs::write(&snapshot_path, snapshot.to_string()).map_err(err)?;
            fs::write(&manifest, json!({"v":1, "audio":dunce::canonicalize(source).map_err(err)?,
                "lyrics":reference, "snapshot":snapshot_path, "language":snapshot["metadata"]["language"],
                "device":"cpu", "separate_vocals":separate_vocals, "selection":selection, "stem":stem}).to_string()).map_err(err)?;
            studio.store.lock().map_err(err)?.start_job(&job_id, &id, base).map_err(err)?;
            let run = (|| {
                supervisor::align(&root, &job_id, &manifest, &cancelled, |message| {
                    let _ = app.emit("align-progress", json!({"project":id, "stage":message["stage"], "fraction":message["fraction"]}));
                })?;
                let artifact_path = folder.join("alignment.json");
                if dunce::canonicalize(&artifact_path).map_err(err)? != artifact_path {
                    return Err("Worker artifact escaped the job directory.".to_string());
                }
                let mut artifact = read_project(artifact_path)?;
                if artifact["audio"]["sha256"].as_str() != Some(expected) || artifact["raw_lyrics"] != snapshot["raw_lyrics"] {
                    return Err("Worker result does not match the project inputs.".into());
                }
                if !artifact["candidate"]["vocal_range"].is_object()
                    || artifact["vocal_range"] != snapshot["vocal_range"]
                    || artifact["candidate"]["signal"] != expected_signal
                    || &artifact["candidate"]["selection"] != selection.as_ref().unwrap_or(&serde_json::Value::Null)
                {
                    return Err("The local engine did not apply the project timing constraints. Update it in Setup.".into());
                }
                artifact["project_id"] = json!(id);
                artifact["revision"] = json!(base);
                artifact["created_at"] = snapshot["created_at"].clone();
                studio.store.lock().map_err(err)?.complete_alignment(&job_id, &id, base, &artifact).map_err(err)
            })();
            if run.is_err() {
                let terminal = if cancelled.load(Ordering::Relaxed) { "cancelled" } else { "failed" };
                studio.store.lock().map_err(err)?.finish_job(&job_id, terminal, Some(terminal)).map_err(err)?;
            }
            run.map(|()| job_id)
        })();
        *studio.active_job.lock().map_err(err)? = None;
        run
    }).await.map_err(err)?
}

#[tauri::command]
pub fn cancel_job(studio: State<'_, Studio>, id: String) -> AppResult<()> {
    let active = studio.active_job.lock().map_err(err)?;
    let Some((_, cancel)) = active.as_ref().filter(|(project, _)| project == &id) else {
        return Err("No alignment is running for this project.".into());
    };
    cancel.store(true, Ordering::Relaxed);
    Ok(())
}

#[tauri::command]
pub fn apply_candidate(
    studio: State<'_, Studio>,
    id: String,
    candidate: String,
    selected: Option<Vec<String>>,
) -> AppResult<Opened> {
    let mut store = studio.store.lock().map_err(err)?;
    let snapshot = store
        .prepare_candidate_selection(&id, &candidate, selected.as_deref())
        .map_err(err)?;
    let prior = snapshot["revision"].as_i64().ok_or("Invalid revision.")? - 1;
    store.save_revision(&snapshot, prior).map_err(err)?;
    let media = studio.sources.lock().map_err(err)?.get(&id).cloned();
    Ok(Opened { snapshot, media })
}

#[tauri::command]
pub fn list_alignment_passes(
    studio: State<'_, Studio>,
    id: String,
) -> AppResult<Vec<serde_json::Value>> {
    studio
        .store
        .lock()
        .map_err(err)?
        .list_alignment_passes(&id)
        .map_err(err)
}
