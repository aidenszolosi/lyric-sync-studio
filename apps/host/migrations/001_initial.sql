CREATE TABLE projects (
    id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    current_revision INTEGER NOT NULL CHECK(current_revision >= 1)
) STRICT;
CREATE TABLE audio_assets (
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    sha256 TEXT NOT NULL CHECK(length(sha256) = 64),
    source_path TEXT NOT NULL,
    duration_ms INTEGER NOT NULL CHECK(duration_ms > 0),
    sample_rate INTEGER NOT NULL CHECK(sample_rate > 0),
    channels INTEGER NOT NULL CHECK(channels > 0),
    PRIMARY KEY(project_id, sha256, source_path)
) STRICT;
CREATE TABLE lyric_revisions (
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    revision INTEGER NOT NULL CHECK(revision >= 1),
    snapshot TEXT NOT NULL CHECK(json_valid(snapshot)),
    PRIMARY KEY(project_id, revision)
) STRICT;
CREATE TABLE jobs (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    base_revision INTEGER NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('queued','running','cancelling','cancelled','failed','succeeded','interrupted')),
    error_code TEXT,
    FOREIGN KEY(project_id, base_revision) REFERENCES lyric_revisions(project_id, revision)
) STRICT;
CREATE TABLE alignment_candidates (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    base_revision INTEGER NOT NULL,
    artifact TEXT NOT NULL CHECK(json_valid(artifact)),
    FOREIGN KEY(project_id, base_revision) REFERENCES lyric_revisions(project_id, revision)
) STRICT;
CREATE TABLE model_registry (
    model_id TEXT NOT NULL,
    model_revision TEXT NOT NULL,
    weights_sha256 TEXT NOT NULL CHECK(length(weights_sha256) = 64),
    details TEXT NOT NULL CHECK(json_valid(details)),
    PRIMARY KEY(model_id, model_revision)
) STRICT;
CREATE TABLE exports (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    revision INTEGER NOT NULL,
    format TEXT NOT NULL,
    destination TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY(project_id, revision) REFERENCES lyric_revisions(project_id, revision)
) STRICT;
CREATE TABLE publish_receipts (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    revision INTEGER NOT NULL,
    payload_sha256 TEXT NOT NULL CHECK(length(payload_sha256) = 64),
    provider_response TEXT NOT NULL CHECK(json_valid(provider_response)),
    created_at TEXT NOT NULL,
    FOREIGN KEY(project_id, revision) REFERENCES lyric_revisions(project_id, revision)
) STRICT;
CREATE TABLE settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL CHECK(json_valid(value))
) STRICT;
PRAGMA user_version = 1;
