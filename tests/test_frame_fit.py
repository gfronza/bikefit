import json
from datetime import UTC, datetime
from typing import Any

import pytest
from test_recommendations import MODEL, FakeClaude, streamed

from bikefit.bar_position import BarPosition, Cockpit, bar_position
from bikefit.bike import Bike, Geometry
from bikefit.calibration import BikeMeasurements
from bikefit.claude import Outcome, save_api_key
from bikefit.errors import BikeError
from bikefit.frame_fit import (
    SCHEMA,
    SYSTEM,
    FrameFit,
    TradeOffs,
    bar_from_bb,
    explain_fit,
    fit_frame,
    fit_onto,
    render_frame_fit,
)
from bikefit.setup_snapshot import Setup
from bikefit.tracking import Side

NOW = datetime(2026, 12, 14, 9, 30, tzinfo=UTC)
CURRENT = Geometry(stack_mm=600, reach_mm=400, head_tube_angle_deg=73)
COCKPIT = Cockpit(100, -6, 20)
BAR = bar_from_bb(CURRENT, COCKPIT)  # (492.3, 638.2)
NEW = Geometry(stack_mm=650, reach_mm=420, head_tube_angle_deg=71)


def test_the_bar_from_the_bb_adds_the_frames_stack_and_reach() -> None:
    # AC-30's cockpit puts the bar (82.5, 36.3) from the head tube top.
    bar = bar_from_bb(CURRENT, Cockpit(90, -6, 20))

    assert (bar.forward_mm, bar.up_mm) == pytest.approx((482.5, 636.3), abs=0.1)


def test_a_frame_without_stack_reach_or_head_tube_angle_cant_place_the_bar() -> None:
    with pytest.raises(BikeError, match="the frame needs its stack, reach and head tube angle"):
        bar_from_bb(Geometry(stack_mm=600, reach_mm=400), COCKPIT)


def test_a_frame_a_stock_stem_fits_exactly_reproduces_the_position() -> None:  # AC-31
    wanted = Cockpit(110, -6, 25)
    stem = bar_position(72, wanted)
    frame = Geometry(
        stack_mm=BAR.up_mm - stem.up_mm,
        reach_mm=BAR.forward_mm - stem.forward_mm,
        head_tube_angle_deg=72,
    )

    fit = fit_frame(720, 60, BAR, frame, COCKPIT)

    assert fit.cockpit == wanted
    assert bar_from_bb(frame, fit.cockpit).distance_to(BAR) < 2
    assert fit.remaining_mm == pytest.approx(0, abs=1e-6)
    assert (fit.saddle_height_mm, fit.setback_mm) == (720, 60)  # both from the BB


def test_a_frame_no_stock_stem_fits_reports_the_remaining_distance() -> None:  # AC-31
    fit = fit_frame(720, 60, BAR, NEW, COCKPIT)  # 50 mm more stack than the current frame

    assert fit.cockpit == Cockpit(80, -17, 20)
    assert fit.bar == bar_from_bb(NEW, fit.cockpit)
    assert fit.remaining_mm == pytest.approx(fit.bar.distance_to(BAR))
    assert fit.remaining_mm == pytest.approx(33.51, abs=0.01)


@pytest.mark.parametrize("current", [COCKPIT, Cockpit(110, -6, 75), Cockpit(100, -6, 12.5)])
def test_the_same_frame_keeps_the_same_stem_and_spacers(current: Cockpit) -> None:
    bar = bar_from_bb(CURRENT, current)

    assert fit_frame(720, 60, bar, CURRENT, current).cockpit == current


def test_the_current_parts_stay_when_they_land_within_2_mm() -> None:
    nudged = Geometry(stack_mm=601, reach_mm=401, head_tube_angle_deg=73)

    fit = fit_frame(720, 60, BAR, nudged, COCKPIT)

    assert fit.cockpit == COCKPIT
    assert fit.remaining_mm == pytest.approx(1.41, abs=0.01)


def test_within_2_mm_moving_spacers_beats_a_new_stem() -> None:
    # 5 mm more stack: 5 mm fewer spacers land 1.48 mm off; a -12° stem would land 0.58 mm off.
    taller = Geometry(stack_mm=605, reach_mm=400, head_tube_angle_deg=73)
    current = Cockpit(100, -6, 40)

    fit = fit_frame(720, 60, bar_from_bb(CURRENT, current), taller, current)

    assert fit.cockpit == Cockpit(100, -6, 35)
    assert fit.remaining_mm == pytest.approx(1.48, abs=0.01)


MEASURED = BikeMeasurements(720.4, 60.6, 540.0, 80.2)
FULL_SETUP = Setup(180, stem_length_mm=100, stem_angle_deg=-6, spacer_stack_mm=20)


def test_fit_onto_starts_from_the_tests_own_bike_and_cockpit() -> None:
    current = Bike("Terravox Evo", Side.LEFT, "gravel", CURRENT)
    new = Bike("Next", Side.LEFT, "gravel", NEW)

    now, bar, fit = fit_onto(current, FULL_SETUP, MEASURED, new)

    assert (now, bar) == (COCKPIT, BAR)
    assert fit == fit_frame(720.4, 60.6, BAR, NEW, COCKPIT)


@pytest.mark.parametrize(
    ("setup", "current", "new", "problem"),
    [
        (
            Setup(180, stem_length_mm=100, stem_angle_deg=-6),
            CURRENT,
            NEW,
            "the test needs its stem length, stem angle and spacer stack",
        ),
        (FULL_SETUP, Geometry(stack_mm=600, reach_mm=400), NEW, "Old needs its stack, reach and"),
        (FULL_SETUP, CURRENT, Geometry(reach_mm=420, head_tube_angle_deg=71), "New needs its"),
    ],
)
def test_fit_onto_says_what_is_missing(
    setup: Setup, current: Geometry, new: Geometry, problem: str
) -> None:
    old_bike = Bike("Old", Side.LEFT, "gravel", current)
    new_bike = Bike("New", Side.LEFT, "gravel", new)

    with pytest.raises(BikeError, match=problem):
        fit_onto(old_bike, setup, MEASURED, new_bike)


