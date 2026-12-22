-- RKS Digital Vault v0.2 - SQLite Schema
-- Required pragmas (applied on every connection in database/db.py):
--   PRAGMA journal_mode=WAL;
--   PRAGMA synchronous=NORMAL;
--   PRAGMA foreign_keys=ON;

PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;
PRAGMA foreign_keys=ON;

-- 1. Scan jobs tracking local and Google Drive indexing runs
CREATE TABLE IF NOT EXISTS scan_jobs (
    job_id          TEXT PRIMARY KEY,
    source_type     TEXT NOT NULL CHECK (source_type IN ('LOCAL', 'GOOGLE_DRIVE')),
    root_path       TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'PENDING',
    total_files     INTEGER NOT NULL DEFAULT 0,
    processed_files INTEGER NOT NULL DEFAULT 0,
    started_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    completed_at    TEXT
);

CREATE INDEX IF NOT EXISTS idx_scan_jobs_source_status
    ON scan_jobs (source_type, status);
CREATE INDEX IF NOT EXISTS idx_scan_jobs_started_at
    ON scan_jobs (started_at DESC);

-- 2. Indexed media files (local and cloud)
CREATE TABLE IF NOT EXISTS files (
    file_id         TEXT PRIMARY KEY,
    source_type     TEXT NOT NULL CHECK (source_type IN ('LOCAL', 'GOOGLE_DRIVE')),
    file_path       TEXT,
    cloud_file_id   TEXT,
    file_size       INTEGER NOT NULL DEFAULT 0,
    mtime_ns        INTEGER,
    xxhash          TEXT,
    sha256          TEXT,
    phash_int       INTEGER,
    width           INTEGER,
    height          INTEGER,
    format          TEXT,
    is_raw          INTEGER NOT NULL DEFAULT 0 CHECK (is_raw IN (0, 1)),
    is_corrupt      INTEGER NOT NULL DEFAULT 0 CHECK (is_corrupt IN (0, 1)),
    exif_json       TEXT,
    has_gps         INTEGER NOT NULL DEFAULT 0 CHECK (has_gps IN (0, 1)),
    thumbnail_path  TEXT,
    viewed_at       TEXT,
    created_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_files_source_type
    ON files (source_type);
CREATE INDEX IF NOT EXISTS idx_files_file_path
    ON files (file_path);
CREATE INDEX IF NOT EXISTS idx_files_cloud_file_id
    ON files (cloud_file_id);
CREATE INDEX IF NOT EXISTS idx_files_xxhash
    ON files (xxhash);
CREATE INDEX IF NOT EXISTS idx_files_sha256
    ON files (sha256);
CREATE INDEX IF NOT EXISTS idx_files_phash_int
    ON files (phash_int);
CREATE INDEX IF NOT EXISTS idx_files_is_raw
    ON files (is_raw);
CREATE INDEX IF NOT EXISTS idx_files_size_mtime
    ON files (file_size, mtime_ns);

-- 3. Duplicate groups identified across files
CREATE TABLE IF NOT EXISTS duplicate_groups (
    group_id        TEXT PRIMARY KEY,
    status          TEXT NOT NULL DEFAULT 'PENDING_REVIEW'
                    CHECK (status IN ('PENDING_REVIEW', 'APPROVED', 'SKIPPED', 'FALSE_POSITIVE')),
    match_type      TEXT NOT NULL
                    CHECK (match_type IN ('EXACT', 'COMPRESSED', 'EDITED', 'DIFF_RES')),
    ai_best_file_id TEXT,
    reviewed_at     TEXT,
    FOREIGN KEY (ai_best_file_id) REFERENCES files (file_id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_duplicate_groups_status
    ON duplicate_groups (status);
CREATE INDEX IF NOT EXISTS idx_duplicate_groups_match_type
    ON duplicate_groups (match_type);
CREATE INDEX IF NOT EXISTS idx_duplicate_groups_ai_best
    ON duplicate_groups (ai_best_file_id);

-- 4. Membership and user decisions within duplicate groups
CREATE TABLE IF NOT EXISTS duplicate_group_items (
    group_id             TEXT NOT NULL,
    file_id              TEXT NOT NULL,
    user_decision        TEXT NOT NULL DEFAULT 'UNDECIDED'
                         CHECK (user_decision IN ('UNDECIDED', 'KEEP', 'CLEANUP_PENDING', 'QUARANTINED')),
    total_score          REAL NOT NULL DEFAULT 0.0,
    score_breakdown_json TEXT,
    PRIMARY KEY (group_id, file_id),
    FOREIGN KEY (group_id) REFERENCES duplicate_groups (group_id) ON DELETE CASCADE,
    FOREIGN KEY (file_id) REFERENCES files (file_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_dup_group_items_file_id
    ON duplicate_group_items (file_id);
CREATE INDEX IF NOT EXISTS idx_dup_group_items_decision
    ON duplicate_group_items (group_id, user_decision);

-- 5. Reversible quarantine batches
CREATE TABLE IF NOT EXISTS quarantine_batches (
    batch_id        TEXT PRIMARY KEY,
    manifest_path   TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'QUARANTINED'
                    CHECK (status IN ('QUARANTINED', 'RESTORED', 'PURGED')),
    retention_until TEXT,
    created_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_quarantine_batches_status
    ON quarantine_batches (status);
CREATE INDEX IF NOT EXISTS idx_quarantine_batches_retention
    ON quarantine_batches (retention_until);

-- 6. Individual items inside a quarantine batch
CREATE TABLE IF NOT EXISTS quarantine_items (
    item_id         TEXT PRIMARY KEY,
    batch_id        TEXT NOT NULL,
    file_id         TEXT NOT NULL,
    original_path   TEXT NOT NULL,
    quarantine_path TEXT NOT NULL,
    sha256          TEXT,
    status          TEXT NOT NULL DEFAULT 'MOVED'
                    CHECK (status IN ('MOVED', 'RESTORED', 'FAILED_LOCKED')),
    FOREIGN KEY (batch_id) REFERENCES quarantine_batches (batch_id) ON DELETE CASCADE,
    FOREIGN KEY (file_id) REFERENCES files (file_id) ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_quarantine_items_batch_id
    ON quarantine_items (batch_id);
CREATE INDEX IF NOT EXISTS idx_quarantine_items_file_id
    ON quarantine_items (file_id);
CREATE INDEX IF NOT EXISTS idx_quarantine_items_status
    ON quarantine_items (status);

-- 7. Cloud offload jobs (Google Drive -> Cool Drive)
CREATE TABLE IF NOT EXISTS cloud_offload_jobs (
    offload_id      TEXT PRIMARY KEY,
    cloud_file_id   TEXT NOT NULL,
    cloud_path      TEXT NOT NULL,
    cool_drive_path TEXT,
    md5_checksum    TEXT,
    status          TEXT NOT NULL DEFAULT 'PENDING'
                    CHECK (status IN ('PENDING', 'COPIED', 'VERIFIED', 'TRASHED_IN_CLOUD', 'RESTORED', 'FAILED')),
    created_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_cloud_offload_cloud_file_id
    ON cloud_offload_jobs (cloud_file_id);
CREATE INDEX IF NOT EXISTS idx_cloud_offload_status
    ON cloud_offload_jobs (status);

-- 8. Immutable audit log of decisions and state transitions
CREATE TABLE IF NOT EXISTS decision_audit_log (
    log_id              TEXT PRIMARY KEY,
    entity_type         TEXT NOT NULL,
    entity_id           TEXT NOT NULL,
    action              TEXT NOT NULL,
    actor               TEXT NOT NULL,
    previous_state_json TEXT,
    new_state_json      TEXT,
    timestamp           TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_audit_log_entity
    ON decision_audit_log (entity_type, entity_id);
CREATE INDEX IF NOT EXISTS idx_audit_log_timestamp
    ON decision_audit_log (timestamp DESC);
