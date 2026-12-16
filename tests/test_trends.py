import re
import xml.etree.ElementTree as ET
from datetime import UTC, datetime

import pytest

from bikefit.metrics import Metric, Summary
from bikefit.presets import Preset, Range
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
        if c.attrib.get("class") != "hit"
    ]


def labels(svg: ET.Element) -> list[str]:
    """The axis labels: chart edges and dates."""
    return [t.text or "" for t in svg.iter(f"{SVG}text") if t.attrib.get("class") != "value"]


def values(svg: ET.Element) -> list[tuple[float, float, str]]:
    """The value printed over each point."""
    return [
        (float(t.attrib["x"]), float(t.attrib["y"]), t.text or "")
        for t in svg.iter(f"{SVG}text")
        if t.attrib.get("class") == "value"
    ]


def test_each_metric_has_a_point_per_test_in_test_order() -> None:  # AC-28
    knees = [150.0, 148.5, 152.0, 149.0, 151.5]
    history = [
        (
            datetime(2026, 12, day, 9, 0, tzinfo=UTC),
            {metric: Summary(knee - i, 1.0) for i, metric in enumerate(Metric)},
        )
        for day, knee in zip(range(1, 6), knees, strict=True)
    ]

    found = charts(render_trends("Terravox", history, None))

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

    found = charts(render_trends("Terravox", history, None))

    first, last = points(found[Metric.KNEE_BDC.value])
    assert first[2].startswith("2026-12-01") and last[2].startswith("2026-12-03")
    assert last[0] - first[0] > 500  # the empty test still takes its place in between
    assert Metric.TORSO.value not in found


def test_a_single_test_shows_one_point() -> None:
    history = [(datetime(2026, 12, 1, tzinfo=UTC), {Metric.KNEE_BDC: Summary(150.0, 1.0)})]

    html = render_trends("Terravox", history, None)

    knee = charts(html)[Metric.KNEE_BDC.value]
    assert len(points(knee)) == 1
    assert [text for _, _, text in values(knee)] == ["150.0°"]
    assert "crowded" not in knee.attrib.get("class", "")


def test_the_page_is_self_contained_and_escapes_the_bike_name() -> None:  # FR-25 offline
    history = [(datetime(2026, 12, 1, tzinfo=UTC), {Metric.KNEE_BDC: Summary(150.0, 1.0)})]

    html = render_trends("<b>Road</b>", history, None)

    assert "<title>Trends for &lt;b&gt;Road&lt;/b&gt;</title>" in html
    assert re.findall(r"(?:src|href)=", html) == []


def bands(svg: ET.Element) -> list[tuple[str, str]]:
    return [(r.attrib["y"], r.attrib["height"]) for r in svg.iter(f"{SVG}rect")]


def test_each_chart_shades_its_target_range() -> None:  # AC-28 amendment
    preset = Preset("gravel", "", {Metric.KNEE_BDC: Range(140, 150)})
    history = [
        (
            datetime(2026, 12, day, 9, 0, tzinfo=UTC),
            {metric: Summary(knee, 1.0) for metric in Metric},
        )
        for day, knee in zip(range(1, 6), [150.0, 148.5, 152.0, 149.0, 151.5], strict=True)
    ]

    html = render_trends("Terravox", history, preset)

    found = charts(html)
    knee = found[Metric.KNEE_BDC.value]
    # The scale widens to show the whole band: 140 to 152, padded to 138 to 154.
    assert labels(knee)[:2] == ["154°", "138°"]
    assert bands(knee) == [("49.5", "83.8")]  # 150° down to 140°
    tags = [child.tag for child in knee]
    assert tags.index(f"{SVG}rect") < tags.index(f"{SVG}g")  # under the points, not over them
    assert '<h2>Knee angle at BDC</h2>\n<p class="target">Target 140 to 150°</p>' in html
    assert "target range from the gravel preset" in html
    elbow = found[Metric.ELBOW.value]  # no range in this preset
    assert bands(elbow) == []
    assert labels(elbow)[:2] == ["153°", "147°"]
    assert "<h2>Elbow angle (stroke mean)</h2>\n<svg" in html


