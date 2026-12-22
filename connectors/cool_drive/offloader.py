"""Cool Drive offload destination abstraction and safe offload pipeline.

Follows AGENT_RULES.md:
- ZERO permanent deletion anywhere in the codebase.
- Windows 11 long-path safety via ``to_long_path()``.
- Safe offload pipeline requires explicit user confirmation (``user_confirmed=True``):
  Download to Cool Drive -> Verify MD5/SHA-256 -> Record in ``cloud_offload_jobs``,
  ``decision_audit_log``, and ``manifest.json`` -> Trash in Google Drive
  (``trashed=True``, NEVER permanent delete).
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import uuid
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from database.db import get_connection, init_db, to_long_path  # noqa: E402

MANIFEST_FILENAME = "manifest.json"
HASH_CHUNK_SIZE = 1024 * 1024  # 1 MiB


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def compute_checksums(file_path: str | os.PathLike[str]) -> tuple[str, str]:
    """Return ``(md5_hex, sha256_hex)`` for a file using long-path safety."""
    md5 = hashlib.md5()
    sha = hashlib.sha256()
    with open(to_long_path(file_path), "rb") as f:
        while True:
            chunk = f.read(HASH_CHUNK_SIZE)
            if not chunk:
                break
            md5.update(chunk)
            sha.update(chunk)
    return md5.hexdigest(), sha.hexdigest()


class BaseCoolDrive(ABC):
    """Pluggable cold-storage destination interface."""

    @abstractmethod
    def store_file(self, local_source_path: str | os.PathLike[str], dest_rel_path: str) -> str:
        """Persist a local file into Cool Drive and return its destination path/URI."""

    @abstractmethod
    def fetch_file(self, cool_drive_path: str, local_dest_path: str | os.PathLike[str]) -> Path:
        """Retrieve a file from Cool Drive to ``local_dest_path``."""

    @abstractmethod
    def exists(self, cool_drive_path: str) -> bool:
        """Return True if the file exists in Cool Drive."""

    @abstractmethod
    def get_manifest_path(self) -> Path:
        """Return the manifest path associated with this Cool Drive target."""


class LocalExternalDriveTarget(BaseCoolDrive):
    """Cool Drive implementation backed by a local or external Windows drive folder."""

    def __init__(self, root_dir: str | os.PathLike[str]) -> None:
        self.root_dir = Path(os.fspath(root_dir))
        os.makedirs(to_long_path(self.root_dir), exist_ok=True)

    def store_file(self, local_source_path: str | os.PathLike[str], dest_rel_path: str) -> str:
        rel = dest_rel_path.lstrip("/\\").replace("/", os.sep)
        final_path = self.root_dir / rel
        os.makedirs(to_long_path(final_path.parent), exist_ok=True)
        tmp_path = final_path.with_name(f"{final_path.name}.tmp")
        shutil.copy2(to_long_path(local_source_path), to_long_path(tmp_path))
        os.replace(to_long_path(tmp_path), to_long_path(final_path))
        return str(final_path)

    def fetch_file(self, cool_drive_path: str, local_dest_path: str | os.PathLike[str]) -> Path:
        src = Path(cool_drive_path)
        dst = Path(os.fspath(local_dest_path))
        os.makedirs(to_long_path(dst.parent), exist_ok=True)
        tmp_dst = dst.with_name(f"{dst.name}.tmp")
        shutil.copy2(to_long_path(src), to_long_path(tmp_dst))
        os.replace(to_long_path(tmp_dst), to_long_path(dst))
        return dst

    def exists(self, cool_drive_path: str) -> bool:
        return os.path.isfile(to_long_path(cool_drive_path))

    def get_manifest_path(self) -> Path:
        return self.root_dir / MANIFEST_FILENAME


class S3GlacierTarget(BaseCoolDrive):
    """Stub for future Amazon S3 Glacier Cool Drive integration."""

    def __init__(self, bucket: str, prefix: str = "") -> None:
        self.bucket = bucket
        self.prefix = prefix

    def store_file(self, local_source_path: str | os.PathLike[str], dest_rel_path: str) -> str:
        raise NotImplementedError("S3GlacierTarget is a planned stub for a future release.")

    def fetch_file(self, cool_drive_path: str, local_dest_path: str | os.PathLike[str]) -> Path:
        raise NotImplementedError("S3GlacierTarget is a planned stub for a future release.")

    def exists(self, cool_drive_path: str) -> bool:
        raise NotImplementedError("S3GlacierTarget is a planned stub for a future release.")

    def get_manifest_path(self) -> Path:
        raise NotImplementedError("S3GlacierTarget is a planned stub for a future release.")


class AzureCoolTarget(BaseCoolDrive):
    """Stub for future Azure Blob Cool/Archive tier integration."""

    def __init__(self, container: str, prefix: str = "") -> None:
        self.container = container
        self.prefix = prefix

    def store_file(self, local_source_path: str | os.PathLike[str], dest_rel_path: str) -> str:
        raise NotImplementedError("AzureCoolTarget is a planned stub for a future release.")

    def fetch_file(self, cool_drive_path: str, local_dest_path: str | os.PathLike[str]) -> Path:
        raise NotImplementedError("AzureCoolTarget is a planned stub for a future release.")

    def exists(self, cool_drive_path: str) -> bool:
        raise NotImplementedError("AzureCoolTarget is a planned stub for a future release.")

    def get_manifest_path(self) -> Path:
        raise NotImplementedError("AzureCoolTarget is a planned stub for a future release.")


class OneLakeTarget(BaseCoolDrive):
    """Stub for future Microsoft OneLake integration."""

    def __init__(self, workspace_id: str, lakehouse_id: str, prefix: str = "") -> None:
        self.workspace_id = workspace_id
        self.lakehouse_id = lakehouse_id
        self.prefix = prefix

    def store_file(self, local_source_path: str | os.PathLike[str], dest_rel_path: str) -> str:
        raise NotImplementedError("OneLakeTarget is a planned stub for a future release.")

    def fetch_file(self, cool_drive_path: str, local_dest_path: str | os.PathLike[str]) -> Path:
        raise NotImplementedError("OneLakeTarget is a planned stub for a future release.")

    def exists(self, cool_drive_path: str) -> bool:
        raise NotImplementedError("OneLakeTarget is a planned stub for a future release.")

    def get_manifest_path(self) -> Path:
        raise NotImplementedError("OneLakeTarget is a planned stub for a future release.")


def _write_audit(
    conn: Any,
    entity_id: str,
    action: str,
    actor: str,
    prev_state: dict[str, Any] | None,
    new_state: dict[str, Any] | None,
) -> None:
    conn.execute(
        """
        INSERT INTO decision_audit_log (
            log_id, entity_type, entity_id, action, actor,
            previous_state_json, new_state_json, timestamp
        ) VALUES (?, 'cloud_offload_job', ?, ?, ?, ?, ?, ?);
        """,
        (
            str(uuid.uuid4()),
            entity_id,
            action,
            actor,
            json.dumps(prev_state) if prev_state is not None else None,
            json.dumps(new_state) if new_state is not None else None,
            _utc_now_iso(),
        ),
    )


def _update_manifest(manifest_path: Path, entry: dict[str, Any]) -> None:
    os.makedirs(to_long_path(manifest_path.parent), exist_ok=True)
    if os.path.isfile(to_long_path(manifest_path)):
        with open(to_long_path(manifest_path), "r", encoding="utf-8") as f:
            data = json.load(f)
    else:
        data = {"entries": []}

    entries = [e for e in data.get("entries", []) if e.get("offload_id") != entry.get("offload_id")]
    entries.append(entry)
    data["entries"] = entries
    data["updated_at"] = _utc_now_iso()

    tmp_path = manifest_path.with_suffix(".json.tmp")
    with open(to_long_path(tmp_path), "w", encoding="utf-8") as f:
        f.write(json.dumps(data, indent=2))
        f.flush()
        os.fsync(f.fileno())
    os.replace(to_long_path(tmp_path), to_long_path(manifest_path))


class CoolDriveOffloader:
    """Orchestrates verified offload from Google Drive to Cool Drive and restore."""

    def __init__(
        self,
        gdrive_client: Any,
        cool_drive_target: BaseCoolDrive,
        db_path: str | os.PathLike[str] | None = None,
    ) -> None:
        self.gdrive_client = gdrive_client
        self.target = cool_drive_target
        self.db_path = init_db(db_path=db_path, create_thumbnail_dir=False)

    def offload_file(
        self,
        file_meta: dict[str, Any],
        user_confirmed: bool = False,
        actor: str = "user",
        staging_dir: str | os.PathLike[str] | None = None,
    ) -> dict[str, Any]:
        """Safely offload one Google Drive file to Cool Drive.

        Steps:
        1. Require ``user_confirmed=True``.
        2. Download to a staging ``.tmp`` file and copy into Cool Drive.
        3. Verify MD5 (against ``file_meta['md5Checksum']`` when present) & compute SHA-256.
        4. Record ``VERIFIED`` in ``cloud_offload_jobs``, ``manifest.json``, and ``decision_audit_log``.
        5. Move Google Drive file to Trash (``trashed=True``, NEVER permanent delete).
        """
        if not user_confirmed:
            raise ValueError("Explicit user confirmation (user_confirmed=True) is required before offloading.")

        cloud_file_id = str(file_meta["id"])
        name = str(file_meta.get("name") or cloud_file_id)
        cloud_path = str(file_meta.get("cloud_path") or f"/{name}")
        expected_md5 = file_meta.get("md5Checksum")
        offload_id = str(uuid.uuid4())
        created_at = _utc_now_iso()

        conn = get_connection(self.db_path)
        try:
            conn.execute(
                """
                INSERT INTO cloud_offload_jobs (
                    offload_id, cloud_file_id, cloud_path, cool_drive_path, md5_checksum, status, created_at
                ) VALUES (?, ?, ?, NULL, ?, 'PENDING', ?);
                """,
                (offload_id, cloud_file_id, cloud_path, expected_md5, created_at),
            )
            conn.commit()

            stage_base = Path(staging_dir) if staging_dir else self.target.get_manifest_path().parent / "_staging"
            os.makedirs(to_long_path(stage_base), exist_ok=True)
            stage_file = stage_base / f"{offload_id}_{name}.tmp"

            try:
                self.gdrive_client.download_file(cloud_file_id, stage_file)
                actual_md5, actual_sha256 = compute_checksums(stage_file)

                if expected_md5 and actual_md5.lower() != str(expected_md5).lower():
                    conn.execute(
                        "UPDATE cloud_offload_jobs SET status = 'FAILED' WHERE offload_id = ?;",
                        (offload_id,),
                    )
                    _write_audit(
                        conn,
                        entity_id=offload_id,
                        action="OFFLOAD_CHECKSUM_FAILED",
                        actor=actor,
                        prev_state={"cloud_file_id": cloud_file_id, "expected_md5": expected_md5},
                        new_state={"status": "FAILED", "actual_md5": actual_md5},
                    )
                    conn.commit()
                    raise IOError(
                        f"MD5 mismatch for {name}: expected {expected_md5}, got {actual_md5}. "
                        "Google Drive file was NOT trashed."
                    )

                cool_rel = f"{cloud_file_id}_{name}"
                cool_path = self.target.store_file(stage_file, cool_rel)

                conn.execute(
                    """
                    UPDATE cloud_offload_jobs
                       SET cool_drive_path = ?, md5_checksum = ?, status = 'COPIED'
                     WHERE offload_id = ?;
                    """,
                    (cool_path, actual_md5, offload_id),
                )
                conn.commit()

                # Verify stored file in Cool Drive matches checksum before trashing in cloud
                stored_md5, stored_sha256 = compute_checksums(cool_path)
                if stored_md5 != actual_md5 or stored_sha256 != actual_sha256:
                    conn.execute(
                        "UPDATE cloud_offload_jobs SET status = 'FAILED' WHERE offload_id = ?;",
                        (offload_id,),
                    )
                    conn.commit()
                    raise IOError(f"Cool Drive verification failed for {cool_path}.")

                conn.execute(
                    "UPDATE cloud_offload_jobs SET status = 'VERIFIED' WHERE offload_id = ?;",
                    (offload_id,),
                )

                manifest_entry = {
                    "offload_id": offload_id,
                    "cloud_file_id": cloud_file_id,
                    "name": name,
                    "cloud_path": cloud_path,
                    "cool_drive_path": cool_path,
                    "md5_checksum": stored_md5,
                    "sha256": stored_sha256,
                    "status": "VERIFIED",
                    "created_at": created_at,
                }
                _update_manifest(self.target.get_manifest_path(), manifest_entry)
                _write_audit(
                    conn,
                    entity_id=offload_id,
                    action="OFFLOAD_VERIFIED",
                    actor=actor,
                    prev_state={"status": "COPIED"},
                    new_state=manifest_entry,
                )
                conn.commit()

                # Move Google Drive file to Trash ONLY after Cool Drive verification & manifest write
                self.gdrive_client.trash_file(cloud_file_id)

                manifest_entry["status"] = "TRASHED_IN_CLOUD"
                _update_manifest(self.target.get_manifest_path(), manifest_entry)
                conn.execute(
                    "UPDATE cloud_offload_jobs SET status = 'TRASHED_IN_CLOUD' WHERE offload_id = ?;",
                    (offload_id,),
                )
                _write_audit(
                    conn,
                    entity_id=offload_id,
                    action="OFFLOAD_TRASHED_IN_CLOUD",
                    actor=actor,
                    prev_state={"status": "VERIFIED"},
                    new_state=manifest_entry,
                )
                conn.commit()

                return manifest_entry
            finally:
                # Safe cleanup of temporary staging file (never touches user source files)
                stage_long = to_long_path(stage_file)
                if os.path.isfile(stage_long):
                    Path(stage_long).unlink()
        finally:
            conn.close()

    def restore_to_gdrive(
        self,
        offload_id: str,
        actor: str = "user",
        prefer_untrash: bool = True,
    ) -> dict[str, Any]:
        """One-click restore from Cool Drive back to Google Drive."""
        conn = get_connection(self.db_path)
        try:
            row = conn.execute(
                "SELECT * FROM cloud_offload_jobs WHERE offload_id = ?;",
                (offload_id,),
            ).fetchone()
            if not row:
                raise ValueError(f"Offload job not found: {offload_id}")

            cool_path = row["cool_drive_path"]
            if not cool_path or not self.target.exists(cool_path):
                raise FileNotFoundError(f"Cool Drive file missing for offload_id={offload_id}: {cool_path}")

            cloud_file_id = row["cloud_file_id"]
            if prefer_untrash and hasattr(self.gdrive_client, "untrash_file"):
                restore_resp = self.gdrive_client.untrash_file(cloud_file_id)
                method = "UNTRASH"
            else:
                name = Path(row["cloud_path"]).name or cloud_file_id
                restore_resp = self.gdrive_client.upload_file(cool_path, name=name)
                method = "UPLOAD"

            conn.execute(
                "UPDATE cloud_offload_jobs SET status = 'RESTORED' WHERE offload_id = ?;",
                (offload_id,),
            )

            entry = {
                "offload_id": offload_id,
                "cloud_file_id": cloud_file_id,
                "cloud_path": row["cloud_path"],
                "cool_drive_path": cool_path,
                "md5_checksum": row["md5_checksum"],
                "status": "RESTORED",
                "restore_method": method,
            }
            _update_manifest(self.target.get_manifest_path(), entry)
            _write_audit(
                conn,
                entity_id=offload_id,
                action="OFFLOAD_RESTORED",
                actor=actor,
                prev_state={"status": row["status"]},
                new_state=entry,
            )
            conn.commit()
            return {**entry, "gdrive_response": restore_resp}
        finally:
            conn.close()
