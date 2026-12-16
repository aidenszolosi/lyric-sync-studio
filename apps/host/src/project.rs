use rusqlite::{params, Connection, OptionalExtension, TransactionBehavior};
use serde_json::Value;
use std::collections::HashSet;
use std::error::Error;
use std::path::Path;
use std::sync::OnceLock;
use std::time::Duration;

type ProjectResult<T> = Result<T, Box<dyn Error>>;

const MIGRATION: &str = include_str!("../migrations/001_initial.sql");
const SCHEMA: &str = include_str!("../../../packages/schema/project-v1.json");
static VALIDATOR: OnceLock<jsonschema::Validator> = OnceLock::new();

pub struct ProjectStore {
    connection: Connection,
}

impl ProjectStore {
    pub fn open(path: &Path) -> ProjectResult<Self> {
        Self::migrate(Connection::open(path)?)
    }

    fn migrate(mut connection: Connection) -> ProjectResult<Self> {
        connection.pragma_update(None, "foreign_keys", true)?;
        connection.busy_timeout(Duration::from_secs(5))?;
        let migration = connection.transaction_with_behavior(TransactionBehavior::Immediate)?;
        let version: u64 = migration.pragma_query_value(None, "user_version", |row| row.get(0))?;
        match version {
            0 => migration.execute_batch(MIGRATION)?,
            1 => {}
            _ => return Err(format!("Unrecognized SQLite schema version {version}").into()),
        }
        migration.commit()?;
        Ok(Self { connection })
    }

    pub fn save_revision(&mut self, snapshot: &Value, expected: i64) -> ProjectResult<()> {
        validate(snapshot)?;
        let id = snapshot["project_id"].as_str().unwrap();
        let next = snapshot["revision"]
            .as_i64()
            .ok_or("Revision is outside the database range")?;
        if expected != 0 && expected.checked_add(1) != Some(next) {
            return Err("Snapshot revision must directly follow the expected revision".into());
        }
        let txn = self
            .connection
            .transaction_with_behavior(TransactionBehavior::Immediate)?;
        let current: Option<i64> = txn
            .query_row(
                "SELECT current_revision FROM projects WHERE id=?1",
                params![id],
                |row| row.get(0),
            )
            .optional()?;
        if expected != current.unwrap_or_default() {
            return Err(format!(
                "Stale revision for {id}. Current revision is {}",
                current.unwrap_or_default()
            )
            .into());
        }
        match current {
            None => {
                txn.execute(
                    "INSERT INTO projects VALUES (?1,?2,?3)",
                    params![id, snapshot["created_at"].as_str(), next],
                )?;
            }
            Some(_) => {
                let original_date: String = txn.query_row(
                    "SELECT created_at FROM projects WHERE id=?1",
                    params![id],
                    |row| row.get(0),
                )?;
                if Some(original_date.as_str()) != snapshot["created_at"].as_str() {
                    return Err("Project creation date cannot change between revisions".into());
                }
                txn.execute(
                    "UPDATE projects SET current_revision=?1 WHERE id=?2",
                    params![next, id],
                )?;
            }
        }
        for asset in [&snapshot["audio"], &snapshot["stem"]] {
            if !asset.is_null() {
                txn.execute(
                    "INSERT INTO audio_assets VALUES (?1,?2,?3,?4,?5,?6)
                     ON CONFLICT(project_id,sha256,source_path) DO NOTHING",
                    params![
                        id,
                        asset["sha256"].as_str(),
                        asset["path"].as_str(),
                        asset["duration_ms"].as_i64(),
                        asset["sample_rate"].as_i64(),
                        asset["channels"].as_i64()
                    ],
                )?;
            }
        }
        txn.execute(
            "INSERT INTO lyric_revisions VALUES (?1,?2,?3)",
            params![id, next, snapshot.to_string()],
        )?;
        txn.commit()?;
        Ok(())
    }

