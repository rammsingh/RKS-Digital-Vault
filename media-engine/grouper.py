"""Fast exact and perceptual duplicate grouper for RKS Digital Vault v0.2.

Uses:
- Exact hash grouping via ``(xxhash, sha256)``.
- A BK-Tree over 64-bit unsigned ``pHash`` values (Hamming distance <= 8) to
  avoid O(N^2) pairwise comparisons on large libraries.
- Classification into ``EXACT``, ``COMPRESSED``, ``EDITED``, or ``DIFF_RES``.
"""

from __future__ import annotations

import json
import sys
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

PROJECT_ROOT = Path(__file__).resolve().parent.parent
MEDIA_ENGINE_DIR = Path(__file__).resolve().parent
for _p in (str(PROJECT_ROOT), str(MEDIA_ENGINE_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from database.db import BATCH_SIZE, batch_insert, get_connection, init_db  # noqa: E402
import video_engine  # noqa: E402

DEFAULT_MAX_HAMMING = 8


def int64_to_uint64(value: int) -> int:
    """Convert a signed 64-bit SQLite INTEGER back to unsigned 64-bit."""
    return value & ((1 << 64) - 1)


def hamming_distance(a: int, b: int) -> int:
    """Return Hamming distance between two 64-bit unsigned integers."""
    return (a ^ b).bit_count()


@dataclass
class _BKNode:
    key: int
    values: list[str] = field(default_factory=list)
    children: dict[int, _BKNode] = field(default_factory=dict)


class BKTree:
    """Burkhard-Keller Tree for fast Hamming-distance similarity search."""

    def __init__(self) -> None:
        self._root: _BKNode | None = None

    def add(self, key: int, value: str) -> None:
        ukey = int64_to_uint64(key)
        if self._root is None:
            self._root = _BKNode(key=ukey, values=[value])
            return

        node = self._root
        while True:
            dist = hamming_distance(ukey, node.key)
            if dist == 0:
                node.values.append(value)
                return
            child = node.children.get(dist)
            if child is None:
                node.children[dist] = _BKNode(key=ukey, values=[value])
                return
            node = child

    def query(self, key: int, max_distance: int = DEFAULT_MAX_HAMMING) -> list[tuple[str, int]]:
        """Return ``[(value, distance), ...]`` for all entries within ``max_distance``."""
        if self._root is None:
            return []

        ukey = int64_to_uint64(key)
        matches: list[tuple[str, int]] = []
        stack: list[_BKNode] = [self._root]

        while stack:
            node = stack.pop()
            dist = hamming_distance(ukey, node.key)
            if dist <= max_distance:
                for val in node.values:
                    matches.append((val, dist))
            low = dist - max_distance
            high = dist + max_distance
            for edge_dist, child in node.children.items():
                if low <= edge_dist <= high:
                    stack.append(child)
        return matches


class _UnionFind:
    def __init__(self, items: Sequence[str]) -> None:
        self.parent = {x: x for x in items}
        self.rank = {x: 0 for x in items}

    def find(self, x: str) -> str:
        root = x
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[x] != root:
            parent = self.parent[x]
            self.parent[x] = root
            x = parent
        return root

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return
        if self.rank[ra] < self.rank[rb]:
            ra, rb = rb, ra
        self.parent[rb] = ra
        if self.rank[ra] == self.rank[rb]:
            self.rank[ra] += 1


def _parse_dhash(rec: dict[str, Any]) -> int | None:
    exif_raw = rec.get("exif_json")
    if not exif_raw:
        return None
    try:
        data = json.loads(exif_raw) if isinstance(exif_raw, str) else exif_raw
        dhash_hex = data.get("dhash")
        if dhash_hex:
            return int(dhash_hex, 16)
    except Exception:
        return None
    return None


def classify_group(members: Sequence[dict[str, Any]]) -> str:
    """Classify a duplicate group as ``EXACT``, ``COMPRESSED``, ``EDITED``, or ``DIFF_RES``."""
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

    formats = {str(m.get("format") or "").upper() for m in members if m.get("format")}
    if len(formats) > 1:
        return "EDITED"

    dhashes = [d for m in members if (d := _parse_dhash(m)) is not None]
    if len(dhashes) >= 2:
        max_dhash_dist = max(
            hamming_distance(dhashes[0], d) for d in dhashes[1:]
        )
        if max_dhash_dist > 2:
            return "EDITED"

    sizes = {m.get("file_size") for m in members if m.get("file_size") is not None}
    if len(sizes) > 1:
        return "COMPRESSED"

    return "EDITED"


def _compute_initial_score(rec: dict[str, Any]) -> float:
    """Compute a simple baseline quality score for selecting ``ai_best_file_id``."""
    w = rec.get("width") or 0
    h = rec.get("height") or 0
    resolution_score = (w * h) / 1_000_000.0
    size_score = (rec.get("file_size") or 0) / (1024.0 * 1024.0)
    raw_bonus = 50.0 if rec.get("is_raw") else 0.0
    gps_bonus = 5.0 if rec.get("has_gps") else 0.0
    corrupt_penalty = -1000.0 if rec.get("is_corrupt") else 0.0
    return round(raw_bonus + gps_bonus + resolution_score + size_score + corrupt_penalty, 4)


def group_records(
    records: Sequence[dict[str, Any]],
    max_hamming_distance: int = DEFAULT_MAX_HAMMING,
) -> list[dict[str, Any]]:
    """Group exact and perceptually similar records into duplicate groups.

    Corrupt files (``is_corrupt == 1``) are excluded from duplicate grouping.
    Returns a list of dicts: ``group_id``, ``match_type``, ``ai_best_file_id``,
    and ``members`` (each with ``file_id`` and ``total_score``).
    """
    valid = [r for r in records if not r.get("is_corrupt")]
    video_records = [r for r in valid if video_engine.is_video_record(r)]
    image_records = [r for r in valid if not video_engine.is_video_record(r)]

    video_groups = video_engine.group_video_records(video_records)
    valid = image_records
    if len(valid) < 2:
        return video_groups

    by_id: dict[str, dict[str, Any]] = {r["file_id"]: r for r in valid}
    uf = _UnionFind(list(by_id.keys()))

    # 1. Exact duplicate grouping via (xxhash, sha256)
    exact_buckets: dict[tuple[str, str], list[str]] = defaultdict(list)
    for r in valid:
        xxh = r.get("xxhash")
        sha = r.get("sha256")
        if xxh and sha:
            exact_buckets[(xxh, sha)].append(r["file_id"])

    representatives: list[str] = []
    seen_exact_keys: set[tuple[str, str]] = set()
    for r in valid:
        xxh = r.get("xxhash")
        sha = r.get("sha256")
        if xxh and sha:
            key = (xxh, sha)
            if key in seen_exact_keys:
                continue
            seen_exact_keys.add(key)
            ids = exact_buckets[key]
            head = ids[0]
            for other in ids[1:]:
                uf.union(head, other)
            representatives.append(head)
        else:
            representatives.append(r["file_id"])

    # 2. Perceptual similarity grouping using a BK-Tree on 64-bit pHash
    tree = BKTree()
    for fid in representatives:
        phash_val = by_id[fid].get("phash_int")
        if phash_val is None:
            continue
        matches = tree.query(phash_val, max_distance=max_hamming_distance)
        for match_fid, _dist in matches:
            uf.union(fid, match_fid)
        tree.add(phash_val, fid)

    # 3. Collect connected components with >= 2 members
    components: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for fid, rec in by_id.items():
        components[uf.find(fid)].append(rec)

    groups: list[dict[str, Any]] = []
    for members in components.values():
        if len(members) < 2:
            continue
        members_sorted = sorted(members, key=lambda r: r["file_id"])
        match_type = classify_group(members_sorted)
        scored = [
            {"file_id": m["file_id"], "total_score": _compute_initial_score(m)}
            for m in members_sorted
        ]
        best = max(scored, key=lambda s: s["total_score"])
        seed = "|".join(m["file_id"] for m in members_sorted)
        groups.append(
            {
                "group_id": str(uuid.uuid5(uuid.NAMESPACE_URL, f"group:{seed}")),
                "match_type": match_type,
                "ai_best_file_id": best["file_id"],
                "members": scored,
            }
        )

    groups.extend(video_groups)
    groups.sort(key=lambda g: g["group_id"])
    return groups


def group_database_files(
    db_path: str | Path | None = None,
    max_hamming_distance: int = DEFAULT_MAX_HAMMING,
    batch_size: int = BATCH_SIZE,
) -> dict[str, Any]:
    """Load indexed files from SQLite, compute duplicate groups, and persist them."""
    resolved_db = init_db(db_path=db_path, create_thumbnail_dir=False)
    conn = get_connection(resolved_db)
    try:
        rows = conn.execute("SELECT * FROM files WHERE is_corrupt = 0;").fetchall()
        records = [dict(row) for row in rows]
        groups = group_records(records, max_hamming_distance=max_hamming_distance)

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

        by_type: dict[str, int] = defaultdict(int)
        for g in groups:
            by_type[g["match_type"]] += 1

        return {
            "total_files_checked": len(records),
            "groups_created": len(groups),
            "by_match_type": dict(by_type),
        }
    finally:
        conn.close()
