"""Unit & integration tests for video_engine.py, video scoring, and HTTP Range streaming."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

PROJECT_ROOT = Path(__file__).resolve().parent.parent
MEDIA_ENGINE_DIR = PROJECT_ROOT / "media-engine"
for p in (str(PROJECT_ROOT), str(MEDIA_ENGINE_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from backend.main import create_app  # noqa: E402
from database.db import get_connection, init_db  # noqa: E402
import grouper  # noqa: E402
import scanner  # noqa: E402
import scorer  # noqa: E402
import video_engine  # noqa: E402


def _generate_clip(
    out_path: Path,
    duration_sec: float = 2.0,
    size: str = "320x240",
    color_filter: str = "testsrc",
    crf: str = "23",
    with_audio: bool = True,
) -> None:
    cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-f", "lavfi", "-i", f"{color_filter}=duration={duration_sec}:size={size}:rate=15",
    ]
    if with_audio:
        cmd += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={duration_sec}"]
    cmd += ["-c:v", "libx264", "-crf", crf, "-pix_fmt", "yuv420p"]
    if with_audio:
        cmd += ["-c:a", "aac", "-shortest"]
    cmd.append(str(out_path))
    subprocess.run(cmd, check=True, timeout=30)


@pytest.mark.skipif(
    not (shutil.which("ffmpeg") and shutil.which("ffprobe")),
    reason="ffmpeg/ffprobe not installed",
)
def test_video_probe_keyframes_grouping_scoring_and_range_api(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    videos_dir = tmp_path / "videos"
    videos_dir.mkdir()
    data_dir = tmp_path / "vault_data"
    db_path = data_dir / "vault.db"
    thumb_dir = data_dir / "thumbnails"

    orig = videos_dir / "clip_orig.mp4"
    compressed = videos_dir / "clip_compressed.mp4"
    different = videos_dir / "clip_other.mp4"
    corrupt = videos_dir / "clip_corrupt.mp4"

    _generate_clip(orig, duration_sec=2.0, size="320x240", color_filter="testsrc", crf="18", with_audio=True)
    _generate_clip(compressed, duration_sec=2.0, size="320x240", color_filter="testsrc", crf="38", with_audio=False)
    _generate_clip(different, duration_sec=2.0, size="320x240", color_filter="smptebars", crf="23", with_audio=True)
    corrupt.write_bytes(b"NOT_A_VALID_MP4_STREAM")

    # Full scan -> group -> score pipeline via scanner/grouper/scorer
    scan_res = scanner.scan_folder(
        root_path=videos_dir,
        db_path=db_path,
        thumbnail_dir=thumb_dir,
        use_process_pool=False,
    )
    assert scan_res["total_files"] == 4
    assert scan_res["corrupt_files"] == 1

    conn = get_connection(db_path)
    try:
        rows = {
            Path(r["file_path"]).name: dict(r)
            for r in conn.execute("SELECT * FROM files;").fetchall()
        }
        assert rows["clip_corrupt.mp4"]["is_corrupt"] == 1
        meta_orig = json.loads(rows["clip_orig.mp4"]["exif_json"])
        assert meta_orig["media_type"] == "VIDEO"
        assert len(meta_orig["keyframe_phashes"]) == 3
        assert meta_orig["has_audio"] is True
        assert rows["clip_orig.mp4"]["thumbnail_path"]
        assert Path(rows["clip_orig.mp4"]["thumbnail_path"]).is_file()
        orig_id = rows["clip_orig.mp4"]["file_id"]
    finally:
        conn.close()

    grp_res = grouper.group_database_files(db_path=db_path)
    assert grp_res["groups_created"] == 1

    scr_res = scorer.score_database_groups(db_path=db_path)
    assert scr_res["groups_scored"] == 1

    conn = get_connection(db_path)
    try:
        best_row = conn.execute(
            """
            SELECT g.ai_best_file_id, f.file_path
              FROM duplicate_groups g
              JOIN files f ON g.ai_best_file_id = f.file_id;
            """
        ).fetchone()
        # Higher-bitrate clip with audio should win over heavily compressed silent copy
        assert Path(best_row["file_path"]).name == "clip_orig.mp4"
    finally:
        conn.close()

    # Verify HTTP Range header support for instant HTML5 <video> seeking
    monkeypatch.setenv("RKS_VAULT_DATA_DIR", str(data_dir))
    monkeypatch.setenv("RKS_DB_PATH", str(db_path))
    monkeypatch.setenv("RKS_THUMBNAIL_CACHE_DIR", str(thumb_dir))

    client = TestClient(create_app())
    r_range = client.get(f"/api/media/original/{orig_id}", headers={"Range": "bytes=0-1023"})
    assert r_range.status_code == 206
    assert r_range.headers["accept-ranges"] == "bytes"
    assert r_range.headers["content-range"].startswith("bytes 0-1023/")
    assert len(r_range.content) == 1024

    # Verify Videos filter on GET /api/groups
    r_vid_groups = client.get("/api/groups?media_type=VIDEO")
    assert r_vid_groups.status_code == 200
    assert r_vid_groups.json()["total"] == 1


def test_video_scorer_corrupt_gets_zero() -> None:
    members = [
        {
            "file_id": "v-corrupt",
            "file_path": "bad.mp4",
            "width": 3840,
            "height": 2160,
            "is_corrupt": 1,
            "has_gps": 0,
            "exif_json": json.dumps({"media_type": "VIDEO", "bitrate": 50_000_000, "codec": "hevc"}),
        },
        {
            "file_id": "v-ok",
            "file_path": "good.mp4",
            "width": 1280,
            "height": 720,
            "is_corrupt": 0,
            "has_gps": 0,
            "exif_json": json.dumps({"media_type": "VIDEO", "bitrate": 5_000_000, "codec": "h264", "duration": 10.0, "has_audio": True}),
        },
    ]
    scored = scorer.score_video_group_members(members)
    by_id = {s["file_id"]: s for s in scored}
    assert by_id["v-corrupt"]["total_score"] == 0.0
    assert scorer.recommend_best_candidate(members, scored) == "v-ok"
