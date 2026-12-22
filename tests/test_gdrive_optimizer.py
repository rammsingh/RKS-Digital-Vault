"""Mocked unit tests for Google Drive optimizer & Cool Drive offloader."""

from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from connectors.cool_drive.offloader import (  # noqa: E402
    AzureCoolTarget,
    CoolDriveOffloader,
    LocalExternalDriveTarget,
    OneLakeTarget,
    S3GlacierTarget,
)
from connectors.google_drive.client import (  # noqa: E402
    GoogleDriveClient,
    build_optimization_summary,
)
from database.db import get_connection, init_db  # noqa: E402


class _FakeRequest:
    def __init__(self, payload: Any) -> None:
        self._payload = payload

    def execute(self) -> Any:
        return self._payload


class _FakeFilesResource:
    def __init__(self, pages: list[dict[str, Any]], media_map: dict[str, bytes]) -> None:
        self._pages = pages
        self._media_map = media_map
        self.list_calls = 0
        self.trashed_ids: list[str] = []
        self.untrashed_ids: list[str] = []
        self.uploaded: list[dict[str, Any]] = []

    def list(self, **kwargs: Any) -> _FakeRequest:
        idx = self.list_calls
        self.list_calls += 1
        return _FakeRequest(self._pages[idx])

    def get_media(self, fileId: str) -> _FakeRequest:
        return _FakeRequest(self._media_map[fileId])

    def update(self, fileId: str, body: dict[str, Any]) -> _FakeRequest:
        if body.get("trashed") is True:
            self.trashed_ids.append(fileId)
        elif body.get("trashed") is False:
            self.untrashed_ids.append(fileId)
        return _FakeRequest({"id": fileId, **body})

    def create(self, body: dict[str, Any], media_body: str, fields: str = "") -> _FakeRequest:
        self.uploaded.append({"body": body, "media_body": media_body})
        return _FakeRequest({"id": "new-drive-id", "name": body.get("name")})


class _FakeDriveService:
    def __init__(self, pages: list[dict[str, Any]], media_map: dict[str, bytes] | None = None) -> None:
        self._files = _FakeFilesResource(pages=pages, media_map=media_map or {})

    def files(self) -> _FakeFilesResource:
        return self._files


def test_metadata_scan_and_categorization() -> None:
    pages = [
        {
            "nextPageToken": "tok-2",
            "files": [
                {
                    "id": "dup-1",
                    "name": "trip.jpg",
                    "size": str(10 * 1024 * 1024),
                    "md5Checksum": "abc123",
                    "modifiedTime": "2026-06-01T00:00:00Z",
                    "viewedByMeTime": "2026-11-01T00:00:00Z",
                    "mimeType": "image/jpeg",
                    "parents": ["root"],
                },
                {
                    "id": "dup-2",
                    "name": "trip_copy.jpg",
                    "size": str(10 * 1024 * 1024),
                    "md5Checksum": "abc123",
                    "modifiedTime": "2026-07-01T00:00:00Z",
                    "viewedByMeTime": "2026-11-01T00:00:00Z",
                    "mimeType": "image/jpeg",
                    "parents": ["root"],
                },
            ],
        },
        {
            "files": [
                {
                    "id": "old-and-cold",
                    "name": "archive_video.mp4",
                    "size": str(200 * 1024 * 1024),
                    "md5Checksum": "vid999",
                    "modifiedTime": "2024-01-01T00:00:00Z",
                    "viewedByMeTime": "2024-02-01T00:00:00Z",
                    "mimeType": "video/mp4",
                    "parents": ["root"],
                },
                {
                    "id": "small-old",
                    "name": "notes.pdf",
                    "size": str(2 * 1024 * 1024),
                    "md5Checksum": "pdf111",
                    "modifiedTime": "2024-05-01T00:00:00Z",
                    "viewedByMeTime": "2024-05-01T00:00:00Z",
                    "mimeType": "application/pdf",
                    "parents": ["root"],
                },
            ]
        },
    ]
    service = _FakeDriveService(pages=pages)
    client = GoogleDriveClient(service=service)
    files = client.scan_metadata()
    assert len(files) == 4
    assert service._files.list_calls == 2

    now = datetime(2026, 12, 22, tzinfo=timezone.utc)
    summary = build_optimization_summary(files, old_months=12, cold_months=12, now=now)

    assert summary["total_scanned_files"] == 4
    assert summary["categories"]["exact_duplicates"]["count"] == 1
    assert summary["categories"]["old_files"]["count"] == 2
    # Only archive_video.mp4 is > 50 MB and unviewed > 12 months
    assert summary["categories"]["cold_files"]["count"] == 1
    assert summary["categories"]["cold_files"]["bytes"] == 200 * 1024 * 1024
    assert summary["total_unique_recoverable_gb"] > 0