    pub fn open_current(&self, project_id: &str) -> ProjectResult<Option<Value>> {
        let row: Option<String> = self
            .connection
            .query_row(
                "SELECT r.snapshot FROM projects p JOIN lyric_revisions r
             ON p.id=r.project_id AND p.current_revision=r.revision WHERE p.id=?1",
                params![project_id],
                |row| row.get(0),
            )
            .optional()?;
        row.map(|encoded| -> ProjectResult<_> {
            let snapshot = serde_json::from_str(&encoded)?;
            validate(&snapshot)?;
            Ok(snapshot)
        })
        .transpose()
    }

    pub fn list_projects(&self) -> ProjectResult<Vec<Value>> {
        let mut query = self.connection.prepare(
            "SELECT p.id, p.current_revision, json_extract(r.snapshot,'$.metadata.title'),
             json_extract(r.snapshot,'$.metadata.artist'), json_extract(r.snapshot,'$.audio.path')
             FROM projects p JOIN lyric_revisions r ON p.id=r.project_id AND p.current_revision=r.revision
             ORDER BY p.created_at DESC",
        )?;
        let rows = query
            .query_map([], |row| {
                let path: String = row.get(4)?;
                let filename = Path::new(&path).file_stem().and_then(|part| part.to_str());
                let title: String = row.get(2)?;
                Ok(serde_json::json!({
                    "id": row.get::<_, String>(0)?,
                    "revision": row.get::<_, i64>(1)?,
                    "title": if title.is_empty() {filename.unwrap_or("Untitled")} else {&title},
                    "artist": row.get::<_, String>(3)?,
                }))
            })?
            .collect::<Result<Vec<_>, _>>()?;
        Ok(rows)
    }

    pub fn get_setting(&self, key: &str) -> ProjectResult<Option<Value>> {
        let encoded: Option<String> = self
            .connection
            .query_row(
                "SELECT value FROM settings WHERE key=?1",
                params![key],
                |row| row.get(0),
            )
            .optional()?;
        Ok(encoded.as_deref().map(serde_json::from_str).transpose()?)
    }

    pub fn put_setting(&mut self, key: &str, value: &Value) -> ProjectResult<()> {
        self.connection.execute(
            "INSERT INTO settings VALUES (?1,?2) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            params![key, value.to_string()],
        )?;
        Ok(())
    }

    pub fn reserve_publish_receipt(
        &mut self,
        id: &str,
        project: &str,
        revision: i64,
        payload: &str,
        prepared: &Value,
    ) -> ProjectResult<()> {
        if payload.len() != 64 || !payload.bytes().all(|byte| byte.is_ascii_hexdigit()) {
            return Err("Invalid publication payload hash".into());
        }
        let data =
            serde_json::json!({"state": "unknown", "payload_hash": payload, "prepared": prepared});
        self.connection.execute(
            "INSERT INTO publish_receipts
             VALUES (?1,?2,?3,?4,?5,
                     strftime('%Y-%m-%dT%H:%M:%fZ','now'))",
            params![id, project, revision, payload, data.to_string()],
        )?;
        Ok(())
    }

    pub fn latest_publish_receipt(&self, project: &str) -> ProjectResult<Option<(String, Value)>> {
        let entry: Option<(String, String)> = self.connection.query_row(
            "SELECT id,provider_response FROM publish_receipts WHERE project_id=?1 ORDER BY rowid DESC LIMIT 1",
            params![project], |row| Ok((row.get(0)?, row.get(1)?)),
        ).optional()?;
        entry
            .map(|(id, encoded)| Ok((id, serde_json::from_str(&encoded)?)))
            .transpose()
    }

    pub fn finish_publish_receipt(&mut self, id: &str, receipt: &Value) -> ProjectResult<()> {
        let payload = receipt["payload_hash"]
            .as_str()
            .ok_or("Receipt has no payload hash")?;
        let created_at = receipt["timestamp_utc"]
            .as_str()
            .ok_or("Receipt has no timestamp")?;
        if !matches!(
            receipt["state"].as_str(),
            Some("accepted" | "verified" | "unknown" | "rejected" | "cancelled")
        ) {
            return Err("Unrecognized publication receipt state".into());
        }
        if self.connection.execute(
            "UPDATE publish_receipts SET provider_response=json_patch(provider_response,?3),created_at=?4
             WHERE id=?1 AND payload_sha256=?2 AND json_extract(provider_response,'$.state') IN ('unknown','accepted')",
            params![id, payload, receipt.to_string(), created_at],
        )? != 1 {
            return Err("Publication receipt does not match its reserved payload".into());
        }
        Ok(())
    }

