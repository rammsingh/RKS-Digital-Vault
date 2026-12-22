"""Safe Quarantine & Manifest Recovery Engine for RKS Digital Vault v0.2.

Follows AGENT_RULES.md strictly:
- ZERO permanent file deletion anywhere in the codebase. All user deletions go through
  this reversible quarantine engine.
- Windows 11 long-path safety using ``\\\\?\\`` prefix where needed.
- SQLite runs in WAL mode via ``database.db.get_connection``.
- Cross-drive move safety: copy to ``.tmp`` -> verify SHA-256 -> rename ``.tmp``
  to final -> write ``manifest.json`` -> unlink original ONLY after verification.
- Strict NO-OVERWRITE restore: occupied targets receive ``_restored_<timestamp>``.
- Every action writes an entry to ``decision_audit_log``.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Sequence

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from database.db import get_connection, init_db, to_long_path  # noqa: E402

QUARANTINE_DIR_NAME = ".rks_vault_quarantine"
MANIFEST_FILENAME = "manifest.json"
HASH_CHUNK_SIZE = 1024 * 1024  # 1 MiB
DEFAULT_RETENTION_DAYS = 30


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _utc_now_iso() -> str:
    return _utc_now().strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _timestamp_suffix() -> str:
    return _utc_now().strftime("%Y%m%d_%H%M%S_%f")


def compute_sha256(file_path: str | os.PathLike[str]) -> str:
    """Compute SHA-256 hex digest using Windows long-path safety."""
    sha = hashlib.sha256()
    with open(to_long_path(file_path), "rb") as f:
        while True:
            chunk = f.read(HASH_CHUNK_SIZE)
            if not chunk:
                break
            sha.update(chunk)
    return sha.hexdigest()


def _drive_quarantine_root(source_path: str | os.PathLike[str]) -> Path:
    """Return ``<drive_root>/.rks_vault_quarantine`` for the source file's drive."""
    abs_src = os.path.abspath(os.fspath(source_path))
    drive, _ = os.path.splitdrive(abs_src)
    if drive:
        return Path(f"{drive}\\") / QUARANTINE_DIR_NAME
    return Path(abs_src).anchor and Path(Path(abs_src).anchor) / QUARANTINE_DIR_NAME or Path(QUARANTINE_DIR_NAME)


def _is_same_volume(src: str | os.PathLike[str], dst_dir: str | os.PathLike[str]) -> bool:
    """Determine whether ``src`` and ``dst_dir`` reside on the same filesystem/volume."""
    src_abs = os.path.abspath(os.fspath(src))
    dst_abs = os.path.abspath(os.fspath(dst_dir))
    src_drive, _ = os.path.splitdrive(src_abs)
    dst_drive, _ = os.path.splitdrive(dst_abs)
    if src_drive or dst_drive:
        return src_drive.lower() == dst_drive.lower()
    try:
        return os.stat(to_long_path(src_abs)).st_dev == os.stat(to_long_path(dst_abs)).st_dev
    except OSError:
        return False


def _next_batch_id(quarantine_root: Path) -> str:
    """Generate ``BATCH_YYYYMMDD_NNN`` unique within ``quarantine_root``."""
    date_part = _utc_now().strftime("%Y%m%d")
    prefix = f"BATCH_{date_part}_"
    max_seq = 0
    long_root = to_long_path(quarantine_root)
    if os.path.isdir(long_root):
        for name in os.listdir(long_root):
            if name.startswith(prefix):
                tail = name[len(prefix) :]
                if tail.isdigit():
                    max_seq = max(max_seq, int(tail))
    return f"{prefix}{max_seq + 1:03d}"


def _unique_quarantine_dest(batch_dir: Path, source_name: str, item_id: str) -> Path:
    """Return a non-colliding destination path inside ``batch_dir``."""
    candidate = batch_dir / source_name
    if not os.path.exists(to_long_path(candidate)):
        return candidate
    p = Path(source_name)
    return batch_dir / f"{p.stem}_{item_id[:8]}{p.suffix}"


def _resolve_no_overwrite_path(original_path: str | os.PathLike[str]) -> tuple[Path, bool]:
    """Return ``(target_path, was_renamed)`` obeying strict NO-OVERWRITE rule."""
    orig = Path(os.fspath(original_path))
    if not os.path.exists(to_long_path(orig)):
        return orig, False
    ts = _timestamp_suffix()
    candidate = orig.with_name(f"{orig.stem}_restored_{ts}{orig.suffix}")
    counter = 1
    while os.path.exists(to_long_path(candidate)):
        candidate = orig.with_name(f"{orig.stem}_restored_{ts}_{counter}{orig.suffix}")
        counter += 1
    return candidate, True