ANSWER: dict[str, Any] = {
    "summary": "A taller front end.",
    "trade_offs": ["The 70 mm stem quickens the steering.", "Check the steerer <length>."],
}


def test_claude_explains_the_trade_offs_of_the_computed_fit() -> None:  # FR-32
    save_api_key("sk-ant-test")
    claude = FakeClaude(streamed(ANSWER))
    fit = fit_frame(720.4, 60.6, BAR, NEW, COCKPIT)

    outcome = explain_fit(CURRENT, COCKPIT, NEW, fit, MODEL, lambda: NOW, claude.client)

    assert outcome.value == TradeOffs(
        MODEL,
        "A taller front end.",
        ("The 70 mm stem quickens the steering.", "Check the steerer <length>."),
    )
    (call,) = outcome.calls
    assert call.purpose == "new-frame fit"
    (request,) = claude.requests
    body = json.loads(request.content)
    assert body["system"] == SYSTEM
    assert body["output_config"]["format"]["schema"] == SCHEMA
    assert json.loads(body["messages"][0]["content"]) == {
        "current_frame": {"stack_mm": 600, "reach_mm": 400, "head_tube_angle_deg": 73},
        "new_frame": {"stack_mm": 650, "reach_mm": 420, "head_tube_angle_deg": 71},
        "saddle_height_mm": 720,
        "saddle_setback_mm": 61,
        "current_cockpit": {"stem_length_mm": 100, "stem_angle_deg": -6, "spacer_stack_mm": 20},
        "proposed_cockpit": {"stem_length_mm": 80, "stem_angle_deg": -17, "spacer_stack_mm": 20},
        "bar_from_bb_now_mm": {"forward": 492, "up": 638},
        "bar_from_bb_on_new_frame_mm": {"forward": 493, "up": 672},
        "remaining_distance_mm": 33.5,
    }


def test_a_failed_explanation_says_why() -> None:
    save_api_key("sk-ant-test")
    claude = FakeClaude(streamed({"summary": "x"}))

    outcome = explain_fit(
        CURRENT,
        COCKPIT,
        NEW,
        fit_frame(720, 60, BAR, NEW, COCKPIT),
        MODEL,
        lambda: NOW,
        claude.client,
    )

    assert outcome.value is None
    assert outcome.problem == "Claude's answer can't be used ('trade_offs')"


def page(fit: FrameFit, trade_offs: Outcome[TradeOffs]) -> str:
    return render_frame_fit("Terravox <Evo>", "Next & best", COCKPIT, BAR, fit, trade_offs)


def test_the_page_sets_the_fit_beside_the_current_setup() -> None:
    fit = fit_frame(720.4, 60.6, BAR, NEW, COCKPIT)

    html = page(
        fit, Outcome(TradeOffs(MODEL, "A <taller> front.", ("Steerer & spacers.",)), None, ())
    )

    assert "<title>BikeFit: fit onto Next &amp; best</title>" in html
    assert (
        "<tr><th>Setting</th><th>Now, on Terravox &lt;Evo&gt;</th>"
        "<th>On Next &amp; best</th></tr>\n"
        "<tr><td>Saddle height</td><td>720 mm</td><td>720 mm</td></tr>\n"
        "<tr><td>Saddle setback</td><td>61 mm</td><td>61 mm</td></tr>\n"
        "<tr><td>Stem</td><td>100 mm at -6°</td><td>80 mm at -17°</td></tr>\n"
        "<tr><td>Spacers</td><td>20 mm</td><td>20 mm</td></tr>\n"
        "<tr><td>Bar ahead of the BB</td><td>492 mm</td><td>493 mm</td></tr>\n"
        "<tr><td>Bar above the BB</td><td>638 mm</td><td>672 mm</td></tr>\n"
        "</table>\n"
        '<p class="flag">The closest stem and spacers leave the bar 33.5 mm from where it is '
        "now.</p>"
    ) in html
    assert "<p>A &lt;taller&gt; front.</p>\n<ul>\n<li>Steerer &amp; spacers.</li>\n</ul>" in html
    assert f"Explained by Claude ({MODEL})" in html
    assert "<script" not in html and "http" not in html  # self-contained


@pytest.mark.parametrize(
    ("remaining", "shown"),
    [
        (1.5, "<p>The bar lands 1.5 mm from where it is now.</p>"),
        (2.04, "<p>The bar lands 2.0 mm from where it is now.</p>"),
        (
            2.06,
            '<p class="flag">The closest stem and spacers leave the bar 2.1 mm from where it is '
            "now.</p>",
        ),
    ],
)
def test_the_flag_follows_the_distance_shown(remaining: float, shown: str) -> None:
    fit = FrameFit(720, 60, COCKPIT, BarPosition(BAR.forward_mm + remaining, BAR.up_mm), remaining)

    html = page(fit, Outcome(TradeOffs(MODEL, "Same.", ()), None, ()))

    assert shown in html


def test_the_fit_is_shown_without_claude_when_it_is_unavailable() -> None:
    html = page(fit_frame(720, 60, BAR, NEW, COCKPIT), Outcome(None, "no <API> key", ()))

    assert '<p class="flag">Claude\'s explanation is unavailable: no &lt;API&gt; key.</p>' in html
    assert "<td>Stem</td>" in html
