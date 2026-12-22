"""Unit tests for media-engine (scanner.py & grouper.py) using synthetic images."""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

PROJECT_ROOT = Path(__file__).resolve().parent.parent
MEDIA_ENGINE_DIR = PROJECT_ROOT / "media-engine"
for p in (str(PROJECT_ROOT), str(MEDIA_ENGINE_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from database.db import get_connection  # noqa: E402
import grouper  # noqa: E402
import scanner  # noqa: E402


def _make_rich_image(width: int = 800, height: int = 600) -> Image.Image:
    """Create a synthetic image with high-contrast structure for stable pHash."""
    img = Image.new("RGB", (width, height), (20, 40, 80))
    draw = ImageDraw.Draw(img)
    draw.rectangle([40, 40, width // 2 - 20, height // 2 - 20], fill=(240, 180, 30))
    draw.ellipse([width // 2, 60, width - 50, height // 2 + 40], fill=(30, 210, 140))
    draw.polygon(
        [(80, height - 60), (width // 2, height // 2), (width - 80, height - 80)],
        fill=(220, 60, 90),
    )
    draw.line([(0, 0), (width, height)], fill=(255, 255, 255), width=10)
    return img


def _make_unrelated_image(width: int = 800, height: int = 600) -> Image.Image:
    """Create a visually distinct image that should NOT match the main photo."""
    img = Image.new("RGB", (width, height), (245, 245, 240))
    draw = ImageDraw.Draw(img)
    for x in range(0, width, 40):
        color = (15, 15, 15) if (x // 40) % 2 == 0 else (245, 245, 240)
        draw.rectangle([x, 0, x + 40, height], fill=color)
    return img


def test_bktree_hamming_and_uint64_high_bit() -> None:
    tree = grouper.BKTree()
    high_a = grouper.int64_to_uint64(-1)  # 0xFFFFFFFFFFFFFFFF
    high_b = high_a ^ 0b10101  # Hamming distance 3
    far = 0x0000000000000000  # Hamming distance 64

    tree.add(-1, "a")
    tree.add(grouper.int64_to_uint64(high_b), "b")
    tree.add(far, "far")

    matches = tree.query(-1, max_distance=8)
    matched_ids = {m[0] for m in matches}
    assert matched_ids == {"a", "b"}


def test_scan_resume_thumbnails_corrupt_and_pairs(tmp_path: Path) -> None:
    photos = tmp_path / "photos"
    photos.mkdir()
    thumb_dir = tmp_path / "thumbs"
    db_path = tmp_path / "vault.db"

    orig_path = photos / "orig.jpg"
    copy_path = photos / "orig_copy.jpg"
    resized_path = photos / "orig_resized.jpg"
    blurry_path = photos / "orig_blurry.jpg"
    unrelated_path = photos / "unrelated.jpg"
    corrupt_path = photos / "corrupt.jpg"
    raw_pair_path = photos / "IMG_001.CR2"
    jpg_pair_path = photos / "IMG_001.JPG"

    base_img = _make_rich_image(800, 600)
    base_img.save(orig_path, format="JPEG", quality=95)
    shutil.copy2(orig_path, copy_path)
    base_img.resize((400, 300), Image.Resampling.LANCZOS).save(resized_path, format="JPEG", quality=90)
    base_img.filter(ImageFilter.GaussianBlur(radius=3)).save(blurry_path, format="JPEG", quality=90)
    _make_unrelated_image(800, 600).save(unrelated_path, format="JPEG", quality=90)
    corrupt_path.write_bytes(b"\xff\xd8\xffNOT_A_VALID_JPEG_DATA")

    # Synthetic RAW+JPEG pair (fake CR2 bytes + real JPG)
    raw_pair_path.write_bytes(b"II*\x00CR2_FAKE_HEADER_BYTES_FOR_PAIR_TEST")
    _make_unrelated_image(640, 480).save(jpg_pair_path, format="JPEG", quality=90)

    # First scan
    summary1 = scanner.scan_folder(
        root_path=photos,
        db_path=db_path,
        thumbnail_dir=thumb_dir,
        use_process_pool=False,
    )
    assert summary1["total_files"] == 8
    assert summary1["processed_files"] == 8
    assert summary1["skipped_files"] == 0
    assert summary1["corrupt_files"] == 1
    assert len(summary1["paired_groups"]) == 1

    # Verify DB contents
    conn = get_connection(db_path)
    try:
        rows = {
            Path(r["file_path"]).name: dict(r)
            for r in conn.execute("SELECT * FROM files;").fetchall()
        }
        assert rows["corrupt.jpg"]["is_corrupt"] == 1
        assert rows["orig.jpg"]["xxhash"] == rows["orig_copy.jpg"]["xxhash"]
        assert rows["orig.jpg"]["sha256"] == rows["orig_copy.jpg"]["sha256"]
        assert rows["orig.jpg"]["phash_int"] is not None

        # Thumbnails exist in thumb_dir (not in photos/) and width <= 400
        thumb_path = Path(rows["orig.jpg"]["thumbnail_path"])
        assert thumb_path.parent == thumb_dir
        assert thumb_path.suffix == ".webp"
        assert thumb_path.is_file()
        with Image.open(thumb_path) as timg:
            assert timg.width <= 400

        # No thumbnails created inside user photo folder
        assert list(photos.glob("*.webp")) == []

        # RAW+JPEG pair tagged as PAIRED_FORMAT
        raw_meta = json.loads(rows["IMG_001.CR2"]["exif_json"])
        jpg_meta = json.loads(rows["IMG_001.JPG"]["exif_json"])
        assert rows["IMG_001.CR2"]["is_raw"] == 1
        assert raw_meta["pair_status"] == "PAIRED_FORMAT"
        assert jpg_meta["pair_status"] == "PAIRED_FORMAT"
    finally:
        conn.close()

    # Second scan must skip unchanged files (resume capability)
    summary2 = scanner.scan_folder(
        root_path=photos,
        db_path=db_path,
        thumbnail_dir=thumb_dir,
        use_process_pool=False,
    )
    assert summary2["total_files"] == 8
    assert summary2["processed_files"] == 0
    assert summary2["skipped_files"] == 8


def test_grouper_exact_resized_blurry_and_unrelated(tmp_path: Path) -> None:
    photos = tmp_path / "photos"
    photos.mkdir()
    thumb_dir = tmp_path / "thumbs"
    db_path = tmp_path / "vault.db"

    base_img = _make_rich_image(800, 600)
    orig_path = photos / "orig.jpg"
    copy_path = photos / "orig_copy.jpg"
    resized_path = photos / "orig_resized.jpg"
    blurry_path = photos / "orig_blurry.jpg"
    unrelated_path = photos / "unrelated.jpg"
    corrupt_path = photos / "corrupt.jpg"

    base_img.save(orig_path, format="JPEG", quality=95)
    shutil.copy2(orig_path, copy_path)
    base_img.resize((400, 300), Image.Resampling.LANCZOS).save(resized_path, format="JPEG", quality=90)
    base_img.filter(ImageFilter.GaussianBlur(radius=2)).save(blurry_path, format="JPEG", quality=90)
    _make_unrelated_image(800, 600).save(unrelated_path, format="JPEG", quality=90)
    corrupt_path.write_bytes(b"corrupt")

    scanner.scan_folder(
        root_path=photos,
        db_path=db_path,
        thumbnail_dir=thumb_dir,
        use_process_pool=True,
        max_workers=2,
    )

    summary = grouper.group_database_files(db_path=db_path, max_hamming_distance=8)
    assert summary["groups_created"] >= 1

    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT g.group_id, g.match_type, g.ai_best_file_id, f.file_path
              FROM duplicate_groups g
              JOIN duplicate_group_items i ON g.group_id = i.group_id
              JOIN files f ON i.file_id = f.file_id;
            """
        ).fetchall()

        grouped_names = {Path(r["file_path"]).name for r in rows}
        assert "orig.jpg" in grouped_names
        assert "orig_copy.jpg" in grouped_names
        assert "orig_resized.jpg" in grouped_names
        assert "orig_blurry.jpg" in grouped_names
        assert "unrelated.jpg" not in grouped_names
        assert "corrupt.jpg" not in grouped_names

        # Verify classification helper directly for each category
        exact_only = [
            {"file_id": "1", "xxhash": "aa", "sha256": "11", "width": 800, "height": 600, "format": "JPEG", "file_size": 100},
            {"file_id": "2", "xxhash": "aa", "sha256": "11", "width": 800, "height": 600, "format": "JPEG", "file_size": 100},
        ]
        diff_res = [
            {"file_id": "1", "xxhash": "aa", "sha256": "11", "width": 800, "height": 600, "format": "JPEG", "file_size": 200},
            {"file_id": "2", "xxhash": "bb", "sha256": "22", "width": 400, "height": 300, "format": "JPEG", "file_size": 100},
        ]
        compressed = [
            {"file_id": "1", "xxhash": "aa", "sha256": "11", "width": 800, "height": 600, "format": "JPEG", "file_size": 200},
            {"file_id": "2", "xxhash": "bb", "sha256": "22", "width": 800, "height": 600, "format": "JPEG", "file_size": 90},
        ]
        edited = [
            {"file_id": "1", "xxhash": "aa", "sha256": "11", "width": 800, "height": 600, "format": "JPEG", "file_size": 200},
            {"file_id": "2", "xxhash": "bb", "sha256": "22", "width": 800, "height": 600, "format": "PNG", "file_size": 250},
        ]
        assert grouper.classify_group(exact_only) == "EXACT"
        assert grouper.classify_group(diff_res) == "DIFF_RES"
        assert grouper.classify_group(compressed) == "COMPRESSED"
        assert grouper.classify_group(edited) == "EDITED"
    finally:
        conn.close()


def test_no_permanent_deletion_in_media_engine() -> None:
    for name in ("scanner.py", "grouper.py"):
        source = (MEDIA_ENGINE_DIR / name).read_text(encoding="utf-8")
        assert "os.remove(" not in source
        assert "os.unlink(" not in source
        assert "shutil.rmtree(" not in source
