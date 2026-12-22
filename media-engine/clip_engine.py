"""Optional OpenCLIP (ViT-B-32) visual similarity engine for heavily edited photos.

Follows AGENT_RULES.md:
- Strictly opt-in (``use_deep_ai=True``); default scans remain fast on CPU.
- Lazy-imports ``open_clip`` and ``torch`` so the core app has zero heavy ML dependency.
- Stores L2-normalized embeddings in a local NumPy cache under
  ``%LOCALAPPDATA%/RKS_Digital_Vault/clip_cache.npz``.
- Runs fast vectorized cosine similarity (``> 0.92``) only within candidate
  folder/time buckets (never global O(N^2)).
"""

from __future__ import annotations

import json
import os
import sys
import uuid
from collections import defaultdict
from pathlib import Path
from typing import Any, Callable, Sequence

import numpy as np
from PIL import Image

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from database.db import BATCH_SIZE, batch_insert, get_connection, get_vault_data_dir, init_db, to_long_path  # noqa: E402

DEFAULT_MODEL_NAME = "ViT-B-32"
DEFAULT_PRETRAINED = "laion2b_s34b_b79k"
DEFAULT_SIMILARITY_THRESHOLD = 0.92
CLIP_CACHE_FILENAME = "clip_cache.npz"


def get_clip_cache_path(cache_path: str | os.PathLike[str] | None = None) -> Path:
    if cache_path is not None:
        return Path(os.fspath(cache_path))
    return get_vault_data_dir() / CLIP_CACHE_FILENAME


def _normalize(vec: np.ndarray) -> np.ndarray:
    arr = np.asarray(vec, dtype=np.float32).reshape(-1)
    norm = float(np.linalg.norm(arr))
    if norm <= 1e-12:
        return arr
    return arr / norm


def _load_cache(cache_path: Path) -> dict[str, np.ndarray]:
    if not os.path.isfile(to_long_path(cache_path)):
        return {}
    try:
        data = np.load(to_long_path(cache_path), allow_pickle=False)
        return {k: np.asarray(data[k], dtype=np.float32) for k in data.files}
    except Exception:
        return {}


def _save_cache(cache_path: Path, embeddings: dict[str, np.ndarray]) -> None:
    os.makedirs(to_long_path(cache_path.parent), exist_ok=True)
    tmp_path = cache_path.with_name(f"{cache_path.name}.tmp.npz")
    with open(to_long_path(tmp_path), "wb") as f:
        np.savez_compressed(f, **embeddings)
    os.replace(to_long_path(tmp_path), to_long_path(cache_path))


def _load_openclip_encoder(
    model_name: str = DEFAULT_MODEL_NAME,
    pretrained: str = DEFAULT_PRETRAINED,
) -> Callable[[str], np.ndarray]:
    """Lazily load OpenCLIP ViT-B-32 encoder callable."""
    try:
        import open_clip
        import torch
    except ImportError as exc:
        raise RuntimeError(
            "OpenCLIP dependencies are not installed. "
            "Install optional packages: pip install open-clip-torch torch"
        ) from exc

    device = "cuda" if torch.cuda.is_available() else "cpu"
    model, _, preprocess = open_clip.create_model_and_transforms(model_name, pretrained=pretrained)
    model.eval()
    model.to(device)

    def _encode(file_path: str) -> np.ndarray:
        with Image.open(to_long_path(file_path)) as img:
            tensor = preprocess(img.convert("RGB")).unsqueeze(0).to(device)
        with torch.no_grad():
            feats = model.encode_image(tensor)
            feats = feats / feats.norm(dim=-1, keepdim=True)
        return feats.cpu().numpy().reshape(-1).astype(np.float32)

    return _encode


def _bucket_key(rec: dict[str, Any]) -> str:
    """Group candidate images by folder or EXIF year-month to avoid global O(N^2)."""
    exif_raw = rec.get("exif_json")
    if exif_raw:
        try:
            meta = json.loads(exif_raw) if isinstance(exif_raw, str) else exif_raw
            dt = meta.get("datetime_original")
            if isinstance(dt, str) and len(dt) >= 7:
                return f"date:{dt[:7]}"
        except Exception:
            pass
    fp = rec.get("file_path") or ""
    parent = str(Path(fp).parent).lower() if fp else "unknown"
    return f"folder:{parent}"