    pub fn complete_alignment(
        &mut self,
        id: &str,
        project_id: &str,
        base: i64,
        data: &Value,
    ) -> ProjectResult<()> {
        validate(data)?;
        if data["project_id"].as_str() != Some(project_id)
            || data["revision"].as_i64() != Some(base)
        {
            return Err("Candidate does not match its base revision".into());
        }
        let job = self
            .connection
            .transaction_with_behavior(TransactionBehavior::Immediate)?;
        if job.execute("UPDATE jobs SET state='succeeded' WHERE id=?1 AND project_id=?2 AND base_revision=?3 AND state='running'",
            params![id, project_id, base])? != 1 {
            return Err("Job state no longer allows completion".into());
        }
        job.execute(
            "INSERT INTO alignment_candidates VALUES (?1,?2,?3,?4)",
            params![id, project_id, base, data.to_string()],
        )?;
        job.commit()?;
        Ok(())
    }

    pub fn start_job(&mut self, id: &str, project: &str, base: i64) -> ProjectResult<()> {
        self.connection.execute(
            "INSERT INTO jobs(id, project_id, base_revision, state) VALUES (?1, ?2, ?3, 'running')",
            params![id, project, base],
        )?;
        Ok(())
    }

    pub fn finish_job(&mut self, id: &str, state: &str, error: Option<&str>) -> ProjectResult<()> {
        if self.connection.execute(
            "UPDATE jobs SET state=?2, error_code=?3 WHERE id=?1 AND state IN ('running', 'cancelling')",
            params![id, state, error],
        )? != 1 {
            return Err("Job state no longer allows completion".into());
        }
        Ok(())
    }

    pub fn recover_interrupted_jobs(&mut self) -> ProjectResult<()> {
        self.connection.execute(
            "UPDATE jobs SET state='interrupted' WHERE state IN ('running','cancelling','queued')",
            [],
        )?;
        Ok(())
    }

    pub fn prepare_candidate(&self, id: &str, candidate_id: &str) -> ProjectResult<Value> {
        self.prepare_candidate_selection(id, candidate_id, None)
    }

    pub fn list_alignment_passes(&self, id: &str) -> ProjectResult<Vec<Value>> {
        let current = self.open_current(id)?.ok_or("Project was not found")?;
        let mut query = self.connection.prepare(
            "SELECT id,artifact FROM alignment_candidates
             WHERE project_id=?1 AND json_extract(artifact,'$.candidate.selection') IS NULL
             ORDER BY rowid DESC",
        )?;
        let mut rows = query.query(params![id])?;
        let mut seen = HashSet::new();
        let mut passes = Vec::new();
        while let Some(row) = rows.next()? {
            let artifact: Value = serde_json::from_str(&row.get::<_, String>(1)?)?;
            let signal = artifact["candidate"]["signal"].as_str().unwrap_or("");
            if matches!(signal, "mix" | "separated_vocals" | "vocal_stem")
                && same_candidate_inputs(&current, &artifact)
                && seen.insert(signal.to_owned())
            {
                passes.push(serde_json::json!({
                    "id":row.get::<_, String>(0)?, "signal":signal, "lines":artifact["lines"],
                    "matched_words":artifact["candidate"]["matched_words"],
                    "reference_words":artifact["candidate"]["reference_words"],
                    "preserved_words":artifact["candidate"]["preserved_words"]
                }));
                if seen.len() == 3 {
                    break;
                }
            }
        }
        Ok(passes)
    }

