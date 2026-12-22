"""Cloud Cool Drive targets: Azure Blob Cool/Archive & Microsoft Fabric OneLake.

Follows AGENT_RULES.md:
- Lazy imports so local-only installs stay lightweight with zero cloud SDK deps.
- Verifies SHA-256 / MD5 checksums on upload and writes ``manifest.json``.
- Supports One-Click Restore back from cloud cold storage.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from connectors.cool_drive.offloader import (  # noqa: E402
    MANIFEST_FILENAME,
    BaseCoolDrive,
    compute_checksums,
)
from database.db import get_vault_data_dir, to_long_path  # noqa: E402


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _update_local_manifest_mirror(manifest_path: Path, entry: dict[str, Any]) -> dict[str, Any]:
    os.makedirs(to_long_path(manifest_path.parent), exist_ok=True)
    if os.path.isfile(to_long_path(manifest_path)):
        with open(to_long_path(manifest_path), "r", encoding="utf-8") as f:
            data = json.load(f)
    else:
        data = {"entries": []}
    entries = [e for e in data.get("entries", []) if e.get("cool_drive_path") != entry.get("cool_drive_path")]
    entries.append(entry)
    data["entries"] = entries
    data["updated_at"] = _utc_now_iso()
    tmp_path = manifest_path.with_suffix(".json.tmp")
    with open(to_long_path(tmp_path), "w", encoding="utf-8") as f:
        f.write(json.dumps(data, indent=2))
        f.flush()
        os.fsync(f.fileno())
    os.replace(to_long_path(tmp_path), to_long_path(manifest_path))
    return data


class AzureCoolTarget(BaseCoolDrive):
    """Azure Blob Storage Cool / Archive tier offload target."""

    def __init__(
        self,
        container: str = "rks-vault-cool",
        connection_string: str | None = None,
        tier: str = "Cool",
        prefix: str = "rks_vault_archive",
        container_client: Any | None = None,
        manifest_dir: str | os.PathLike[str] | None = None,
    ) -> None:
        self.container = container
        self.connection_string = connection_string or os.environ.get("AZURE_STORAGE_CONNECTION_STRING")
        self.tier = tier
        self.prefix = prefix.strip("/")
        self._container_client = container_client
        self._manifest_dir = Path(manifest_dir) if manifest_dir else get_vault_data_dir() / "azure_cool_manifests"

    def _get_container_client(self) -> Any:
        if self._container_client is not None:
            return self._container_client
        if not self.connection_string:
            raise RuntimeError("AZURE_STORAGE_CONNECTION_STRING is required for AzureCoolTarget.")
        try:
            from azure.storage.blob import BlobServiceClient
        except ImportError as exc:
            raise RuntimeError(
                "azure-storage-blob is not installed. Install optional package: pip install azure-storage-blob"
            ) from exc
        service = BlobServiceClient.from_connection_string(self.connection_string)
        self._container_client = service.get_container_client(self.container)
        return self._container_client

    def _blob_name(self, dest_rel_path: str) -> str:
        clean = dest_rel_path.lstrip("/\\").replace("\\", "/")
        return f"{self.prefix}/{clean}" if self.prefix else clean

    def store_file(self, local_source_path: str | os.PathLike[str], dest_rel_path: str) -> str:
        client = self._get_container_client()
        blob_name = self._blob_name(dest_rel_path)
        md5_hex, sha256_hex = compute_checksums(local_source_path)

        with open(to_long_path(local_source_path), "rb") as f:
            payload = f.read()

        blob_client = client.get_blob_client(blob_name)
        blob_client.upload_blob(payload, overwrite=True, standard_blob_tier=self.tier)

        # Verify uploaded bytes if downloader is available
        if hasattr(blob_client, "download_blob"):
            verified_bytes = blob_client.download_blob().readall()
            if hashlib.sha256(verified_bytes).hexdigest() != sha256_hex:
                raise IOError(f"Azure Cool SHA-256 verification failed for {blob_name}")

        uri = f"azure://{self.container}/{blob_name}"
        manifest_data = _update_local_manifest_mirror(
            self.get_manifest_path(),
            {
                "cool_drive_path": uri,
                "blob_name": blob_name,
                "tier": self.tier,
                "md5_checksum": md5_hex,
                "sha256": sha256_hex,
                "uploaded_at": _utc_now_iso(),
            },
        )
        # Also persist manifest.json inside Azure container
        manifest_blob = client.get_blob_client(self._blob_name(MANIFEST_FILENAME))
        manifest_blob.upload_blob(json.dumps(manifest_data, indent=2).encode("utf-8"), overwrite=True)
        return uri

    def fetch_file(self, cool_drive_path: str, local_dest_path: str | os.PathLike[str]) -> Path:
        client = self._get_container_client()
        prefix = f"azure://{self.container}/"
        blob_name = cool_drive_path[len(prefix) :] if cool_drive_path.startswith(prefix) else cool_drive_path
        blob_client = client.get_blob_client(blob_name)
        data = blob_client.download_blob().readall()

        dst = Path(os.fspath(local_dest_path))
        os.makedirs(to_long_path(dst.parent), exist_ok=True)
        tmp_dst = dst.with_name(f"{dst.name}.tmp")
        with open(to_long_path(tmp_dst), "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(to_long_path(tmp_dst), to_long_path(dst))
        return dst

    def exists(self, cool_drive_path: str) -> bool:
        client = self._get_container_client()
        prefix = f"azure://{self.container}/"
        blob_name = cool_drive_path[len(prefix) :] if cool_drive_path.startswith(prefix) else cool_drive_path
        return bool(client.get_blob_client(blob_name).exists())

    def get_manifest_path(self) -> Path:
        return self._manifest_dir / MANIFEST_FILENAME


class OneLakeTarget(BaseCoolDrive):
    """Microsoft Fabric OneLake offload target.

    Path format:
        ``onelake.dfs.fabric.microsoft.com/<workspace>/<lakehouse>/Files/rks_vault_archive/``
    """

    def __init__(
        self,
        workspace_id: str | None = None,
        lakehouse_id: str | None = None,
        prefix: str = "Files/rks_vault_archive",
        fs_client: Any | None = None,
        manifest_dir: str | os.PathLike[str] | None = None,
    ) -> None:
        self.workspace_id = workspace_id or os.environ.get("ONELAKE_WORKSPACE_ID") or ""
        self.lakehouse_id = lakehouse_id or os.environ.get("ONELAKE_LAKEHOUSE_ID") or ""
        self.prefix = prefix.strip("/")
        self._fs_client = fs_client
        self._manifest_dir = Path(manifest_dir) if manifest_dir else get_vault_data_dir() / "onelake_manifests"

    def _get_fs_client(self) -> Any:
        if self._fs_client is not None:
            return self._fs_client
        if not self.workspace_id or not self.lakehouse_id:
            raise RuntimeError("ONELAKE_WORKSPACE_ID and ONELAKE_LAKEHOUSE_ID are required for OneLakeTarget.")
        try:
            from azure.identity import DefaultAzureCredential
            from azure.storage.filedatalake import DataLakeServiceClient
        except ImportError as exc:
            raise RuntimeError(
                "OneLake SDK packages are not installed. "
                "Install optional packages: pip install azure-storage-file-datalake azure-identity"
            ) from exc
        service = DataLakeServiceClient(
            account_url="https://onelake.dfs.fabric.microsoft.com",
            credential=DefaultAzureCredential(),
        )
        self._fs_client = service.get_file_system_client(file_system=self.workspace_id)
        return self._fs_client

    def _remote_path(self, dest_rel_path: str) -> str:
        clean = dest_rel_path.lstrip("/\\").replace("\\", "/")
        return f"{self.lakehouse_id}/{self.prefix}/{clean}".strip("/")

    def _uri(self, remote_path: str) -> str:
        return f"https://onelake.dfs.fabric.microsoft.com/{self.workspace_id}/{remote_path}"

    def store_file(self, local_source_path: str | os.PathLike[str], dest_rel_path: str) -> str:
        fs = self._get_fs_client()
        remote_path = self._remote_path(dest_rel_path)
        md5_hex, sha256_hex = compute_checksums(local_source_path)

        with open(to_long_path(local_source_path), "rb") as f:
            payload = f.read()

        file_client = fs.get_file_client(remote_path)
        file_client.upload_data(payload, overwrite=True)

        if hasattr(file_client, "download_file"):
            verified = file_client.download_file().readall()
            if hashlib.sha256(verified).hexdigest() != sha256_hex:
                raise IOError(f"OneLake SHA-256 verification failed for {remote_path}")

        uri = self._uri(remote_path)
        manifest_data = _update_local_manifest_mirror(
            self.get_manifest_path(),
            {
                "cool_drive_path": uri,
                "remote_path": remote_path,
                "workspace_id": self.workspace_id,
                "lakehouse_id": self.lakehouse_id,
                "md5_checksum": md5_hex,
                "sha256": sha256_hex,
                "uploaded_at": _utc_now_iso(),
            },
        )
        manifest_client = fs.get_file_client(self._remote_path(MANIFEST_FILENAME))
        manifest_client.upload_data(json.dumps(manifest_data, indent=2).encode("utf-8"), overwrite=True)
        return uri

    def fetch_file(self, cool_drive_path: str, local_dest_path: str | os.PathLike[str]) -> Path:
        fs = self._get_fs_client()
        base = f"https://onelake.dfs.fabric.microsoft.com/{self.workspace_id}/"
        remote_path = cool_drive_path[len(base) :] if cool_drive_path.startswith(base) else cool_drive_path
        data = fs.get_file_client(remote_path).download_file().readall()

        dst = Path(os.fspath(local_dest_path))
        os.makedirs(to_long_path(dst.parent), exist_ok=True)
        tmp_dst = dst.with_name(f"{dst.name}.tmp")
        with open(to_long_path(tmp_dst), "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(to_long_path(tmp_dst), to_long_path(dst))
        return dst

    def exists(self, cool_drive_path: str) -> bool:
        fs = self._get_fs_client()
        base = f"https://onelake.dfs.fabric.microsoft.com/{self.workspace_id}/"
        remote_path = cool_drive_path[len(base) :] if cool_drive_path.startswith(base) else cool_drive_path
        return bool(fs.get_file_client(remote_path).exists())

    def get_manifest_path(self) -> Path:
        return self._manifest_dir / MANIFEST_FILENAME