def _write_manifest(manifest_path: Path, payload: dict[str, Any]) -> None:
    """Atomically write ``manifest.json`` via temp file + ``os.replace``."""
    os.makedirs(to_long_path(manifest_path.parent), exist_ok=True)
    tmp_path = manifest_path.with_suffix(".json.tmp")
    content = json.dumps(payload, indent=2)
    with open(to_long_path(tmp_path), "w", encoding="utf-8") as f:
        f.write(content)
        f.flush()
        os.fsync(f.fileno())
    os.replace(to_long_path(tmp_path), to_long_path(manifest_path))


def _load_manifest(manifest_path: Path) -> dict[str, Any]:
    with open(to_long_path(manifest_path), "r", encoding="utf-8") as f:
        return json.load(f)


def _write_audit_log(
    conn: Any,
    entity_type: str,
    entity_id: str,
    action: str,
    actor: str,
    previous_state: dict[str, Any] | None,
    new_state: dict[str, Any] | None,
) -> None:
    conn.execute(
        """
        INSERT INTO decision_audit_log (
            log_id, entity_type, entity_id, action, actor,
            previous_state_json, new_state_json, timestamp
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (
            str(uuid.uuid4()),
            entity_type,
            entity_id,
            action,
            actor,
            json.dumps(previous_state) if previous_state is not None else None,
            json.dumps(new_state) if new_state is not None else None,
            _utc_now_iso(),
        ),
    )


def recover_from_manifest(
    manifest_path: str | os.PathLike[str],
    db_path: str | os.PathLike[str] | None = None,
    actor: str = "system",
) -> dict[str, Any]:
    """Restore all ``MOVED`` items directly from ``manifest.json`` without a DB dependency.

    If ``db_path`` is provided and exists, best-effort audit entries are also written.
    Obeys the strict NO-OVERWRITE rule on every restored file.
    """
    mpath = Path(os.fspath(manifest_path))
    manifest = _load_manifest(mpath)
    restored: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []

    for item in manifest.get("items", []):
        if item.get("status") != "MOVED":
            skipped.append({"item_id": item.get("item_id"), "reason": f"status={item.get('status')}"})
            continue

        q_path = Path(item["quarantine_path"])
        orig_path = Path(item["original_path"])
        if not os.path.exists(to_long_path(q_path)):
            skipped.append({"item_id": item.get("item_id"), "reason": "quarantine_file_missing"})
            continue

        target_path, was_renamed = _resolve_no_overwrite_path(orig_path)
        os.makedirs(to_long_path(target_path.parent), exist_ok=True)

        if _is_same_volume(q_path, target_path.parent):
            os.replace(to_long_path(q_path), to_long_path(target_path))
        else:
            tmp_target = target_path.with_name(f"{target_path.name}.tmp")
            shutil.copy2(to_long_path(q_path), to_long_path(tmp_target))
            expected_sha = item.get("sha256")
            actual_sha = compute_sha256(tmp_target)
            if expected_sha and actual_sha != expected_sha:
                raise IOError(f"SHA-256 mismatch during manifest restore for {q_path}")
            os.replace(to_long_path(tmp_target), to_long_path(target_path))
            Path(to_long_path(q_path)).unlink()

        item["status"] = "RESTORED"
        item["restored_path"] = str(target_path)
        restored.append(
            {
                "item_id": item.get("item_id"),
                "original_path": str(orig_path),
                "restored_path": str(target_path),
                "was_renamed": was_renamed,
            }
        )

    all_restored = all(i.get("status") != "MOVED" for i in manifest.get("items", []))
    if all_restored and restored:
        manifest["status"] = "RESTORED"
    _write_manifest(mpath, manifest)

    if db_path is not None and Path(os.fspath(db_path)).is_file():
        conn = get_connection(db_path)
        try:
            _write_audit_log(
                conn,
                entity_type="quarantine_batch",
                entity_id=manifest.get("batch_id", str(mpath)),
                action="RECOVER_FROM_MANIFEST",
                actor=actor,
                previous_state={"manifest_path": str(mpath)},
                new_state={"restored_count": len(restored), "status": manifest.get("status")},
            )
            conn.commit()
        finally:
            conn.close()

    return {
        "batch_id": manifest.get("batch_id"),
        "manifest_path": str(mpath),
        "restored": restored,
        "skipped": skipped,
        "status": manifest.get("status"),
    }


class QuarantineManager:
    """Reversible quarantine engine backed by SQLite + ``manifest.json``."""

    def __init__(
        self,
        db_path: str | os.PathLike[str] | None = None,
        quarantine_root: str | os.PathLike[str] | None = None,
        retention_days: int = DEFAULT_RETENTION_DAYS,
    ) -> None:
        self.db_path = init_db(db_path=db_path, create_thumbnail_dir=False)
        self.quarantine_root = Path(os.fspath(quarantine_root)) if quarantine_root is not None else None
        self.retention_days = retention_days

    def _resolve_root_for(self, source_path: str | os.PathLike[str]) -> Path:
        if self.quarantine_root is not None:
            return self.quarantine_root
        return _drive_quarantine_root(source_path)

    def quarantine_file(
        self,
        file_id: str,
        file_path: str | os.PathLike[str] | None = None,
        actor: str = "user",
        force_cross_drive: bool = False,
    ) -> dict[str, Any]:
        """Quarantine a single file (e.g., from File Explorer) into its own batch."""
        return self.quarantine_files(
            items=[{"file_id": file_id, "file_path": os.fspath(file_path) if file_path else None}],
            actor=actor,
            force_cross_drive=force_cross_drive,
        )

    def quarantine_files(
        self,
        items: Sequence[dict[str, Any]],
        actor: str = "user",
        force_cross_drive: bool = False,
    ) -> dict[str, Any]:
        """Quarantine one or more files into a new ``BATCH_YYYYMMDD_NNN`` folder.

        Each element of ``items`` must contain ``file_id`` (and optionally ``file_path``;
        if omitted, it is looked up from the ``files`` table).
        Locked files (``PermissionError``) are marked ``FAILED_LOCKED`` without
        aborting the rest of the batch.
        """
        if not items:
            raise ValueError("Cannot create an empty quarantine batch")

        conn = get_connection(self.db_path)
        try:
            resolved_entries: list[tuple[str, Path]] = []
            for entry in items:
                fid = entry["file_id"]
                fp = entry.get("file_path")
                if not fp:
                    row = conn.execute(
                        "SELECT file_path FROM files WHERE file_id = ?;",
                        (fid,),
                    ).fetchone()
                    if not row or not row["file_path"]:
                        raise ValueError(f"File path not found for file_id={fid}")
                    fp = row["file_path"]
                resolved_entries.append((fid, Path(os.path.normpath(fp))))

            q_root = self._resolve_root_for(resolved_entries[0][1])
            os.makedirs(to_long_path(q_root), exist_ok=True)
            batch_id = _next_batch_id(q_root)
            batch_dir = q_root / batch_id
            os.makedirs(to_long_path(batch_dir), exist_ok=True)
            manifest_path = batch_dir / MANIFEST_FILENAME

            created_at = _utc_now_iso()
            retention_until = (_utc_now() + timedelta(days=self.retention_days)).strftime(
                "%Y-%m-%dT%H:%M:%S.%fZ"
            )

            manifest: dict[str, Any] = {
                "batch_id": batch_id,
                "status": "QUARANTINED",
                "created_at": created_at,
                "retention_until": retention_until,
                "items": [],
            }

            conn.execute(
                """
                INSERT INTO quarantine_batches (batch_id, manifest_path, status, retention_until, created_at)
                VALUES (?, ?, 'QUARANTINED', ?, ?);
                """,
                (batch_id, str(manifest_path), retention_until, created_at),
            )

            moved_count = 0
            locked_count = 0
            pending_unlinks: list[Path] = []

            for fid, orig_path in resolved_entries:
                item_id = str(uuid.uuid4())
                dest_path = _unique_quarantine_dest(batch_dir, orig_path.name, item_id)
                sha256_hex: str | None = None
                status = "MOVED"
                is_cross_drive = force_cross_drive or (not _is_same_volume(orig_path, batch_dir))

                try:
                    sha256_hex = compute_sha256(orig_path)

                    if not is_cross_drive:
                        # Same-volume atomic rename/move
                        os.replace(to_long_path(orig_path), to_long_path(dest_path))
                    else:
                        # Cross-drive safe copy -> verify SHA-256 -> rename .tmp -> defer unlink until after manifest write
                        tmp_dest = dest_path.with_name(f"{dest_path.name}.tmp")
                        shutil.copy2(to_long_path(orig_path), to_long_path(tmp_dest))
                        copied_sha = compute_sha256(tmp_dest)
                        if copied_sha != sha256_hex:
                            raise IOError(
                                f"SHA-256 verification failed for {orig_path} "
                                f"(expected {sha256_hex}, got {copied_sha})"
                            )
                        os.replace(to_long_path(tmp_dest), to_long_path(dest_path))
                        pending_unlinks.append(orig_path)

                    moved_count += 1
                except PermissionError:
                    status = "FAILED_LOCKED"
                    locked_count += 1

                manifest_item = {
                    "item_id": item_id,
                    "file_id": fid,
                    "original_path": str(orig_path),
                    "quarantine_path": str(dest_path),
                    "sha256": sha256_hex,
                    "status": status,
                }
                manifest["items"].append(manifest_item)

                conn.execute(
                    """
                    INSERT INTO quarantine_items (
                        item_id, batch_id, file_id, original_path, quarantine_path, sha256, status
                    ) VALUES (?, ?, ?, ?, ?, ?, ?);
                    """,
                    (item_id, batch_id, fid, str(orig_path), str(dest_path), sha256_hex, status),
                )

                if status == "MOVED":
                    conn.execute(
                        "UPDATE duplicate_group_items SET user_decision = 'QUARANTINED' WHERE file_id = ?;",
                        (fid,),
                    )

                _write_audit_log(
                    conn,
                    entity_type="quarantine_item",
                    entity_id=item_id,
                    action="QUARANTINE_MOVED" if status == "MOVED" else "QUARANTINE_FAILED_LOCKED",
                    actor=actor,
                    previous_state={"file_id": fid, "original_path": str(orig_path)},
                    new_state=manifest_item,
                )

            # Write manifest.json BEFORE unlinking any cross-drive originals
            _write_manifest(manifest_path, manifest)

            # Unlink verified cross-drive originals ONLY after manifest is durably written
            for orig_to_unlink in pending_unlinks:
                try:
                    Path(to_long_path(orig_to_unlink)).unlink()
                except PermissionError:
                    # Source became locked after copy; mark item FAILED_LOCKED in DB and manifest
                    for m_item in manifest["items"]:
                        if m_item["original_path"] == str(orig_to_unlink):
                            m_item["status"] = "FAILED_LOCKED"
                            conn.execute(
                                "UPDATE quarantine_items SET status = 'FAILED_LOCKED' WHERE item_id = ?;",
                                (m_item["item_id"],),
                            )
                            moved_count = max(0, moved_count - 1)
                            locked_count += 1
                    _write_manifest(manifest_path, manifest)

            _write_audit_log(
                conn,
                entity_type="quarantine_batch",
                entity_id=batch_id,
                action="QUARANTINE_BATCH_CREATED",
                actor=actor,
                previous_state=None,
                new_state={
                    "batch_id": batch_id,
                    "manifest_path": str(manifest_path),
                    "moved_count": moved_count,
                    "failed_locked_count": locked_count,
                },
            )
            conn.commit()

            return {
                "batch_id": batch_id,
                "batch_dir": str(batch_dir),
                "manifest_path": str(manifest_path),
                "moved_count": moved_count,
                "failed_locked_count": locked_count,
                "items": manifest["items"],
            }
        finally:
            conn.close()

    def restore_file(
        self,
        item_id: str,
        actor: str = "user",
        force_cross_drive: bool = False,
    ) -> dict[str, Any]:
        """Restore a single quarantined item with strict NO-OVERWRITE protection."""
        conn = get_connection(self.db_path)
        try:
            row = conn.execute(
                """
                SELECT qi.*, qb.manifest_path
                  FROM quarantine_items qi
                  JOIN quarantine_batches qb ON qi.batch_id = qb.batch_id
                 WHERE qi.item_id = ?;
                """,
                (item_id,),
            ).fetchone()
            if not row:
                raise ValueError(f"Quarantine item not found: {item_id}")

            if row["status"] != "MOVED":
                raise ValueError(f"Item {item_id} cannot be restored from status {row['status']}")

            q_path = Path(row["quarantine_path"])
            orig_path = Path(row["original_path"])
            target_path, was_renamed = _resolve_no_overwrite_path(orig_path)
            os.makedirs(to_long_path(target_path.parent), exist_ok=True)

            is_cross_drive = force_cross_drive or (not _is_same_volume(q_path, target_path.parent))
            if not is_cross_drive:
                os.replace(to_long_path(q_path), to_long_path(target_path))
            else:
                tmp_target = target_path.with_name(f"{target_path.name}.tmp")
                shutil.copy2(to_long_path(q_path), to_long_path(tmp_target))
                if row["sha256"]:
                    actual_sha = compute_sha256(tmp_target)
                    if actual_sha != row["sha256"]:
                        raise IOError(f"SHA-256 mismatch restoring item {item_id}")
                os.replace(to_long_path(tmp_target), to_long_path(target_path))
                Path(to_long_path(q_path)).unlink()

            conn.execute(
                "UPDATE quarantine_items SET status = 'RESTORED' WHERE item_id = ?;",
                (item_id,),
            )

            # Update manifest.json
            manifest_path = Path(row["manifest_path"])
            if os.path.isfile(to_long_path(manifest_path)):
                manifest = _load_manifest(manifest_path)
                for m_item in manifest.get("items", []):
                    if m_item.get("item_id") == item_id:
                        m_item["status"] = "RESTORED"
                        m_item["restored_path"] = str(target_path)
                remaining = conn.execute(
                    "SELECT COUNT(*) FROM quarantine_items WHERE batch_id = ? AND status = 'MOVED';",
                    (row["batch_id"],),
                ).fetchone()[0]
                if remaining == 0:
                    manifest["status"] = "RESTORED"
                    conn.execute(
                        "UPDATE quarantine_batches SET status = 'RESTORED' WHERE batch_id = ?;",
                        (row["batch_id"],),
                    )
                _write_manifest(manifest_path, manifest)

            _write_audit_log(
                conn,
                entity_type="quarantine_item",
                entity_id=item_id,
                action="RESTORE_FILE_RENAMED" if was_renamed else "RESTORE_FILE",
                actor=actor,
                previous_state={
                    "status": "MOVED",
                    "quarantine_path": str(q_path),
                    "original_path": str(orig_path),
                },
                new_state={
                    "status": "RESTORED",
                    "restored_path": str(target_path),
                    "was_renamed": was_renamed,
                },
            )
            conn.commit()

            return {
                "item_id": item_id,
                "batch_id": row["batch_id"],
                "original_path": str(orig_path),
                "restored_path": str(target_path),
                "was_renamed": was_renamed,
                "status": "RESTORED",
            }
        finally:
            conn.close()

    def restore_batch(
        self,
        batch_id: str,
        actor: str = "user",
        force_cross_drive: bool = False,
    ) -> dict[str, Any]:
        """Restore all ``MOVED`` items in ``batch_id`` with strict NO-OVERWRITE rule."""
        conn = get_connection(self.db_path)
        try:
            batch = conn.execute(
                "SELECT * FROM quarantine_batches WHERE batch_id = ?;",
                (batch_id,),
            ).fetchone()
            if not batch:
                raise ValueError(f"Quarantine batch not found: {batch_id}")

            items = conn.execute(
                "SELECT item_id FROM quarantine_items WHERE batch_id = ? AND status = 'MOVED';",
                (batch_id,),
            ).fetchall()
            item_ids = [r["item_id"] for r in items]
        finally:
            conn.close()

        restored: list[dict[str, Any]] = []
        for item_id in item_ids:
            restored.append(
                self.restore_file(item_id=item_id, actor=actor, force_cross_drive=force_cross_drive)
            )

        conn = get_connection(self.db_path)
        try:
            conn.execute(
                "UPDATE quarantine_batches SET status = 'RESTORED' WHERE batch_id = ?;",
                (batch_id,),
            )
            _write_audit_log(
                conn,
                entity_type="quarantine_batch",
                entity_id=batch_id,
                action="RESTORE_BATCH",
                actor=actor,
                previous_state={"status": "QUARANTINED"},
                new_state={"status": "RESTORED", "restored_count": len(restored)},
            )
            conn.commit()
        finally:
            conn.close()

        return {
            "batch_id": batch_id,
            "restored_count": len(restored),
            "restored": restored,
            "status": "RESTORED",
        }
