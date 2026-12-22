"""Generate a safe 200-file synthetic pilot dataset for RKS Digital Vault v0.2.

Contains:
- Exact duplicates (byte-for-byte copies)
- Compressed copies (same dimensions, lower JPEG quality)
- Resized copies (different resolution)
- Blurry images (GaussianBlur)
- RAW+JPG pairs (.CR2 + .JPG sharing the same stem)
- 1 corrupt JPEG file (corrupt_test.jpg)
- Distinct unique photos to bring the total to exactly 200 files.

Usage:
    python scripts/create_pilot_dataset.py [output_dir]
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

TOTAL_TARGET = 200


def _make_scene(seed: int, width: int = 800, height: int = 600) -> Image.Image:
    """Create a deterministic, visually distinct synthetic image."""
    bg = ((seed * 37) % 200 + 20, (seed * 67) % 200 + 20, (seed * 97) % 200 + 20)
    fg1 = ((seed * 53) % 220 + 30, (seed * 29) % 220 + 30, (seed * 113) % 220 + 30)
    fg2 = ((seed * 83) % 220 + 30, (seed * 41) % 220 + 30, (seed * 131) % 220 + 30)

    img = Image.new("RGB", (width, height), bg)
    draw = ImageDraw.Draw(img)

    # Distinct geometric composition per seed for separated pHashes
    x1 = 40 + (seed * 17) % 240
    y1 = 40 + (seed * 23) % 180
    draw.rectangle([x1, y1, x1 + 220, y1 + 160], fill=fg1)
    cx = width - 200 - (seed * 13) % 200
    cy = height - 180 - (seed * 19) % 150
    draw.ellipse([cx - 100, cy - 90, cx + 100, cy + 90], fill=fg2)
    if seed % 2 == 0:
        draw.line([(0, height - 10), (width, 10)], fill=(255, 255, 255), width=8)
    else:
        draw.line([(0, 10), (width, height - 10)], fill=(15, 15, 15), width=8)
    return img


def generate_pilot_dataset(output_dir: Path) -> dict[str, int]:
    output_dir.mkdir(parents=True, exist_ok=True)
    counts = {
        "originals_for_groups": 0,
        "exact_duplicates": 0,
        "compressed_copies": 0,
        "resized_copies": 0,
        "blurry_copies": 0,
        "raw_jpg_pairs": 0,
        "corrupt_files": 0,
        "unique_images": 0,
    }

    # 1. Exact duplicate sets (15 originals + 15 copies = 30 files)
    exact_dir = output_dir / "exact_duplicates"
    exact_dir.mkdir(exist_ok=True)
    for i in range(15):
        img = _make_scene(100 + i)
        orig = exact_dir / f"EXACT_{i:03d}.jpg"
        copy = exact_dir / f"EXACT_{i:03d}_copy.jpg"
        img.save(orig, format="JPEG", quality=95)
        shutil.copy2(orig, copy)
        counts["originals_for_groups"] += 1
        counts["exact_duplicates"] += 1

    # 2. Compressed copies (10 originals + 10 lower-quality copies = 20 files)
    comp_dir = output_dir / "compressed"
    comp_dir.mkdir(exist_ok=True)
    for i in range(10):
        img = _make_scene(200 + i)
        orig = comp_dir / f"COMP_{i:03d}.jpg"
        lowq = comp_dir / f"COMP_{i:03d}_whatsapp.jpg"
        img.save(orig, format="JPEG", quality=95)
        img.save(lowq, format="JPEG", quality=30)
        counts["originals_for_groups"] += 1
        counts["compressed_copies"] += 1

    # 3. Resized copies (10 originals + 10 resized = 20 files)
    res_dir = output_dir / "resized"
    res_dir.mkdir(exist_ok=True)
    for i in range(10):
        img = _make_scene(300 + i, 800, 600)
        orig = res_dir / f"RES_{i:03d}.jpg"
        small = res_dir / f"RES_{i:03d}_small.jpg"
        img.save(orig, format="JPEG", quality=92)
        img.resize((400, 300), Image.Resampling.LANCZOS).save(small, format="JPEG", quality=90)
        counts["originals_for_groups"] += 1
        counts["resized_copies"] += 1

    # 4. Blurry images (10 originals + 10 blurred = 20 files)
    blur_dir = output_dir / "blurry"
    blur_dir.mkdir(exist_ok=True)
    for i in range(10):
        img = _make_scene(400 + i)
        orig = blur_dir / f"BLUR_{i:03d}.jpg"
        blur = blur_dir / f"BLUR_{i:03d}_soft.jpg"
        img.save(orig, format="JPEG", quality=92)
        img.filter(ImageFilter.GaussianBlur(radius=4)).save(blur, format="JPEG", quality=90)
        counts["originals_for_groups"] += 1
        counts["blurry_copies"] += 1

    # 5. RAW+JPG pairs (5 pairs = 10 files)
    pair_dir = output_dir / "raw_pairs"
    pair_dir.mkdir(exist_ok=True)
    for i in range(5):
        img = _make_scene(500 + i)
        jpg_path = pair_dir / f"IMG_PAIR_{i:03d}.JPG"
        raw_path = pair_dir / f"IMG_PAIR_{i:03d}.CR2"
        img.save(jpg_path, format="JPEG", quality=95)
        raw_path.write_bytes(b"II*\x00SYNTHETIC_CR2_RAW_HEADER_" + f"{i:03d}".encode("ascii"))
        counts["raw_jpg_pairs"] += 1

    # 6. Exactly 1 corrupt file (1 file)
    corrupt_path = output_dir / "corrupt_test.jpg"
    corrupt_path.write_bytes(b"\xff\xd8\xffCORRUPT_NOT_A_VALID_JPEG")
    counts["corrupt_files"] += 1

    # 7. Fill remaining slots with distinct unique photos (99 files -> total 200)
    unique_dir = output_dir / "unique"
    unique_dir.mkdir(exist_ok=True)
    current_total = (
        counts["originals_for_groups"]
        + counts["exact_duplicates"]
        + counts["compressed_copies"]
        + counts["resized_copies"]
        + counts["blurry_copies"]
        + counts["raw_jpg_pairs"] * 2
        + counts["corrupt_files"]
    )
    remaining = max(0, TOTAL_TARGET - current_total)
    for i in range(remaining):
        img = _make_scene(1000 + i * 3, 640, 480)
        img.save(unique_dir / f"UNIQUE_{i:03d}.jpg", format="JPEG", quality=88)
        counts["unique_images"] += 1

    counts["total_files"] = current_total + remaining
    return counts


def main() -> None:
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("pilot_dataset")
    summary = generate_pilot_dataset(target)
    print(f"Created pilot dataset in: {target.resolve()}")
    for k, v in summary.items():
        print(f"  {k}: {v}")


if __name__ == "__main__":
    main()
