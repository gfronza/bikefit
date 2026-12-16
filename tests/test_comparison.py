import dataclasses
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from test_report import strokes_analysis

from bikefit.analysis import MeasuredStroke
from bikefit.calibration import BarPoint, Calibration, Point
from bikefit.comparison import (
    Combined,
    FitTestSummary,
    changed_position_fields,
    combine,
    multiple_changes_warning,
    power_mismatch_warning,
    same_setup_run,
)
from bikefit.metrics import Metric, Summary
from bikefit.presets import Preset, Range
from bikefit.report import render_report
from bikefit.setup_snapshot import Setup
from bikefit.video import Clip

BEFORE = Setup(
    test_power_w=180, stem_length_mm=100, stem_angle_deg=-6, spacer_stack_mm=20, saddle_model="Argo"
)
CLIP = Clip(path=Path("ride.mov"), fps=240, width=160, height=90, timestamps_s=(0.0, 15.0))
# Level, facing right, 1 mm per pixel: saddle top 700 mm straight above the BB, nose 20 mm
# behind it, bar 500 mm ahead of the nose and 85 mm below it.
POINTS = {
    Point.REAR_AXLE: (100.0, 1500.0),
    Point.FRONT_AXLE: (1100.0, 1500.0),
    Point.BB: (520.0, 1520.0),
    Point.SADDLE_TOP: (520.0, 820.0),
    Point.SADDLE_NOSE: (500.0, 815.0),
    Point.BAR: (1000.0, 900.0),
}
CALIBRATION = Calibration(POINTS, wheelbase_mm=1000, frame_s=1.0)
MEASURED = CALIBRATION.measurements


def raised(points: dict[Point, tuple[float, float]], mm: float) -> Calibration:
    """The saddle `mm` higher."""
    x, y = points[Point.SADDLE_TOP]
    return Calibration({**points, Point.SADDLE_TOP: (x, y - mm)}, wheelbase_mm=1000, frame_s=1.0)


@pytest.mark.parametrize(
    ("changes", "warned"),
    [
        ({}, False),
        ({"stem_length_mm": 110.0}, False),
        ({"test_power_w": 200, "stem_length_mm": 110.0}, False),  # power has its own warning
        ({"notes": "New cleats."}, False),
        ({"stem_length_mm": 110.0, "camera_distance_mm": 3000.0}, False),  # moves the camera
        ({"stem_length_mm": 110.0, "spacer_stack_mm": 10.0}, True),
        ({"crank_length_mm": 170.0, "saddle_model": "Antares"}, True),  # unset to set counts
        ({"stem_angle_deg": 6.0, "spacer_stack_mm": 10.0}, True),
    ],
)
def test_warns_when_more_than_one_setup_field_changed(
    changes: dict[str, object], warned: bool
) -> None:  # AC-27
    after = dataclasses.replace(BEFORE, **changes)  # type: ignore[arg-type]  # parametrized

    assert (multiple_changes_warning(BEFORE, after, MEASURED, MEASURED) is not None) == warned


@pytest.mark.parametrize(("mm", "counted"), [(5.0, False), (5.4, False), (6.0, True), (-6.0, True)])
def test_a_measured_field_counts_as_changed_beyond_click_precision(
    mm: float, counted: bool
) -> None:  # FR-27, NFR-4
    after = dataclasses.replace(BEFORE, stem_length_mm=110.0)

    warning = multiple_changes_warning(BEFORE, after, MEASURED, raised(POINTS, mm).measurements)

    assert (warning is not None) == counted
    if counted:
        assert "(saddle height, stem length)" in (warning or "")


def test_the_multiple_change_warning_names_the_fields() -> None:
    after = dataclasses.replace(BEFORE, stem_length_mm=110.0, spacer_stack_mm=10.0)

    assert multiple_changes_warning(BEFORE, after, MEASURED, MEASURED) == (
        "2 setup fields changed since the previous test (stem length, spacer stack); "
        "their effects can't be told apart."
    )


