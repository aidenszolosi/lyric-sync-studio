use super::supervisor::ProcessGroup;
use super::{err, get_snapshot, managed_python, AppResult, Studio};
use serde::Deserialize;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::fs;
use std::io::Write;
use std::path::{Path, PathBuf};
use std::process::Stdio;
use std::time::{SystemTime, UNIX_EPOCH};
use tauri::{AppHandle, Manager};
use tauri_plugin_dialog::{DialogExt, MessageDialogButtons};

const MAX_AGE_SECONDS: u64 = 24 * 60 * 60;

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ImportedLyrics {
    record_id: i64,
    publish_back: bool,
    include_versions: bool,
}

#[derive(Default)]
pub enum Publication {
    #[default]
    Idle,
    Prepared(Value),
    Running {
        id: String,
        cancel_file: PathBuf,
    },
}

fn provider_request(mode: &str, data: &Value, cancel_file: Option<&Path>) -> AppResult<Value> {
    let mut command = managed_python()?;
    command.args(["-m", "lyricsync_lrclib", mode]);
    if let Some(file) = cancel_file {
        command.arg("--cancel-file").arg(file);
    }
    let mut child = command
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .map_err(err)?;
    let _group = match ProcessGroup::attach(&child) {
        Ok(group) => group,
        Err(error) => {
            let _ = child.kill();
            let _ = child.wait();
            return Err(error);
        }
    };
    let write = (|| -> AppResult<()> {
        let mut input = child
            .stdin
            .take()
            .ok_or("LRCLIB client input is unavailable.")?;
        input.write_all(data.to_string().as_bytes()).map_err(err)
    })();
    if let Err(error) = write {
        let _ = child.kill();
        let _ = child.wait();
        return Err(error);
    }
    let output = child.wait_with_output().map_err(err)?;
    let reply: Value = serde_json::from_slice(&output.stdout).map_err(|_| {
        "The LRCLIB client could not start. Verify the local engine in Setup.".to_string()
    })?;
    if (output.status.success() && reply.get("result").is_some()) || reply.get("error").is_some() {
        Ok(reply)
    } else {
        Err("The LRCLIB client did not return a valid response.".into())
    }
}

fn provider_result(reply: Value) -> AppResult<Value> {
    if let Some(result) = reply.get("result") {
        return Ok(result.clone());
    }
    let error = &reply["error"];
    let reason = error["message"]
        .as_str()
        .unwrap_or("LRCLIB request failed.");
    match error["retry_after"].as_u64() {
        Some(wait) => Err(format!("{reason} Retry after {wait} seconds.")),
        None => Err(reason.into()),
    }
}

fn signature(snapshot: &Value) -> Value {
    let metadata = &snapshot["metadata"];
    json!({
        "title": metadata["title"], "artist": metadata["artist"], "album": metadata["album"],
        "duration_ms": snapshot["audio"]["duration_ms"]
    })
}

fn cache_key(signature: &Value, include_versions: bool) -> String {
    let base = format!(
        "lrclib/v1/{:x}",
        Sha256::digest(signature.to_string().as_bytes())
    );
    if include_versions {
        format!("{base}/versions")
    } else {
        base
    }
}

fn cached_record(
    studio: &Studio,
    snapshot: &Value,
    record_id: i64,
    include_versions: bool,
) -> AppResult<Value> {
    let key = cache_key(&signature(snapshot), include_versions);
    let store = studio.store.lock().map_err(err)?;
    if let Some(cached) = store.get_setting(&key).map_err(err)? {
        if let Some(record) = cached["data"]["records"].as_array().and_then(|records| {
            records
                .iter()
                .find(|record| record["id"].as_i64() == Some(record_id))
        }) {
            return Ok(record.clone());
        }
    }
    Err("Look up this LRCLIB recording again before importing it.".into())
}

