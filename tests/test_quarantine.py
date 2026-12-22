"""Unit tests for quarantine/manager.py."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from database.db import get_connection, init_db  # noqa: E402
from quarantine.manager import (  # noqa: E402
    QuarantineManager,
    compute_sha256,
    recover_from_manifest,
)


def _seed_file_row(db_path: Path, file_id: str, file_path: Path) -> None:
    conn = get_connection(db_path)
    try:
        conn.execute(
            "INSERT INTO files (file_id, source_type, file_path, file_size, sha256) "
            "VALUES (?, 'LOCAL', ?, ?, ?);",
            (file_id, str(file_path), file_path.stat().st_size, compute_sha256(file_path)),
        )
        conn.commit()
    finally:
        conn.close()


def test_same_volume_quarantine_and_manifest_and_audit(tmp_path: Path) -> None:
    db_path = tmp_path / "vault.db"
    init_db(db_path, create_thumbnail_dir=False)
    q_root = tmp_path / ".rks_vault_quarantine"

    photo = tmp_path / "photo1.jpg"
    photo.write_bytes(b"PHOTO_DATA_ONE")
    expected_sha = compute_sha256(photo)
    _seed_file_row(db_path, "f-1", photo)

    mgr = QuarantineManager(db_path=db_path, quarantine_root=q_root)
    result = mgr.quarantine_file("f-1", actor="test_user")

    assert result["batch_id"].startswith("BATCH_")
    assert result["batch_id"].endswith("_001")
    assert result["moved_count"] == 1
    assert result["failed_locked_count"] == 0
    assert not photo.exists()

    manifest_path = Path(result["manifest_path"])
    assert manifest_path.is_file()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["batch_id"] == result["batch_id"]
    assert manifest["status"] == "QUARANTINED"
    assert manifest["created_at"]
    assert len(manifest["items"]) == 1
    item = manifest["items"][0]
    assert item["original_path"] == str(photo)
    assert item["sha256"] == expected_sha
    assert item["status"] == "MOVED"
    assert Path(item["quarantine_path"]).is_file()

    # Check audit log
    conn = get_connection(db_path)
    try:
        actions = [
            r["action"]
            for r in conn.execute("SELECT action FROM decision_audit_log;").fetchall()
        ]
        assert "QUARANTINE_MOVED" in actions
        assert "QUARANTINE_BATCH_CREATED" in actions
    finally:
        conn.close()


def test_cross_drive_move_verifies_sha256_before_unlink(tmp_path: Path) -> None:
    db_path = tmp_path / "vault.db"
    init_db(db_path, create_thumbnail_dir=False)
    q_root = tmp_path / "other_drive_quarantine"

    f1 = tmp_path / "cross1.jpg"
    f2 = tmp_path / "cross2.jpg"
    f1.write_bytes(b"CROSS_DRIVE_CONTENT_1")
    f2.write_bytes(b"CROSS_DRIVE_CONTENT_2")
    sha1 = compute_sha256(f1)
    sha2 = compute_sha256(f2)
    _seed_file_row(db_path, "c-1", f1)
    _seed_file_row(db_path, "c-2", f2)

    mgr = QuarantineManager(db_path=db_path, quarantine_root=q_root)
    result = mgr.quarantine_files(
        [{"file_id": "c-1"}, {"file_id": "c-2"}],
        actor="user",
        force_cross_drive=True,
    )

    assert result["moved_count"] == 2
    assert not f1.exists()
    assert not f2.exists()

    # No leftover .tmp files
    batch_dir = Path(result["batch_dir"])
    assert list(batch_dir.glob("*.tmp")) == []

    by_fid = {i["file_id"]: i for i in result["items"]}
    assert compute_sha256(by_fid["c-1"]["quarantine_path"]) == sha1
    assert compute_sha256(by_fid["c-2"]["quarantine_path"]) == sha2


def test_locked_file_marked_failed_locked_batch_continues(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "vault.db"
    init_db(db_path, create_thumbnail_dir=False)
    q_root = tmp_path / ".rks_vault_quarantine"

    locked_file = tmp_path / "locked.jpg"
    ok_file = tmp_path / "ok.jpg"
    locked_file.write_bytes(b"LOCKED_FILE")
    ok_file.write_bytes(b"OK_FILE")
    _seed_file_row(db_path, "lk-1", locked_file)
    _seed_file_row(db_path, "ok-1", ok_file)

    import quarantine.manager as qm

    real_replace = qm.os.replace

    def fake_replace(src: str, dst: str) -> None:
        if "locked.jpg" in str(src):
            raise PermissionError("File is locked by another process")
        real_replace(src, dst)

    monkeypatch.setattr(qm.os, "replace", fake_replace)

    mgr = QuarantineManager(db_path=db_path, quarantine_root=q_root)
    result = mgr.quarantine_files([{"file_id": "lk-1"}, {"file_id": "ok-1"}])

    assert result["moved_count"] == 1
    assert result["failed_locked_count"] == 1
    assert locked_file.exists()
    assert not ok_file.exists()

    manifest = json.loads(Path(result["manifest_path"]).read_text(encoding="utf-8"))
    by_fid = {i["file_id"]: i for i in manifest["items"]}
    assert by_fid["lk-1"]["status"] == "FAILED_LOCKED"
    assert by_fid["ok-1"]["status"] == "MOVED"

    conn = get_connection(db_path)
    try:
        db_statuses = {
            r["file_id"]: r["status"]
            for r in conn.execute("SELECT file_id, status FROM quarantine_items;").fetchall()
        }
        assert db_statuses == {"lk-1": "FAILED_LOCKED", "ok-1": "MOVED"}
    finally:
        conn.close()


def test_restore_batch_no_overwrite_rule(tmp_path: Path) -> None:
    db_path = tmp_path / "vault.db"
    init_db(db_path, create_thumbnail_dir=False)
    q_root = tmp_path / ".rks_vault_quarantine"

    f1 = tmp_path / "vacation.jpg"
    f2 = tmp_path / "portrait.jpg"
    f1.write_bytes(b"ORIGINAL_VACATION")
    f2.write_bytes(b"ORIGINAL_PORTRAIT")
    _seed_file_row(db_path, "r-1", f1)
    _seed_file_row(db_path, "r-2", f2)

    mgr = QuarantineManager(db_path=db_path, quarantine_root=q_root)
    q_res = mgr.quarantine_files([{"file_id": "r-1"}, {"file_id": "r-2"}])

    # Place a new file at f1's original path to trigger NO-OVERWRITE rule
    f1.write_bytes(b"NEW_OCCUPYING_FILE")

    restore_res = mgr.restore_batch(q_res["batch_id"], actor="test_user")
    assert restore_res["restored_count"] == 2
    assert restore_res["status"] == "RESTORED"

    # Occupying file must be completely untouched
    assert f1.read_bytes() == b"NEW_OCCUPYING_FILE"

    # Restored f1 must have _restored_ suffix and contain original bytes
    by_orig = {r["original_path"]: r for r in restore_res["restored"]}
    r1_path = Path(by_orig[str(f1)]["restored_path"])
    assert "_restored_" in r1_path.stem
    assert r1_path.suffix == ".jpg"
    assert r1_path.read_bytes() == b"ORIGINAL_VACATION"
    assert by_orig[str(f1)]["was_renamed"] is True

    # Unoccupied f2 restores directly to its original path
    assert f2.read_bytes() == b"ORIGINAL_PORTRAIT"
    assert by_orig[str(f2)]["was_renamed"] is False

    # Audit log captures renamed restore
    conn = get_connection(db_path)
    try:
        actions = [
            r["action"]
            for r in conn.execute("SELECT action FROM decision_audit_log;").fetchall()
        ]
        assert "RESTORE_FILE_RENAMED" in actions
        assert "RESTORE_FILE" in actions
        assert "RESTORE_BATCH" in actions
    finally:
        conn.close()


def test_manifest_only_recovery_without_database(tmp_path: Path) -> None:
    db_path = tmp_path / "vault.db"
    init_db(db_path, create_thumbnail_dir=False)
    q_root = tmp_path / ".rks_vault_quarantine"

    photo = tmp_path / "precious.jpg"
    photo.write_bytes(b"PRECIOUS_MEMORIES")
    _seed_file_row(db_path, "m-1", photo)

    mgr = QuarantineManager(db_path=db_path, quarantine_root=q_root)
    q_res = mgr.quarantine_file("m-1")
    manifest_path = Path(q_res["manifest_path"])

    # Recover directly from manifest.json with no DB path passed
    rec = recover_from_manifest(manifest_path, db_path=None)
    assert rec["status"] == "RESTORED"
    assert len(rec["restored"]) == 1
    assert photo.read_bytes() == b"PRECIOUS_MEMORIES"

    updated_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert updated_manifest["status"] == "RESTORED"
    assert updated_manifest["items"][0]["status"] == "RESTORED"


def test_no_os_remove_in_quarantine_manager() -> None:
    source = (PROJECT_ROOT / "quarantine" / "manager.py").read_text(encoding="utf-8")
    assert "os.remove(" not in source