@pytest.mark.parametrize(
    ("power", "warned"), [(200, True), (183, False), (185, False), (174, True)]
)
def test_warns_when_the_test_powers_differ_by_more_than_5_w(power: int, warned: bool) -> None:
    warning = power_mismatch_warning(BEFORE, dataclasses.replace(BEFORE, test_power_w=power))

    assert (warning is not None) == warned  # AC-22.b


def test_the_report_compares_setup_and_every_metric_with_the_previous_test() -> None:  # AC-26
    previous = FitTestSummary(
        created_at=datetime(2026, 12, 7, 18, 5, tzinfo=UTC),
        setup=BEFORE,
        measurements=MEASURED,
        metrics={m: Summary(10.0, 1.0) for m in Metric if m is not Metric.ANKLE_RANGE},
    )
    after = dataclasses.replace(
        BEFORE, test_power_w=200, stem_length_mm=106.0, stem_angle_deg=6.0, notes="New cleats."
    )
    # Every metric's median is 9.5 over strokes 0-19.

    html = render_report(
        CLIP,
        strokes_analysis(detected=20, usable=20),
        raised(POINTS, 6),
        None,
        setup=after,
        previous=previous,
    )

    assert "<h2>Since the previous test</h2>" in html
    assert "<p>Previous test: 2026-12-07 18:05.</p>" in html
    assert "<td>Saddle height</td><td>700 mm</td><td>706 mm</td><td>+6 mm</td>" in html
    assert "<td>Saddle setback</td><td>20 mm</td><td>20 mm</td><td>+0 mm</td>" in html
    assert "<td>Stem length</td><td>100 mm</td><td>106 mm</td><td>+6 mm</td>" in html
    assert "<td>Stem angle</td><td>-6 °</td><td>6 °</td><td>+12 °</td>" in html
    assert "<td>Spacer stack</td><td>20 mm</td><td>20 mm</td><td>no change</td>" in html
    assert "<td>Notes</td><td>not recorded</td><td>New cleats.</td><td>changed</td>" in html
    assert (
        "<td>Crank length</td><td>not recorded</td><td>not recorded</td><td>no change</td>" in html
    )
    assert "<td>Saddle model</td><td>Argo</td><td>Argo</td><td>no change</td>" in html
    assert "<td>Test power</td><td>180 W</td><td>200 W</td><td>+20 W</td>" in html
    for metric in Metric:
        if metric not in (Metric.ANKLE_RANGE, Metric.KOPS):
            row = f"<td>{metric.value}</td><td>10.0°</td><td>9.5°</td><td>-0.5°</td>"
            assert row in html, metric
    assert "<td>KOPS offset</td><td>10.0 mm</td><td>9.5 mm</td><td>-0.5 mm</td>" in html
    # A test from before ankle range was measured.
    assert "<td>Ankle range</td><td>not measured</td><td>9.5°</td><td></td>" in html
    assert "Test power differs from the previous test (180 W, now 200 W)" in html
    assert (
        "3 setup fields changed since the previous test (saddle height, stem length, stem angle)"
        in html
    )


def test_a_previous_test_without_usable_strokes_has_no_medians() -> None:
    previous = FitTestSummary(datetime(2026, 12, 7, tzinfo=UTC), BEFORE, MEASURED, metrics={})

    html = render_report(
        CLIP,
        strokes_analysis(detected=20, usable=20),
        CALIBRATION,
        None,
        setup=BEFORE,
        previous=previous,
    )

    assert "<td>Knee angle at BDC</td><td>no usable strokes</td><td>9.5°</td><td></td>" in html


def test_the_comparison_change_matches_the_medians_shown() -> None:
    previous = FitTestSummary(
        datetime(2026, 12, 7, tzinfo=UTC), BEFORE, MEASURED, {Metric.KNEE_BDC: Summary(9.44, 0.0)}
    )
    analysis = strokes_analysis(detected=1, usable=1)
    measured = MeasuredStroke(analysis.usable[0].stroke, dict.fromkeys(Metric, 9.46))
    analysis = dataclasses.replace(analysis, usable=(measured,))

    html = render_report(CLIP, analysis, CALIBRATION, None, setup=BEFORE, previous=previous)

    # 9.44 shows as 9.4 and 9.46 as 9.5: the change reads +0.1, not +0.0 from 0.02.
    assert "<td>Knee angle at BDC</td><td>9.4°</td><td>9.5°</td><td>+0.1°</td>" in html


