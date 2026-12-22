"""File Explorer endpoints: browse indexed files and safely quarantine single/bulk files."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.deps import (  # noqa: E402
    get_active_db_path,
    get_active_quarantine_root,
    parse_json_field,
)
from database.db import get_connection  # noqa: E402
from quarantine.manager import QuarantineManager  # noqa: E402

router = APIRouter(prefix="/api/files", tags=["files"])


class FileQuarantineRequest(BaseModel):
    file_ids: list[str] = Field(default_factory=list)
    confirm_override: bool = False
    confirm_raw_preservation: bool = False
    actor: str = "user"


@router.get("")
def list_files(
    q: str | None = Query(default=None, description="Substring match on file_path"),
    source_type: str | None = Query(default=None),
    is_raw: bool | None = Query(default=None),
    is_corrupt: bool | None = Query(default=None),
    has_gps: bool | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    conn = get_connection(get_active_db_path())
    try:
        clauses: list[str] = []
        params: list[Any] = []
        if q:
            clauses.append("file_path LIKE ?")
            params.append(f"%{q}%")
        if source_type:
            clauses.append("source_type = ?")
            params.append(source_type)
        if is_raw is not None:
            clauses.append("is_raw = ?")
            params.append(1 if is_raw else 0)
        if is_corrupt is not None:
            clauses.append("is_corrupt = ?")
            params.append(1 if is_corrupt else 0)
        if has_gps is not None:
            clauses.append("has_gps = ?")
            params.append(1 if has_gps else 0)

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        total = conn.execute(
            f"SELECT COUNT(*) FROM files {where_sql};",
            tuple(params),
        ).fetchone()[0]

        rows = conn.execute(
            f"""
            SELECT * FROM files
             {where_sql}
             ORDER BY created_at DESC, file_id ASC
             LIMIT ? OFFSET ?;
            """,
            (*params, limit, offset),
        ).fetchall()

        items = []
        for r in rows:
            d = dict(r)
            d["is_raw"] = bool(d["is_raw"])
            d["is_corrupt"] = bool(d["is_corrupt"])
            d["has_gps"] = bool(d["has_gps"])
            d["exif"] = parse_json_field(d.pop("exif_json", None))
            d["thumbnail_url"] = f"/api/media/thumb/{d['file_id']}"
            d["original_url"] = f"/api/media/original/{d['file_id']}"
            items.append(d)

        return {"total": total, "limit": limit, "offset": offset, "items": items}
    finally:
        conn.close()


@router.post("/quarantine")
def quarantine_selected_files(payload: FileQuarantineRequest) -> dict[str, Any]:
    file_ids = list(dict.fromkeys(payload.file_ids))
    if not file_ids:
        raise HTTPException(
            status_code=400,
            detail="Cannot quarantine with 0 files selected.",
        )

    db_path = get_active_db_path()
    conn = get_connection(db_path)
    try:
        placeholders = ", ".join("?" for _ in file_ids)
        rows = conn.execute(
            f"SELECT file_id, file_path, is_raw, sha256 FROM files WHERE file_id IN ({placeholders});",
            tuple(file_ids),
        ).fetchall()
        found = {r["file_id"]: dict(r) for r in rows}
        missing = [fid for fid in file_ids if fid not in found]
        if missing:
            raise HTTPException(status_code=404, detail=f"File(s) not found: {missing}")

        # Boundary safety: RAW preservation check
        raw_ids = [fid for fid in file_ids if found[fid]["is_raw"]]
        if raw_ids and not (payload.confirm_override or payload.confirm_raw_preservation):
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Safety warning: selection includes original RAW file(s) {raw_ids}. "
                    "Confirm with confirm_override=true to proceed."
                ),
            )

        # Boundary safety: Last remaining copy check (check duplicate groups & same SHA-256)
        last_copy_ids: list[str] = []
        selected_set = set(file_ids)
        for fid in file_ids:
            sha = found[fid].get("sha256")
            if sha:
                remaining_same_hash = conn.execute(
                    f"""
                    SELECT COUNT(*) FROM files
                     WHERE sha256 = ?
                       AND file_id NOT IN ({placeholders});
                    """,
                    (sha, *file_ids),
                ).fetchone()[0]
                if remaining_same_hash == 0:
                    last_copy_ids.append(fid)
            else:
                # Without a hash, check if the file is the last non-quarantined copy in any group
                group_rows = conn.execute(
                    "SELECT group_id FROM duplicate_group_items WHERE file_id = ?;",
                    (fid,),
                ).fetchall()
                if not group_rows:
                    last_copy_ids.append(fid)
                else:
                    for gr in group_rows:
                        other_in_group = conn.execute(
                            f"""
                            SELECT COUNT(*) FROM duplicate_group_items
                             WHERE group_id = ?
                               AND file_id NOT IN ({placeholders})
                               AND user_decision != 'QUARANTINED';
                            """,
                            (gr["group_id"], *file_ids),
                        ).fetchone()[0]
                        if other_in_group == 0:
                            last_copy_ids.append(fid)
                            break

        if last_copy_ids and not payload.confirm_override:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Safety warning: quarantining last remaining copy for {sorted(set(last_copy_ids))} "
                    "requires confirm_override=true."
                ),
            )
    finally:
        conn.close()

    mgr = QuarantineManager(db_path=db_path, quarantine_root=get_active_quarantine_root())
    return mgr.quarantine_files(
        items=[{"file_id": fid} for fid in file_ids],
        actor=payload.actor,
    )
