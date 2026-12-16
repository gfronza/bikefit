import dataclasses
import math
from pathlib import Path

import pytest

from bikefit.analysis import Analysis, KeyFrame, MeasuredStroke, SampleFrame
from bikefit.calibration import Calibration, Point
from bikefit.metrics import Metric
from bikefit.presets import Preset, Range
from bikefit.profile import Discipline, Profile
from bikefit.report import key_frames, render_report
from bikefit.setup_snapshot import Setup
from bikefit.strokes import Stroke
from bikefit.tracking import Joint, Landmark, TrackerInfo
from bikefit.video import Clip

KNEE = {Joint.KNEE: Landmark(x=1.0, y=2.0, visibility=1.0)}


def test_report_says_when_no_strokes_were_found() -> None:
    clip = Clip(path=Path("ride.mov"), fps=30, width=160, height=90, timestamps_s=(0.0, 0.1))
    analysis = Analysis(
        tracker=TrackerInfo(name="t", model="m", version="1", settings={}),
        poses=(None, None),
        samples=(),
        strokes=(),
        usable=(),
        key_frames=(),
    )

    html = render_report(clip, analysis, None, None)

    assert "No usable pedal strokes." in html
    assert "<dt>Quality score</dt><dd>none</dd>" in html
    assert "<dt>Median cadence</dt><dd>no usable strokes</dd>" in html


def test_report_records_tracker_and_tracking_coverage() -> None:
    clip = Clip(path=Path("ride.mov"), fps=240, width=160, height=90, timestamps_s=(0.0, 0.5, 1.0))
    analysis = Analysis(
        tracker=TrackerInfo(
            name="lib-pose",
            model="big",
            version="lib 1, model sha256 abc",
            settings={"side": "left", "delegate": "cpu"},
        ),
        poses=(KNEE, None, KNEE),
        samples=(SampleFrame(0.0, b"x"), SampleFrame(1.0, b"y")),
        strokes=(Stroke(0.0, 0.6), Stroke(0.6, 1.3), Stroke(1.3, 2.0)),
        usable=(
            MeasuredStroke(Stroke(0.0, 0.6), dict.fromkeys(Metric, 140.0)),
            MeasuredStroke(Stroke(1.3, 2.0), dict.fromkeys(Metric, 146.0)),
        ),
        key_frames=(KeyFrame("BDC", 0.6, b"z"), KeyFrame("3 o'clock", 0.75, b"w")),
    )

    html = render_report(clip, analysis, None, None)

    assert "lib-pose (big)" in html
    assert "lib 1, model sha256 abc" in html
    assert "side=left, delegate=cpu" in html
    assert "2 of 3 frames" in html
    assert "<dt>Pedal strokes</dt><dd>2 usable of 3 detected</dd>" in html
    assert "93 rpm" in html  # usable strokes of 0.6 and 0.7 s; all three would read 86
    assert "<td>Knee angle at BDC</td><td>143.0°</td><td>3.0°</td>" in html
    assert "<figcaption>BDC, 0.60 s</figcaption>" in html
    assert "<figcaption>3 o&#x27;clock, 0.75 s</figcaption>" in html
    assert "<figcaption>0.00 s</figcaption>" in html
    assert "<figcaption>1.00 s</figcaption>" in html
    # The key positions read back, and not the sample frames.
    assert key_frames(html) == analysis.key_frames


def strokes_analysis(detected: int, usable: int) -> Analysis:
    """Detected strokes of 0.5 s; the first `usable` of them kept, knee BDC = stroke number."""
    strokes = tuple(Stroke(i * 0.5, (i + 1) * 0.5) for i in range(detected))
    return Analysis(
        tracker=TrackerInfo(name="t", model="m", version="1", settings={}),
        poses=(),
        samples=(),
        strokes=strokes,
        usable=tuple(
            MeasuredStroke(stroke, dict.fromkeys(Metric, float(i)))
            for i, stroke in enumerate(strokes[:usable])
        ),
        key_frames=(),
    )


def test_report_scores_quality_over_usable_strokes() -> None:  # AC-20
    clip = Clip(path=Path("ride.mov"), fps=240, width=160, height=90, timestamps_s=(0.0, 15.0))

    html = render_report(clip, strokes_analysis(detected=30, usable=24), None, None)

    assert "<dt>Pedal strokes</dt><dd>24 usable of 30 detected</dd>" in html
    assert "<dt>Quality score</dt><dd>80%</dd>" in html
    # Strokes 0-23: median 11.5, quartiles 5.75 and 17.25.
    assert "<td>Knee angle at BDC</td><td>11.5°</td><td>11.5°</td>" in html
    assert "Over 24 usable strokes" in html