def test_without_a_preset_no_chart_is_shaded() -> None:
    history = [(datetime(2026, 12, 1, 9, 0, tzinfo=UTC), {Metric.KNEE_BDC: Summary(145, 1.0)})]

    html = render_trends("Terravox", history, None)

    assert all(bands(svg) == [] for svg in charts(html).values())
    assert '<p class="target">' not in html
    assert "target range from" not in html


def test_each_point_shows_its_value_above_it() -> None:
    history = [
        (datetime(2026, 12, day, 9, 0, tzinfo=UTC), {Metric.KNEE_BDC: Summary(knee, 1.0)})
        for day, knee in zip(range(1, 4), [146.04, 141.5, 150.0], strict=True)
    ]

    knee = charts(render_trends("Terravox", history, None))[Metric.KNEE_BDC.value]

    shown = values(knee)
    assert [text for _, _, text in shown] == ["146.0°", "141.5°", "150.0°"]
    for (vx, vy, _), (px, py, _) in zip(shown, points(knee), strict=True):
        assert vx == px  # centred
        assert vy == pytest.approx(py - 8, abs=0.05)  # just above
    assert {
        t.attrib["text-anchor"] for t in knee.iter(f"{SVG}text") if t.attrib.get("class") == "value"
    } == {"middle"}


def test_the_kops_chart_is_in_mm() -> None:  # FR-18
    preset = Preset("gravel", "", {Metric.KOPS: Range(-10, 10)})
    history = [
        (datetime(2026, 12, day, 9, 0, tzinfo=UTC), {Metric.KOPS: Summary(kops, 1.0)})
        for day, kops in zip(range(1, 3), [12.0, -4.5], strict=True)
    ]

    html = render_trends("Terravox", history, preset)

    kops = charts(html)[Metric.KOPS.value]
    assert [text for _, _, text in values(kops)] == ["12.0 mm", "-4.5 mm"]
    assert [title for _, _, title in points(kops)] == [
        "2026-12-01 09:00: 12.0 mm",
        "2026-12-02 09:00: -4.5 mm",
    ]
    assert labels(kops)[:2] == ["15 mm", "-13 mm"]  # -10 to 12, padded by 2.2
    assert '<p class="target">Target -10 to 10 mm</p>' in html


def test_crowded_charts_show_each_value_on_hover() -> None:
    history = [
        (datetime(2026, 12, 1, 9, 0, tzinfo=UTC), {Metric.KNEE_BDC: Summary(140.0 + i, 1.0)})
        for i in range(16)  # 560 px across 15 gaps: 37 px apart, under the 40 px a label needs
    ]

    html = render_trends("Terravox", history, None)

    knee = charts(html)[Metric.KNEE_BDC.value]
    assert knee.attrib["class"] == "crowded"
    assert "svg.crowded text.value { visibility: hidden; }" in html
    assert "svg.crowded g.point:hover text.value { visibility: visible; }" in html
    # Each value sits in its point's hover group, beside a wide invisible hit circle.
    for group, value in zip(knee.iter(f"{SVG}g"), range(140, 156), strict=True):
        assert group.attrib["class"] == "point"
        assert [c.attrib.get("class") for c in group.iter(f"{SVG}circle")] == ["hit", None]
        assert group.findtext(f"{SVG}text") == f"{value:.1f}°"


def test_a_one_value_target_still_shows_a_band() -> None:
    preset = Preset("custom", "", {Metric.TORSO: Range(50, 50)})
    history = [(datetime(2026, 12, 1, tzinfo=UTC), {Metric.TORSO: Summary(48.0, 1.0)})]

    torso = charts(render_trends("Terravox", history, preset))[Metric.TORSO.value]

    assert bands(torso) == [("48.5", "2.0")]  # centred on 50°, at y = 49.5