def test_a_first_test_has_no_comparison() -> None:
    html = render_report(
        CLIP, strokes_analysis(detected=20, usable=20), CALIBRATION, None, setup=BEFORE
    )

    assert "Since the previous test" not in html


def test_a_measured_change_matches_the_values_shown() -> None:
    previous = FitTestSummary(
        datetime(2026, 12, 7, tzinfo=UTC), BEFORE, raised(POINTS, 0.4).measurements, {}
    )
    after = dataclasses.replace(BEFORE, stem_length_mm=110.0)

    html = render_report(
        CLIP,
        strokes_analysis(detected=20, usable=20),
        raised(POINTS, 5.6),
        None,
        setup=after,
        previous=previous,
    )

    # 700.4 shows as 700 and 705.6 as 706: the change reads +6, as does the FR-27 count.
    assert "<td>Saddle height</td><td>700 mm</td><td>706 mm</td><td>+6 mm</td>" in html
    assert "2 setup fields changed since the previous test (saddle height, stem length)" in html


def summary(
    calibration: Calibration = CALIBRATION, setup: Setup = BEFORE, knee: float = 150.0
) -> FitTestSummary:
    return FitTestSummary(
        datetime(2026, 12, 16, 11, 0, tzinfo=UTC),
        setup,
        calibration.measurements,
        {Metric.KNEE_BDC: Summary(knee, 2.0)},
    )


def test_the_same_setup_run_ends_at_the_first_test_that_differs() -> None:
    lowered = summary(raised(POINTS, -6))
    older, newer = summary(knee=150.0), summary(knee=154.0)

    # Latest first, as the bike's tests are read back; the run comes back oldest first.
    run = same_setup_run([newer, older, lowered, summary(knee=140.0)], BEFORE, MEASURED)

    assert run == (older, newer)


def test_the_same_setup_run_compares_each_test_with_this_one() -> None:
    # 4 mm steps: each within click precision of its neighbour, 8 mm from this test.
    four_up, eight_up = summary(raised(POINTS, 4)), summary(raised(POINTS, 8))

    assert same_setup_run([four_up, eight_up], BEFORE, MEASURED) == (four_up,)


@pytest.mark.parametrize(
    ("changes", "same"),
    [
        ({"notes": "Hands on the hoods."}, True),
        ({"camera_distance_mm": 1930.0}, True),
        ({"test_power_w": 185}, True),
        ({"test_power_w": 186}, False),
        ({"test_power_w": 175}, True),
        ({"test_power_w": 174}, False),
        ({"stem_length_mm": 110.0}, False),
    ],
)
def test_the_same_setup_run_counts_fields_as_fr27_and_power_within_5_w(
    changes: dict[str, object], same: bool
) -> None:
    earlier = summary(setup=dataclasses.replace(BEFORE, **changes))  # type: ignore[arg-type]

    assert same_setup_run([earlier], BEFORE, MEASURED) == ((earlier,) if same else ())


def test_the_same_setup_run_reads_no_further_than_the_first_test_that_differs() -> None:
    def latest_first() -> Iterator[FitTestSummary]:
        yield summary(setup=dataclasses.replace(BEFORE, stem_length_mm=110.0))
        raise AssertionError("read past the end of the run")

    assert same_setup_run(latest_first(), BEFORE, MEASURED) == ()


def test_combining_takes_the_median_and_range_of_the_medians_as_shown() -> None:
    run = [summary(knee=149.44), summary(knee=154.0)]

    combined = combine(run, {Metric.KNEE_BDC: 151.0, Metric.KOPS: -28.0})

    assert combined == {
        Metric.KNEE_BDC: Combined(151.0, 149.4, 154.0, 3),
        # No earlier test measured it: this test's own.
        Metric.KOPS: Combined(-28.0, -28.0, -28.0, 1),
    }


