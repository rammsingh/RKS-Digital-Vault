"""Mocked unit tests for AzureCoolTarget and OneLakeTarget (cloud_targets.py)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from connectors.cool_drive.cloud_targets import AzureCoolTarget, OneLakeTarget  # noqa: E402


class _FakeDownloadStream:
    def __init__(self, data: bytes) -> None:
        self._data = data

    def readall(self) -> bytes:
        return self._data


class _FakeBlobClient:
    def __init__(self, store: dict[str, bytes], tiers: dict[str, str | None], name: str) -> None:
        self._store = store
        self._tiers = tiers
        self._name = name

    def upload_blob(self, data: bytes, overwrite: bool = True, standard_blob_tier: str | None = None) -> None:
        self._store[self._name] = data
        self._tiers[self._name] = standard_blob_tier

    def download_blob(self) -> _FakeDownloadStream:
        return _FakeDownloadStream(self._store[self._name])

    def exists(self) -> bool:
        return self._name in self._store


class _FakeContainerClient:
    def __init__(self) -> None:
        self.store: dict[str, bytes] = {}
        self.tiers: dict[str, str | None] = {}

    def get_blob_client(self, blob_name: str) -> _FakeBlobClient:
        return _FakeBlobClient(self.store, self.tiers, blob_name)


class _FakeLakeFileClient:
    def __init__(self, store: dict[str, bytes], path: str) -> None:
        self._store = store
        self._path = path

    def upload_data(self, data: bytes, overwrite: bool = True) -> None:
        self._store[self._path] = data

    def download_file(self) -> _FakeDownloadStream:
        return _FakeDownloadStream(self._store[self._path])

    def exists(self) -> bool:
        return self._path in self._store


class _FakeFileSystemClient:
    def __init__(self) -> None:
        self.store: dict[str, bytes] = {}

    def get_file_client(self, path: str) -> _FakeLakeFileClient:
        return _FakeLakeFileClient(self.store, path)


def test_azure_cool_target_upload_verify_manifest_and_restore(tmp_path: Path) -> None:
    fake_container = _FakeContainerClient()
    target = AzureCoolTarget(
        container="rks-cool",
        tier="Cool",
        container_client=fake_container,
        manifest_dir=tmp_path / "az_manifest",
    )

    src = tmp_path / "sample.jpg"
    src.write_bytes(b"AZURE_COOL_PHOTO_BYTES")

    uri = target.store_file(src, "2026/sample.jpg")
    assert uri == "azure://rks-cool/rks_vault_archive/2026/sample.jpg"
    assert target.exists(uri) is True
    assert fake_container.tiers["rks_vault_archive/2026/sample.jpg"] == "Cool"

    # Both remote and local mirror manifest.json must exist
    assert "rks_vault_archive/manifest.json" in fake_container.store
    manifest = json.loads(target.get_manifest_path().read_text(encoding="utf-8"))
    assert manifest["entries"][0]["cool_drive_path"] == uri
    assert manifest["entries"][0]["tier"] == "Cool"

    restored = target.fetch_file(uri, tmp_path / "restored_sample.jpg")
    assert restored.read_bytes() == b"AZURE_COOL_PHOTO_BYTES"


def test_onelake_target_upload_verify_manifest_and_restore(tmp_path: Path) -> None:
    fake_fs = _FakeFileSystemClient()
    target = OneLakeTarget(
        workspace_id="ws-123",
        lakehouse_id="lh-456",
        fs_client=fake_fs,
        manifest_dir=tmp_path / "ol_manifest",
    )

    src = tmp_path / "video.mp4"
    src.write_bytes(b"ONELAKE_ARCHIVE_VIDEO_BYTES")

    uri = target.store_file(src, "videos/video.mp4")
    assert uri == (
        "https://onelake.dfs.fabric.microsoft.com/ws-123/lh-456/"
        "Files/rks_vault_archive/videos/video.mp4"
    )
    assert target.exists(uri) is True

    # Remote and local manifest.json exist
    assert "lh-456/Files/rks_vault_archive/manifest.json" in fake_fs.store
    manifest = json.loads(target.get_manifest_path().read_text(encoding="utf-8"))
    assert manifest["entries"][0]["workspace_id"] == "ws-123"
    assert manifest["entries"][0]["lakehouse_id"] == "lh-456"

    restored = target.fetch_file(uri, tmp_path / "restored_video.mp4")
    assert restored.read_bytes() == b"ONELAKE_ARCHIVE_VIDEO_BYTES"