def find_similar_groups(
    records: Sequence[dict[str, Any]],
    encoder: Callable[[str], np.ndarray] | None = None,
    cache_path: str | os.PathLike[str] | None = None,
    threshold: float = DEFAULT_SIMILARITY_THRESHOLD,
) -> list[dict[str, Any]]:
    """Compute/load normalized OpenCLIP embeddings and group matches with cosine > ``threshold``."""
    eligible = [r for r in records if not r.get("is_corrupt") and r.get("file_path")]
    if len(eligible) < 2:
        return []

    resolved_cache = get_clip_cache_path(cache_path)
    cache = _load_cache(resolved_cache)
    cache_dirty = False

    active_encoder = encoder
    embeddings: dict[str, np.ndarray] = {}

    for rec in eligible:
        fid = rec["file_id"]
        sha = rec.get("sha256") or fid
        if sha in cache:
            embeddings[fid] = _normalize(cache[sha])
            continue
        if active_encoder is None:
            active_encoder = _load_openclip_encoder()
        vec = _normalize(active_encoder(rec["file_path"]))
        cache[sha] = vec
        embeddings[fid] = vec
        cache_dirty = True

    if cache_dirty:
        _save_cache(resolved_cache, cache)

    # Bucket by folder/date and run vectorized cosine similarity within each bucket
    buckets: dict[str, list[str]] = defaultdict(list)
    for rec in eligible:
        fid = rec["file_id"]
        if fid in embeddings:
            buckets[_bucket_key(rec)].append(fid)

    parent: dict[str, str] = {r["file_id"]: r["file_id"] for r in eligible}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    for fids in buckets.values():
        if len(fids) < 2:
            continue
        mat = np.vstack([embeddings[fid] for fid in fids])  # (M, D), L2-normalized
        sim_matrix = mat @ mat.T  # Cosine similarity in [-1, 1]
        rows, cols = np.where(np.triu(sim_matrix, k=1) > threshold)
        for r_idx, c_idx in zip(rows.tolist(), cols.tolist()):
            union(fids[r_idx], fids[c_idx])

    comps: dict[str, list[str]] = defaultdict(list)
    for rec in eligible:
        comps[find(rec["file_id"])].append(rec["file_id"])

    groups: list[dict[str, Any]] = []
    for member_ids in comps.values():
        if len(member_ids) < 2:
            continue
        member_ids.sort()
        seed = "|".join(member_ids)
        groups.append(
            {
                "group_id": str(uuid.uuid5(uuid.NAMESPACE_URL, f"clip:{seed}")),
                "match_type": "EDITED",
                "ai_best_file_id": member_ids[0],
                "members": [{"file_id": fid, "total_score": 0.0} for fid in member_ids],
            }
        )
    groups.sort(key=lambda g: g["group_id"])
    return groups


def find_clip_duplicates_in_db(
    db_path: str | os.PathLike[str] | None = None,
    encoder: Callable[[str], np.ndarray] | None = None,
    cache_path: str | os.PathLike[str] | None = None,
    threshold: float = DEFAULT_SIMILARITY_THRESHOLD,
    batch_size: int = BATCH_SIZE,
) -> dict[str, Any]:
    """Run opt-in OpenCLIP similarity scan on indexed image files and persist new groups."""
    resolved_db = init_db(db_path=db_path, create_thumbnail_dir=False)
    conn = get_connection(resolved_db)
    try:
        rows = conn.execute("SELECT * FROM files WHERE is_corrupt = 0;").fetchall()
        records = []
        for r in rows:
            d = dict(r)
            exif_raw = d.get("exif_json")
            if exif_raw and '"media_type": "VIDEO"' in exif_raw:
                continue
            records.append(d)

        groups = find_similar_groups(
            records=records,
            encoder=encoder,
            cache_path=cache_path,
            threshold=threshold,
        )

        group_rows = [
            (g["group_id"], "PENDING_REVIEW", g["match_type"], g["ai_best_file_id"], None)
            for g in groups
        ]
        item_rows = [
            (g["group_id"], m["file_id"], "UNDECIDED", m["total_score"], None)
            for g in groups
            for m in g["members"]
        ]
        if group_rows:
            batch_insert(
                conn,
                table="duplicate_groups",
                columns=("group_id", "status", "match_type", "ai_best_file_id", "reviewed_at"),
                rows=group_rows,
                batch_size=batch_size,
                or_replace=True,
            )
        if item_rows:
            batch_insert(
                conn,
                table="duplicate_group_items",
                columns=("group_id", "file_id", "user_decision", "total_score", "score_breakdown_json"),
                rows=item_rows,
                batch_size=batch_size,
                or_replace=True,
            )

        return {
            "files_checked": len(records),
            "clip_groups_created": len(groups),
            "threshold": threshold,
        }
    finally:
        conn.close()