@pytest.mark.parametrize(
    ("earlier", "now", "median"),
    [
        (149.0, 154.0, 151.5),  # two tests: the midpoint
        (64.9, 65.0, 65.0),  # 64.95, rounded as reports show it, so it classifies alike
    ],
)
def test_two_tests_combine_to_their_midpoint_as_shown(
    earlier: float, now: float, median: float
) -> None:
    combined = combine([summary(knee=earlier)], {Metric.KNEE_BDC: now})

    assert combined[Metric.KNEE_BDC].median == median


def test_the_report_combines_same_setup_tests() -> None:  # AC-26 amendment
    analysis = strokes_analysis(detected=20, usable=20)
    analysis = dataclasses.replace(
        analysis,
        usable=tuple(MeasuredStroke(m.stroke, {Metric.KNEE_BDC: 149.0}) for m in analysis.usable),
    )
    run = [summary(knee=154.0), summary(knee=151.0)]
    preset = Preset("gravel", "Gravel", {Metric.KNEE_BDC: Range(140, 150)})

    html = render_report(
        CLIP, analysis, CALIBRATION, preset, setup=BEFORE, previous=run[-1], same_setup=run
    )

    assert "<h2>Same setup</h2>" in html
    assert "also tested 2 times just before: 2026-12-16 11:00, 2026-12-16 11:00." in html
    assert (
        # This test alone is within 140-150°; combined, the setup is above it.
        "<td>Knee angle at BDC</td><td>149.0°</td><td>151.0°</td><td>149.0° to 154.0°</td>"
        "<td>3</td><td>140&ndash;150°</td><td>above</td>"
    ) in html
    assert "Same setup as the previous test: these differences are run-to-run variation." in html


def test_without_same_setup_tests_the_report_combines_nothing() -> None:  # AC-26 amendment
    previous = summary(raised(POINTS, -6))

    html = render_report(
        CLIP,
        strokes_analysis(detected=20, usable=20),
        CALIBRATION,
        None,
        setup=BEFORE,
        previous=previous,
    )

    assert "Same setup" not in html
    assert "run-to-run" not in html


HOOD_TOP = dataclasses.replace(CALIBRATION, bar_point=BarPoint.HOOD_TOP)
# The hood tip sits 40 mm ahead of where the palm rests and 10 mm higher.
HOOD_TIP = Calibration({**POINTS, Point.BAR: (1040.0, 890.0)}, wheelbase_mm=1000, frame_s=1.0)


def test_reach_and_drop_clicked_at_different_points_are_not_compared() -> None:
    # AC-10 amendment (FR-7)
    previous = FitTestSummary(datetime(2026, 12, 16, tzinfo=UTC), BEFORE, HOOD_TOP.measurements, {})

    html = render_report(
        CLIP,
        strokes_analysis(detected=20, usable=20),
        HOOD_TIP,
        None,
        setup=dataclasses.replace(BEFORE, stem_length_mm=110.0),
        previous=previous,
    )

    assert (
        "<td>Saddle-to-hood reach</td><td>500 mm</td><td>540 mm</td>"
        "<td>not comparable (hood tip now)</td>"
    ) in html
    assert (
        "<td>Saddle-to-hood drop</td><td>85 mm</td><td>75 mm</td>"
        "<td>not comparable (hood tip now)</td>"
    ) in html
    assert "<dt>Saddle-to-hood reach</dt><dd>540 mm, to the hood tip</dd>" in html
    # Only the stem counts as a change.
    assert "setup fields changed" not in html
    assert (
        changed_position_fields(BEFORE, BEFORE, HOOD_TOP.measurements, HOOD_TIP.measurements) == []
    )
    assert same_setup_run([previous], BEFORE, HOOD_TIP.measurements) == (previous,)


def test_an_older_test_reports_reach_to_the_top_of_the_hood() -> None:
    html = render_report(CLIP, strokes_analysis(detected=20, usable=20), HOOD_TOP, None)

    assert "<dt>Saddle-to-hood reach</dt><dd>500 mm, to the top of the hood</dd>" in html
