import dataclasses
import math
import re
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from test_analysis import FIXTURES, INFO, CirclingAnkleTracker

from bikefit.analysis import analyze
from bikefit.bike import Bike, Geometry
from bikefit.calibration import Calibration, Point
from bikefit.comparison import FitTestSummary
from bikefit.errors import SetupError, StorageError
from bikefit.fit_test import analyze_for_test, profile_flags, store_clip
from bikefit.metrics import Metric, Summary
from bikefit.presets import install_presets
from bikefit.profile import Discipline, Profile
from bikefit.setup_snapshot import Setup
from bikefit.tracking import Side
from bikefit.video import read_clip

NOW = datetime(2026, 12, 14, 9, 30, tzinfo=UTC)
BIKE = Bike("Terravox Evo", Side.LEFT, "gravel", Geometry(wheelbase_mm=1067))
PROFILE = Profile(1700, 800, 90, 180, Discipline.GRAVEL, "", "")
CALIBRATION = Calibration(
    points={point: (10.0 * i, 50.0) for i, point in enumerate(Point)},
    wheelbase_mm=1067,
    frame_s=1.0,
)


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"test_power_w": 0}, "test power is required"),
        ({"stem_length_mm": 0.0}, "stem length must be above 0 mm"),
        ({"crank_length_mm": float("nan")}, "crank length must be above 0 mm"),
        ({"spacer_stack_mm": -5.0}, "spacer stack can't be negative"),
        ({"stem_angle_deg": 90.0}, "stem angle must be between -90 and 90°"),
        ({"camera_distance_mm": -3000.0}, "camera distance must be above 0 mm"),
    ],
)
def test_rejects_an_impossible_setup(changes: dict[str, Any], message: str) -> None:
    with pytest.raises(SetupError, match=message):
        dataclasses.replace(Setup(test_power_w=180), **changes)


def test_a_setup_allows_a_downward_stem_no_spacers_and_unknown_fields() -> None:
    setup = Setup(test_power_w=180, stem_angle_deg=-6.0, spacer_stack_mm=0.0)

    assert setup.stem_length_mm is None


def test_a_setup_with_crank_length_and_camera_distance_gets_a_kops_offset(
    tmp_path: Path,
) -> None:  # FR-18
    install_presets(tmp_path)

    record = analyze_for_test(
        read_clip(FIXTURES / "hevc_240fps_dropped.mov"),
        BIKE,
        Setup(test_power_w=200, crank_length_mm=172.5, camera_distance_mm=3000),
        CALIBRATION,
        PROFILE,
        None,
        tmp_path,
        track_with=lambda side: nullcontext(CirclingAnkleTracker()),
        now=lambda: NOW,
    )

    assert set(record.metrics) == set(Metric)
    assert "The KOPS offset is the knee ahead (+)" in record.report_html


def test_analyzes_a_clip_against_the_bikes_preset(tmp_path: Path) -> None:
    install_presets(tmp_path)
    clip = read_clip(FIXTURES / "hevc_240fps_dropped.mov")
    seen: list[tuple[int, int]] = []

    record = analyze_for_test(
        clip,
        BIKE,
        Setup(test_power_w=200),
        CALIBRATION,
        PROFILE,
        None,
        tmp_path,
        track_with=lambda side: nullcontext(CirclingAnkleTracker()),
        now=lambda: NOW,
        progress=lambda done, total: seen.append((done, total)),
    )

    assert record.created_at == NOW
    assert record.tracker == INFO
    assert (record.detected_strokes, record.usable_strokes) == (3, 3)
    assert record.cadence_rpm == pytest.approx(120, abs=1)
    assert set(record.metrics) == set(Metric) - {Metric.KOPS}  # no crank length or distance
    assert "<dt>Targets</dt><dd>gravel: " in record.report_html
    assert "1067 mm wheelbase" in record.report_html
    # The fake rider pedals at 120 rpm and the test ran at 200 W, off a 90 rpm / 180 W profile.
    assert "Cadence 120 rpm is more than 5 rpm off your 90 rpm target" in record.report_html
    assert "Test power 200 W is more than 5 W off your standard 180 W" in record.report_html
    assert seen == [(n, clip.frame_count) for n in range(1, clip.frame_count + 1)]


def test_the_report_has_every_section_in_one_file(tmp_path: Path) -> None:  # AC-25
    install_presets(tmp_path)
    clip = read_clip(FIXTURES / "hevc_240fps_dropped.mov")
    setup = Setup(
        test_power_w=200,
        stem_length_mm=100,
        saddle_model="Argo <Pro>",
        notes="Day 1.\nCleats & pedals.",
    )
    previous = FitTestSummary(
        datetime(2026, 12, 7, 18, 5, tzinfo=UTC),
        dataclasses.replace(setup, stem_length_mm=110),
        CALIBRATION.measurements,
        {Metric.KNEE_BDC: Summary(140.0, 1.0)},
    )

    html = analyze_for_test(
        clip,
        BIKE,
        setup,
        CALIBRATION,
        PROFILE,
        previous,
        tmp_path,
        track_with=lambda side: nullcontext(CirclingAnkleTracker()),
        now=lambda: NOW,
    ).report_html

    for caption in ("BDC, ", "TDC, ", "3 o&#x27;clock, "):  # annotated frames
        assert f"<figcaption>{caption}" in html
    assert "<th>Metric</th><th>Median</th><th>IQR</th><th>Target</th>" in html
    assert "<dt>Quality score</dt><dd>100%</dd>" in html
    assert '<p class="flag">Cadence 120 rpm' in html
    snapshot = html.split("<h2>Setup</h2>")[1].split("</table>")[0]
    assert "<td>Stem length</td><td>100 mm</td></tr>" in snapshot
    assert "<td>Saddle model</td><td>Argo &lt;Pro&gt;</td></tr>" in snapshot
    assert "<td>Notes</td><td>Day 1.\nCleats &amp; pedals.</td></tr>" in snapshot
    assert "<td>Crank length</td><td>not recorded</td></tr>" in snapshot
    assert "<h2>Since the previous test</h2>" in html
    # Offline: every image is inline and nothing is fetched.
    assert re.findall(r'(?:src|href)="(?!data:)', html) == []
    assert "url(" not in html and "@import" not in html and "<script" not in html


