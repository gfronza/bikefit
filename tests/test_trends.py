import re
import xml.etree.ElementTree as ET
from datetime import UTC, datetime

import pytest

from bikefit.metrics import Metric, Summary
from bikefit.trends import BOTTOM, HEIGHT, TOP, render_trends

SVG = "{http://www.w3.org/2000/svg}"


def charts(html: str) -> dict[str, ET.Element]:
    """Each metric's chart, by the metric named in its label."""
    found = {}
    for block in re.findall(r"<svg .*?</svg>", html, re.DOTALL):
        svg = ET.fromstring(block)
        found[svg.attrib["aria-label"].removesuffix(" by test")] = svg
    return found


def points(svg: ET.Element) -> list[tuple[float, float, str]]:
    return [
        (float(c.attrib["cx"]), float(c.attrib["cy"]), c.findtext(f"{SVG}title") or "")
        for c in svg.iter(f"{SVG}circle")
    ]


def labels(svg: ET.Element) -> list[str]:
    return [text.text or "" for text in svg.iter(f"{SVG}text")]


def test_each_metric_has_a_point_per_test_in_test_order() -> None:  # AC-28
    knees = [150.0, 148.5, 152.0, 149.0, 151.5]
    history = [
        (
            datetime(2026, 12, day, 9, 0, tzinfo=UTC),
            {metric: Summary(knee - i, 1.0) for i, metric in enumerate(Metric)},
        )
        for day, knee in zip(range(1, 6), knees, strict=True)
    ]

    found = charts(render_trends("Terravox", history))

    assert set(found) == {metric.value for metric in Metric}
    for metric in Metric:
        shown = points(found[metric.value])
        assert len(shown) == 5, metric
        assert [x for x, _, _ in shown] == sorted(x for x, _, _ in shown)
    knee = points(found[Metric.KNEE_BDC.value])
    assert [title for _, _, title in knee] == [
        f"2026-12-0{day} 09:00: {value:.1f}°" for day, value in zip(range(1, 6), knees, strict=True)
    ]
    # Higher values sit higher on the chart (smaller y).
    ys = [y for _, y, _ in knee]
    assert ys[2] < ys[4] < ys[0] < ys[3] < ys[1]
    # The axis names the chart's whole-degree edges and the first and last test dates.
    assert labels(found[Metric.KNEE_BDC.value]) == ["153°", "147°", "2026-12-01", "2026-12-05"]
    top, bottom = TOP, HEIGHT - BOTTOM
    assert min(ys) - top == pytest.approx(1 / 6 * (bottom - top), abs=0.1)
    assert bottom - max(ys) == pytest.approx(1.5 / 6 * (bottom - top), abs=0.1)


def test_a_test_without_a_metric_leaves_a_gap_in_its_place() -> None:
    history = [
        (datetime(2026, 12, 1, tzinfo=UTC), {Metric.KNEE_BDC: Summary(150.0, 1.0)}),
        (datetime(2026, 12, 2, tzinfo=UTC), {}),
        (datetime(2026, 12, 3, tzinfo=UTC), {Metric.KNEE_BDC: Summary(148.0, 1.0)}),
    ]

    found = charts(render_trends("Terravox", history))

    first, last = points(found[Metric.KNEE_BDC.value])
    assert first[2].startswith("2026-12-01") and last[2].startswith("2026-12-03")
    assert last[0] - first[0] > 500  # the empty test still takes its place in between
    assert Metric.TORSO.value not in found


def test_a_single_test_shows_one_point() -> None:
    history = [(datetime(2026, 12, 1, tzinfo=UTC), {Metric.KNEE_BDC: Summary(150.0, 1.0)})]

    html = render_trends("Terravox", history)

    assert len(points(charts(html)[Metric.KNEE_BDC.value])) == 1


def test_the_page_is_self_contained_and_escapes_the_bike_name() -> None:  # FR-25 offline
    history = [(datetime(2026, 12, 1, tzinfo=UTC), {Metric.KNEE_BDC: Summary(150.0, 1.0)})]

    html = render_trends("<b>Road</b>", history)

    assert "<title>Trends for &lt;b&gt;Road&lt;/b&gt;</title>" in html
    assert re.findall(r"(?:src|href)=", html) == []
