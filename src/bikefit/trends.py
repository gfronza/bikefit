"""FR-28: each metric's median across a bike's tests, as an offline HTML page."""

import math
from collections.abc import Mapping, Sequence
from datetime import datetime
from html import escape

from bikefit.metrics import Metric, Summary

WIDTH, HEIGHT = 640, 180
LEFT, RIGHT, TOP, BOTTOM = 60, 20, 16, 30

type History = Sequence[tuple[datetime, Mapping[Metric, Summary]]]


def render_trends(bike_name: str, history: History) -> str:
    """One chart per metric, a point per test in test order; tests without the metric are
    left out of its chart."""
    charts = "\n".join(
        f"<h2>{escape(metric.value)}</h2>\n{_chart(metric, history)}" for metric in Metric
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
text {{ font-size: 12px; fill: #555; }}
</style>
</head>
<body>
<h1>{title}</h1>
<p>Median of each metric, one point per test, oldest first.</p>
{charts}
</body>
</html>
"""


def _chart(metric: Metric, history: History) -> str:
    points = [
        (index, created_at, metrics[metric].median)
        for index, (created_at, metrics) in enumerate(history)
        if metric in metrics
    ]
    if not points:
        return "<p>No test has a value yet.</p>"
    low, high = min(p[2] for p in points), max(p[2] for p in points)
    pad = max(1.0, (high - low) * 0.1)
    # Whole-degree bounds, so the axis labels name the chart's edges exactly.
    low, high = math.floor(low - pad), math.ceil(high + pad)
    span = max(len(history) - 1, 1)

    def x(index: int) -> float:
        if len(history) == 1:
            return LEFT + (WIDTH - LEFT - RIGHT) / 2
        return LEFT + (WIDTH - LEFT - RIGHT) * index / span

    def y(value: float) -> float:
        return TOP + (HEIGHT - TOP - BOTTOM) * (high - value) / (high - low)

    line = " ".join(f"{x(i):.1f},{y(v):.1f}" for i, _, v in points)
    dots = "\n".join(
        f'<circle cx="{x(i):.1f}" cy="{y(v):.1f}" r="4">'
        f"<title>{created_at:%Y-%m-%d %H:%M}: {v:.1f}°</title></circle>"
        for i, created_at, v in points
    )
    first, last = history[0][0], history[-1][0]
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}" '
        f'role="img" aria-label="{escape(metric.value)} by test">\n'
        f'<text x="4" y="{TOP + 4}">{high:.0f}°</text>\n'
        f'<text x="4" y="{HEIGHT - BOTTOM}">{low:.0f}°</text>\n'
        f'<text x="{LEFT}" y="{HEIGHT - 8}">{first:%Y-%m-%d}</text>\n'
        f'<text x="{WIDTH - RIGHT}" y="{HEIGHT - 8}" text-anchor="end">{last:%Y-%m-%d}</text>\n'
        f'<polyline points="{line}"/>\n{dots}\n</svg>'
    )
