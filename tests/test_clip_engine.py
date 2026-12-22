"""Lightweight unit tests for optional OpenCLIP similarity engine (clip_engine.py)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parent.parent
MEDIA_ENGINE_DIR = PROJECT_ROOT / "media-engine"
for p in (str(PROJECT_ROOT), str(MEDIA_ENGINE_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

import clip_engine  # noqa: E402
from database.db import get_connection, init_db  # noqa: E402


def test_clip_similarity_cache_and_threshold(tmp_path: Path) -> None:
    db_path = tmp_path / "vault.db"
    init_db(db_path, create_thumbnail_dir=False)
    cache_path = tmp_path / "clip_cache.npz"

    # Seed 3 images in the same folder bucket:
    # img_a and img_b have cosine similarity ~0.99 (> 0.92)
    # img_c is orthogonal (similarity ~0.0)
    conn = get_connection(db_path)
    try:
        rows = [
            ("a", "LOCAL", str(tmp_path / "a.jpg"), 100, "sha-a", json.dumps({"datetime_original": "2026:05:01 10:00:00"})),
            ("b", "LOCAL", str(tmp_path / "b.jpg"), 100, "sha-b", json.dumps({"datetime_original": "2026:05:02 10:00:00"})),
            ("c", "LOCAL", str(tmp_path / "c.jpg"), 100, "sha-c", json.dumps({"datetime_original": "2026:05:03 10:00:00"})),
        ]
        conn.executemany(
            "INSERT INTO files (file_id, source_type, file_path, file_size, sha256, exif_json) VALUES (?, ?, ?, ?, ?, ?);",
            rows,
        )
        conn.commit()
    finally:
        conn.close()

    call_count = 0

    def mock_encoder(path: str) -> np.ndarray:
        nonlocal call_count
        call_count += 1
        name = Path(path).name
        if name == "a.jpg":
            return np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32)
        if name == "b.jpg":
            return np.array([0.99, 0.14, 0.0, 0.0], dtype=np.float32)
        return np.array([0.0, 0.0, 1.0, 0.0], dtype=np.float32)

    res1 = clip_engine.find_clip_duplicates_in_db(
        db_path=db_path,
        encoder=mock_encoder,
        cache_path=cache_path,
        threshold=0.92,
    )
    assert res1["files_checked"] == 3
    assert res1["clip_groups_created"] == 1
    assert call_count == 3
    assert cache_path.is_file()

    # Second run must hit local embedding cache (0 encoder calls)
    res2 = clip_engine.find_clip_duplicates_in_db(
        db_path=db_path,
        encoder=mock_encoder,
        cache_path=cache_path,
        threshold=0.92,
    )
    assert res2["clip_groups_created"] == 1
    assert call_count == 3

    conn = get_connection(db_path)
    try:
        grouped_ids = {
            r["file_id"]
            for r in conn.execute("SELECT file_id FROM duplicate_group_items;").fetchall()
        }
        assert grouped_ids == {"a", "b"}
    finally:
        conn.close()
