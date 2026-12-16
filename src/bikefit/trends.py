"""FR-28: each metric's median across a bike's tests, as an offline HTML page."""

import math
from collections.abc import Mapping, Sequence
from datetime import datetime
from html import escape

from bikefit.metrics import Metric, Summary
from bikefit.presets import Preset, Range

WIDTH, HEIGHT = 640, 180
LEFT, RIGHT, TOP, BOTTOM = 60, 20, 16, 30
# Closer than this, value labels over the points would overlap, so each shows only on hover.
MIN_LABEL_GAP = 40
# A one-value target (low == high) still needs a visible band.
MIN_BAND_PX = 2.0

type History = Sequence[tuple[datetime, Mapping[Metric, Summary]]]


def render_trends(bike_name: str, history: History, preset: Preset | None) -> str:
    """One chart per metric, a point per test in test order, over the preset's target range;
    tests without the metric are left out of its chart."""
    charts = "\n".join(_section(metric, history, preset) for metric in Metric)
    targets = (
        ""
        if preset is None
        else f" The green band is the target range from the {escape(preset.name)} preset."
    )
    title = escape(f"Trends for {bike_name}")
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>{title}</title>
<style>
body {{ font-family: -apple-system, sans-serif; margin: 2em; color: #222; }}
svg {{ display: block; }}
polyline {{ fill: none; stroke: #2563eb; stroke-width: 2; }}
circle {{ fill: #2563eb; }}
circle.hit {{ fill: #2563eb; fill-opacity: 0; }}
rect {{ fill: #16a34a; fill-opacity: 0.15; pointer-events: none; }}
p.target {{ margin-top: -0.5em; color: #555; }}
text {{ font-size: 12px; fill: #555; }}
text.value {{ font-size: 11px; fill: #1e3a8a; }}
svg.crowded text.value {{ visibility: hidden; }}
svg.crowded g.point:hover text.value {{ visibility: visible; }}
</style>
</head>
<body>
<h1>{title}</h1>
<p>Median of each metric, one point per test, oldest first.{targets}</p>
{charts}
</body>
</html>
"""


def _section(metric: Metric, history: History, preset: Preset | None) -> str:
    target = None if preset is None else preset.ranges.get(metric)
    named = (
        ""
        if target is None
        else f'<p class="target">Target {target.low:g} to {target.high:g}{metric.suffix}</p>\n'
    )
    return f"<h2>{escape(metric.value)}</h2>\n{named}{_chart(metric, history, target)}"


def _chart(metric: Metric, history: History, target: Range | None) -> str:
    points = [
        (index, created_at, metrics[metric].median)
        for index, (created_at, metrics) in enumerate(history)
        if metric in metrics
    ]
    if not points:
        return "<p>No test has a value yet.</p>"
    values = [p[2] for p in points] + ([] if target is None else [target.low, target.high])
    low, high = min(values), max(values)
    pad = max(1.0, (high - low) * 0.1)
    # Whole-unit bounds, so the axis labels name the chart's edges exactly.
    low, high = math.floor(low - pad), math.ceil(high + pad)
    span = max(len(history) - 1, 1)

    def x(index: int) -> float:
        if len(history) == 1:
            return LEFT + (WIDTH - LEFT - RIGHT) / 2
        return LEFT + (WIDTH - LEFT - RIGHT) * index / span

    def y(value: float) -> float:
        return TOP + (HEIGHT - TOP - BOTTOM) * (high - value) / (high - low)

    band = "" if target is None else _band(y(target.low), y(target.high))
    line = " ".join(f"{x(i):.1f},{y(v):.1f}" for i, _, v in points)
    # Each point carries its value; a wider invisible circle makes it easy to hover.
    dots = "\n".join(
        f'<g class="point"><circle class="hit" cx="{x(i):.1f}" cy="{y(v):.1f}" r="12"/>'
        f'<circle cx="{x(i):.1f}" cy="{y(v):.1f}" r="4">'
        f"<title>{created_at:%Y-%m-%d %H:%M}: {metric.shown(v)}</title></circle>"
        f'<text class="value" x="{x(i):.1f}" y="{y(v) - 8:.1f}" text-anchor="middle">'
        f"{metric.shown(v)}</text></g>"
        for i, created_at, v in points
    )
    crowded = len(history) > 1 and (WIDTH - LEFT - RIGHT) / span < MIN_LABEL_GAP
    first, last = history[0][0], history[-1][0]
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}" '
        f"{'class="crowded" ' if crowded else ''}"
        f'role="img" aria-label="{escape(metric.value)} by test">\n'
        f'<text x="4" y="{TOP + 4}">{high:.0f}{metric.suffix}</text>\n'
        f'<text x="4" y="{HEIGHT - BOTTOM}">{low:.0f}{metric.suffix}</text>\n'
        f'<text x="{LEFT}" y="{HEIGHT - 8}">{first:%Y-%m-%d}</text>\n'
        f'<text x="{WIDTH - RIGHT}" y="{HEIGHT - 8}" text-anchor="end">{last:%Y-%m-%d}</text>\n'
        f'{band}<polyline points="{line}"/>\n{dots}\n</svg>'
    )


def _band(low_y: float, high_y: float) -> str:
    """The target range from `high_y` (top) down to `low_y`, never thinner than MIN_BAND_PX."""
    height = max(low_y - high_y, MIN_BAND_PX)
    top = (low_y + high_y - height) / 2
    return (
        f'<rect x="{LEFT}" y="{top:.1f}" width="{WIDTH - LEFT - RIGHT}" height="{height:.1f}"/>\n'
    )
