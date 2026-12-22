"""Transparent 100-point Best Candidate Scoring Engine for RKS Digital Vault v0.2.

Weights (total = 100 points):
- Resolution (normalized megapixels within group): 35 points
- Sharpness (OpenCV Laplacian variance): 30 points
- Metadata completeness (DateTimeOriginal, Camera Make/Model, intact EXIF): 20 points
- Encoding / compression quality (bytes-per-pixel ratio & format fidelity): 15 points

Strict Safeguards:
- Does NOT automatically rank RAW higher than JPEG in all cases.
- Does NOT give any score bonus for GPS metadata (``has_gps`` is exposed only
  as a separate privacy indicator in ``score_breakdown_json``).
- Corrupt files receive a score of ``0.0`` and can NEVER be recommended as
  ``ai_best_file_id``.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Sequence

import cv2
import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from database.db import BATCH_SIZE, batch_insert, get_connection, init_db, to_long_path  # noqa: E402

WEIGHT_RESOLUTION = 35.0
WEIGHT_SHARPNESS = 30.0
WEIGHT_METADATA = 20.0
WEIGHT_ENCODING = 15.0

LOSSLESS_FORMATS: frozenset[str] = frozenset({"PNG", "TIFF", "TIF", "BMP", "WEBP"})
RAW_FORMATS: frozenset[str] = frozenset(
    {"CR2", "CR3", "NEF", "ARW", "DNG", "ORF", "RW2", "RAF", "PEF", "SRW", "RAW"}
)


def _parse_exif(exif_raw: Any) -> dict[str, Any]:
    if not exif_raw:
        return {}
    if isinstance(exif_raw, dict):
        return exif_raw
    try:
        parsed = json.loads(exif_raw)
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


def compute_sharpness_laplacian(file_path: str | None) -> float | None:
    """Compute OpenCV Laplacian variance (focus/sharpness metric) for an image.

    Uses ``numpy.fromfile`` + ``cv2.imdecode`` so Windows Unicode and long
    (``\\\\?\\``) paths are handled reliably.
    Returns ``None`` if the file cannot be decoded.
    """
    if not file_path:
        return None
    try:
        long_p = to_long_path(file_path)
        raw_bytes = np.fromfile(long_p, dtype=np.uint8)
        if raw_bytes.size == 0:
            return None
        gray = cv2.imdecode(raw_bytes, cv2.IMREAD_GRAYSCALE)
        if gray is None or gray.size == 0:
            return None
        # Normalize very large images to keep comparison consistent & fast
        h, w = gray.shape[:2]
        max_dim = max(h, w)
        if max_dim > 1600:
            scale = 1600.0 / max_dim
            gray = cv2.resize(
                gray,
                (max(1, int(round(w * scale))), max(1, int(round(h * scale)))),
                interpolation=cv2.INTER_AREA,
            )
        variance = float(cv2.Laplacian(gray, cv2.CV_64F).var())
        return max(0.0, variance)
    except Exception:
        return None


def _megapixels(rec: dict[str, Any]) -> float:
    w = rec.get("width") or 0
    h = rec.get("height") or 0
    if w <= 0 or h <= 0:
        return 0.0
    return (w * h) / 1_000_000.0


def _bytes_per_pixel(rec: dict[str, Any]) -> float:
    w = rec.get("width") or 0
    h = rec.get("height") or 0
    size = rec.get("file_size") or 0
    if w <= 0 or h <= 0 or size <= 0:
        return 0.0
    return size / float(w * h)


def _metadata_score_and_notes(rec: dict[str, Any]) -> tuple[float, list[str]]:
    """Score metadata completeness up to 20 points (NO GPS bonus)."""
    meta = _parse_exif(rec.get("exif_json"))
    score = 0.0
    notes: list[str] = []

    if meta.get("datetime_original"):
        score += 8.0
        notes.append("Has DateTimeOriginal (+8)")
    else:
        notes.append("Missing DateTimeOriginal (+0)")

    if meta.get("camera"):
        score += 7.0
        notes.append(f"Has camera metadata: {meta['camera']} (+7)")
    else:
        notes.append("Missing camera Make/Model (+0)")

    # Intact EXIF presence (excluding internal helper keys like dhash/error/pair_status)
    intact_keys = [
        k for k in meta
        if k not in {"error", "decode_note", "pair_status", "paired_with", "dhash"}
        and meta.get(k) not in (None, "")
    ]
    if intact_keys and not meta.get("error"):
        score += 5.0
        notes.append("Intact EXIF metadata (+5)")
    else:
        notes.append("EXIF stripped or empty (+0)")

    return min(WEIGHT_METADATA, score), notes


def _encoding_factor(rec: dict[str, Any]) -> tuple[float, str]:
    """Return a format fidelity multiplier (no blanket RAW superiority)."""
    fmt = str(rec.get("format") or "").upper()
    if fmt in LOSSLESS_FORMATS:
        return 1.0, f"lossless format ({fmt})"
    if fmt in {"JPG", "JPEG"}:
        return 0.95, "JPEG encoding"
    if fmt in RAW_FORMATS or rec.get("is_raw"):
        # Explicitly NOT guaranteed to beat a clean lossless/original JPEG
        return 0.95, f"RAW format ({fmt or 'RAW'})"
    return 0.85, f"other format ({fmt or 'unknown'})"


def score_group_members(
    members: Sequence[dict[str, Any]],
    compute_sharpness: bool = True,
) -> list[dict[str, Any]]:
    """Score every member of a duplicate group on a transparent 0-100 scale.

    Each input dict can optionally include a precomputed ``sharpness_score``
    (Laplacian variance). If omitted and ``compute_sharpness=True``, it is
    computed from ``file_path`` via OpenCV.

    Returns a list of dicts matching the input order, each containing:
    - ``file_id``
    - ``total_score`` (0.0 - 100.0; always 0.0 for corrupt files)
    - ``score_breakdown`` (dict)
    - ``score_breakdown_json`` (JSON string)
    - ``has_gps`` (bool privacy indicator; never adds to score)
    """
    if not members:
        return []

    non_corrupt = [m for m in members if not m.get("is_corrupt")]

    # Compute metrics for non-corrupt candidates
    mp_map: dict[str, float] = {}
    sharp_map: dict[str, float] = {}
    bpp_map: dict[str, float] = {}

    for m in non_corrupt:
        fid = m["file_id"]
        mp_map[fid] = _megapixels(m)

        if m.get("sharpness_score") is not None:
            sharp_map[fid] = max(0.0, float(m["sharpness_score"]))
        elif compute_sharpness:
            val = compute_sharpness_laplacian(m.get("file_path"))
            sharp_map[fid] = val if val is not None else 0.0
        else:
            sharp_map[fid] = 0.0

        bpp_map[fid] = _bytes_per_pixel(m)

    max_mp = max(mp_map.values(), default=0.0)
    max_sharp = max(sharp_map.values(), default=0.0)
    max_bpp = max(bpp_map.values(), default=0.0)

    results: list[dict[str, Any]] = []
    for m in members:
        fid = m["file_id"]
        has_gps = bool(m.get("has_gps"))

        if m.get("is_corrupt"):
            breakdown = {
                "is_corrupt": True,
                "resolution": {"score": 0.0, "max": WEIGHT_RESOLUTION, "megapixels": 0.0},
                "sharpness": {"score": 0.0, "max": WEIGHT_SHARPNESS, "laplacian_var": 0.0},
                "metadata": {"score": 0.0, "max": WEIGHT_METADATA, "notes": ["Corrupt file"]},
                "encoding": {"score": 0.0, "max": WEIGHT_ENCODING, "bytes_per_pixel": 0.0, "note": "Corrupt file"},
                "privacy": {"has_gps": has_gps, "gps_score_bonus": 0.0},
                "summary": "Score set to 0 because file is corrupt; excluded from Best Candidate recommendation.",
            }
            results.append(
                {
                    "file_id": fid,
                    "total_score": 0.0,
                    "score_breakdown": breakdown,
                    "score_breakdown_json": json.dumps(breakdown),
                    "has_gps": has_gps,
                }
            )
            continue

        # 1. Resolution (35 pts)
        mp = mp_map[fid]
        res_score = (mp / max_mp) * WEIGHT_RESOLUTION if max_mp > 0 else 0.0

        # 2. Sharpness (30 pts)
        lap_var = sharp_map[fid]
        sharp_score = (lap_var / max_sharp) * WEIGHT_SHARPNESS if max_sharp > 0 else 0.0

        # 3. Metadata completeness (20 pts, NO GPS bonus)
        meta_score, meta_notes = _metadata_score_and_notes(m)

        # 4. Encoding / compression quality (15 pts)
        bpp = bpp_map[fid]
        enc_factor, enc_note = _encoding_factor(m)
        bpp_ratio = (bpp / max_bpp) if max_bpp > 0 else 0.0
        enc_score = bpp_ratio * enc_factor * WEIGHT_ENCODING

        total = round(
            min(100.0, max(0.0, res_score + sharp_score + meta_score + enc_score)),
            2,
        )

        reasons: list[str] = []
        if max_mp > 0 and mp == max_mp:
            reasons.append(f"highest resolution ({mp:.2f} MP)")
        if max_sharp > 0 and lap_var == max_sharp:
            reasons.append(f"sharpest image (Laplacian {lap_var:.1f})")
        if meta_score >= 15.0:
            reasons.append("complete EXIF metadata")
        elif meta_score == 0.0:
            reasons.append("stripped/missing EXIF")
        if bpp_ratio >= 0.95 and max_bpp > 0:
            reasons.append(f"strong encoding quality ({bpp:.2f} B/px)")

        breakdown = {
            "is_corrupt": False,
            "resolution": {
                "score": round(res_score, 2),
                "max": WEIGHT_RESOLUTION,
                "megapixels": round(mp, 3),
                "dimensions": f"{m.get('width') or 0}x{m.get('height') or 0}",
            },
            "sharpness": {
                "score": round(sharp_score, 2),
                "max": WEIGHT_SHARPNESS,
                "laplacian_var": round(lap_var, 2),
            },
            "metadata": {
                "score": round(meta_score, 2),
                "max": WEIGHT_METADATA,
                "notes": meta_notes,
            },
            "encoding": {
                "score": round(enc_score, 2),
                "max": WEIGHT_ENCODING,
                "bytes_per_pixel": round(bpp, 4),
                "note": enc_note,
            },
            "privacy": {
                "has_gps": has_gps,
                "gps_score_bonus": 0.0,
            },
            "summary": "; ".join(reasons).capitalize() if reasons else "Scored using normalized group metrics.",
        }

        results.append(
            {
                "file_id": fid,
                "total_score": total,
                "score_breakdown": breakdown,
                "score_breakdown_json": json.dumps(breakdown),
                "has_gps": has_gps,
            }
        )

    return results


def recommend_best_candidate(
    members: Sequence[dict[str, Any]],
    scored_results: Sequence[dict[str, Any]],
) -> str | None:
    """Return ``file_id`` of the highest-scoring non-corrupt candidate, or ``None``."""
    corrupt_ids = {m["file_id"] for m in members if m.get("is_corrupt")}
    eligible = [s for s in scored_results if s["file_id"] not in corrupt_ids]
    if not eligible:
        return None
    best = max(eligible, key=lambda s: (s["total_score"], s["file_id"]))
    return best["file_id"]


VIDEO_WEIGHT_RESOLUTION = 35.0
VIDEO_WEIGHT_QUALITY = 35.0
VIDEO_WEIGHT_METADATA = 20.0
VIDEO_WEIGHT_INTEGRITY = 10.0

_CODEC_EFFICIENCY: dict[str, float] = {
    "av1": 1.0,
    "hevc": 0.98,
    "h265": 0.98,
    "vp9": 0.95,
    "h264": 0.90,
    "avc": 0.90,
    "vp8": 0.82,
    "mpeg4": 0.78,
}


def _is_video_member(rec: dict[str, Any]) -> bool:
    meta = _parse_exif(rec.get("exif_json"))
    if meta.get("media_type") == "VIDEO":
        return True
    fp = str(rec.get("file_path") or "").lower()
    return fp.endswith((".mp4", ".mov", ".mkv", ".avi", ".m4v", ".webm", ".wmv", ".mts", ".m2ts", ".3gp"))


def score_video_group_members(members: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Score video group members on a transparent 100-point scale:

    - Resolution (35 pts)
    - Bitrate / Codec Quality (35 pts)
    - Metadata Completeness (20 pts)
    - Audio / Stream Integrity (10 pts)
    """
    if not members:
        return []

    non_corrupt = [m for m in members if not m.get("is_corrupt")]
    px_map = {m["file_id"]: (m.get("width") or 0) * (m.get("height") or 0) for m in non_corrupt}
    meta_map = {m["file_id"]: _parse_exif(m.get("exif_json")) for m in members}
    br_map = {m["file_id"]: float(meta_map[m["file_id"]].get("bitrate") or 0.0) for m in non_corrupt}

    max_px = max(px_map.values(), default=0)
    max_br = max(br_map.values(), default=0.0)

    results: list[dict[str, Any]] = []
    for m in members:
        fid = m["file_id"]
        meta = meta_map[fid]
        if m.get("is_corrupt"):
            breakdown = {
                "is_corrupt": True,
                "media_type": "VIDEO",
                "resolution": {"score": 0.0, "max": VIDEO_WEIGHT_RESOLUTION},
                "bitrate_codec": {"score": 0.0, "max": VIDEO_WEIGHT_QUALITY},
                "metadata": {"score": 0.0, "max": VIDEO_WEIGHT_METADATA},
                "integrity": {"score": 0.0, "max": VIDEO_WEIGHT_INTEGRITY},
                "privacy": {"has_gps": bool(m.get("has_gps")), "gps_score_bonus": 0.0},
                "summary": "Score set to 0 because video stream is corrupt.",
            }
            results.append(
                {
                    "file_id": fid,
                    "total_score": 0.0,
                    "score_breakdown": breakdown,
                    "score_breakdown_json": json.dumps(breakdown),
                    "has_gps": bool(m.get("has_gps")),
                }
            )
            continue

        px = px_map[fid]
        res_score = (px / max_px) * VIDEO_WEIGHT_RESOLUTION if max_px > 0 else 0.0

        br = br_map[fid]
        codec = str(meta.get("codec") or "").lower()
        codec_mult = _CODEC_EFFICIENCY.get(codec, 0.85)
        br_ratio = (br / max_br) if max_br > 0 else 0.5
        qual_score = br_ratio * codec_mult * VIDEO_WEIGHT_QUALITY

        meta_score = 0.0
        notes: list[str] = []
        if meta.get("creation_time"):
            meta_score += 10.0
            notes.append("Has creation_time (+10)")
        if codec:
            meta_score += 5.0
            notes.append(f"Codec: {codec} (+5)")
        if meta.get("duration"):
            meta_score += 5.0
            notes.append(f"Duration: {meta['duration']}s (+5)")

        integrity_score = 6.0  # non-corrupt video stream
        if meta.get("has_audio"):
            integrity_score += 4.0

        total = round(min(100.0, max(0.0, res_score + qual_score + meta_score + integrity_score)), 2)
        breakdown = {
            "is_corrupt": False,
            "media_type": "VIDEO",
            "resolution": {
                "score": round(res_score, 2),
                "max": VIDEO_WEIGHT_RESOLUTION,
                "dimensions": f"{m.get('width') or 0}x{m.get('height') or 0}",
            },
            "bitrate_codec": {
                "score": round(qual_score, 2),
                "max": VIDEO_WEIGHT_QUALITY,
                "bitrate_bps": int(br),
                "codec": codec or "unknown",
            },
            "metadata": {
                "score": round(meta_score, 2),
                "max": VIDEO_WEIGHT_METADATA,
                "notes": notes,
            },
            "integrity": {
                "score": round(integrity_score, 2),
                "max": VIDEO_WEIGHT_INTEGRITY,
                "has_audio": bool(meta.get("has_audio")),
            },
            "privacy": {"has_gps": bool(m.get("has_gps")), "gps_score_bonus": 0.0},
            "summary": f"{m.get('width') or 0}x{m.get('height') or 0} {codec or 'video'}, {int(br / 1000)} kbps.",
        }
        results.append(
            {
                "file_id": fid,
                "total_score": total,
                "score_breakdown": breakdown,
                "score_breakdown_json": json.dumps(breakdown),
                "has_gps": bool(m.get("has_gps")),
            }
        )
    return results


