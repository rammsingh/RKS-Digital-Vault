"""Unit tests for the SQLite database layer (database/schema.sql & database/db.py)."""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

import pytest

from database import (
    BATCH_SIZE,
    batch_insert,
    batch_insert_files,
    get_connection,
    get_db_path,
    get_thumbnail_cache_dir,
    init_db,
    to_long_path,
)

EXPECTED_TABLES = {
    "scan_jobs",
    "files",
    "duplicate_groups",
    "duplicate_group_items",
    "quarantine_batches",
    "quarantine_items",
    "cloud_offload_jobs",
    "decision_audit_log",
}


def test_wal_mode_and_pragmas(tmp_path: Path) -> None:
    db_file = tmp_path / "vault.db"
    init_db(db_file, create_thumbnail_dir=False)

    conn = get_connection(db_file)
    try:
        journal_mode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
        synchronous = conn.execute("PRAGMA synchronous;").fetchone()[0]
        foreign_keys = conn.execute("PRAGMA foreign_keys;").fetchone()[0]

        assert journal_mode.lower() == "wal"
        # 1 corresponds to NORMAL in SQLite
        assert synchronous == 1
        assert foreign_keys == 1
    finally:
        conn.close()


def test_all_tables_and_columns_created(tmp_path: Path) -> None:
    db_file = tmp_path / "vault.db"
    init_db(db_file, create_thumbnail_dir=False)

    conn = get_connection(db_file)
    try:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%';"
        ).fetchall()
        table_names = {row["name"] for row in rows}
        assert EXPECTED_TABLES.issubset(table_names)

        expected_columns = {
            "scan_jobs": {
                "job_id", "source_type", "root_path", "status",
                "total_files", "processed_files", "started_at", "completed_at",
            },
            "files": {
                "file_id", "source_type", "file_path", "cloud_file_id",
                "file_size", "mtime_ns", "xxhash", "sha256", "phash_int",
                "width", "height", "format", "is_raw", "is_corrupt",
                "exif_json", "has_gps", "thumbnail_path", "viewed_at", "created_at",
            },
            "duplicate_groups": {
                "group_id", "status", "match_type", "ai_best_file_id", "reviewed_at",
            },
            "duplicate_group_items": {
                "group_id", "file_id", "user_decision", "total_score", "score_breakdown_json",
            },
            "quarantine_batches": {
                "batch_id", "manifest_path", "status", "retention_until", "created_at",
            },
            "quarantine_items": {
                "item_id", "batch_id", "file_id", "original_path",
                "quarantine_path", "sha256", "status",
            },
            "cloud_offload_jobs": {
                "offload_id", "cloud_file_id", "cloud_path", "cool_drive_path",
                "md5_checksum", "status", "created_at",
            },
            "decision_audit_log": {
                "log_id", "entity_type", "entity_id", "action", "actor",
                "previous_state_json", "new_state_json", "timestamp",
            },
        }

        for table, cols in expected_columns.items():
            info = conn.execute(f"PRAGMA table_info({table});").fetchall()
            actual_cols = {row["name"] for row in info}
            assert actual_cols == cols, f"Mismatch in columns for table {table}"

        indexes = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index' AND name LIKE 'idx_%';"
            ).fetchall()
        }
        assert "idx_files_sha256" in indexes
        assert "idx_files_phash_int" in indexes
        assert "idx_dup_group_items_decision" in indexes
        assert "idx_quarantine_items_batch_id" in indexes
        assert "idx_audit_log_entity" in indexes
    finally:
        conn.close()


def test_foreign_keys_and_check_constraints(tmp_path: Path) -> None:
    db_file = tmp_path / "vault.db"
    init_db(db_file, create_thumbnail_dir=False)

    conn = get_connection(db_file)
    try:
        # Invalid FK into duplicate_groups / files should fail
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO duplicate_group_items (group_id, file_id) VALUES (?, ?);",
                ("missing-group", "missing-file"),
            )

        # Invalid CHECK constraint on source_type should fail
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO scan_jobs (job_id, source_type, root_path) VALUES (?, ?, ?);",
                ("job-1", "DROPBOX", "C:\\Photos"),
            )

        # Valid relational chain
        conn.execute(
            "INSERT INTO files (file_id, source_type, file_path) VALUES (?, ?, ?);",
            ("f-1", "LOCAL", "C:\\Photos\\img1.jpg"),
        )
        conn.execute(
            "INSERT INTO duplicate_groups (group_id, match_type, ai_best_file_id) VALUES (?, ?, ?);",
            ("g-1", "EXACT", "f-1"),
        )
        conn.execute(
            "INSERT INTO duplicate_group_items (group_id, file_id, user_decision, total_score) "
            "VALUES (?, ?, ?, ?);",
            ("g-1", "f-1", "KEEP", 95.5),
        )
        conn.execute(
            "INSERT INTO quarantine_batches (batch_id, manifest_path) VALUES (?, ?);",
            ("b-1", "C:\\Quarantine\\b-1\\manifest.json"),
        )
        conn.execute(
            "INSERT INTO quarantine_items (item_id, batch_id, file_id, original_path, quarantine_path) "
            "VALUES (?, ?, ?, ?, ?);",
            ("qi-1", "b-1", "f-1", "C:\\Photos\\img1.jpg", "C:\\Quarantine\\b-1\\img1.jpg"),
        )
        conn.execute(
            "INSERT INTO cloud_offload_jobs (offload_id, cloud_file_id, cloud_path, status) "
            "VALUES (?, ?, ?, ?);",
            ("co-1", "gd-123", "/Photos/img1.jpg", "VERIFIED"),
        )
        conn.execute(
            "INSERT INTO decision_audit_log (log_id, entity_type, entity_id, action, actor) "
            "VALUES (?, ?, ?, ?, ?);",
            ("log-1", "duplicate_group_item", "g-1:f-1", "SET_KEEP", "user"),
        )
        conn.commit()
    finally:
        conn.close()


