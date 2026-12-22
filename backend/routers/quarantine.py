"""Quarantine batch listing, restoration, and audit undo endpoints."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.deps import (  # noqa: E402
    get_active_db_path,
    get_active_quarantine_root,
    write_audit_log,
)
from database.db import get_connection  # noqa: E402
from quarantine.manager import QuarantineManager  # noqa: E402

router = APIRouter(tags=["quarantine", "audit"])


@router.get("/api/quarantine/batches")
def list_quarantine_batches() -> dict[str, Any]:
    conn = get_connection(get_active_db_path())
    try:
        rows = conn.execute(
            """
            SELECT b.*,
                   (SELECT COUNT(*) FROM quarantine_items i WHERE i.batch_id = b.batch_id) AS item_count,
                   (SELECT COUNT(*) FROM quarantine_items i WHERE i.batch_id = b.batch_id AND i.status = 'MOVED') AS moved_count,
                   (SELECT COUNT(*) FROM quarantine_items i WHERE i.batch_id = b.batch_id AND i.status = 'RESTORED') AS restored_count,
                   (SELECT COUNT(*) FROM quarantine_items i WHERE i.batch_id = b.batch_id AND i.status = 'FAILED_LOCKED') AS failed_locked_count
              FROM quarantine_batches b
             ORDER BY b.created_at DESC;
            """
        ).fetchall()
        return {"items": [dict(r) for r in rows]}
    finally:
        conn.close()


@router.post("/api/quarantine/{batch_id}/restore")
def restore_quarantine_batch(batch_id: str) -> dict[str, Any]:
    db_path = get_active_db_path()
    mgr = QuarantineManager(db_path=db_path, quarantine_root=get_active_quarantine_root())
    try:
        return mgr.restore_batch(batch_id=batch_id, actor="user")
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/api/audit/undo-last")
def undo_last_action() -> dict[str, Any]:
    db_path = get_active_db_path()
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            """
            SELECT * FROM decision_audit_log
             WHERE action LIKE 'GROUP_DECISION_%'
                OR action = 'QUARANTINE_BATCH_CREATED'
             ORDER BY timestamp DESC, rowid DESC
             LIMIT 1;
            """
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="No undoable action found in audit log.")

        action = row["action"]
        entity_id = row["entity_id"]
        prev_state = json.loads(row["previous_state_json"]) if row["previous_state_json"] else None

        if action.startswith("GROUP_DECISION_"):
            if not prev_state:
                raise HTTPException(status_code=400, detail="Audit entry lacks previous state.")
            conn.execute(
                "UPDATE duplicate_groups SET status = ? WHERE group_id = ?;",
                (prev_state["status"], entity_id),
            )
            for fid, dec in prev_state.get("decisions", {}).items():
                conn.execute(
                    "UPDATE duplicate_group_items SET user_decision = ? WHERE group_id = ? AND file_id = ?;",
                    (dec, entity_id, fid),
                )
            write_audit_log(
                conn,
                entity_type="duplicate_group",
                entity_id=entity_id,
                action="UNDO_GROUP_DECISION",
                actor="user",
                previous_state={"undone_log_id": row["log_id"], "undone_action": action},
                new_state=prev_state,
            )
            conn.commit()
            return {
                "undone_log_id": row["log_id"],
                "undone_action": action,
                "entity_id": entity_id,
                "restored_state": prev_state,
            }
    finally:
        conn.close()

    if action == "QUARANTINE_BATCH_CREATED":
        mgr = QuarantineManager(db_path=db_path, quarantine_root=get_active_quarantine_root())
        restored = mgr.restore_batch(batch_id=entity_id, actor="user")
        return {
            "undone_log_id": row["log_id"],
            "undone_action": action,
            "entity_id": entity_id,
            "restore_result": restored,
        }

    raise HTTPException(status_code=400, detail=f"Action {action} is not undoable.")
