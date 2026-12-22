"""Resume-capable parallel media scanner for RKS Digital Vault v0.2.

Follows AGENT_RULES.md:
- ZERO permanent file deletion anywhere in this module.
- Windows 11 long-path safety using ``\\\\?\\`` prefix where needed.
- SQLite runs in WAL mode via ``database.db.get_connection``.
- Single-writer pattern: ``ProcessPoolExecutor`` workers only compute hashes,
  thumbnails, and EXIF metadata and return results; the main process commits
  to SQLite in 500-row batches.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import uuid
import warnings
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

import imagehash
import xxhash
from PIL import ExifTags, Image, ImageOps, UnidentifiedImageError

PROJECT_ROOT = Path(__file__).resolve().parent.parent
MEDIA_ENGINE_DIR = Path(__file__).resolve().parent
for _p in (str(PROJECT_ROOT), str(MEDIA_ENGINE_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from database.db import (  # noqa: E402
    BATCH_SIZE,
    batch_insert_files,
    get_connection,
    get_db_path,
    get_thumbnail_cache_dir,
    init_db,
    to_long_path,
)
import video_engine  # noqa: E402

RAW_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".cr2", ".cr3", ".nef", ".arw", ".dng",
        ".orf", ".rw2", ".raf", ".pef", ".srw",
    }
)
JPEG_EXTENSIONS: frozenset[str] = frozenset({".jpg", ".jpeg"})
RASTER_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".jpg", ".jpeg", ".png", ".webp", ".bmp",
        ".tif", ".tiff", ".gif", ".heic", ".heif",
    }
)
SUPPORTED_EXTENSIONS: frozenset[str] = (
    RASTER_EXTENSIONS | RAW_EXTENSIONS | video_engine.VIDEO_EXTENSIONS
)

HASH_CHUNK_SIZE = 1024 * 1024  # 1 MiB
THUMBNAIL_WIDTH = 400


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def uint64_to_int64(value: int) -> int:
    """Convert an unsigned 64-bit integer to signed 64-bit for SQLite INTEGER."""
    value &= (1 << 64) - 1
    return value - (1 << 64) if value >= (1 << 63) else value


def int64_to_uint64(value: int) -> int:
    """Convert a signed 64-bit SQLite INTEGER back to unsigned 64-bit."""
    return value & ((1 << 64) - 1)


def phash_to_int64(phash: imagehash.ImageHash) -> int:
    """Convert an ``imagehash.ImageHash`` (64-bit) into a signed 64-bit int."""
    return uint64_to_int64(int(str(phash), 16))


def compute_file_hashes(file_path: str) -> tuple[str, str]:
    """Stream a file once and return ``(xxhash64_hex, sha256_hex)``."""
    xxh = xxhash.xxh64()
    sha = hashlib.sha256()
    long_p = to_long_path(file_path)
    with open(long_p, "rb") as f:
        while True:
            chunk = f.read(HASH_CHUNK_SIZE)
            if not chunk:
                break
            xxh.update(chunk)
            sha.update(chunk)
    return xxh.hexdigest(), sha.hexdigest()


def _extract_exif_pillow(img: Image.Image) -> tuple[dict[str, Any], int]:
    """Extract camera, DateTimeOriginal, and GPS flag using Pillow."""
    metadata: dict[str, Any] = {}
    has_gps = 0
    try:
        exif = img.getexif()
        if not exif:
            return metadata, 0

        tag_map = {ExifTags.TAGS.get(k, str(k)): v for k, v in exif.items()}
        make = str(tag_map.get("Make", "")).strip()
        model = str(tag_map.get("Model", "")).strip()
        camera = f"{make} {model}".strip()
        if camera:
            metadata["camera"] = camera

        dt_orig = tag_map.get("DateTimeOriginal") or tag_map.get("DateTime")
        if dt_orig:
            metadata["datetime_original"] = str(dt_orig).strip()

        # Check IFD Exif Sub-IFD for DateTimeOriginal if not on root
        if "datetime_original" not in metadata:
            try:
                exif_ifd = exif.get_ifd(ExifTags.IFD.Exif)
                if exif_ifd:
                    sub_tags = {ExifTags.TAGS.get(k, str(k)): v for k, v in exif_ifd.items()}
                    sub_dt = sub_tags.get("DateTimeOriginal")
                    if sub_dt:
                        metadata["datetime_original"] = str(sub_dt).strip()
            except Exception:
                pass

        # GPS IFD check
        try:
            gps_ifd = exif.get_ifd(ExifTags.IFD.GPSInfo)
            if gps_ifd and len(gps_ifd) > 0:
                has_gps = 1
        except Exception:
            if tag_map.get("GPSInfo"):
                has_gps = 1
    except Exception:
        return metadata, 0

    return metadata, has_gps


def _extract_exif_exiftool(file_path: str) -> tuple[dict[str, Any], int]:
    """Optional fallback using ``exiftool`` CLI when available on PATH."""
    if not shutil.which("exiftool"):
        return {}, 0
    try:
        proc = subprocess.run(
            [
                "exiftool",
                "-j",
                "-Make",
                "-Model",
                "-DateTimeOriginal",
                "-GPSLatitude",
                "-GPSLongitude",
                to_long_path(file_path),
            ],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return {}, 0
        payload = json.loads(proc.stdout)
        if not payload:
            return {}, 0
        item = payload[0]
        meta: dict[str, Any] = {}
        camera = f"{item.get('Make', '')} {item.get('Model', '')}".strip()
        if camera:
            meta["camera"] = camera
        if item.get("DateTimeOriginal"):
            meta["datetime_original"] = str(item["DateTimeOriginal"]).strip()
        has_gps = 1 if (item.get("GPSLatitude") is not None and item.get("GPSLongitude") is not None) else 0
        return meta, has_gps
    except Exception:
        return {}, 0


def _generate_webp_thumbnail(
    img: Image.Image,
    sha256_hex: str,
    thumbnail_dir: str,
    width: int = THUMBNAIL_WIDTH,
) -> str | None:
    """Save a WebP thumbnail (max ``width`` px wide) into ``thumbnail_dir``."""
    os.makedirs(to_long_path(thumbnail_dir), exist_ok=True)
    thumb_path = os.path.join(thumbnail_dir, f"{sha256_hex[:16]}.webp")

    if os.path.exists(to_long_path(thumb_path)):
        return thumb_path

    oriented = ImageOps.exif_transpose(img)
    if oriented.mode not in ("RGB", "RGBA"):
        oriented = oriented.convert("RGB")

    orig_w, orig_h = oriented.size
    if orig_w > width and orig_w > 0:
        new_h = max(1, int(round(orig_h * (width / orig_w))))
        resized = oriented.resize((width, new_h), Image.Resampling.LANCZOS)
    else:
        resized = oriented

    resized.save(to_long_path(thumb_path), format="WEBP", quality=80, method=4)
    return thumb_path


def process_single_file(
    file_path: str,
    thumbnail_dir: str,
    thumbnail_width: int = THUMBNAIL_WIDTH,
) -> dict[str, Any]:
    """Worker-safe function: hash, extract EXIF/pHash/dHash, and create thumbnail.

    Dispatches video files to ``video_engine.process_single_video``.
    """
    if video_engine.is_video_path(file_path):
        return video_engine.process_single_video(
            file_path=file_path,
            thumbnail_dir=thumbnail_dir,
            thumbnail_width=thumbnail_width,
        )

    norm_path = os.path.normpath(file_path)
    ext = os.path.splitext(norm_path)[1].lower()
    is_raw = 1 if ext in RAW_EXTENSIONS else 0
    long_p = to_long_path(norm_path)

    stat_info = os.stat(long_p)
    file_size = stat_info.st_size
    mtime_ns = stat_info.st_mtime_ns

    xxh_hex, sha_hex = compute_file_hashes(norm_path)

    record: dict[str, Any] = {
        "file_id": str(uuid.uuid5(uuid.NAMESPACE_URL, f"local:{norm_path}:{sha_hex}")),
        "source_type": "LOCAL",
        "file_path": norm_path,
        "cloud_file_id": None,
        "file_size": file_size,
        "mtime_ns": mtime_ns,
        "xxhash": xxh_hex,
        "sha256": sha_hex,
        "phash_int": None,
        "width": None,
        "height": None,
        "format": ext.lstrip(".").upper() or None,
        "is_raw": is_raw,
        "is_corrupt": 0,
        "exif_json": None,
        "has_gps": 0,
        "thumbnail_path": None,
        "viewed_at": None,
    }

    exif_meta: dict[str, Any] = {}
    has_gps = 0

    if file_size == 0:
        record["is_corrupt"] = 1
        exif_meta["error"] = "empty_file"
        record["exif_json"] = json.dumps(exif_meta)
        return record

    try:
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", message="Corrupt EXIF data", category=UserWarning)
            with Image.open(long_p) as img:
                img.load()
                width, height = img.size
                record["width"] = width
                record["height"] = height
                record["format"] = (img.format or ext.lstrip(".")).upper()

                phash_obj = imagehash.phash(img)
                dhash_obj = imagehash.dhash(img)
                record["phash_int"] = phash_to_int64(phash_obj)
                exif_meta["dhash"] = str(dhash_obj)

                pil_meta, has_gps = _extract_exif_pillow(img)
                exif_meta.update(pil_meta)

                record["thumbnail_path"] = _generate_webp_thumbnail(
                    img=img,
                    sha256_hex=sha_hex,
                    thumbnail_dir=thumbnail_dir,
                    width=thumbnail_width,
                )
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as exc:
        if is_raw:
            # Pillow may not natively decode proprietary RAW formats.
            et_meta, et_gps = _extract_exif_exiftool(norm_path)
            exif_meta.update(et_meta)
            has_gps = max(has_gps, et_gps)
            exif_meta["decode_note"] = f"raw_not_decoded_by_pillow:{type(exc).__name__}"
        else:
            record["is_corrupt"] = 1
            exif_meta["error"] = f"{type(exc).__name__}:{exc}"

    if is_raw and not exif_meta.get("camera"):
        et_meta, et_gps = _extract_exif_exiftool(norm_path)
        exif_meta.update(et_meta)
        has_gps = max(has_gps, et_gps)

    record["has_gps"] = has_gps
    record["exif_json"] = json.dumps(exif_meta) if exif_meta else None
    return record


def _worker_star(args: tuple[str, str, int]) -> dict[str, Any]:
    return process_single_file(*args)


def discover_media_files(root_path: str | os.PathLike[str]) -> list[str]:
    """Recursively discover supported image/RAW files using long-path safety."""
    root_str = os.path.normpath(os.fspath(root_path))
    found: list[str] = []
    for dirpath, _dirnames, filenames in os.walk(to_long_path(root_str)):
        # Strip \\?\ prefix for canonical stored path while keeping safe traversal
        clean_dir = dirpath
        if clean_dir.startswith("\\\\?\\UNC\\"):
            clean_dir = "\\\\" + clean_dir[8:]
        elif clean_dir.startswith("\\\\?\\"):
            clean_dir = clean_dir[4:]
        for name in filenames:
            ext = os.path.splitext(name)[1].lower()
            if ext in SUPPORTED_EXTENSIONS:
                found.append(os.path.normpath(os.path.join(clean_dir, name)))
    found.sort()
    return found


def detect_raw_jpeg_pairs(file_records: list[dict[str, Any]]) -> dict[str, list[str]]:
    """Detect RAW+JPEG pairs in the same directory sharing a stem.

    Mutates each paired record's ``exif_json`` to include:
    ``"pair_status": "PAIRED_FORMAT"`` and ``"paired_with": [...]``.
    Returns a mapping ``{pair_key: [file_paths...]}``.
    """
    buckets: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for rec in file_records:
        fp = rec.get("file_path")
        if not fp:
            continue
        p = Path(fp)
        key = (str(p.parent).lower(), p.stem.lower())
        buckets[key].append(rec)

    pairs: dict[str, list[str]] = {}
    for (parent_lower, stem_lower), group in buckets.items():
        if len(group) < 2:
            continue
        has_raw = any(Path(r["file_path"]).suffix.lower() in RAW_EXTENSIONS for r in group)
        has_jpeg = any(Path(r["file_path"]).suffix.lower() in JPEG_EXTENSIONS for r in group)
        if has_raw and has_jpeg:
            paths = [r["file_path"] for r in group]
            pair_key = f"{parent_lower}\\{stem_lower}"
            pairs[pair_key] = paths
            for r in group:
                meta = json.loads(r["exif_json"]) if r.get("exif_json") else {}
                meta["pair_status"] = "PAIRED_FORMAT"
                meta["paired_with"] = [p for p in paths if p != r["file_path"]]
                r["exif_json"] = json.dumps(meta)
    return pairs


def _load_existing_signatures(conn: Any) -> dict[str, tuple[int, int | None]]:
    """Load ``{file_path: (file_size, mtime_ns)}`` for resume skipping."""
    rows = conn.execute(
        "SELECT file_path, file_size, mtime_ns FROM files WHERE source_type = 'LOCAL' AND file_path IS NOT NULL;"
    ).fetchall()
    return {row["file_path"]: (row["file_size"], row["mtime_ns"]) for row in rows}


def scan_folder(
    root_path: str | os.PathLike[str],
    db_path: str | os.PathLike[str] | None = None,
    thumbnail_dir: str | os.PathLike[str] | None = None,
    max_workers: int | None = None,
    batch_size: int = BATCH_SIZE,
    thumbnail_width: int = THUMBNAIL_WIDTH,
    use_process_pool: bool = True,
) -> dict[str, Any]:
    """Scan a folder tree, skip unchanged files, and commit results in batches.

    Returns a summary dict with ``job_id``, ``total_files``, ``processed_files``,
    ``skipped_files``, ``corrupt_files``, and ``paired_groups``.
    """
    resolved_db = init_db(db_path=db_path, create_thumbnail_dir=thumbnail_dir is None)
    resolved_thumbs = str(
        Path(thumbnail_dir) if thumbnail_dir is not None else get_thumbnail_cache_dir()
    )
    os.makedirs(to_long_path(resolved_thumbs), exist_ok=True)

    root_str = os.path.normpath(os.fspath(root_path))
    all_paths = discover_media_files(root_str)
    job_id = str(uuid.uuid4())
    started_at = _utc_now_iso()

    conn = get_connection(resolved_db)
    try:
        conn.execute(
            """
            INSERT INTO scan_jobs (
                job_id, source_type, root_path, status, total_files, processed_files, started_at
            ) VALUES (?, 'LOCAL', ?, 'RUNNING', ?, 0, ?);
            """,
            (job_id, root_str, len(all_paths), started_at),
        )
        conn.commit()

        existing = _load_existing_signatures(conn)
        to_process: list[str] = []
        skipped_count = 0

        for path_str in all_paths:
            try:
                st = os.stat(to_long_path(path_str))
                sig = (st.st_size, st.st_mtime_ns)
            except OSError:
                continue

            if existing.get(path_str) == sig:
                skipped_count += 1
            else:
                to_process.append(path_str)

        tasks = [(p, resolved_thumbs, thumbnail_width) for p in to_process]
        results: list[dict[str, Any]] = []

        if tasks:
            if use_process_pool and len(tasks) > 1:
                workers = max_workers or max(1, min(os.cpu_count() or 2, 8))
                with ProcessPoolExecutor(max_workers=workers) as executor:
                    for rec in executor.map(_worker_star, tasks):
                        results.append(rec)
            else:
                for task in tasks:
                    results.append(_worker_star(task))

        # Tag RAW+JPEG pairs before committing so metadata is stored together
        paired_groups = detect_raw_jpeg_pairs(results)

        corrupt_count = sum(1 for r in results if r.get("is_corrupt"))
        processed_count = 0
        if results:
            processed_count = batch_insert_files(
                conn=conn,
                file_rows=results,
                batch_size=batch_size,
                or_replace=True,
            )

        completed_at = _utc_now_iso()
        conn.execute(
            """
            UPDATE scan_jobs
               SET status = 'COMPLETED',
                   processed_files = ?,
                   completed_at = ?
             WHERE job_id = ?;
            """,
            (processed_count, completed_at, job_id),
        )
        conn.commit()

        return {
            "job_id": job_id,
            "root_path": root_str,
            "total_files": len(all_paths),
            "processed_files": processed_count,
            "skipped_files": skipped_count,
            "corrupt_files": corrupt_count,
            "paired_groups": paired_groups,
        }
    except Exception:
        conn.execute(
            "UPDATE scan_jobs SET status = 'FAILED', completed_at = ? WHERE job_id = ?;",
            (_utc_now_iso(), job_id),
        )
        conn.commit()
        raise
    finally:
        conn.close()
