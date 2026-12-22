"""Scan job endpoints: POST /api/scans/local, GET /api/scans/{job_id}/status."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
MEDIA_ENGINE_DIR = PROJECT_ROOT / "media-engine"
for p in (str(PROJECT_ROOT), str(MEDIA_ENGINE_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from backend.deps import get_active_db_path  # noqa: E402
from database.db import get_connection, get_thumbnail_cache_dir, to_long_path  # noqa: E402
import clip_engine  # noqa: E402
import grouper  # noqa: E402
import scanner  # noqa: E402
import scorer  # noqa: E402

router = APIRouter(prefix="/api/scans", tags=["scans"])


class LocalScanRequest(BaseModel):
    root_path: str = Field(..., min_length=1)
    max_hamming_distance: int = Field(default=8, ge=0, le=32)
    run_grouping: bool = True
    run_scoring: bool = True
    use_process_pool: bool = True
    use_deep_ai: bool = False


@router.post("/local")
def start_local_scan(payload: LocalScanRequest) -> dict[str, Any]:
    if not os.path.isdir(to_long_path(payload.root_path)):
        raise HTTPException(status_code=400, detail=f"Folder does not exist: {payload.root_path}")

    db_path = get_active_db_path()
    thumb_dir = get_thumbnail_cache_dir()
    scan_summary = scanner.scan_folder(
        root_path=payload.root_path,
        db_path=db_path,
        thumbnail_dir=thumb_dir,
        use_process_pool=payload.use_process_pool,
    )

    group_summary = None
    clip_summary = None
    score_summary = None
    if payload.run_grouping:
        group_summary = grouper.group_database_files(
            db_path=db_path,
            max_hamming_distance=payload.max_hamming_distance,
        )
    if payload.use_deep_ai:
        try:
            clip_summary = clip_engine.find_clip_duplicates_in_db(db_path=db_path)
        except RuntimeError as exc:
            clip_summary = {"skipped": True, "reason": str(exc)}
    if payload.run_scoring and payload.run_grouping:
        score_summary = scorer.score_database_groups(db_path=db_path, compute_sharpness=True)

    return {
        **scan_summary,
        "grouping": group_summary,
        "deep_ai": clip_summary,
        "scoring": score_summary,
    }


@router.get("/{job_id}/status")
def get_scan_status(job_id: str) -> dict[str, Any]:
    conn = get_connection(get_active_db_path())
    try:
        row = conn.execute("SELECT * FROM scan_jobs WHERE job_id = ?;", (job_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail=f"Scan job not found: {job_id}")
        return dict(row)
    finally:
        conn.close()