pub fn apply_import(
    studio: &Studio,
    prior: &Value,
    updated: &mut Value,
    imported: ImportedLyrics,
) -> AppResult<()> {
    let record = cached_record(studio, prior, imported.record_id, imported.include_versions)?;
    if imported.publish_back {
        let seconds = record["duration_seconds"]
            .as_f64()
            .ok_or("Missing LRCLIB duration.")?;
        let local_ms = prior["audio"]["duration_ms"]
            .as_f64()
            .ok_or("Missing source duration.")?;
        if (seconds - local_ms / 1000.0).abs() > 2.0 {
            return Err("This LRCLIB duration differs from the recording. Import the text without linking the record.".into());
        }
        for field in ["title", "artist", "album"] {
            updated["metadata"][field] = record[field].clone();
        }
        updated["lrclib_record_id"] = json!(imported.record_id);
    } else if let Some(fields) = updated.as_object_mut() {
        fields.remove("lrclib_record_id");
    }
    Ok(())
}

#[tauri::command]
pub async fn lrclib_reference(
    app: AppHandle,
    id: String,
    record_id: i64,
    include_versions: bool,
) -> AppResult<String> {
    tauri::async_runtime::spawn_blocking(move || {
        let studio = app.state::<Studio>();
        let snapshot = get_snapshot(&studio, &id)?;
        let record = cached_record(&studio, &snapshot, record_id, include_versions)?;
        let result = provider_result(provider_request(
            "reference",
            &json!({"record": record}),
            None,
        )?)?;
        let lyrics = result
            .as_str()
            .ok_or("LRCLIB returned invalid reference lyrics.")?;
        if lyrics.len() > 2 * 1024 * 1024 {
            return Err("The LRCLIB lyrics exceed the 2 MiB project limit.".into());
        }
        Ok(lyrics.to_owned())
    })
    .await
    .map_err(err)?
}

#[tauri::command]
pub async fn lrclib_lookup(
    app: AppHandle,
    id: String,
    refresh: bool,
    include_versions: Option<bool>,
) -> AppResult<Value> {
    tauri::async_runtime::spawn_blocking(move || {
        let studio = app.state::<Studio>();
        let snapshot = get_snapshot(&studio, &id)?;
        let mut signature = signature(&snapshot);
        let include_versions = include_versions.unwrap_or_default();
        let cache_key = cache_key(&signature, include_versions);
        let cache = studio
            .store
            .lock()
            .map_err(err)?
            .get_setting(&cache_key)
            .map_err(err)?;
        let now = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map_err(err)?
            .as_secs();
        if let Some(saved) = &cache {
            if !refresh
                && saved["timestamp"]
                    .as_u64()
                    .is_some_and(|timestamp| now.saturating_sub(timestamp) < MAX_AGE_SECONDS)
            {
                return Ok(json!({"data": saved["data"], "cached": true, "stale": false}));
            }
        }

        signature["include_versions"] = json!(include_versions);
        let reply = provider_request("lookup", &signature, None)?;
        if let Some(result) = reply.get("result") {
            let entry = json!({"data": result, "timestamp": now});
            studio
                .store
                .lock()
                .map_err(err)?
                .put_setting(&cache_key, &entry)
                .map_err(err)?;
            return Ok(json!({"data": result, "cached": false, "stale": false}));
        }
        let error = &reply["error"];
        let reason = error["message"].as_str().unwrap_or("LRCLIB lookup failed.");
        if let Some(saved) = cache.filter(|_| {
            matches!(
                error["code"].as_str(),
                Some("offline" | "remote_error" | "rate_limit")
            )
        }) {
            return Ok(
                json!({"data": saved["data"], "cached": true, "stale": true, "warning": reason}),
            );
        }
        provider_result(reply)
    })
    .await
    .map_err(err)?
}

