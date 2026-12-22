"""Video duplicate detection & keyframe engine using FFprobe/FFmpeg.

Follows AGENT_RULES.md:
- ZERO permanent file deletion anywhere in this module (keyframes are piped via stdout).
- Windows 11 long-path safety via ``to_long_path()``.
- Single-writer pattern: workers return dicts for main-process batch SQLite commits.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import uuid
from collections import defaultdict
from pathlib import Path
from typing import Any, Sequence

import imagehash
import xxhash
from PIL import Image

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from database.db import to_long_path  # noqa: E402

VIDEO_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".mp4", ".mov", ".mkv", ".avi", ".m4v",
        ".webm", ".wmv", ".mts", ".m2ts", ".3gp",
    }
)
HASH_CHUNK_SIZE = 1024 * 1024
THUMBNAIL_WIDTH = 400
KEYFRAME_FRACTIONS: tuple[float, float, float] = (0.10, 0.50, 0.85)
DEFAULT_DURATION_TOLERANCE_SEC = 2.0
DEFAULT_MAX_KEYFRAME_HAMMING = 10


def is_video_path(file_path: str | os.PathLike[str] | None) -> bool:
    if not file_path:
        return False
    return os.path.splitext(os.fspath(file_path))[1].lower() in VIDEO_EXTENSIONS


def is_video_record(rec: dict[str, Any]) -> bool:
    if is_video_path(rec.get("file_path")):
        return True
    exif_raw = rec.get("exif_json")
    if exif_raw:
        try:
            meta = json.loads(exif_raw) if isinstance(exif_raw, str) else exif_raw
            return meta.get("media_type") == "VIDEO"
        except Exception:
            return False
    return False


def _uint64_to_int64(value: int) -> int:
    value &= (1 << 64) - 1
    return value - (1 << 64) if value >= (1 << 63) else value


def _int64_to_uint64(value: int) -> int:
    return value & ((1 << 64) - 1)


def _hamming(a: int, b: int) -> int:
    return (_int64_to_uint64(a) ^ _int64_to_uint64(b)).bit_count()


def _compute_file_hashes(file_path: str) -> tuple[str, str]:
    xxh = xxhash.xxh64()
    sha = hashlib.sha256()
    with open(to_long_path(file_path), "rb") as f:
        while True:
            chunk = f.read(HASH_CHUNK_SIZE)
            if not chunk:
                break
            xxh.update(chunk)
            sha.update(chunk)
    return xxh.hexdigest(), sha.hexdigest()


def probe_video(file_path: str | os.PathLike[str]) -> dict[str, Any]:
    """Extract video stream metadata via FFprobe and detect corrupt streams."""
    if not shutil.which("ffprobe"):
        return {"is_corrupt": 0, "error": "ffprobe_not_found"}

    long_p = to_long_path(file_path)
    try:
        proc = subprocess.run(
            [
                "ffprobe",
                "-v", "error",
                "-print_format", "json",
                "-show_format",
                "-show_streams",
                long_p,
            ],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return {
                "is_corrupt": 1,
                "error": (proc.stderr or "ffprobe_failed").strip()[:240],
            }

        data = json.loads(proc.stdout)
        streams = data.get("streams") or []
        fmt = data.get("format") or {}

        video_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
        audio_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

        if video_stream is None:
            return {"is_corrupt": 1, "error": "no_video_stream"}

        duration_raw = fmt.get("duration") or video_stream.get("duration")
        duration = float(duration_raw) if duration_raw not in (None, "N/A") else 0.0

        bitrate_raw = fmt.get("bit_rate") or video_stream.get("bit_rate")
        bitrate = int(float(bitrate_raw)) if bitrate_raw not in (None, "N/A") else 0

        tags = {**(fmt.get("tags") or {}), **(video_stream.get("tags") or {})}
        creation_time = tags.get("creation_time") or tags.get("DATE")

        return {
            "is_corrupt": 0,
            "duration": round(duration, 3),
            "width": int(video_stream["width"]) if video_stream.get("width") else None,
            "height": int(video_stream["height"]) if video_stream.get("height") else None,
            "codec": str(video_stream.get("codec_name") or "").lower() or None,
            "bitrate": bitrate,
            "creation_time": str(creation_time).strip() if creation_time else None,
            "has_audio": audio_stream is not None,
            "audio_codec": str(audio_stream.get("codec_name") or "").lower() if audio_stream else None,
            "container": str(fmt.get("format_name") or "").lower() or None,
        }
    except Exception as exc:
        return {"is_corrupt": 1, "error": f"{type(exc).__name__}:{exc}"}


def _extract_frame_at(file_path: str, timestamp_sec: float) -> Image.Image | None:
    """Pipe a single video frame at ``timestamp_sec`` into Pillow via FFmpeg stdout."""
    if not shutil.which("ffmpeg"):
        return None
    long_p = to_long_path(file_path)
    try:
        proc = subprocess.run(
            [
                "ffmpeg",
                "-v", "error",
                "-ss", f"{max(0.0, timestamp_sec):.3f}",
                "-i", long_p,
                "-frames:v", "1",
                "-f", "image2pipe",
                "-vcodec", "png",
                "-",
            ],
            capture_output=True,
            timeout=30,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout:
            return None
        with Image.open(io.BytesIO(proc.stdout)) as img:
            img.load()
            return img.convert("RGB")
    except Exception:
        return None


def extract_keyframes_and_thumbnail(
    file_path: str,
    sha256_hex: str,
    thumbnail_dir: str,
    duration: float,
    thumbnail_width: int = THUMBNAIL_WIDTH,
) -> tuple[list[int | None], str | None]:
    """Extract 3 keyframes (10%, 50%, 85%), compute 64-bit pHashes, and save 50% WebP thumbnail."""
    os.makedirs(to_long_path(thumbnail_dir), exist_ok=True)
    phashes: list[int | None] = []
    thumb_path: str | None = None

    for idx, frac in enumerate(KEYFRAME_FRACTIONS):
        ts = max(0.0, duration * frac) if duration > 0 else 0.0
        frame = _extract_frame_at(file_path, ts)
        if frame is None:
            phashes.append(None)
            continue

        phash_obj = imagehash.phash(frame)
        phashes.append(_uint64_to_int64(int(str(phash_obj), 16)))

        # Middle frame (50%) becomes the WebP thumbnail
        if idx == 1:
            candidate = os.path.join(thumbnail_dir, f"{sha256_hex[:16]}.webp")
            if not os.path.exists(to_long_path(candidate)):
                ow, oh = frame.size
                if ow > thumbnail_width and ow > 0:
                    nh = max(1, int(round(oh * (thumbnail_width / ow))))
                    thumb_img = frame.resize((thumbnail_width, nh), Image.Resampling.LANCZOS)
                else:
                    thumb_img = frame
                thumb_img.save(to_long_path(candidate), format="WEBP", quality=80, method=4)
            thumb_path = candidate

    return phashes, thumb_path


def process_single_video(
    file_path: str,
    thumbnail_dir: str,
    thumbnail_width: int = THUMBNAIL_WIDTH,
) -> dict[str, Any]:
    """Worker-safe video indexer compatible with ``database.db.batch_insert_files``."""
    norm_path = os.path.normpath(file_path)
    ext = os.path.splitext(norm_path)[1].lower()
    long_p = to_long_path(norm_path)

    stat_info = os.stat(long_p)
    file_size = stat_info.st_size
    mtime_ns = stat_info.st_mtime_ns
    xxh_hex, sha_hex = _compute_file_hashes(norm_path)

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
        "format": ext.lstrip(".").upper() or "VIDEO",
        "is_raw": 0,
        "is_corrupt": 0,
        "exif_json": None,
        "has_gps": 0,
        "thumbnail_path": None,
        "viewed_at": None,
    }

    if file_size == 0:
        record["is_corrupt"] = 1
        record["exif_json"] = json.dumps({"media_type": "VIDEO", "error": "empty_file"})
        return record

    probe = probe_video(norm_path)
    meta: dict[str, Any] = {"media_type": "VIDEO", **probe}

    if probe.get("is_corrupt"):
        record["is_corrupt"] = 1
        record["exif_json"] = json.dumps(meta)
        return record

    record["width"] = probe.get("width")
    record["height"] = probe.get("height")

    phashes, thumb_path = extract_keyframes_and_thumbnail(
        file_path=norm_path,
        sha256_hex=sha_hex,
        thumbnail_dir=thumbnail_dir,
        duration=float(probe.get("duration") or 0.0),
        thumbnail_width=thumbnail_width,
    )
    meta["keyframe_phashes"] = phashes
    record["phash_int"] = phashes[1] if len(phashes) > 1 and phashes[1] is not None else next(
        (p for p in phashes if p is not None), None
    )
    record["thumbnail_path"] = thumb_path
    record["exif_json"] = json.dumps(meta)
    return record


def _parse_video_meta(rec: dict[str, Any]) -> dict[str, Any]:
    raw = rec.get("exif_json")
    if not raw:
        return {}
    if isinstance(raw, dict):
        return raw
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


def _keyframes_match(
    kf_a: Sequence[int | None],
    kf_b: Sequence[int | None],
    max_hamming: int = DEFAULT_MAX_KEYFRAME_HAMMING,
) -> bool:
    compared = 0
    for pa, pb in zip(kf_a, kf_b):
        if pa is None or pb is None:
            continue
        compared += 1
        if _hamming(pa, pb) > max_hamming:
            return False
    return compared >= 1


def _classify_video_group(members: Sequence[dict[str, Any]]) -> str:
    exact_keys = {
        (m.get("xxhash"), m.get("sha256"))
        for m in members
        if m.get("xxhash") and m.get("sha256")
    }
    if len(exact_keys) == 1 and all(m.get("xxhash") and m.get("sha256") for m in members):
        return "EXACT"

    resolutions = {
        (m.get("width"), m.get("height"))
        for m in members
        if m.get("width") is not None and m.get("height") is not None
    }
    if len(resolutions) > 1:
        return "DIFF_RES"

    sizes = {m.get("file_size") for m in members if m.get("file_size") is not None}
    if len(sizes) > 1:
        return "COMPRESSED"
    return "EDITED"


def group_video_records(
    records: Sequence[dict[str, Any]],
    duration_tolerance_sec: float = DEFAULT_DURATION_TOLERANCE_SEC,
    max_hamming: int = DEFAULT_MAX_KEYFRAME_HAMMING,
) -> list[dict[str, Any]]:
    """Group duplicate videos by exact hash or (duration ±2s AND keyframe pHash <= 10)."""
    valid = [r for r in records if not r.get("is_corrupt") and is_video_record(r)]
    if len(valid) < 2:
        return []

    by_id = {r["file_id"]: r for r in valid}
    meta_by_id = {r["file_id"]: _parse_video_meta(r) for r in valid}
    parent = {fid: fid for fid in by_id}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    # 1. Exact hash grouping
    exact_buckets: dict[tuple[str, str], list[str]] = defaultdict(list)
    for r in valid:
        if r.get("xxhash") and r.get("sha256"):
            exact_buckets[(r["xxhash"], r["sha256"])].append(r["file_id"])
    for ids in exact_buckets.values():
        for other in ids[1:]:
            union(ids[0], other)

    # 2. Duration-sorted sliding window comparison (avoids full O(N^2) on large libraries)
    sortable = sorted(
        valid,
        key=lambda r: float(meta_by_id[r["file_id"]].get("duration") or 0.0),
    )
    for i in range(len(sortable)):
        ri = sortable[i]
        mi = meta_by_id[ri["file_id"]]
        di = float(mi.get("duration") or 0.0)
        kfi = mi.get("keyframe_phashes") or []
        if not kfi:
            continue
        for j in range(i + 1, len(sortable)):
            rj = sortable[j]
            mj = meta_by_id[rj["file_id"]]
            dj = float(mj.get("duration") or 0.0)
            if dj - di > duration_tolerance_sec:
                break
            kfj = mj.get("keyframe_phashes") or []
            if kfj and _keyframes_match(kfi, kfj, max_hamming=max_hamming):
                union(ri["file_id"], rj["file_id"])

    comps: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for fid, rec in by_id.items():
        comps[find(fid)].append(rec)

    groups: list[dict[str, Any]] = []
    for members in comps.values():
        if len(members) < 2:
            continue
        members_sorted = sorted(members, key=lambda r: r["file_id"])
        match_type = _classify_video_group(members_sorted)
        seed = "|".join(m["file_id"] for m in members_sorted)
        groups.append(
            {
                "group_id": str(uuid.uuid5(uuid.NAMESPACE_URL, f"vgroup:{seed}")),
                "match_type": match_type,
                "ai_best_file_id": members_sorted[0]["file_id"],
                "members": [{"file_id": m["file_id"], "total_score": 0.0} for m in members_sorted],
            }
        )

    groups.sort(key=lambda g: g["group_id"])
    return groups
