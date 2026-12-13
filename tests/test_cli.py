import re
import shutil
from pathlib import Path

import pytest

from bikefit.cli import main

FIXTURES = Path(__file__).parent / "fixtures"


def copy_fixture(name: str, dest: Path) -> Path:
    shutil.copy(FIXTURES / name, dest)
    return dest


def test_analyze_writes_report_beside_clip(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    clip = copy_fixture("hevc_240fps_dropped.mov", tmp_path / "ride.mov")

    assert main(["analyze", str(clip), "--side", "left"]) == 0

    report = tmp_path / "ride.html"
    assert capsys.readouterr().out.strip() == str(report)
    html = report.read_text(encoding="utf-8")
    assert "240 fps" in html
    assert "360 of 480 (25% dropped)" in html
    assert "2.00 s" in html
    assert "mediapipe-pose-landmarker" in html


def test_report_loads_no_external_resources(tmp_path: Path) -> None:
    clip = copy_fixture("h264_30fps.mp4", tmp_path / "ride.mp4")
    assert main(["analyze", str(clip), "--side", "left"]) == 0

    html = (tmp_path / "ride.html").read_text(encoding="utf-8")
    assert "30 fps" in html
    assert html.count('src="data:image/jpeg;base64,') == 6
    assert re.search(r"""(src|href)\s*=\s*(?!["']?data:)|@import|url\(""", html) is None


def test_report_escapes_clip_name(tmp_path: Path) -> None:
    clip = copy_fixture("h264_30fps.mp4", tmp_path / "<b>ride.mp4")
    assert main(["analyze", str(clip), "--side", "left"]) == 0

    html = (tmp_path / "<b>ride.html").read_text(encoding="utf-8")
    assert "&lt;b&gt;ride.mp4" in html
    assert "<b>" not in html


def test_unreadable_clip_fails_without_writing_report(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    clip = tmp_path / "broken.mov"
    clip.write_text("not a video")

    assert main(["analyze", str(clip), "--side", "left"]) == 1

    assert "broken.mov" in capsys.readouterr().err
    assert not (tmp_path / "broken.html").exists()