#[tauri::command]
pub async fn prepare_publish(
    app: AppHandle,
    id: String,
    rights_attested: bool,
) -> AppResult<Value> {
    tauri::async_runtime::spawn_blocking(move || {
        if !rights_attested {
            return Err("Confirm that you have permission to publish these lyrics.".into());
        }
        let studio = app.state::<Studio>();
        let snapshot = get_snapshot(&studio, &id)?;
        let prepared = provider_result(provider_request(
            "prepare",
            &json!({"snapshot": snapshot, "rights_attested": rights_attested}),
            None,
        )?)?;
        if prepared["project_id"] != snapshot["project_id"]
            || prepared["revision"] != snapshot["revision"]
        {
            return Err("Prepared lyrics belong to a different revision.".into());
        }
        let mut publication = studio.publication.lock().map_err(err)?;
        if matches!(*publication, Publication::Running { .. }) {
            return Err("A publication is already running.".into());
        }
        *publication = Publication::Prepared(prepared.clone());
        Ok(prepared)
    })
    .await
    .map_err(err)?
}

#[tauri::command]
pub async fn confirm_publish(
    app: AppHandle,
    id: String,
    hash: String,
    acknowledge_existing: bool,
) -> AppResult<Option<Value>> {
    tauri::async_runtime::spawn_blocking(move || {
        let studio = app.state::<Studio>();
        let prepared = match &*studio.publication.lock().map_err(err)? {
            Publication::Prepared(value) if value["project_id"] == id && value["confirmation_hash"] == hash => value.clone(),
            _ => return Err("Prepare and review the current lyrics before publishing.".into()),
        };
        if !prepared["existing"].is_null() && !acknowledge_existing {
            return Err("Review the existing LRCLIB record before publishing another version.".into());
        }
        let revision = prepared["revision"].as_i64().ok_or("Invalid publication revision.")?;
        let saved = get_snapshot(&studio, &id)?;
        if saved["revision"].as_i64() != Some(revision) {
            return Err("The project has changed. Prepare the current revision again.".into());
        }
        let title = saved["metadata"]["title"].as_str().unwrap_or("the selected track");
        let approved = app.dialog().message(format!(
            "Publish the reviewed lyrics for “{title}” to LRCLIB? The lyrics will be public and may remain in caches."
        )).title("Confirm public publication")
            .buttons(MessageDialogButtons::OkCancelCustom("Publish publicly".into(), "Cancel".into()))
            .blocking_show();
        if !approved {
            return Ok(None);
        }
        if get_snapshot(&studio, &id)?["revision"].as_i64() != Some(revision) {
            return Err("The project has changed. Prepare the current revision again.".into());
        }
        let temp = tempfile::tempdir_in(&studio.job_root).map_err(err)?;
        let cancel_file = temp.path().join("cancel.signal");
        {
            let mut publication = studio.publication.lock().map_err(err)?;
            if !matches!(&*publication, Publication::Prepared(current) if current["confirmation_hash"] == hash) {
                return Err("The publication is already running or the preview has changed.".into());
            }
            *publication = Publication::Running { id: id.clone(), cancel_file: cancel_file.clone() };
        }
        let receipt = (|| {
            let receipt_id = uuid::Uuid::new_v4().to_string();
            let digest = prepared["payload_hash"].as_str().ok_or("The prepared publication has no payload hash.")?;
            studio.store.lock().map_err(err)?.reserve_publish_receipt(&receipt_id, &id, revision, digest).map_err(err)?;
            let receipt = provider_result(provider_request("confirm", &json!({
                "prepared":prepared, "project_id":id, "revision":revision, "confirmation_hash":hash,
                "acknowledge_existing":acknowledge_existing,
            }), Some(&cancel_file))?)?;
            studio.store.lock().map_err(err)?.finish_publish_receipt(&receipt_id, &receipt).map_err(err)?;
            Ok::<_, String>(Some(receipt))
        })();
        *studio.publication.lock().map_err(err)? = Publication::Idle;
        receipt
    }).await.map_err(err)?
}

#[tauri::command]
pub fn cancel_publish(app: AppHandle, id: String) -> AppResult<()> {
    let studio = app.state::<Studio>();
    let publication = studio.publication.lock().map_err(err)?;
    if let Publication::Running {
        id: running,
        cancel_file,
    } = &*publication
    {
        if running == &id {
            return fs::write(cancel_file, []).map_err(err);
        }
    }
    Err("There is no cancellable publication for this project.".into())
}