def test_measures_torso_against_the_calibrated_axle_line(tmp_path: Path) -> None:  # FR-10
    install_presets(tmp_path)
    clip = read_clip(FIXTURES / "hevc_240fps_dropped.mov")
    # The front axle 10° higher than the rear in the image.
    tilted = Calibration(
        {
            **CALIBRATION.points,
            Point.FRONT_AXLE: (100 * math.cos(0.1745), 50 - 100 * math.sin(0.1745)),
        },
        wheelbase_mm=1067,
        frame_s=1.0,
    )
    level = analyze(clip, CirclingAnkleTracker()).usable[0].metrics[Metric.TORSO]

    record = analyze_for_test(
        clip,
        BIKE,
        Setup(test_power_w=180),
        tilted,
        None,
        None,
        tmp_path,
        track_with=lambda side: nullcontext(CirclingAnkleTracker()),
        now=lambda: NOW,
    )

    assert tilted.tilt_deg == pytest.approx(10.0, abs=0.01)
    assert record.metrics[Metric.TORSO].median == pytest.approx(level - tilted.tilt_deg)


def test_a_clip_without_usable_strokes_has_no_metrics(tmp_path: Path) -> None:
    install_presets(tmp_path)

    class Nobody:
        info = INFO

        def track(self, frame: object, timestamp_s: float) -> None:
            return None

    record = analyze_for_test(
        read_clip(FIXTURES / "h264_30fps.mp4"),
        BIKE,
        Setup(test_power_w=180),
        CALIBRATION,
        None,
        None,
        tmp_path,
        track_with=lambda side: nullcontext(Nobody()),
        now=lambda: NOW,
    )

    assert (record.usable_strokes, record.cadence_rpm, record.metrics) == (0, None, {})
    assert "more than 5" not in record.report_html  # no profile, nothing to flag against


@pytest.mark.parametrize(
    ("cadence", "flagged"),
    [
        (84.0, True),
        (86.0, False),
        (95.0, False),
        (96.0, True),
        (84.6, False),
        (84.4, True),
        (95.6, True),
    ],
)
def test_flags_a_cadence_more_than_5_rpm_off_target(cadence: float, flagged: bool) -> None:
    flags = profile_flags(cadence, 180, PROFILE)  # AC-22; judged as shown, to the whole rpm

    assert flags == (
        [
            f"Cadence {round(cadence)} rpm is more than 5 rpm off your 90 rpm target;"
            " joint angles change with cadence."
        ]
        if flagged
        else []
    )


@pytest.mark.parametrize(
    ("power", "flagged"), [(190, True), (184, False), (175, False), (174, True)]
)
def test_flags_a_test_power_more_than_5_w_off_standard(power: int, flagged: bool) -> None:
    flags = profile_flags(90.0, power, PROFILE)  # AC-22.a

    assert flags == (
        [
            f"Test power {power} W is more than 5 W off your standard 180 W;"
            " joint angles change with effort."
        ]
        if flagged
        else []
    )


def test_a_test_without_usable_strokes_has_no_cadence_to_flag() -> None:
    assert profile_flags(None, 180, PROFILE) == []


def test_stores_a_copy_of_the_clip_under_a_new_name(tmp_path: Path) -> None:
    source = tmp_path / "IMG_3069.MOV"
    source.write_bytes(b"clip bytes")

    first = store_clip(source, tmp_path / "clips")
    second = store_clip(source, tmp_path / "clips")

    assert first != second
    assert first.endswith(".mov")
    assert (tmp_path / "clips" / first).read_bytes() == b"clip bytes"
    assert sorted(p.name for p in (tmp_path / "clips").iterdir()) == sorted([first, second])
    assert source.read_bytes() == b"clip bytes"


def test_a_clip_that_cant_be_copied_leaves_nothing_behind(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "IMG_3069.MOV"
    source.write_bytes(b"clip bytes")

    def disk_full(src: Path, dst: Path) -> None:
        Path(dst).write_bytes(b"clip")
        raise OSError(28, "No space left on device")

    monkeypatch.setattr("bikefit.fit_test.shutil.copyfile", disk_full)

    with pytest.raises(StorageError, match=r"can't store the clip: .*No space left on device"):
        store_clip(source, tmp_path / "clips")
    assert list((tmp_path / "clips").iterdir()) == []
