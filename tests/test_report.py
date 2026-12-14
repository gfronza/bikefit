from pathlib import Path

import pytest

from bikefit.analysis import Analysis, KeyFrame, MeasuredStroke, SampleFrame
from bikefit.metrics import Metric
from bikefit.report import render_report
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

    html = render_report(clip, analysis)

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

    html = render_report(clip, analysis)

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

    html = render_report(clip, strokes_analysis(detected=30, usable=24))

    assert "<dt>Pedal strokes</dt><dd>24 usable of 30 detected</dd>" in html
    assert "<dt>Quality score</dt><dd>80%</dd>" in html
    # Strokes 0-23: median 11.5, quartiles 5.75 and 17.25.
    assert "<td>Knee angle at BDC</td><td>11.5°</td><td>11.5°</td>" in html
    assert "Over 24 usable strokes" in html


@pytest.mark.parametrize(("usable", "flagged"), [(14, True), (15, False)])
def test_report_flags_fewer_than_fifteen_usable_strokes(usable: int, flagged: bool) -> None:
    clip = Clip(path=Path("ride.mov"), fps=240, width=160, height=90, timestamps_s=(0.0, 15.0))

    html = render_report(clip, strokes_analysis(detected=20, usable=usable))  # AC-21

    assert ("Low confidence:" in html) == flagged