@pytest.mark.parametrize(("usable", "flagged"), [(14, True), (15, False)])
def test_report_flags_fewer_than_fifteen_usable_strokes(usable: int, flagged: bool) -> None:
    clip = Clip(path=Path("ride.mov"), fps=240, width=160, height=90, timestamps_s=(0.0, 15.0))

    html = render_report(clip, strokes_analysis(detected=20, usable=usable), None, None)  # AC-21

    assert ("Low confidence:" in html) == flagged


def test_report_shows_the_calibration_and_its_level_warning() -> None:
    clip = Clip(path=Path("ride.mov"), fps=240, width=160, height=90, timestamps_s=(0.0, 15.0))
    # Axles 1000 px apart along a line 2° off level, front higher.
    front = (100 + 1000 * math.cos(math.radians(2)), 800 - 1000 * math.sin(math.radians(2)))
    points = {point: (0.0, 0.0) for point in Point} | {
        Point.REAR_AXLE: (100.0, 800.0),
        Point.FRONT_AXLE: front,
    }
    calibration = Calibration(points=points, wheelbase_mm=1010.0, frame_s=0.0)

    html = render_report(clip, strokes_analysis(detected=20, usable=20), calibration, None)

    assert "1.010 mm/px from a 1010 mm wheelbase; axle line +2.0° from image horizontal" in html
    assert '<p class="flag">The axle line is 2.0° off level (front axle higher).' in html


def test_report_without_calibration_says_how_to_add_one() -> None:
    clip = Clip(path=Path("ride.mov"), fps=240, width=160, height=90, timestamps_s=(0.0, 15.0))

    html = render_report(clip, strokes_analysis(detected=20, usable=20), None, None)

    assert "<dt>Calibration</dt><dd>none (run bikefit calibrate)</dd>" in html
    assert 'class="flag"' not in html
    assert "Saddle height" not in html
    assert "Torso angle (stroke mean) is against the image horizontal until calibration." in html


def test_report_shows_the_bike_measurements_and_torso_against_the_axle_line() -> None:
    clip = Clip(path=Path("ride.mov"), fps=240, width=160, height=90, timestamps_s=(0.0, 15.0))
    # 1 mm per pixel; saddle top 700 above the BB, nose 20 behind it, bar 500 ahead and 85 below.
    points = {
        Point.REAR_AXLE: (100.0, 1500.0),
        Point.FRONT_AXLE: (1100.0, 1500.0),
        Point.BB: (520.0, 1520.0),
        Point.SADDLE_TOP: (520.0, 820.0),
        Point.SADDLE_NOSE: (500.0, 815.0),
        Point.BAR: (1000.0, 900.0),
    }
    calibration = Calibration(points=points, wheelbase_mm=1000.0, frame_s=0.0)

    html = render_report(clip, strokes_analysis(detected=20, usable=20), calibration, None)

    assert "<dt>Saddle height</dt><dd>700 mm</dd>" in html  # FR-10
    assert "<dt>Saddle setback</dt><dd>20 mm</dd>" in html
    assert "<dt>Saddle-to-hood reach</dt><dd>500 mm, to the hood tip</dd>" in html
    assert "<dt>Saddle-to-hood drop</dt><dd>85 mm, to the hood tip</dd>" in html
    assert "Torso angle (stroke mean) is against the axle line." in html


def test_report_classifies_each_median_against_the_preset() -> None:
    clip = Clip(path=Path("ride.mov"), fps=240, width=160, height=90, timestamps_s=(0.0, 15.0))
    # Every metric's median is 9.5 over strokes 0-19.
    ranges = {
        Metric.KNEE_BDC: Range(10, 20),
        Metric.TORSO: Range(5, 9.5),
        Metric.ELBOW: Range(1, 2),
        Metric.KOPS: Range(-10, 10),
    }
    preset = Preset(name="mine", description="Test <targets>", ranges=ranges)

    html = render_report(clip, strokes_analysis(detected=20, usable=20), None, preset)

    assert "<dt>Targets</dt><dd>mine: Test &lt;targets&gt;</dd>" in html
    assert "<th>Target</th><th>Median vs target</th>" in html
    assert (
        "<td>Knee angle at BDC</td><td>9.5°</td><td>9.5°</td><td>10&ndash;20°</td><td>below</td>"
        in html
    )
    assert "<td>9.5°</td><td>5&ndash;9.5°</td><td>within</td>" in html
    assert "<td>1&ndash;2°</td><td>above</td>" in html
    assert "<td>Ankle range</td><td>9.5°</td><td>9.5°</td><td>none</td><td></td>" in html
    assert (
        "<td>KOPS offset</td><td>9.5 mm</td><td>9.5 mm</td><td>-10&ndash;10 mm</td><td>within</td>"
        in html
    )


