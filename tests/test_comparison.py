import dataclasses
from datetime import UTC, datetime
from pathlib import Path

import pytest
from test_report import strokes_analysis

from bikefit.analysis import MeasuredStroke
from bikefit.comparison import PreviousTest, multiple_changes_warning, power_mismatch_warning
from bikefit.metrics import Metric, Summary
from bikefit.report import render_report
from bikefit.setup_snapshot import Setup
from bikefit.video import Clip

BEFORE = Setup(
    test_power_w=180, stem_length_mm=100, stem_angle_deg=-6, spacer_stack_mm=20, saddle_model="Argo"
)
CLIP = Clip(path=Path("ride.mov"), fps=240, width=160, height=90, timestamps_s=(0.0, 15.0))


@pytest.mark.parametrize(
    ("changes", "warned"),
    [
        ({}, False),
        ({"stem_length_mm": 110.0}, False),
        ({"test_power_w": 200, "stem_length_mm": 110.0}, False),  # power has its own warning
        ({"notes": "New cleats."}, False),
        ({"stem_length_mm": 110.0, "spacer_stack_mm": 10.0}, True),
        ({"crank_length_mm": 170.0, "saddle_model": "Antares"}, True),  # unset to set counts
        ({"stem_angle_deg": 6.0, "spacer_stack_mm": 10.0}, True),
    ],
)
def test_warns_when_more_than_one_setup_field_changed(
    changes: dict[str, object], warned: bool
) -> None:  # AC-27
    after = dataclasses.replace(BEFORE, **changes)  # type: ignore[arg-type]  # parametrized

    assert (multiple_changes_warning(BEFORE, after) is not None) == warned


def test_the_multiple_change_warning_names_the_fields() -> None:
    after = dataclasses.replace(BEFORE, stem_length_mm=110.0, spacer_stack_mm=10.0)

    assert multiple_changes_warning(BEFORE, after) == (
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
    previous = PreviousTest(
        created_at=datetime(2026, 12, 7, 18, 5, tzinfo=UTC),
        setup=BEFORE,
        metrics={m: Summary(10.0, 1.0) for m in Metric if m is not Metric.ANKLE_RANGE},
    )
    after = dataclasses.replace(
        BEFORE, test_power_w=200, stem_length_mm=106.0, stem_angle_deg=6.0, notes="New cleats."
    )
    # Every metric's median is 9.5 over strokes 0-19.

    html = render_report(
        CLIP, strokes_analysis(detected=20, usable=20), None, None, setup=after, previous=previous
    )

    assert "<h2>Since the previous test</h2>" in html
    assert "<p>Previous test: 2026-12-07 18:05.</p>" in html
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
        if metric is not Metric.ANKLE_RANGE:
            row = f"<td>{metric.value}</td><td>10.0°</td><td>9.5°</td><td>-0.5°</td>"
            assert row in html, metric
    assert "<td>Ankle range</td><td>no usable strokes</td><td>9.5°</td><td></td>" in html
    assert "Test power differs from the previous test (180 W, now 200 W)" in html
    assert "2 setup fields changed since the previous test (stem length, stem angle)" in html


def test_the_comparison_change_matches_the_medians_shown() -> None:
    previous = PreviousTest(
        datetime(2026, 12, 7, tzinfo=UTC), BEFORE, {Metric.KNEE_BDC: Summary(9.44, 0.0)}
    )
    analysis = strokes_analysis(detected=1, usable=1)
    measured = MeasuredStroke(analysis.usable[0].stroke, dict.fromkeys(Metric, 9.46))
    analysis = dataclasses.replace(analysis, usable=(measured,))

    html = render_report(CLIP, analysis, None, None, setup=BEFORE, previous=previous)

    # 9.44 shows as 9.4 and 9.46 as 9.5: the change reads +0.1, not +0.0 from 0.02.
    assert "<td>Knee angle at BDC</td><td>9.4°</td><td>9.5°</td><td>+0.1°</td>" in html


def test_a_first_test_has_no_comparison() -> None:
    html = render_report(CLIP, strokes_analysis(detected=20, usable=20), None, None, setup=BEFORE)

    assert "Since the previous test" not in html
