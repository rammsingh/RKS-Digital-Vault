"""Unit tests for media-engine/scorer.py."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

PROJECT_ROOT = Path(__file__).resolve().parent.parent
MEDIA_ENGINE_DIR = PROJECT_ROOT / "media-engine"
for p in (str(PROJECT_ROOT), str(MEDIA_ENGINE_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

import scorer  # noqa: E402


def _make_sharp_image(width: int, height: int) -> Image.Image:
    """High-frequency sharp checkerboard/edge pattern for high Laplacian variance."""
    img = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    step = 16
    for y in range(0, height, step):
        for x in range(0, width, step):
            if ((x // step) + (y // step)) % 2 == 0:
                draw.rectangle([x, y, x + step, y + step], fill=(10, 20, 40))
    return img


def test_blurry_high_res_vs_sharp_mid_res(tmp_path: Path) -> None:
    blurry_path = tmp_path / "blurry_hi.jpg"
    sharp_path = tmp_path / "sharp_mid.jpg"

    hi = _make_sharp_image(1200, 900).filter(ImageFilter.GaussianBlur(radius=10))
    mid = _make_sharp_image(1000, 750)

    hi.save(blurry_path, format="JPEG", quality=92)
    mid.save(sharp_path, format="JPEG", quality=92)

    members = [
        {
            "file_id": "blurry-hi",
            "file_path": str(blurry_path),
            "width": 1200,
            "height": 900,
            "format": "JPEG",
            "file_size": blurry_path.stat().st_size,
            "is_raw": 0,
            "is_corrupt": 0,
            "has_gps": 0,
            "exif_json": json.dumps({"camera": "Canon R6", "datetime_original": "2026:01:01 12:00:00"}),
        },
        {
            "file_id": "sharp-mid",
            "file_path": str(sharp_path),
            "width": 1000,
            "height": 750,
            "format": "JPEG",
            "file_size": sharp_path.stat().st_size,
            "is_raw": 0,
            "is_corrupt": 0,
            "has_gps": 0,
            "exif_json": json.dumps({"camera": "Canon R6", "datetime_original": "2026:01:01 12:00:00"}),
        },
    ]

    scored = scorer.score_group_members(members, compute_sharpness=True)
    by_id = {s["file_id"]: s for s in scored}

    assert by_id["sharp-mid"]["score_breakdown"]["sharpness"]["laplacian_var"] > (
        by_id["blurry-hi"]["score_breakdown"]["sharpness"]["laplacian_var"]
    )
    assert by_id["sharp-mid"]["total_score"] > by_id["blurry-hi"]["total_score"]
    assert scorer.recommend_best_candidate(members, scored) == "sharp-mid"


def test_stripped_exif_whatsapp_copy_vs_original() -> None:
    members = [
        {
            "file_id": "original",
            "width": 4000,
            "height": 3000,
            "format": "JPEG",
            "file_size": 4_200_000,
            "sharpness_score": 500.0,
            "is_raw": 0,
            "is_corrupt": 0,
            "has_gps": 0,
            "exif_json": json.dumps(
                {
                    "camera": "Sony A7 IV",
                    "datetime_original": "2026:05:10 18:30:00",
                }
            ),
        },
        {
            "file_id": "whatsapp",
            "width": 1600,
            "height": 1200,
            "format": "JPEG",
            "file_size": 180_000,
            "sharpness_score": 480.0,
            "is_raw": 0,
            "is_corrupt": 0,
            "has_gps": 0,
            "exif_json": None,
        },
    ]

    scored = scorer.score_group_members(members, compute_sharpness=False)
    by_id = {s["file_id"]: s for s in scored}

    assert by_id["original"]["score_breakdown"]["metadata"]["score"] == 20.0
    assert by_id["whatsapp"]["score_breakdown"]["metadata"]["score"] == 0.0
    assert by_id["original"]["total_score"] > by_id["whatsapp"]["total_score"]
    assert scorer.recommend_best_candidate(members, scored) == "original"

    # Verify JSON breakdown is valid and human-readable
    parsed = json.loads(by_id["original"]["score_breakdown_json"])
    assert "summary" in parsed and parsed["summary"]
    assert parsed["privacy"]["gps_score_bonus"] == 0.0


def test_gps_gives_zero_score_bonus_and_raw_not_forced_winner() -> None:
    members = [
        {
            "file_id": "jpeg-with-gps",
            "width": 4000,
            "height": 3000,
            "format": "JPEG",
            "file_size": 4_000_000,
            "sharpness_score": 600.0,
            "is_raw": 0,
            "is_corrupt": 0,
            "has_gps": 1,
            "exif_json": json.dumps({"camera": "Nikon Z6", "datetime_original": "2026:02:02 10:00:00"}),
        },
        {
            "file_id": "jpeg-no-gps",
            "width": 4000,
            "height": 3000,
            "format": "JPEG",
            "file_size": 4_000_000,
            "sharpness_score": 600.0,
            "is_raw": 0,
            "is_corrupt": 0,
            "has_gps": 0,
            "exif_json": json.dumps({"camera": "Nikon Z6", "datetime_original": "2026:02:02 10:00:00"}),
        },
        {
            "file_id": "soft-raw",
            "width": 4000,
            "height": 3000,
            "format": "CR2",
            "file_size": 3_500_000,
            "sharpness_score": 250.0,
            "is_raw": 1,
            "is_corrupt": 0,
            "has_gps": 0,
            "exif_json": json.dumps({"camera": "Nikon Z6", "datetime_original": "2026:02:02 10:00:00"}),
        },
    ]

    scored = scorer.score_group_members(members, compute_sharpness=False)
    by_id = {s["file_id"]: s for s in scored}

    assert by_id["jpeg-with-gps"]["total_score"] == by_id["jpeg-no-gps"]["total_score"]
    assert by_id["jpeg-with-gps"]["has_gps"] is True
    assert by_id["jpeg-no-gps"]["has_gps"] is False
    # Sharper/better-encoded JPEG must beat softer RAW
    assert by_id["jpeg-no-gps"]["total_score"] > by_id["soft-raw"]["total_score"]


def test_corrupt_file_scores_zero_and_never_recommended() -> None:
    members = [
        {
            "file_id": "corrupt-huge",
            "width": 8000,
            "height": 6000,
            "format": "JPEG",
            "file_size": 50_000_000,
            "sharpness_score": 9999.0,
            "is_raw": 0,
            "is_corrupt": 1,
            "has_gps": 1,
            "exif_json": json.dumps({"camera": "Pro Cam", "datetime_original": "2026:03:03 08:00:00"}),
        },
        {
            "file_id": "valid-small",
            "width": 800,
            "height": 600,
            "format": "JPEG",
            "file_size": 100_000,
            "sharpness_score": 100.0,
            "is_raw": 0,
            "is_corrupt": 0,
            "has_gps": 0,
            "exif_json": None,
        },
    ]

    scored = scorer.score_group_members(members, compute_sharpness=False)
    by_id = {s["file_id"]: s for s in scored}

    assert by_id["corrupt-huge"]["total_score"] == 0.0
    assert by_id["corrupt-huge"]["score_breakdown"]["is_corrupt"] is True
    assert scorer.recommend_best_candidate(members, scored) == "valid-small"

    # All corrupt -> None recommended
    only_corrupt = [members[0]]
    only_corrupt_scored = scorer.score_group_members(only_corrupt, compute_sharpness=False)
    assert scorer.recommend_best_candidate(only_corrupt, only_corrupt_scored) is None