def test_offload_requires_user_confirmation(tmp_path: Path) -> None:
    db_path = tmp_path / "vault.db"
    init_db(db_path, create_thumbnail_dir=False)
    target = LocalExternalDriveTarget(tmp_path / "cool")
    service = _FakeDriveService(pages=[{"files": []}], media_map={"g-1": b"DATA"})
    client = GoogleDriveClient(service=service)
    offloader = CoolDriveOffloader(client, target, db_path=db_path)

    with pytest.raises(ValueError, match="confirmation"):
        offloader.offload_file(
            {"id": "g-1", "name": "a.jpg", "md5Checksum": hashlib.md5(b"DATA").hexdigest()},
            user_confirmed=False,
        )
    assert service._files.trashed_ids == []


def test_offload_checksum_mismatch_blocks_trash(tmp_path: Path) -> None:
    db_path = tmp_path / "vault.db"
    init_db(db_path, create_thumbnail_dir=False)
    target = LocalExternalDriveTarget(tmp_path / "cool")
    service = _FakeDriveService(pages=[{"files": []}], media_map={"g-bad": b"CORRUPTED_DOWNLOAD"})
    client = GoogleDriveClient(service=service)
    offloader = CoolDriveOffloader(client, target, db_path=db_path)

    with pytest.raises(IOError, match="MD5 mismatch"):
        offloader.offload_file(
            {"id": "g-bad", "name": "bad.jpg", "md5Checksum": "00000000000000000000000000000000"},
            user_confirmed=True,
        )

    # MUST NOT trash Google Drive file on checksum failure
    assert service._files.trashed_ids == []

    conn = get_connection(db_path)
    try:
        row = conn.execute(
            "SELECT status FROM cloud_offload_jobs WHERE cloud_file_id = 'g-bad';"
        ).fetchone()
        assert row["status"] == "FAILED"
    finally:
        conn.close()


def test_verified_offload_and_one_click_restore(tmp_path: Path) -> None:
    db_path = tmp_path / "vault.db"
    init_db(db_path, create_thumbnail_dir=False)
    cool_dir = tmp_path / "cool"
    target = LocalExternalDriveTarget(cool_dir)

    payload = b"HIGH_RES_ARCHIVE_VIDEO_BYTES"
    md5_hex = hashlib.md5(payload).hexdigest()
    service = _FakeDriveService(pages=[{"files": []}], media_map={"g-ok": payload})
    client = GoogleDriveClient(service=service)
    offloader = CoolDriveOffloader(client, target, db_path=db_path)

    entry = offloader.offload_file(
        {"id": "g-ok", "name": "video.mp4", "cloud_path": "/Archive/video.mp4", "md5Checksum": md5_hex},
        user_confirmed=True,
    )

    assert entry["status"] == "TRASHED_IN_CLOUD"
    assert service._files.trashed_ids == ["g-ok"]
    assert Path(entry["cool_drive_path"]).read_bytes() == payload

    manifest = json.loads(target.get_manifest_path().read_text(encoding="utf-8"))
    assert manifest["entries"][0]["status"] == "TRASHED_IN_CLOUD"
    assert manifest["entries"][0]["md5_checksum"] == md5_hex

    # Restore via untrash
    restored = offloader.restore_to_gdrive(entry["offload_id"], prefer_untrash=True)
    assert restored["status"] == "RESTORED"
    assert restored["restore_method"] == "UNTRASH"
    assert service._files.untrashed_ids == ["g-ok"]

    # Restore via upload fallback
    restored_up = offloader.restore_to_gdrive(entry["offload_id"], prefer_untrash=False)
    assert restored_up["status"] == "RESTORED"
    assert restored_up["restore_method"] == "UPLOAD"
    assert len(service._files.uploaded) == 1

    conn = get_connection(db_path)
    try:
        actions = [
            r["action"]
            for r in conn.execute("SELECT action FROM decision_audit_log;").fetchall()
        ]
        assert "OFFLOAD_VERIFIED" in actions
        assert "OFFLOAD_TRASHED_IN_CLOUD" in actions
        assert "OFFLOAD_RESTORED" in actions
    finally:
        conn.close()


def test_cloud_stubs_raise_not_implemented() -> None:
    for stub in (
        S3GlacierTarget("my-bucket"),
        AzureCoolTarget("my-container"),
        OneLakeTarget("ws-1", "lh-1"),
    ):
        with pytest.raises(NotImplementedError):
            stub.exists("some/path")
