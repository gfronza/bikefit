import dataclasses
from datetime import UTC, datetime, timedelta

import pytest
from test_comparison import BEFORE, POINTS, raised

from bikefit.analysis import KeyFrame
from bikefit.calibration import BarPoint
from bikefit.comparison import FitTestSummary
from bikefit.metrics import Metric, Summary
from bikefit.presets import Preset, Range
from bikefit.side_by_side import Column, render_side_by_side

FIRST = datetime(2026, 12, 15, 9, 0, tzinfo=UTC)
PICTURES = (
    KeyFrame("BDC", 1.0, b"b"),
    KeyFrame("TDC", 1.25, b"t"),
    KeyFrame("3 o'clock", 1.5, b"3"),
)


def column(day: int, saddle_mm: float, knee: float, **setup: object) -> Column:
    test = FitTestSummary(
        FIRST + timedelta(days=day),
        dataclasses.replace(BEFORE, **setup),  # type: ignore[arg-type]  # keyword fixtures
        raised(POINTS, saddle_mm).measurements,
        {metric: Summary(knee, 2.0) for metric in Metric},
    )
    return Column(test, PICTURES)


def cells(html: str, label: str) -> list[str]:
    """The cells of the row named `label`, without the label."""
    row = html.split(f"<tr><td>{label}</td>")[1].split("</tr>")[0]
    return row.removeprefix("<td>").removesuffix("</td>").split("</td><td>")


def test_three_tests_sit_oldest_first_each_with_its_change_and_pictures() -> None:  # AC-26
    columns = [column(2, 12, 146.0), column(0, 0, 140.0), column(1, 6, 143.5)]

    html = render_side_by_side("Terravox", columns, None)

    assert "<th>2026-12-15 09:00</th><th>2026-12-16 09:00</th><th>2026-12-17 09:00</th>" in html
    assert cells(html, "Saddle height") == ["700 mm", "706 mm\n+6 mm", "712 mm\n+6 mm"]
    assert cells(html, "Knee angle at BDC") == ["140.0°", "143.5°\n+3.5°", "146.0°\n+2.5°"]
    assert cells(html, "KOPS offset") == ["140.0 mm", "143.5 mm\n+3.5 mm", "146.0 mm\n+2.5 mm"]
    assert cells(html, "Stem length") == ["100 mm", "100 mm\nno change", "100 mm\nno change"]
    for label in ("BDC, 1.00 s", "TDC, 1.25 s", "3 o&#x27;clock, 1.50 s"):
        assert html.count(f"<figcaption>{label}</figcaption>") == 3, label


def test_each_median_is_classified_against_its_target() -> None:
    preset = Preset("gravel", "", {Metric.KNEE_BDC: Range(140, 145)})

    html = render_side_by_side("Terravox", [column(0, 0, 140.0), column(1, 0, 146.0)], preset)

    assert cells(html, "Knee angle at BDC (target 140 to 145°)") == [
        "140.0° (within)",
        "146.0° (above)\n+6.0°",
    ]
    assert "Targets are from the gravel preset." in html


def test_a_power_change_from_the_test_to_the_left_is_flagged() -> None:  # FR-22.b
    columns = [
        column(0, 0, 140.0),
        column(1, 0, 140.0, test_power_w=200),
        column(2, 0, 140.0, test_power_w=200),
    ]

    html = render_side_by_side("Terravox", columns, None)

    assert html.count('<p class="flag">') == 1
    assert (
        "2026-12-16 09:00: Test power differs from the 2026-12-15 09:00 test (180 W, now 200 W)"
        in html
    )


def test_a_test_without_a_metric_or_pictures_says_so() -> None:
    older = column(0, 0, 140.0)
    older = Column(
        dataclasses.replace(
            older.test,
            metrics={m: s for m, s in older.test.metrics.items() if m is not Metric.KOPS},
        ),
        (),
    )

    html = render_side_by_side("Terravox", [older, column(1, 0, 141.0)], None)

    assert cells(html, "KOPS offset") == ["not measured", "141.0 mm"]
    assert "<tr><th>BDC</th><td>no picture</td><td><figure>" in html


@pytest.mark.parametrize("count", [1, 4])
def test_side_by_side_takes_two_to_three_tests(count: int) -> None:
    with pytest.raises(ValueError, match=f"side by side takes 2 to 3 tests, got {count}"):
        render_side_by_side("Terravox", [column(day, 0, 140.0) for day in range(count)], None)


def test_reach_clicked_at_a_different_point_is_not_compared() -> None:  # FR-7 amendment
    hood_top = dataclasses.replace(raised(POINTS, 0), bar_point=BarPoint.HOOD_TOP).measurements
    first = column(0, 0, 140.0)
    first = Column(dataclasses.replace(first.test, measurements=hood_top), PICTURES)

    html = render_side_by_side("Terravox", [first, column(1, 0, 140.0)], None)

    assert cells(html, "Saddle-to-hood reach") == [
        "500 mm",
        "500 mm\nnot comparable (hood tip now)",
    ]
    assert cells(html, "Saddle height") == ["700 mm", "700 mm\n+0 mm"]
