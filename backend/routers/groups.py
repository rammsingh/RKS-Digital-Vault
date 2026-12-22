"""Duplicate review endpoints enforcing all AGENT_RULES.md boundary safety rules."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.deps import (  # noqa: E402
    get_active_db_path,
    get_active_quarantine_root,
    parse_json_field,
    utc_now_iso,
    write_audit_log,
)
from database.db import get_connection  # noqa: E402
from quarantine.manager import QuarantineManager  # noqa: E402

router = APIRouter(prefix="/api/groups", tags=["groups"])


class GroupDecisionRequest(BaseModel):
    action: Literal["KEEP_SELECTED", "KEEP_BEST", "KEEP_ALL", "SKIP", "REJECT_AI"]
    keep_file_ids: list[str] = Field(default_factory=list)
    reason: str | None = None
    actor: str = "user"


class ApproveCleanupRequest(BaseModel):
    file_ids: list[str] | None = None
    confirm_override: bool = False
    confirm_raw_preservation: bool = False
    actor: str = "user"


@router.get("")
def list_groups(
    status: str | None = Query(default=None),
    match_type: str | None = Query(default=None),
    media_type: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    conn = get_connection(get_active_db_path())
    try:
        clauses: list[str] = []
        params: list[Any] = []
        if status:
            clauses.append("g.status = ?")
            params.append(status)
        if match_type:
            clauses.append("g.match_type = ?")
            params.append(match_type)
        if media_type and media_type.upper() == "VIDEO":
            clauses.append(
                """
                EXISTS (
                    SELECT 1 FROM duplicate_group_items vi
                      JOIN files vf ON vi.file_id = vf.file_id
                     WHERE vi.group_id = g.group_id
                       AND (vf.exif_json LIKE '%"media_type": "VIDEO"%'
                            OR lower(vf.file_path) LIKE '%.mp4'
                            OR lower(vf.file_path) LIKE '%.mov'
                            OR lower(vf.file_path) LIKE '%.mkv'
                            OR lower(vf.file_path) LIKE '%.webm'
                            OR lower(vf.file_path) LIKE '%.avi')
                )
                """
            )

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        total = conn.execute(
            f"SELECT COUNT(*) FROM duplicate_groups g {where_sql};",
            tuple(params),
        ).fetchone()[0]

        rows = conn.execute(
            f"""
            SELECT g.*,
                   (SELECT COUNT(*) FROM duplicate_group_items i WHERE i.group_id = g.group_id) AS item_count,
                   (SELECT COUNT(*) FROM duplicate_group_items i WHERE i.group_id = g.group_id AND i.user_decision = 'CLEANUP_PENDING') AS cleanup_pending_count
              FROM duplicate_groups g
              {where_sql}
             ORDER BY g.group_id
             LIMIT ? OFFSET ?;
            """,
            (*params, limit, offset),
        ).fetchall()

        return {
            "total": total,
            "limit": limit,
            "offset": offset,
            "items": [dict(r) for r in rows],
        }
    finally:
        conn.close()


@router.get("/{group_id}")
def get_group_detail(group_id: str) -> dict[str, Any]:
    conn = get_connection(get_active_db_path())
    try:
        group = conn.execute(
            "SELECT * FROM duplicate_groups WHERE group_id = ?;",
            (group_id,),
        ).fetchone()
        if not group:
            raise HTTPException(status_code=404, detail=f"Duplicate group not found: {group_id}")

        rows = conn.execute(
            """
            SELECT i.user_decision, i.total_score, i.score_breakdown_json, f.*
              FROM duplicate_group_items i
              JOIN files f ON i.file_id = f.file_id
             WHERE i.group_id = ?
             ORDER BY i.total_score DESC, f.file_id ASC;
            """,
            (group_id,),
        ).fetchall()

        items = []
        for r in rows:
            d = dict(r)
            exif_parsed = parse_json_field(d["exif_json"])
            is_video = bool(
                (isinstance(exif_parsed, dict) and exif_parsed.get("media_type") == "VIDEO")
                or str(d.get("file_path") or "").lower().endswith((".mp4", ".mov", ".mkv", ".webm", ".avi"))
            )
            items.append(
                {
                    "file_id": d["file_id"],
                    "file_path": d["file_path"],
                    "source_type": d["source_type"],
                    "file_size": d["file_size"],
                    "width": d["width"],
                    "height": d["height"],
                    "format": d["format"],
                    "media_type": "VIDEO" if is_video else "IMAGE",
                    "is_raw": bool(d["is_raw"]),
                    "is_corrupt": bool(d["is_corrupt"]),
                    "has_gps": bool(d["has_gps"]),
                    "exif": exif_parsed,
                    "thumbnail_url": f"/api/media/thumb/{d['file_id']}",
                    "original_url": f"/api/media/original/{d['file_id']}",
                    "user_decision": d["user_decision"],
                    "total_score": d["total_score"],
                    "score_breakdown": parse_json_field(d["score_breakdown_json"]),
                }
            )

        return {
            **dict(group),
            "items": items,
        }
    finally:
        conn.close()


@router.post("/{group_id}/decision")
def set_group_decision(group_id: str, payload: GroupDecisionRequest) -> dict[str, Any]:
    conn = get_connection(get_active_db_path())
    try:
        group = conn.execute(
            "SELECT * FROM duplicate_groups WHERE group_id = ?;",
            (group_id,),
        ).fetchone()
        if not group:
            raise HTTPException(status_code=404, detail=f"Duplicate group not found: {group_id}")

        items = conn.execute(
            "SELECT file_id, user_decision FROM duplicate_group_items WHERE group_id = ?;",
            (group_id,),
        ).fetchall()
        member_ids = [r["file_id"] for r in items]
        prev_decisions = {r["file_id"]: r["user_decision"] for r in items}
        prev_status = group["status"]
        reviewed_at = utc_now_iso()

        new_status = prev_status
        new_decisions = dict(prev_decisions)

        if payload.action == "KEEP_ALL":
            for fid in member_ids:
                new_decisions[fid] = "KEEP"
            new_status = "APPROVED"
        elif payload.action == "KEEP_BEST":
            best_id = group["ai_best_file_id"]
            if not best_id:
                raise HTTPException(
                    status_code=400,
                    detail="No eligible Best Candidate available for this group.",
                )
            for fid in member_ids:
                new_decisions[fid] = "KEEP" if fid == best_id else "CLEANUP_PENDING"
        elif payload.action == "KEEP_SELECTED":
            keep_set = set(payload.keep_file_ids)
            if not keep_set:
                raise HTTPException(
                    status_code=400,
                    detail="Must select at least one file to keep (0 files selected).",
                )
            invalid = keep_set - set(member_ids)
            if invalid:
                raise HTTPException(
                    status_code=400,
                    detail=f"Unknown file_id(s) for group {group_id}: {sorted(invalid)}",
                )
            for fid in member_ids:
                new_decisions[fid] = "KEEP" if fid in keep_set else "CLEANUP_PENDING"
        elif payload.action == "SKIP":
            new_status = "SKIPPED"
        elif payload.action == "REJECT_AI":
            new_status = "FALSE_POSITIVE"
            for fid in member_ids:
                new_decisions[fid] = "KEEP"

        for fid, dec in new_decisions.items():
            conn.execute(
                "UPDATE duplicate_group_items SET user_decision = ? WHERE group_id = ? AND file_id = ?;",
                (dec, group_id, fid),
            )
        conn.execute(
            "UPDATE duplicate_groups SET status = ?, reviewed_at = ? WHERE group_id = ?;",
            (new_status, reviewed_at, group_id),
        )

        write_audit_log(
            conn,
            entity_type="duplicate_group",
            entity_id=group_id,
            action=f"GROUP_DECISION_{payload.action}",
            actor=payload.actor,
            previous_state={"status": prev_status, "decisions": prev_decisions},
            new_state={"status": new_status, "decisions": new_decisions, "reason": payload.reason},
        )
        conn.commit()

        cleanup_candidates = [fid for fid, dec in new_decisions.items() if dec == "CLEANUP_PENDING"]
        return {
            "group_id": group_id,
            "action": payload.action,
            "status": new_status,
            "cleanup_candidate_count": len(cleanup_candidates),
            "cleanup_candidate_ids": cleanup_candidates,
            "decisions": new_decisions,
        }
    finally:
        conn.close()


@router.post("/{group_id}/approve-cleanup")
def approve_group_cleanup(group_id: str, payload: ApproveCleanupRequest) -> dict[str, Any]:
    db_path = get_active_db_path()
    conn = get_connection(db_path)
    try:
        group = conn.execute(
            "SELECT * FROM duplicate_groups WHERE group_id = ?;",
            (group_id,),
        ).fetchone()
        if not group:
            raise HTTPException(status_code=404, detail=f"Duplicate group not found: {group_id}")

        rows = conn.execute(
            """
            SELECT i.file_id, i.user_decision, f.file_path, f.is_raw
              FROM duplicate_group_items i
              JOIN files f ON i.file_id = f.file_id
             WHERE i.group_id = ?;
            """,
            (group_id,),
        ).fetchall()
        all_items = [dict(r) for r in rows]
        by_id = {r["file_id"]: r for r in all_items}

        # Determine requested cleanup candidates
        if payload.file_ids is not None:
            candidate_ids = list(dict.fromkeys(payload.file_ids))
            if len(candidate_ids) == 0:
                raise HTTPException(
                    status_code=400,
                    detail="Cannot approve cleanup with 0 files selected.",
                )
            unknown = [fid for fid in candidate_ids if fid not in by_id]
            if unknown:
                raise HTTPException(
                    status_code=400,
                    detail=f"Unknown file_id(s) for group {group_id}: {unknown}",
                )
        else:
            # Rule 5a: If all files are marked KEEP -> 0 cleanup candidates
            candidate_ids = [
                r["file_id"] for r in all_items if r["user_decision"] == "CLEANUP_PENDING"
            ]
            if len(candidate_ids) == 0:
                all_kept = all(r["user_decision"] == "KEEP" for r in all_items)
                if all_kept:
                    return {
                        "group_id": group_id,
                        "status": group["status"],
                        "cleanup_candidate_count": 0,
                        "quarantined_count": 0,
                        "message": "All files in group are marked KEEP; 0 cleanup candidates.",
                    }
                raise HTTPException(
                    status_code=400,
                    detail="No cleanup candidates selected (0 files marked for cleanup).",
                )

        # Boundary safety: Last remaining copy quarantine check
        remaining_ids = [r["file_id"] for r in all_items if r["file_id"] not in set(candidate_ids)]
        if len(remaining_ids) == 0 and not payload.confirm_override:
            raise HTTPException(
                status_code=409,
                detail=(
                    "Safety warning: quarantining the last remaining copy in this group "
                    "requires confirm_override=true."
                ),
            )

        # Boundary safety: Original RAW file quarantine check
        raw_candidates = [fid for fid in candidate_ids if by_id[fid]["is_raw"]]
        if raw_candidates and not (payload.confirm_override or payload.confirm_raw_preservation):
            raise HTTPException(
                status_code=409,
                detail=(
                    "Safety warning: selection includes original RAW file(s) "
                    f"{raw_candidates}. Confirm with confirm_override=true to proceed."
                ),
            )
    finally:
        conn.close()

    mgr = QuarantineManager(db_path=db_path, quarantine_root=get_active_quarantine_root())
    q_result = mgr.quarantine_files(
        items=[{"file_id": fid} for fid in candidate_ids],
        actor=payload.actor,
    )

    conn = get_connection(db_path)
    try:
        conn.execute(
            "UPDATE duplicate_groups SET status = 'APPROVED', reviewed_at = ? WHERE group_id = ?;",
            (utc_now_iso(), group_id),
        )
        conn.commit()
    finally:
        conn.close()

    return {
        "group_id": group_id,
        "status": "APPROVED",
        "cleanup_candidate_count": len(candidate_ids),
        "quarantined_count": q_result["moved_count"],
        "failed_locked_count": q_result["failed_locked_count"],
        "batch_id": q_result["batch_id"],
        "manifest_path": q_result["manifest_path"],
    }
