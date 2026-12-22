"""End-to-end smoke test using the 200-file synthetic pilot dataset.

Exercises the full lifecycle:
  generate (200 files) -> scan -> resume scan -> group -> score
  -> quarantine (with SHA-256 manifest) -> restore without overwrite.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
MEDIA_ENGINE_DIR = PROJECT_ROOT / "media-engine"
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
for p in (str(PROJECT_ROOT), str(MEDIA_ENGINE_DIR), str(SCRIPTS_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

import create_pilot_dataset  # noqa: E402
from database.db import get_connection  # noqa: E402
import grouper  # noqa: E402
from quarantine.manager import QuarantineManager, compute_sha256  # noqa: E402
import scanner  # noqa: E402
import scorer  # noqa: E402


def test_e2e_pilot_dataset_lifecycle(tmp_path: Path) -> None:
    pilot_dir = tmp_path / "pilot_dataset"
    db_path = tmp_path / "vault.db"
    thumb_dir = tmp_path / "thumbnails"
    q_root = tmp_path / ".rks_vault_quarantine"

    # 1. Generate 200-file synthetic pilot dataset
    gen_summary = create_pilot_dataset.generate_pilot_dataset(pilot_dir)
    assert gen_summary["total_files"] == 200
    assert gen_summary["corrupt_files"] == 1
    assert gen_summary["raw_jpg_pairs"] == 5

    # 2. Initial scan (single-process for fast deterministic CI smoke test)
    scan1 = scanner.scan_folder(
        root_path=pilot_dir,
        db_path=db_path,
        thumbnail_dir=thumb_dir,
        use_process_pool=False,
    )
    assert scan1["total_files"] == 200
    assert scan1["processed_files"] == 200
    assert scan1["skipped_files"] == 0
    assert scan1["corrupt_files"] == 1
    assert len(scan1["paired_groups"]) == 5

    # Ensure zero thumbnails leaked into user photo folder
    assert list(pilot_dir.rglob("*.webp")) == []

    # 3. Resume scan skips all 200 unchanged files
    scan2 = scanner.scan_folder(
        root_path=pilot_dir,
        db_path=db_path,
        thumbnail_dir=thumb_dir,
        use_process_pool=False,
    )
    assert scan2["processed_files"] == 0
    assert scan2["skipped_files"] == 200

    # 4. Group duplicates via BK-Tree + exact hashes
    grp = grouper.group_database_files(db_path=db_path, max_hamming_distance=8)
    assert grp["groups_created"] >= 15  # at least the 15 exact duplicate groups

    # 5. Score all duplicate groups
    scr = scorer.score_database_groups(db_path=db_path, compute_sharpness=True)
    assert scr["groups_scored"] == grp["groups_created"]
    assert scr["items_scored"] > 0

    # Pick one exact duplicate pair to quarantine and restore without overwrite
    conn = get_connection(db_path)
    try:
        corrupt_row = conn.execute(
            "SELECT is_corrupt FROM files WHERE file_path LIKE '%corrupt_test.jpg';"
        ).fetchone()
        assert corrupt_row["is_corrupt"] == 1

        pair_rows = conn.execute(
            """
            SELECT g.group_id, i.file_id, f.file_path, f.sha256
              FROM duplicate_groups g
              JOIN duplicate_group_items i ON g.group_id = i.group_id
              JOIN files f ON i.file_id = f.file_id
             WHERE g.match_type = 'EXACT'
             LIMIT 2;
            """
        ).fetchall()
        assert len(pair_rows) == 2
        victim = dict(pair_rows[1])
    finally:
        conn.close()

    victim_path = Path(victim["file_path"])
    victim_sha = victim["sha256"]
    assert victim_path.is_file()

    # 6. Quarantine victim file
    mgr = QuarantineManager(db_path=db_path, quarantine_root=q_root)
    q_res = mgr.quarantine_file(victim["file_id"], actor="e2e_pilot")
    assert q_res["moved_count"] == 1
    assert not victim_path.exists()
    manifest = json.loads(Path(q_res["manifest_path"]).read_text(encoding="utf-8"))
    assert manifest["items"][0]["sha256"] == victim_sha

    # 7. Restore without overwrite: occupy original path with dummy data
    victim_path.write_bytes(b"OCCUPYING_DUMMY_FILE")
    restored = mgr.restore_batch(q_res["batch_id"], actor="e2e_pilot")
    assert restored["restored_count"] == 1
    assert victim_path.read_bytes() == b"OCCUPYING_DUMMY_FILE"

    restored_path = Path(restored["restored"][0]["restored_path"])
    assert "_restored_" in restored_path.stem
    assert compute_sha256(restored_path) == victim_sha