def score_database_groups(
    db_path: str | Path | None = None,
    compute_sharpness: bool = True,
    batch_size: int = BATCH_SIZE,
) -> dict[str, Any]:
    """Score all duplicate groups in SQLite and persist scores and ``ai_best_file_id``."""
    resolved_db = init_db(db_path=db_path, create_thumbnail_dir=False)
    conn = get_connection(resolved_db)
    try:
        groups = conn.execute("SELECT group_id FROM duplicate_groups;").fetchall()
        item_updates: list[tuple[Any, ...]] = []
        group_updates: list[tuple[Any, ...]] = []

        for g in groups:
            gid = g["group_id"]
            rows = conn.execute(
                """
                SELECT f.*, i.user_decision
                  FROM duplicate_group_items i
                  JOIN files f ON i.file_id = f.file_id
                 WHERE i.group_id = ?;
                """,
                (gid,),
            ).fetchall()
            members = [dict(r) for r in rows]
            if members and all(_is_video_member(m) for m in members):
                scored = score_video_group_members(members)
            else:
                scored = score_group_members(members, compute_sharpness=compute_sharpness)
            best_id = recommend_best_candidate(members, scored)

            group_updates.append((best_id, gid))
            for s in scored:
                item_updates.append(
                    (s["total_score"], s["score_breakdown_json"], gid, s["file_id"])
                )

        if item_updates:
            for start in range(0, len(item_updates), batch_size):
                chunk = item_updates[start : start + batch_size]
                conn.executemany(
                    """
                    UPDATE duplicate_group_items
                       SET total_score = ?,
                           score_breakdown_json = ?
                     WHERE group_id = ? AND file_id = ?;
                    """,
                    chunk,
                )
                conn.commit()

        if group_updates:
            for start in range(0, len(group_updates), batch_size):
                chunk = group_updates[start : start + batch_size]
                conn.executemany(
                    "UPDATE duplicate_groups SET ai_best_file_id = ? WHERE group_id = ?;",
                    chunk,
                )
                conn.commit()

        return {
            "groups_scored": len(groups),
            "items_scored": len(item_updates),
        }
    finally:
        conn.close()