    pub fn prepare_candidate_selection(
        &self,
        id: &str,
        candidate_id: &str,
        selected: Option<&[String]>,
    ) -> ProjectResult<Value> {
        let (base, encoded): (i64, String) = self.connection.query_row(
            "SELECT base_revision, artifact FROM alignment_candidates WHERE project_id=?1 AND id=?2",
            params![id, candidate_id], |row| Ok((row.get(0)?, row.get(1)?)),
        )?;
        let current = self.open_current(id)?.ok_or("Project was not found")?;
        let revision = current["revision"]
            .as_i64()
            .ok_or("Invalid current revision")?;
        if selected.is_none() && revision != base {
            return Err("This candidate predates saved edits. Run alignment again to use the current revision.".into());
        }
        let data: Value = serde_json::from_str(&encoded)?;
        let selected =
            selected.map(|items| items.iter().map(String::as_str).collect::<HashSet<_>>());
        if selected.as_ref().is_some_and(|ids| {
            ids.is_empty()
                || ids.iter().any(|id| {
                    !current["lines"]
                        .as_array()
                        .unwrap()
                        .iter()
                        .any(|line| line["id"].as_str() == Some(*id))
                })
        }) {
            return Err("Select lyric lines from the current project".into());
        }
        let mut merged = merge_selected_timings(&current, &data, selected.as_ref())?;
        merged["revision"] =
            serde_json::json!(revision.checked_add(1).ok_or("Revision limit reached")?);
        Ok(merged)
    }
}

fn copy_timing(target: &mut Value, estimate: &Value) {
    for field in [
        "start_ms",
        "end_ms",
        "state",
        "source",
        "confidence",
        "reason",
    ] {
        target[field] = estimate[field].clone();
    }
}

fn same_candidate_inputs(current: &Value, candidate: &Value) -> bool {
    current["raw_lyrics"] == candidate["raw_lyrics"]
        && current["audio"]["sha256"] == candidate["audio"]["sha256"]
        && current["vocal_range"] == candidate["vocal_range"]
        && current["metadata"]["language"] == candidate["metadata"]["language"]
        && (candidate["candidate"]["signal"] != "vocal_stem"
            || current["stem"] == candidate["stem"])
}

#[cfg(test)]
fn merge_timings(current: &Value, candidate: &Value) -> ProjectResult<Value> {
    merge_selected_timings(current, candidate, None)
}

fn merge_selected_timings(
    current: &Value,
    candidate: &Value,
    selected: Option<&HashSet<&str>>,
) -> ProjectResult<Value> {
    let mut snapshot = current.clone();
    if !same_candidate_inputs(current, candidate) {
        return Err("Candidate belongs to another recording or lyric revision".into());
    }
    let estimate_lines = candidate["lines"]
        .as_array()
        .ok_or("Candidate has no lines")?;
    let lines = snapshot["lines"]
        .as_array_mut()
        .ok_or("Project has no lines")?;
    if lines.len() != estimate_lines.len() {
        return Err("Candidate lines do not match the project".into());
    }
    for (line, estimate) in lines.iter_mut().zip(estimate_lines) {
        if let Some(ids) = selected {
            let id = line["id"].as_str().ok_or("Invalid line ID")?;
            if !ids.contains(id) {
                continue;
            }
            if line["id"] != estimate["id"] {
                return Err("The candidate contains different lyric line IDs".into());
            }
        }
        if line["locked"] == true {
            continue;
        }
        if line["source"] == "manual"
            && ((!line["start_ms"].is_null()
                && line["fixed_start"] != false
                && line["start_ms"] != estimate["start_ms"])
                || (!line["end_ms"].is_null()
                    && line["fixed_end"] != false
                    && line["end_ms"] != estimate["end_ms"]))
        {
            return Err("Candidate changed a manual line boundary. Run alignment again.".into());
        }
        copy_timing(line, estimate);
        let words = line["words"]
            .as_array_mut()
            .ok_or("Project words are missing")?;
        let estimates = estimate["words"]
            .as_array()
            .ok_or("Candidate words are missing")?;
        if words.len() != estimates.len() {
            return Err("Candidate words do not match the project".into());
        }
        for (word, guess) in words.iter_mut().zip(estimates) {
            if word["char_start"] != guess["char_start"]
                || word["char_end"] != guess["char_end"]
                || (selected.is_some() && word["id"] != guess["id"])
            {
                return Err("Candidate word locations do not match the project".into());
            }
            if word["locked"] != true && word["source"] != "manual" {
                copy_timing(word, guess);
            }
        }
    }
    snapshot["candidate"] = candidate["candidate"].clone();
    validate(&snapshot)
        .map_err(|error| format!("Candidate conflicts with existing timing. {error}"))?;
    Ok(snapshot)
}

