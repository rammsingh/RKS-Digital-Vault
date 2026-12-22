"""Media serving endpoints: WebP thumbnails and original preview streaming."""

from __future__ import annotations

import mimetypes
import os
import sys
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.deps import get_active_db_path  # noqa: E402
from database.db import get_connection, to_long_path  # noqa: E402

router = APIRouter(prefix="/api/media", tags=["media"])


@router.get("/thumb/{file_id}")
def serve_thumbnail(file_id: str) -> Response:
    conn = get_connection(get_active_db_path())
    try:
        row = conn.execute(
            "SELECT thumbnail_path FROM files WHERE file_id = ?;",
            (file_id,),
        ).fetchone()
    finally:
        conn.close()

    if not row or not row["thumbnail_path"]:
        raise HTTPException(status_code=404, detail=f"Thumbnail not found for file_id={file_id}")

    thumb_long = to_long_path(row["thumbnail_path"])
    if not os.path.isfile(thumb_long):
        raise HTTPException(status_code=404, detail=f"Thumbnail file missing on disk for file_id={file_id}")

    with open(thumb_long, "rb") as f:
        data = f.read()
    return Response(content=data, media_type="image/webp")


@router.get("/original/{file_id}")
def serve_original(file_id: str) -> Response:
    conn = get_connection(get_active_db_path())
    try:
        row = conn.execute(
            "SELECT file_path FROM files WHERE file_id = ?;",
            (file_id,),
        ).fetchone()
    finally:
        conn.close()

    if not row or not row["file_path"]:
        raise HTTPException(status_code=404, detail=f"Original file not found for file_id={file_id}")

    orig_long = to_long_path(row["file_path"])
    if not os.path.isfile(orig_long):
        raise HTTPException(status_code=404, detail=f"Original file missing on disk for file_id={file_id}")

    mime, _ = mimetypes.guess_type(row["file_path"])
    with open(orig_long, "rb") as f:
        data = f.read()
    return Response(content=data, media_type=mime or "application/octet-stream")
