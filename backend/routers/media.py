"""Media serving endpoints: WebP thumbnails and original preview streaming."""

from __future__ import annotations

import mimetypes
import os
import sys
from pathlib import Path

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response, StreamingResponse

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
def serve_original(file_id: str, request: Request) -> Response:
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
    media_type = mime or "application/octet-stream"
    file_size = os.path.getsize(orig_long)
    range_header = request.headers.get("range")

    if range_header and range_header.startswith("bytes="):
        try:
            byte_range = range_header.replace("bytes=", "", 1).split("-", 1)
            start = int(byte_range[0]) if byte_range[0] else 0
            end = int(byte_range[1]) if len(byte_range) > 1 and byte_range[1] else file_size - 1
        except ValueError as exc:
            raise HTTPException(status_code=416, detail="Invalid Range header") from exc

        if start >= file_size or end < start:
            raise HTTPException(
                status_code=416,
                detail="Requested Range Not Satisfiable",
                headers={"Content-Range": f"bytes */{file_size}"},
            )
        end = min(end, file_size - 1)
        length = end - start + 1

        def _iter_slice() -> Any:
            with open(orig_long, "rb") as f:
                f.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = f.read(min(64 * 1024, remaining))
                    if not chunk:
                        break
                    remaining -= len(chunk)
                    yield chunk

        return StreamingResponse(
            _iter_slice(),
            status_code=206,
            media_type=media_type,
            headers={
                "Content-Range": f"bytes {start}-{end}/{file_size}",
                "Accept-Ranges": "bytes",
                "Content-Length": str(length),
            },
        )

    def _iter_full() -> Any:
        with open(orig_long, "rb") as f:
            while True:
                chunk = f.read(64 * 1024)
                if not chunk:
                    break
                yield chunk

    return StreamingResponse(
        _iter_full(),
        status_code=200,
        media_type=media_type,
        headers={
            "Accept-Ranges": "bytes",
            "Content-Length": str(file_size),
        },
    )