pub fn validate(snapshot: &Value) -> ProjectResult<()> {
    let schema = VALIDATOR.get_or_init(|| {
        let schema: Value = serde_json::from_str(SCHEMA).expect("embedded project schema parses");
        jsonschema::options()
            .should_validate_formats(true)
            .build(&schema)
            .expect("embedded project schema builds")
    });
    if let Err(error) = schema.validate(snapshot) {
        return Err(format!("{}: {}", error.instance_path, error).into());
    }
    let source = snapshot["raw_lyrics"]
        .as_str()
        .unwrap()
        .replace("\r\n", "\n")
        .replace('\r', "\n");
    let lines = snapshot["lines"].as_array().unwrap();
    if !source
        .split('\n')
        .eq(lines.iter().map(|line| line["text"].as_str().unwrap()))
    {
        return Err("Source lyrics do not match the document lines".into());
    }
    let duration = snapshot["audio"]["duration_ms"]
        .as_u64()
        .ok_or("Duration must be an integer")?;
    let marker = |key: &str, fallback| -> ProjectResult<u64> {
        let value = &snapshot["vocal_range"][key];
        if value.is_null() {
            Ok(fallback)
        } else {
            value
                .as_u64()
                .ok_or_else(|| "Vocal markers must be whole milliseconds".into())
        }
    };
    let lower = marker("start_ms", 0)?;
    let upper = marker("end_ms", duration)?;
    if lower >= upper || upper > duration {
        return Err("Vocal start and end must form a positive range inside the recording".into());
    }
    let mut ids = HashSet::new();
    let mut previous_line = 0;
    for line in lines {
        insert_id(&mut ids, line)?;
        let (start, end) = span(line, previous_line, duration)?;
        if let Some(time) = end.or(start) {
            previous_line = time;
        }
        let chars: Vec<char> = line["text"].as_str().unwrap().chars().collect();
        let mut previous_char = 0;
        let mut previous_word = start.unwrap_or(0);
        for word in line["words"].as_array().unwrap() {
            insert_id(&mut ids, word)?;
            let first = index(&word["char_start"])?;
            let after = index(&word["char_end"])?;
            if first < previous_char
                || first >= after
                || after > chars.len()
                || chars[first..after]
                    .iter()
                    .copied()
                    .ne(word["text"].as_str().unwrap().chars())
            {
                return Err("Word does not match its original Unicode character span".into());
            }
            previous_char = after;
            let (word_start, word_end) = span(word, previous_word, end.unwrap_or(duration))?;
            if word_start.is_some() {
                if start.is_none() || end.is_none() || word_end.is_none() {
                    return Err("Timed words require complete line and word spans".into());
                }
                previous_word = word_end.unwrap();
            }
        }
    }
    Ok(())
}

fn index(value: &Value) -> ProjectResult<usize> {
    Ok(usize::try_from(
        value.as_u64().ok_or("Expected a character index")?,
    )?)
}

fn insert_id<'a>(ids: &mut HashSet<&'a str>, item: &'a Value) -> ProjectResult<()> {
    if !ids.insert(item["id"].as_str().unwrap()) {
        return Err("Repeated document ID".into());
    }
    Ok(())
}

