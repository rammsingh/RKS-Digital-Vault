"""API integration tests for FastAPI backend (backend/main.py & backend/routers/)."""

from __future__ import annotations

import hashlib
import shutil
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.main import create_app  # noqa: E402
from backend.routers import gdrive as gdrive_router  # noqa: E402
from connectors.google_drive.client import GoogleDriveClient  # noqa: E402


def _make_image(path: Path, color: tuple[int, int, int] = (30, 120, 220)) -> None:
    img = Image.new("RGB", (600, 400), color)
    draw = ImageDraw.Draw(img)
    draw.rectangle([50, 50, 300, 250], fill=(240, 200, 40))
    img.save(path, format="JPEG", quality=92)


@pytest.fixture()
def api_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    data_dir = tmp_path / "vault_data"
    db_path = data_dir / "vault.db"
    thumb_dir = data_dir / "thumbnails"
    q_root = tmp_path / ".rks_vault_quarantine"
    cool_root = tmp_path / "cool_drive"
    photos_dir = tmp_path / "photos"
    photos_dir.mkdir()

    monkeypatch.setenv("RKS_VAULT_DATA_DIR", str(data_dir))
    monkeypatch.setenv("RKS_DB_PATH", str(db_path))
    monkeypatch.setenv("RKS_THUMBNAIL_CACHE_DIR", str(thumb_dir))
    monkeypatch.setenv("RKS_QUARANTINE_ROOT", str(q_root))
    monkeypatch.setenv("RKS_COOL_DRIVE_ROOT", str(cool_root))

    gdrive_router.set_gdrive_client(None)
    gdrive_router.set_cool_drive_root(str(cool_root))

    client = TestClient(create_app())
    return {
        "client": client,
        "photos_dir": photos_dir,
        "db_path": db_path,
        "thumb_dir": thumb_dir,
        "q_root": q_root,
        "cool_root": cool_root,
    }


def test_health_and_scan_and_media_endpoints(api_env: dict[str, Any]) -> None:
    client: TestClient = api_env["client"]
    photos: Path = api_env["photos_dir"]

    assert client.get("/api/health").json()["status"] == "ok"

    p1 = photos / "dup1.jpg"
    p2 = photos / "dup2.jpg"
    _make_image(p1)
    shutil.copy2(p1, p2)

    scan_resp = client.post(
        "/api/scans/local",
        json={"root_path": str(photos), "use_process_pool": False},
    )
    assert scan_resp.status_code == 200
    scan_data = scan_resp.json()
    assert scan_data["total_files"] == 2
    assert scan_data["processed_files"] == 2

    job_id = scan_data["job_id"]
    status_resp = client.get(f"/api/scans/{job_id}/status")
    assert status_resp.status_code == 200
    assert status_resp.json()["status"] == "COMPLETED"

    # List duplicate groups & get detail
    groups_resp = client.get("/api/groups?status=PENDING_REVIEW&match_type=EXACT")
    assert groups_resp.status_code == 200
    assert groups_resp.json()["total"] == 1
    group_id = groups_resp.json()["items"][0]["group_id"]

    detail_resp = client.get(f"/api/groups/{group_id}")
    assert detail_resp.status_code == 200
    detail = detail_resp.json()
    assert len(detail["items"]) == 2
    fid = detail["items"][0]["file_id"]
    assert "score_breakdown" in detail["items"][0]
    assert "has_gps" in detail["items"][0]
    assert "is_raw" in detail["items"][0]

    # Thumbnail & original media serving
    thumb_resp = client.get(f"/api/media/thumb/{fid}")
    assert thumb_resp.status_code == 200
    assert thumb_resp.headers["content-type"] == "image/webp"

    orig_resp = client.get(f"/api/media/original/{fid}")
    assert orig_resp.status_code == 200
    assert orig_resp.headers["content-type"].startswith("image/")


