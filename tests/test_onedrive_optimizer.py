"""Mocked unit tests for Microsoft OneDrive optimizer & API endpoints."""

from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.main import create_app  # noqa: E402
from backend.routers import onedrive as onedrive_router  # noqa: E402
from connectors.cool_drive.offloader import CoolDriveOffloader, LocalExternalDriveTarget  # noqa: E402
from connectors.onedrive.client import OneDriveClient, build_onedrive_summary  # noqa: E402
from database.db import get_connection, init_db  # noqa: E402


def test_onedrive_metadata_scan_and_categorization() -> None:
    pages = [
        {
            "value": [
                {
                    "id": "folder-1",
                    "name": "Photos",
                    "folder": {"childCount": 10},
                },
                {
                    "id": "od-dup-1",
                    "name": "beach.jpg",
                    "size": 12_000_000,
                    "lastModifiedDateTime": "2026-05-01T00:00:00Z",
                    "file": {"hashes": {"sha256Hash": "aaa111", "quickXorHash": "qx1"}},
                },
                {
                    "id": "od-dup-2",
                    "name": "beach_copy.jpg",
                    "size": 12_000_000,
                    "lastModifiedDateTime": "2026-06-01T00:00:00Z",
                    "file": {"hashes": {"sha256Hash": "aaa111", "quickXorHash": "qx1"}},
                },
            ],
            "@odata.nextLink": "https://graph.microsoft.com/v1.0/next-page",
        },
        {
            "value": [
                {
                    "id": "od-cold-1",
                    "name": "raw_archive.zip",
                    "size": 150 * 1024 * 1024,
                    "lastModifiedDateTime": "2024-01-01T00:00:00Z",
                    "file": {"hashes": {"quickXorHash": "qx99"}},
                }
            ]
        },
    ]
    call_idx = 0

    def fake_request(method: str, url: str, json_body: dict[str, Any] | None = None) -> dict[str, Any]:
        nonlocal call_idx
        assert method == "GET"
        resp = pages[call_idx]
        call_idx += 1
        return resp

    client = OneDriveClient(request_fn=fake_request)
    items = client.scan_metadata()
    # Folder excluded, 3 files returned across 2 paginated requests
    assert len(items) == 3
    assert call_idx == 2

    now = datetime(2026, 12, 22, tzinfo=timezone.utc)
    summary = build_onedrive_summary(items, old_months=12, cold_months=12, now=now)
    assert summary["provider"] == "ONEDRIVE"
    assert summary["categories"]["exact_duplicates"]["count"] == 1
    assert summary["categories"]["old_files"]["count"] == 1
    assert summary["categories"]["cold_files"]["count"] == 1
    assert summary["total_unique_recoverable_gb"] > 0


def test_onedrive_checksum_before_recycle_bin_and_restore(tmp_path: Path) -> None:
    db_path = tmp_path / "vault.db"
    init_db(db_path, create_thumbnail_dir=False)
    target = LocalExternalDriveTarget(tmp_path / "cool")
    payload = b"ONEDRIVE_ARCHIVE_BYTES_SAFE"
    md5_hex = hashlib.md5(payload).hexdigest()

    calls: list[tuple[str, str]] = []

    def fake_request(method: str, url: str, json_body: dict[str, Any] | None = None) -> dict[str, Any]:
        calls.append((method, url))
        return {"ok": True}

    def fake_download(file_id: str) -> bytes:
        return payload

    client = OneDriveClient(request_fn=fake_request, download_fn=fake_download)
    offloader = CoolDriveOffloader(client, target, db_path=db_path)

    # Mismatch must NOT call DELETE (Recycle Bin)
    with pytest.raises(IOError, match="MD5 mismatch"):
        offloader.offload_file(
            {"id": "od-bad", "name": "bad.bin", "md5Checksum": "deadbeef" * 4},
            user_confirmed=True,
        )
    assert calls == []

    # Verified offload calls DELETE (OneDrive Recycle Bin) ONLY after verification
    entry = offloader.offload_file(
        {"id": "od-ok", "name": "ok.bin", "md5Checksum": md5_hex},
        user_confirmed=True,
    )
    assert entry["status"] == "TRASHED_IN_CLOUD"
    assert calls == [("DELETE", "https://graph.microsoft.com/v1.0/me/drive/items/od-ok")]
    assert Path(entry["cool_drive_path"]).read_bytes() == payload

    # One-click restore calls /restore
    restored = offloader.restore_to_gdrive(entry["offload_id"], prefer_untrash=True)
    assert restored["status"] == "RESTORED"
    assert ("POST", "https://graph.microsoft.com/v1.0/me/drive/items/od-ok/restore") in calls

    conn = get_connection(db_path)
    try:
        actions = [r["action"] for r in conn.execute("SELECT action FROM decision_audit_log;").fetchall()]
        assert "OFFLOAD_VERIFIED" in actions
        assert "OFFLOAD_TRASHED_IN_CLOUD" in actions
        assert "OFFLOAD_RESTORED" in actions
    finally:
        conn.close()


def test_onedrive_api_endpoints(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data_dir = tmp_path / "vault_data"
    cool_dir = tmp_path / "cool"
    monkeypatch.setenv("RKS_VAULT_DATA_DIR", str(data_dir))
    monkeypatch.setenv("RKS_DB_PATH", str(data_dir / "vault.db"))
    monkeypatch.setenv("RKS_COOL_DRIVE_ROOT", str(cool_dir))

    payload = b"OD_API_TEST"
    md5_hex = hashlib.md5(payload).hexdigest()

    def fake_request(method: str, url: str, json_body: dict[str, Any] | None = None) -> dict[str, Any]:
        if method == "GET":
            return {
                "value": [
                    {
                        "id": "od-1",
                        "name": "doc.mp4",
                        "size": 80 * 1024 * 1024,
                        "lastModifiedDateTime": "2024-01-01T00:00:00Z",
                        "file": {"hashes": {"sha256Hash": "abc"}},
                    }
                ]
            }
        return {"ok": True}

    onedrive_router.set_onedrive_client(
        OneDriveClient(request_fn=fake_request, download_fn=lambda _id: payload)
    )
    onedrive_router.set_onedrive_cool_drive_root(cool_dir)

    client = TestClient(create_app())
    assert client.post("/api/onedrive/connect", json={}).json()["connected"] is True
    assert client.post("/api/onedrive/scan").json()["scanned_count"] == 1
    assert client.get("/api/onedrive/report").json()["categories"]["cold_files"]["count"] == 1

    # Unconfirmed offload -> HTTP 400
    assert client.post(
        "/api/onedrive/offload/approve",
        json={"file_meta": {"id": "od-1", "name": "doc.mp4", "md5Checksum": md5_hex}, "user_confirmed": False},
    ).status_code == 400

    # Confirmed offload -> TRASHED_IN_CLOUD
    r_ok = client.post(
        "/api/onedrive/offload/approve",
        json={"file_meta": {"id": "od-1", "name": "doc.mp4", "md5Checksum": md5_hex}, "user_confirmed": True},
    )
    assert r_ok.status_code == 200
    assert r_ok.json()["status"] == "TRASHED_IN_CLOUD"
    offload_id = r_ok.json()["offload_id"]

    # Restore -> RESTORED
    r_res = client.post(f"/api/onedrive/offload/{offload_id}/restore")
    assert r_res.status_code == 200
    assert r_res.json()["status"] == "RESTORED"