fn span(item: &Value, lower: u64, upper: u64) -> ProjectResult<(Option<u64>, Option<u64>)> {
    let raw_start = &item["start_ms"];
    let raw_end = &item["end_ms"];
    let start = raw_start.as_u64();
    let end = raw_end.as_u64();
    if (!raw_start.is_null() && start.is_none()) || (!raw_end.is_null() && end.is_none()) {
        return Err("Timestamps must be integers".into());
    }
    let unmatched = item["state"] == "unmatched";
    if let Some(first) = start {
        if first < lower
            || first >= upper
            || unmatched
            || item["source"].is_null()
            || end.is_some_and(|last| last <= first || last > upper)
            || (end.is_none() && item["source"] == "model")
        {
            return Err("Unordered or out-of-bounds timing span".into());
        }
    } else if end.is_some() || !unmatched {
        return Err("Incomplete timing span".into());
    }
    Ok((start, end))
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    const ID: &str = "ef501143-6cd7-4425-afdb-79ae0b1ecf3d";

    fn fixture() -> Value {
        json!({
            "schema_version": 1, "project_id": ID, "revision": 1,
            "created_at": "2026-12-14T00:00:00Z", "candidate": null,
            "audio": {"path": "C:\\fixtures\\例.wav", "sha256": "a".repeat(64), "duration_ms": 1000, "sample_rate": 16000, "channels": 1},
            "metadata": {"title": "", "artist": "", "album": "", "language": "en"},
            "raw_lyrics": "😀 Hello",
            "lines": [{
                "id": "96a14b2d-e31b-4bf2-b823-f9b5e112bbc0", "text": "😀 Hello",
                "start_ms": 0, "end_ms": 700, "state": "aligned", "source": "manual", "locked": true, "reason": null, "confidence": null,
                "words": [{
                    "id": "2400a68e-0b34-4183-b184-424405b93b7b", "text": "Hello", "char_start": 2, "char_end": 7,
                    "start_ms": 0, "end_ms": 700, "state": "aligned", "source": "manual", "locked": true, "reason": null, "confidence": null
                }]
            }]
        })
    }

    #[test]
    fn saves_revisions_and_rejects_stale_updates_without_touching_current() {
        let mut db = ProjectStore::migrate(Connection::open_in_memory().unwrap()).unwrap();
        let mut snapshot = fixture();
        db.save_revision(&snapshot, 0).unwrap();
        db.start_job("candidate-demo", ID, 1).unwrap();
        db.complete_alignment("candidate-demo", ID, 1, &snapshot)
            .unwrap();
        snapshot["revision"] = json!(2);
        snapshot["metadata"]["title"] = json!("Corrected");
        db.save_revision(&snapshot, 1).unwrap();
        assert!(db
            .save_revision(&snapshot, 1)
            .unwrap_err()
            .to_string()
            .starts_with("Stale revision"));
        assert_eq!(db.open_current(ID).unwrap().unwrap(), snapshot);
    }

    #[test]
    fn rejects_a_candidate_with_an_out_of_bounds_timing() {
        let mut snapshot = fixture();
        snapshot["lines"][0]["words"][0]["end_ms"] = json!(701);
        assert!(validate(&snapshot).is_err());
    }

    #[test]
    fn candidate_application_preserves_lock_and_refuses_stale_base() {
        let mut db = ProjectStore::migrate(Connection::open_in_memory().unwrap()).unwrap();
        let mut initial = fixture();
        db.save_revision(&initial, 0).unwrap();
        let mut model = initial.clone();
        model["lines"][0]["start_ms"] = json!(300);
        model["lines"][0]["words"][0]["start_ms"] = json!(300);
        db.start_job("aligned", ID, 1).unwrap();
        db.complete_alignment("aligned", ID, 1, &model).unwrap();
        let proposed = db.prepare_candidate(ID, "aligned").unwrap();
        assert_eq!(proposed["lines"], initial["lines"]);
        assert_eq!(proposed["revision"], 2);
        initial["revision"] = json!(2);
        initial["metadata"]["title"] = json!("Saved during alignment");
        db.save_revision(&initial, 1).unwrap();
        assert!(db.prepare_candidate(ID, "aligned").is_err());
        assert_eq!(db.open_current(ID).unwrap(), Some(initial));
    }

    #[test]
    fn candidate_preserves_an_unlocked_manual_word_and_can_update_a_suggested_line_end() {
        let mut initial = fixture();
        initial["vocal_range"] = json!({"start_ms": 0, "end_ms": 900});
        initial["lines"][0]["locked"] = json!(false);
        initial["lines"][0]["fixed_end"] = json!(false);
        initial["lines"][0]["words"][0]["locked"] = json!(false);
        let mut model = initial.clone();
        model["lines"][0]["end_ms"] = json!(800);
        model["lines"][0]["words"][0]["start_ms"] = json!(15);
        let applied = merge_timings(&initial, &model).unwrap();
        assert_eq!(applied["lines"][0]["end_ms"], json!(800));
        assert_eq!(applied["lines"][0]["words"], initial["lines"][0]["words"]);
        model["lines"][0]["start_ms"] = json!(10);
        assert!(merge_timings(&initial, &model).is_err());
    }

    #[test]
    fn retains_both_passes_and_applies_only_selected_lines_after_an_interruption() {
        let mut db = ProjectStore::migrate(Connection::open_in_memory().unwrap()).unwrap();
        let mut initial = fixture();
        let selected_id = "8a320f70-e6a4-4815-87b9-ae67ddb97953";
        let mut second = initial["lines"][0].clone();
        second["id"] = json!(selected_id);
        second["locked"] = json!(false);
        second["source"] = json!("model");
        second["start_ms"] = json!(720);
        second["end_ms"] = json!(950);
        second["words"][0]["id"] = json!("589479ca-1cb8-469f-968f-85c7cd6010f2");
        second["words"][0]["locked"] = json!(false);
        second["words"][0]["source"] = json!("model");
        second["words"][0]["start_ms"] = json!(720);
        second["words"][0]["end_ms"] = json!(950);
        initial["lines"].as_array_mut().unwrap().push(second);
        initial["raw_lyrics"] = json!("😀 Hello\n😀 Hello");
        db.save_revision(&initial, 0).unwrap();

        let mut model = initial.clone();
        model["candidate"] = json!({"signal": "separated_vocals"});
        model["lines"][1]["start_ms"] = json!(780);
        model["lines"][1]["words"][0]["start_ms"] = json!(780);
        db.start_job("vocals", ID, 1).unwrap();
        db.complete_alignment("vocals", ID, 1, &model).unwrap();
        model["candidate"] = json!({"signal": "mix"});
        for index in 0..61 {
            let id = format!("mix-{index}");
            db.start_job(&id, ID, 1).unwrap();
            db.complete_alignment(&id, ID, 1, &model).unwrap();
        }

        initial["revision"] = json!(2);
        initial["lines"][0]["end_ms"] = json!(705);
        db.save_revision(&initial, 1).unwrap();
        db.start_job("interrupted", ID, 2).unwrap();
        db.recover_interrupted_jobs().unwrap();
        assert!(db
            .complete_alignment("interrupted", ID, 2, &initial)
            .is_err());
        assert_eq!(db.open_current(ID).unwrap(), Some(initial.clone()));
        let passes = db.list_alignment_passes(ID).unwrap();
        assert_eq!(passes.len(), 2);
        assert_eq!(passes[0]["id"], "mix-60");
        assert_eq!(passes[1]["id"], "vocals");
        let merged = db
            .prepare_candidate_selection(ID, "vocals", Some(&[selected_id.into()]))
            .unwrap();
        assert_eq!(merged["lines"][0], initial["lines"][0]);
        assert_eq!(merged["lines"][1]["start_ms"], 780);
        assert_eq!(merged["revision"], 3);
    }

    #[test]
    fn publication_receipt_is_reserved_before_updating_the_exact_payload() {
        let mut db = ProjectStore::migrate(Connection::open_in_memory().unwrap()).unwrap();
        db.save_revision(&fixture(), 0).unwrap();
        let hash = "a".repeat(64);
        db.reserve_publish_receipt("receipt", ID, 1, &hash, &json!({"payload": "fixture"}))
            .unwrap();
        let current: String = db.connection.query_row(
            "SELECT json_extract(provider_response,'$.state') FROM publish_receipts WHERE id='receipt'",
            [], |row| row.get(0),
        ).unwrap();
        assert_eq!(current, "unknown");
        let mut receipt = json!({"payload_hash":"b".repeat(64),"timestamp_utc":"2026-12-15T00:00:00Z","state":"verified"});
        assert!(db.finish_publish_receipt("receipt", &receipt).is_err());
        receipt["payload_hash"] = json!(hash);
        db.finish_publish_receipt("receipt", &receipt).unwrap();
        assert!(db.finish_publish_receipt("receipt", &receipt).is_err());
    }
}