def test_group_decision_boundary_safety_and_undo(api_env: dict[str, Any]) -> None:
    client: TestClient = api_env["client"]
    photos: Path = api_env["photos_dir"]

    p1 = photos / "a.jpg"
    p2 = photos / "b.jpg"
    _make_image(p1)
    shutil.copy2(p1, p2)

    client.post("/api/scans/local", json={"root_path": str(photos), "use_process_pool": False})
    group_id = client.get("/api/groups").json()["items"][0]["group_id"]
    detail = client.get(f"/api/groups/{group_id}").json()
    ids = [i["file_id"] for i in detail["items"]]

    # Rule 5b: 0 files selected in approve-cleanup -> HTTP 400
    r_empty = client.post(f"/api/groups/{group_id}/approve-cleanup", json={"file_ids": []})
    assert r_empty.status_code == 400

    # Rule 5b: KEEP_SELECTED with empty list -> HTTP 400
    r_empty_keep = client.post(
        f"/api/groups/{group_id}/decision",
        json={"action": "KEEP_SELECTED", "keep_file_ids": []},
    )
    assert r_empty_keep.status_code == 400

    # Rule 5a: KEEP_ALL -> 0 cleanup candidates
    r_keep_all = client.post(f"/api/groups/{group_id}/decision", json={"action": "KEEP_ALL"})
    assert r_keep_all.status_code == 200
    assert r_keep_all.json()["cleanup_candidate_count"] == 0
    r_cleanup_all_kept = client.post(f"/api/groups/{group_id}/approve-cleanup", json={})
    assert r_cleanup_all_kept.status_code == 200
    assert r_cleanup_all_kept.json()["cleanup_candidate_count"] == 0

    # Undo last decision (KEEP_ALL)
    undo_resp = client.post("/api/audit/undo-last")
    assert undo_resp.status_code == 200
    assert undo_resp.json()["undone_action"] == "GROUP_DECISION_KEEP_ALL"

    # Rule 5c: Last remaining copy quarantine -> HTTP 409 unless confirm_override=true
    r_last_copy = client.post(
        f"/api/groups/{group_id}/approve-cleanup",
        json={"file_ids": ids, "confirm_override": False},
    )
    assert r_last_copy.status_code == 409

    # Normal KEEP_BEST + approve cleanup quarantines 1 file
    r_best = client.post(f"/api/groups/{group_id}/decision", json={"action": "KEEP_BEST"})
    assert r_best.status_code == 200
    assert r_best.json()["cleanup_candidate_count"] == 1

    r_approve = client.post(f"/api/groups/{group_id}/approve-cleanup", json={})
    assert r_approve.status_code == 200
    assert r_approve.json()["quarantined_count"] == 1
    batch_id = r_approve.json()["batch_id"]

    # List & restore quarantine batch
    batches = client.get("/api/quarantine/batches").json()["items"]
    assert len(batches) == 1
    restore_resp = client.post(f"/api/quarantine/{batch_id}/restore")
    assert restore_resp.status_code == 200
    assert restore_resp.json()["status"] == "RESTORED"


def test_file_explorer_and_raw_last_copy_overrides(api_env: dict[str, Any]) -> None:
    client: TestClient = api_env["client"]
    photos: Path = api_env["photos_dir"]

    raw_file = photos / "solo.CR2"
    raw_file.write_bytes(b"II*\x00RAW_DATA_SOLO")

    client.post("/api/scans/local", json={"root_path": str(photos), "use_process_pool": False})
    files_resp = client.get("/api/files?is_raw=true")
    assert files_resp.status_code == 200
    assert files_resp.json()["total"] == 1
    raw_id = files_resp.json()["items"][0]["file_id"]

    # Empty selection -> HTTP 400
    assert client.post("/api/files/quarantine", json={"file_ids": []}).status_code == 400

    # RAW + last copy without override -> HTTP 409
    assert client.post("/api/files/quarantine", json={"file_ids": [raw_id]}).status_code == 409

    # With confirm_override=true -> succeeds
    ok_resp = client.post(
        "/api/files/quarantine",
        json={"file_ids": [raw_id], "confirm_override": True},
    )
    assert ok_resp.status_code == 200
    assert ok_resp.json()["moved_count"] == 1


def test_gdrive_optimizer_endpoints(api_env: dict[str, Any]) -> None:
    client: TestClient = api_env["client"]
    payload = b"GDRIVE_ARCHIVE_BYTES"
    md5_hex = hashlib.md5(payload).hexdigest()

    class _MockReq:
        def __init__(self, data: Any) -> None:
            self._data = data

        def execute(self) -> Any:
            return self._data

    class _MockFiles:
        def list(self, **kwargs: Any) -> _MockReq:
            return _MockReq(
                {
                    "files": [
                        {
                            "id": "gd-1",
                            "name": "old.mp4",
                            "size": str(100 * 1024 * 1024),
                            "md5Checksum": md5_hex,
                            "modifiedTime": "2024-01-01T00:00:00Z",
                            "viewedByMeTime": "2024-01-01T00:00:00Z",
                            "mimeType": "video/mp4",
                            "parents": ["root"],
                        }
                    ]
                }
            )

        def get_media(self, fileId: str) -> _MockReq:
            return _MockReq(payload)

        def update(self, fileId: str, body: dict[str, Any]) -> _MockReq:
            return _MockReq({"id": fileId, **body})

    class _MockService:
        def files(self) -> _MockFiles:
            return _MockFiles()

    gdrive_router.set_gdrive_client(GoogleDriveClient(service=_MockService()))

    assert client.post("/api/gdrive/connect", json={}).json()["connected"] is True
    assert client.post("/api/gdrive/scan").json()["scanned_count"] == 1

    report = client.get("/api/gdrive/report?old_months=12&cold_months=12").json()
    assert report["categories"]["cold_files"]["count"] == 1

    # Unconfirmed offload -> HTTP 400
    r_unconf = client.post(
        "/api/gdrive/offload/approve",
        json={"file_meta": {"id": "gd-1", "name": "old.mp4", "md5Checksum": md5_hex}, "user_confirmed": False},
    )
    assert r_unconf.status_code == 400

    # Confirmed offload -> TRASHED_IN_CLOUD
    r_offload = client.post(
        "/api/gdrive/offload/approve",
        json={"file_meta": {"id": "gd-1", "name": "old.mp4", "md5Checksum": md5_hex}, "user_confirmed": True},
    )
    assert r_offload.status_code == 200
    offload_id = r_offload.json()["offload_id"]
    assert r_offload.json()["status"] == "TRASHED_IN_CLOUD"

    # Restore -> RESTORED
    r_restore = client.post(f"/api/gdrive/offload/{offload_id}/restore")
    assert r_restore.status_code == 200
    assert r_restore.json()["status"] == "RESTORED"