def test_report_classifies_the_median_as_shown() -> None:
    clip = Clip(path=Path("ride.mov"), fps=240, width=160, height=90, timestamps_s=(0.0, 15.0))
    analysis = strokes_analysis(detected=1, usable=1)
    nudged = MeasuredStroke(analysis.usable[0].stroke, dict.fromkeys(Metric, 150.04))
    analysis = dataclasses.replace(analysis, usable=(nudged,))
    preset = Preset(name="mine", description="", ranges={Metric.KNEE_BDC: Range(140, 150)})

    html = render_report(clip, analysis, None, preset)

    assert (
        "<td>Knee angle at BDC</td><td>150.0°</td><td>0.0°</td>"
        "<td>140&ndash;150°</td><td>within</td>" in html
    )


MEASURED_SETUP = Setup(test_power_w=180, crank_length_mm=172.5, camera_distance_mm=3000)


@pytest.mark.parametrize(
    ("setup", "kops_in_strokes", "note"),
    [
        (
            MEASURED_SETUP,
            True,
            "The KOPS offset is the knee ahead (+) or behind (-) the pedal spindle at 3 o'clock.",
        ),
        (
            dataclasses.replace(MEASURED_SETUP, camera_distance_mm=None),
            False,
            "The KOPS offset needs camera distance in the setup.",
        ),
        (
            dataclasses.replace(MEASURED_SETUP, crank_length_mm=None, camera_distance_mm=None),
            False,
            "The KOPS offset needs crank length and camera distance in the setup.",
        ),
        (
            MEASURED_SETUP,
            False,
            "No KOPS offset: the knee was unsure at 3 o'clock in every stroke.",
        ),
    ],
)
def test_report_says_what_the_kops_offset_is_or_why_there_is_none(
    setup: Setup, kops_in_strokes: bool, note: str
) -> None:  # FR-18, AC-18
    clip = Clip(path=Path("ride.mov"), fps=240, width=160, height=90, timestamps_s=(0.0, 15.0))
    analysis = strokes_analysis(detected=20, usable=20)
    if not kops_in_strokes:
        analysis = dataclasses.replace(
            analysis,
            usable=tuple(
                MeasuredStroke(
                    u.stroke, {m: v for m, v in u.metrics.items() if m is not Metric.KOPS}
                )
                for u in analysis.usable
            ),
        )

    html = render_report(clip, analysis, None, None, setup=setup)

    assert note in html
    assert ("<td>KOPS offset</td>" in html) == kops_in_strokes


@pytest.mark.parametrize(
    ("with_kops", "note"),
    [
        (
            16,
            "pedal spindle at 3 o'clock, over 16 of these strokes: the knee was unsure at "
            "3 o'clock in the rest.</p>",
        ),
        (
            14,
            "over 14 of these strokes: the knee was unsure at 3 o'clock in the rest. "
            "Under 15 strokes, its median is low-confidence (FR-21).</p>",
        ),
    ],
)
def test_report_says_when_the_kops_offset_covers_fewer_strokes(
    with_kops: int, note: str
) -> None:  # FR-18, FR-21
    clip = Clip(path=Path("ride.mov"), fps=240, width=160, height=90, timestamps_s=(0.0, 15.0))
    analysis = strokes_analysis(detected=20, usable=20)
    analysis = dataclasses.replace(
        analysis,
        usable=tuple(
            u
            if i < with_kops
            else MeasuredStroke(
                u.stroke, {m: v for m, v in u.metrics.items() if m is not Metric.KOPS}
            )
            for i, u in enumerate(analysis.usable)
        ),
    )

    html = render_report(clip, analysis, None, None, setup=MEASURED_SETUP)

    assert note in html
    assert "Over 20 usable strokes." in html


def test_report_says_a_camera_distance_inside_the_body_plane_is_unusable() -> None:
    clip = Clip(path=Path("ride.mov"), fps=240, width=160, height=90, timestamps_s=(0.0, 15.0))
    in_cm = dataclasses.replace(MEASURED_SETUP, camera_distance_mm=300)
    rider = Profile(1700, 800, 90, 180, Discipline.GRAVEL, "", "", hip_width_mm=620)

    html = render_report(
        clip, strokes_analysis(detected=20, usable=20), None, None, setup=in_cm, profile=rider
    )

    assert "The KOPS offset needs a camera distance above 310 mm; check it's in mm." in html


def test_report_without_a_preset_has_no_target_columns() -> None:
    clip = Clip(path=Path("ride.mov"), fps=240, width=160, height=90, timestamps_s=(0.0, 15.0))

    html = render_report(clip, strokes_analysis(detected=20, usable=20), None, None)

    assert "<dt>Targets</dt><dd>none (choose a preset)</dd>" in html
    assert "Median vs target" not in html