def test_batch_inserts_500_row_chunks(tmp_path: Path) -> None:
    db_file = tmp_path / "vault.db"
    init_db(db_file, create_thumbnail_dir=False)

    assert BATCH_SIZE == 500
    total_rows = 1234

    class TrackingConnection:
        """Proxy around sqlite3.Connection to count commit() calls per batch."""

        def __init__(self, real_conn: sqlite3.Connection) -> None:
            self._conn = real_conn
            self.commit_count = 0
            self.batch_sizes: list[int] = []

        def executemany(self, sql: str, seq: list[tuple[object, ...]]) -> sqlite3.Cursor:
            self.batch_sizes.append(len(seq))
            return self._conn.executemany(sql, seq)

        def commit(self) -> None:
            self.commit_count += 1
            self._conn.commit()

    real_conn = get_connection(db_file)
    try:
        proxy = TrackingConnection(real_conn)
        file_rows = [
            {
                "file_id": f"file-{i}",
                "source_type": "LOCAL",
                "file_path": f"C:\\Photos\\photo_{i}.jpg",
                "file_size": 1000 + i,
                "sha256": f"{i:064x}",
            }
            for i in range(total_rows)
        ]

        inserted = batch_insert_files(proxy, file_rows)  # type: ignore[arg-type]
        assert inserted == total_rows
        assert proxy.batch_sizes == [500, 500, 234]
        assert proxy.commit_count == 3

        count = real_conn.execute("SELECT COUNT(*) FROM files;").fetchone()[0]
        assert count == total_rows

        # Verify generic batch_insert helper as well
        log_rows = [
            (f"log-{i}", "files", f"file-{i}", "INDEXED", "scanner", None, None)
            for i in range(10)
        ]
        log_inserted = batch_insert(
            real_conn,
            table="decision_audit_log",
            columns=(
                "log_id", "entity_type", "entity_id", "action",
                "actor", "previous_state_json", "new_state_json",
            ),
            rows=log_rows,
            batch_size=4,
        )
        assert log_inserted == 10
        assert real_conn.execute("SELECT COUNT(*) FROM decision_audit_log;").fetchone()[0] == 10
    finally:
        real_conn.close()


def test_default_paths_and_env_override(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("RKS_VAULT_DATA_DIR", raising=False)
    monkeypatch.delenv("RKS_DB_PATH", raising=False)
    monkeypatch.delenv("RKS_THUMBNAIL_CACHE_DIR", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "LocalAppData"))

    empty_env = tmp_path / "empty.env"
    default_db = get_db_path(env_path=empty_env)
    default_thumbs = get_thumbnail_cache_dir(env_path=empty_env)

    assert default_db == tmp_path / "LocalAppData" / "RKS_Digital_Vault" / "vault.db"
    assert default_thumbs == tmp_path / "LocalAppData" / "RKS_Digital_Vault" / "thumbnails"

    custom_env = tmp_path / ".env"
    custom_db_path = tmp_path / "custom" / "my_vault.db"
    custom_thumb_dir = tmp_path / "custom" / "webp_cache"
    custom_env.write_text(
        f"RKS_DB_PATH={custom_db_path}\n"
        f"RKS_THUMBNAIL_CACHE_DIR={custom_thumb_dir}\n",
        encoding="utf-8",
    )

    assert get_db_path(env_path=custom_env) == custom_db_path
    assert get_thumbnail_cache_dir(env_path=custom_env) == custom_thumb_dir


def test_windows_long_path_prefix() -> None:
    long_path = "C:\\" + ("a\\" * 140) + "photo.jpg"
    assert len(long_path) > 260
    result = to_long_path(long_path)
    if os.name == "nt":
        assert result.startswith("\\\\?\\")
    else:
        assert result == long_path


def test_no_permanent_deletion_in_database_module() -> None:
    db_py = Path(__file__).resolve().parent.parent / "database" / "db.py"
    source = db_py.read_text(encoding="utf-8")
    assert "os.remove(" not in source
    assert "os.unlink(" not in source
    assert "shutil.rmtree(" not in source
