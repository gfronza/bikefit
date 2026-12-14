from pathlib import Path

from bikefit.analysis import Analysis, KeyFrame, SampleFrame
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
        stroke_metrics=(),
        key_frames=(),
    )

    html = render_report(clip, analysis)

    assert "No pedal strokes detected." in html
    assert "none detected" in html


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
        stroke_metrics=tuple(dict.fromkeys(Metric, value) for value in (140.0, 150.0, 146.0)),
        key_frames=(KeyFrame("BDC", 0.6, b"z"), KeyFrame("3 o'clock", 0.75, b"w")),
    )

    html = render_report(clip, analysis)

    assert "lib-pose (big)" in html
    assert "lib 1, model sha256 abc" in html
    assert "side=left, delegate=cpu" in html
    assert "2 of 3 frames" in html
    assert "<dt>Pedal strokes</dt><dd>3</dd>" in html
    assert "86 rpm" in html  # median stroke 0.7 s
    # Median 146, quartiles 143 and 148.
    assert "<td>Knee angle at BDC</td><td>146.0°</td><td>5.0°</td>" in html
    assert "<figcaption>BDC, 0.60 s</figcaption>" in html
    assert "<figcaption>3 o&#x27;clock, 0.75 s</figcaption>" in html
    assert "<figcaption>0.00 s</figcaption>" in html
    assert "<figcaption>1.00 s</figcaption>" in html
