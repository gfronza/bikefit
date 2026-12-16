"""FR-26 amendment: up to 3 tests of one bike side by side, oldest first."""

from collections.abc import Sequence
from dataclasses import dataclass
from html import escape
from itertools import pairwise

from bikefit.analysis import KeyFrame
from bikefit.comparison import (
    MEASURED_FIELDS,
    SETUP_FIELDS,
    FitTestSummary,
    measured_change,
    not_comparable,
    power_mismatch_warning,
)
from bikefit.metrics import Metric
from bikefit.presets import Preset
from bikefit.report import figure, median_change, median_text, setup_change, setup_value

MAX_TESTS = 3
KEY_POSITIONS = ("BDC", "TDC", "3 o'clock")


@dataclass(frozen=True, slots=True)
class Column:
    test: FitTestSummary
    pictures: tuple[KeyFrame, ...]


def render_side_by_side(bike_name: str, columns: Sequence[Column], preset: Preset | None) -> str:
    """One column per test, oldest first; each after the first shows its changes from the
    column to its left."""
    if not 2 <= len(columns) <= MAX_TESTS:
        raise ValueError(f"side by side takes 2 to {MAX_TESTS} tests, got {len(columns)}")
    ordered = sorted(columns, key=lambda column: column.test.created_at)
    tests = [column.test for column in ordered]
    pairs: Pairs = [(None, tests[0]), *pairwise(tests)]
    warnings = []
    for earlier, later in pairwise(tests):
        # The test to the left need not be the one just before it.
        reference = f"the {earlier.created_at:%Y-%m-%d %H:%M} test"
        if (warning := power_mismatch_warning(earlier.setup, later.setup, reference)) is not None:
            warnings.append(f"{later.created_at:%Y-%m-%d %H:%M}: {warning}")
    header = "".join(f"<th>{test.created_at:%Y-%m-%d %H:%M}</th>" for test in tests)
    rows = "\n".join(
        [
            *(_measured_row(name, label, pairs) for name, label in MEASURED_FIELDS.items()),
            *(_setup_row(name, label, unit, pairs) for name, (label, unit) in SETUP_FIELDS.items()),
            *(_metric_row(metric, pairs, preset) for metric in Metric),
        ]
    )
    pictures = "\n".join(
        "<tr><th>"
        + escape(label)
        + "</th>"
        + "".join(f"<td>{_picture(column, label)}</td>" for column in ordered)
        + "</tr>"
        for label in KEY_POSITIONS
    )
    title = escape(f"{bike_name}: tests side by side")
    targets = "" if preset is None else f" Targets are from the {escape(preset.name)} preset."
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>{title}</title>
<style>
body {{ font-family: -apple-system, system-ui, sans-serif; margin: 2rem; }}
table {{ border-collapse: collapse; }}
th, td {{ padding: 0.2rem 0.8rem; text-align: right; white-space: pre-line; vertical-align: top; }}
th:first-child, td:first-child {{ text-align: left; }}
figure {{ margin: 0; }}
img {{ width: 28vw; }}
.flag {{ padding: 0.5rem 0.8rem; background: #fff3cd; border-left: 4px solid #d39e00; }}
</style>
</head>
<body>
<h1>{title}</h1>
{"".join(f'<p class="flag">{escape(warning)}</p>' for warning in warnings)}
<p>Oldest first. Each test after the first shows its change from the one to its left.{targets}</p>
<table><tr><th></th>{header}</tr>
{rows}
</table>
<h2>Key positions</h2>
<table><tr><th></th>{header}</tr>
{pictures}
</table>
</body>
</html>
"""


type Pairs = list[tuple[FitTestSummary | None, FitTestSummary]]


def _row(label: str, cells: list[str]) -> str:
    return (
        f"<tr><td>{escape(label)}</td>" + "".join(f"<td>{escape(c)}</td>" for c in cells) + "</tr>"
    )


def _measured_row(name: str, label: str, pairs: Pairs) -> str:
    def cell(earlier: FitTestSummary | None, later: FitTestSummary) -> str:
        now = round(getattr(later.measurements, name))
        if earlier is None:
            return f"{now} mm"
        change = measured_change(name, earlier.measurements, later.measurements)
        if change is None:
            return f"{now} mm\n{not_comparable(later.measurements)}"
        return f"{now} mm\n{change:+d} mm"

    return _row(label, [cell(earlier, later) for earlier, later in pairs])


def _setup_row(name: str, label: str, unit: str, pairs: Pairs) -> str:
    def cell(earlier: FitTestSummary | None, later: FitTestSummary) -> str:
        now = getattr(later.setup, name)
        if earlier is None:
            return setup_value(now, unit)
        return f"{setup_value(now, unit)}\n{setup_change(getattr(earlier.setup, name), now, unit)}"

    return _row(label, [cell(earlier, later) for earlier, later in pairs])


def _metric_row(metric: Metric, pairs: Pairs, preset: Preset | None) -> str:
    target = None if preset is None else preset.ranges.get(metric)

    def cell(earlier: FitTestSummary | None, later: FitTestSummary) -> str:
        summary = later.metrics.get(metric)
        text = median_text(metric, summary, bool(later.metrics))
        if target is not None and summary is not None:
            # Classify the median as shown, as the report does.
            text += f" ({target.classify(round(summary.median, 1)).value})"
        if earlier is not None and (
            change := median_change(
                metric, earlier.metrics.get(metric), None if summary is None else summary.median
            )
        ):
            text += "\n" + change
        return text

    label = metric.value
    if target is not None:
        label += f" (target {target.low:g} to {target.high:g}{metric.suffix})"
    return _row(label, [cell(earlier, later) for earlier, later in pairs])


def _picture(column: Column, label: str) -> str:
    found = [frame for frame in column.pictures if frame.label == label]
    if not found:
        return "no picture"
    frame = found[0]
    return figure(f"{frame.label}, {frame.timestamp_s:.2f} s", frame.jpeg)
