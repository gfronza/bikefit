import math
import re
import shutil
from collections.abc import Callable
from contextlib import nullcontext
from pathlib import Path

import pytest
from cv2.typing import MatLike
from test_analysis import CirclingAnkleTracker

from bikefit.calibration import Calibration, Pixel, Point, load_calibration, save_calibration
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


def fake_clicks(
    points: dict[Point, Pixel] | None,
) -> Callable[[MatLike], dict[Point, Pixel] | None]:
    """Stands in for the rider clicking in the calibration window."""

    def clicked(frame: MatLike) -> dict[Point, Pixel] | None:
        assert frame.shape == (90, 160, 3)
        return points

    return clicked


# Axles 100 px apart, front 2° higher than the rear.
CLICKED = {point: (80.0, 40.0) for point in Point} | {
    Point.REAR_AXLE: (30.0, 70.0),
    Point.FRONT_AXLE: (30 + 100 * math.cos(math.radians(2)), 70 - 100 * math.sin(math.radians(2))),
}


def test_calibrate_saves_the_clicks_beside_the_clip_and_analyze_uses_them(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    clip = copy_fixture("h264_30fps.mp4", tmp_path / "ride.mp4")
    monkeypatch.setattr("bikefit.cli.click_points", fake_clicks(CLICKED))

    assert main(["calibrate", str(clip), "--wheelbase", "1000", "--at", "0.2"]) == 0

    saved = tmp_path / "ride.calibration.json"
    out = capsys.readouterr().out
    assert out.startswith(f"{saved}\n")
    assert "2.0° off level (front axle higher)" in out
    assert load_calibration(saved).frame_s == pytest.approx(0.2)
    assert main(["analyze", str(clip), "--side", "left"]) == 0
    html = (tmp_path / "ride.html").read_text(encoding="utf-8")
    assert "10.000 mm/px from a 1000 mm wheelbase" in html
    assert "2.0° off level" in html


def test_calibrate_saves_nothing_when_the_window_is_closed_early(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    clip = copy_fixture("h264_30fps.mp4", tmp_path / "ride.mp4")
    monkeypatch.setattr("bikefit.cli.click_points", fake_clicks(None))

    assert main(["calibrate", str(clip), "--wheelbase", "1000"]) == 1

    assert "nothing saved" in capsys.readouterr().err
    assert not (tmp_path / "ride.calibration.json").exists()


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--wheelbase", "0"], "wheelbase must be positive"),
        (["--wheelbase", "1000", "--at", "9"], "has no frame at 9 s"),
    ],
)
def test_calibrate_rejects_bad_input_before_opening_the_window(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    args: list[str],
    message: str,
) -> None:
    clip = copy_fixture("h264_30fps.mp4", tmp_path / "ride.mp4")

    def never(frame: MatLike) -> dict[Point, Pixel] | None:
        raise AssertionError("window opened")

    monkeypatch.setattr("bikefit.cli.click_points", never)

    assert main(["calibrate", str(clip), *args]) == 1
    assert message in capsys.readouterr().err


def test_analyze_reports_a_damaged_calibration_instead_of_ignoring_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    clip = copy_fixture("h264_30fps.mp4", tmp_path / "ride.mp4")
    (tmp_path / "ride.calibration.json").write_text("{", encoding="utf-8")

    assert main(["analyze", str(clip), "--side", "left"]) == 1

    assert "ride.calibration.json is not a usable calibration" in capsys.readouterr().err
    assert not (tmp_path / "ride.html").exists()


def test_analyze_classifies_against_a_preset_from_the_data_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clip = copy_fixture("h264_30fps.mp4", tmp_path / "ride.mp4")
    monkeypatch.setattr("bikefit.cli.DATA_DIR", tmp_path / "data")

    assert main(["analyze", str(clip), "--side", "left", "--preset", "gravel"]) == 0

    html = (tmp_path / "ride.html").read_text(encoding="utf-8")
    assert "<dt>Targets</dt><dd>gravel: Drop-bar gravel position" in html
    assert (tmp_path / "data" / "presets" / "gravel.yaml").exists()


def test_analyze_rejects_an_unknown_preset_before_tracking(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    clip = copy_fixture("h264_30fps.mp4", tmp_path / "ride.mp4")
    monkeypatch.setattr("bikefit.cli.DATA_DIR", tmp_path / "data")

    def no_tracking(*args: object) -> None:
        raise AssertionError("tracking started")

    monkeypatch.setattr("bikefit.cli.MediaPipeTracker", no_tracking)

    assert main(["analyze", str(clip), "--side", "left", "--preset", "race"]) == 1
    assert "no preset named 'race'" in capsys.readouterr().err
    assert not (tmp_path / "ride.html").exists()


def torso_median(html: str) -> float:
    found = re.search(r"<td>Torso angle \(stroke mean\)</td><td>(-?[\d.]+)°", html)
    assert found is not None, "no torso row"
    return float(found[1])


def test_analyze_measures_torso_against_the_saved_axle_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:  # FR-10
    clip = copy_fixture("hevc_240fps_dropped.mov", tmp_path / "ride.mov")
    monkeypatch.setattr(
        "bikefit.cli.MediaPipeTracker", lambda side: nullcontext(CirclingAnkleTracker())
    )
    assert main(["analyze", str(clip), "--side", "left"]) == 0
    level = torso_median((tmp_path / "ride.html").read_text(encoding="utf-8"))
    save_calibration(
        Calibration(CLICKED, wheelbase_mm=1000, frame_s=0.0), tmp_path / "ride.calibration.json"
    )

    assert main(["analyze", str(clip), "--side", "left"]) == 0

    assert torso_median((tmp_path / "ride.html").read_text(encoding="utf-8")) == pytest.approx(
        level - 2.0, abs=0.11
    )
