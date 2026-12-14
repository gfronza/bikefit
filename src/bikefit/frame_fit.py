"""Fit the rider's current position onto a new frame (FR-32): a deterministic search, no Claude."""

import itertools
import json
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime
from html import escape
from typing import Any

from bikefit.bar_position import BarPosition, Cockpit, bar_position
from bikefit.bike import Bike, Geometry
from bikefit.calibration import BikeMeasurements
from bikefit.claude import (
    ClaudeCall,
    ClientFactory,
    Outcome,
    UnusableAnswer,
    ask_json,
    client_for,
    settle,
)
from bikefit.errors import BikeError
from bikefit.fit_test import cockpit
from bikefit.setup_snapshot import Setup

# Stems and spacers a rider can buy: common lengths and angles (flipped too), 5 mm spacers.
STEM_LENGTHS_MM = tuple(range(60, 141, 10))
STEM_ANGLES_DEG = (-17, -12, -10, -8, -6, 0, 6, 8, 10, 12, 17)
# Spacer stack runs to the stem's centreline, so even a slammed stem sits about 20 mm up.
SPACER_STACKS_MM = tuple(range(20, 71, 5))


@dataclass(frozen=True, slots=True)
class FrameFit:
    saddle_height_mm: float
    """Measured from the BB, so the same on any frame."""
    setback_mm: float
    cockpit: Cockpit
    bar: BarPosition
    """Where `cockpit` puts the bar on the new frame, from the BB."""
    remaining_mm: float
    """How far that is from the current bar position."""


def fit_onto(
    current: Bike, setup: Setup, measured: BikeMeasurements, new: Bike
) -> tuple[Cockpit, BarPosition, FrameFit]:
    """FR-32: the test's cockpit and bar on its own bike, and the closest fit on `new`."""
    if (now := cockpit(setup)) is None:
        raise BikeError("the test needs its stem length, stem angle and spacer stack")
    for bike in (current, new):
        frame = bike.geometry
        if frame.stack_mm is None or frame.reach_mm is None or frame.head_tube_angle_deg is None:
            raise BikeError(f"{bike.name} needs its stack, reach and head tube angle")
    bar = bar_from_bb(current.geometry, now)
    fit = fit_frame(measured.saddle_height_mm, measured.setback_mm, bar, new.geometry, now)
    return now, bar, fit


def bar_from_bb(geometry: Geometry, cockpit: Cockpit) -> BarPosition:
    """The bar from the BB centre: the frame's stack and reach point plus the cockpit."""
    stack, reach, head_tube = (
        geometry.stack_mm,
        geometry.reach_mm,
        geometry.head_tube_angle_deg,
    )
    if stack is None or reach is None or head_tube is None:
        raise BikeError("the frame needs its stack, reach and head tube angle")
    from_head_tube = bar_position(head_tube, cockpit)
    return BarPosition(reach + from_head_tube.forward_mm, stack + from_head_tube.up_mm)


def fit_frame(
    saddle_height_mm: float,
    setback_mm: float,
    bar: BarPosition,
    frame: Geometry,
    current: Cockpit,
) -> FrameFit:
    """FR-32: the stem and spacers that bring the new frame's bar closest to `bar`. Within
    AC-31's 2 mm, keeping `current` wins, then moving only spacers: a closer bar isn't worth
    a new stem."""
    candidates = [current] + [
        Cockpit(length, angle, spacers)
        for length, angle, spacers in itertools.product(
            STEM_LENGTHS_MM, STEM_ANGLES_DEG, SPACER_STACKS_MM
        )
    ]

    def rank(cockpit: Cockpit) -> tuple[bool, bool, bool, float]:
        distance = bar_from_bb(frame, cockpit).distance_to(bar)
        if not _close_enough(distance):
            return True, False, False, distance
        new_stem = (cockpit.stem_length_mm, cockpit.stem_angle_deg) != (
            current.stem_length_mm,
            current.stem_angle_deg,
        )
        return False, new_stem, cockpit.spacer_stack_mm != current.spacer_stack_mm, distance

    best = min(candidates, key=rank)
    reached = bar_from_bb(frame, best)
    return FrameFit(saddle_height_mm, setback_mm, best, reached, reached.distance_to(bar))


MAX_TOKENS = 20000  # within NFR-9's US$0.50 at Opus 5.5 output prices
CLOSE_ENOUGH_MM = 2  # AC-31


def _close_enough(distance_mm: float) -> bool:
    # Judged on the tenth of a millimetre the page shows, so the flag matches the number.
    return round(distance_mm, 1) <= CLOSE_ENOUGH_MM


SYSTEM = """You're an experienced bike fitter. A rider wants to move their current position \
onto a new frame. BikeFit has worked out, by plain geometry, the saddle height, saddle setback, \
stem and spacers that put the saddle and bar where they are now, and how far the closest stem \
and spacers leave the bar from its current place. Every number was measured, typed in or \
computed: take it as correct.

Explain the trade-offs to the rider: what the new frame's geometry changes, what the proposed \
stem and spacers do to handling and comfort, whether the remaining distance matters, and what \
to check before buying (seatpost offset against the seat tube angle, steerer length for the \
spacers). Start with a short summary, then one trade-off per item. Speak to the rider as \
"you"."""

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "trade_offs": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["summary", "trade_offs"],
    "additionalProperties": False,
}


@dataclass(frozen=True, slots=True)
class TradeOffs:
    model: str
    summary: str
    items: tuple[str, ...]


def explain_fit(
    current_frame: Geometry,
    current: Cockpit,
    new_frame: Geometry,
    fit: FrameFit,
    model: str,
    now: Callable[[], datetime],
    make_client: ClientFactory = client_for,
) -> Outcome[TradeOffs]:
    """FR-32: Claude's explanation of the trade-offs; on failure, say why instead of raising."""
    facts = json.dumps(
        {
            "current_frame": _known(current_frame),
            "new_frame": _known(new_frame),
            "saddle_height_mm": round(fit.saddle_height_mm),
            "saddle_setback_mm": round(fit.setback_mm),
            "current_cockpit": asdict(current),
            "proposed_cockpit": asdict(fit.cockpit),
            "bar_from_bb_now_mm": _rounded(bar_from_bb(current_frame, current)),
            "bar_from_bb_on_new_frame_mm": _rounded(fit.bar),
            "remaining_distance_mm": round(fit.remaining_mm, 1),
        },
        indent=1,
    )

    def ask() -> tuple[TradeOffs, tuple[ClaudeCall, ...]]:
        answer = ask_json(
            purpose="new-frame fit",
            system=SYSTEM,
            content=facts,
            schema=SCHEMA,
            max_tokens=MAX_TOKENS,
            model=model,
            now=now,
            make_client=make_client,
        )
        try:
            summary = str(answer.data["summary"]).strip()
            items = tuple(str(item).strip() for item in answer.data["trade_offs"])
        except (KeyError, TypeError) as err:
            raise UnusableAnswer(f"Claude's answer can't be used ({err})", answer.calls) from err
        return TradeOffs(answer.model, summary, items), answer.calls

    return settle(ask)


def _known(geometry: Geometry) -> dict[str, float]:
    return {name: value for name, value in asdict(geometry).items() if value is not None}


def _rounded(bar: BarPosition) -> dict[str, int]:
    return {"forward": round(bar.forward_mm), "up": round(bar.up_mm)}


def render_frame_fit(
    current_name: str,
    new_name: str,
    current: Cockpit,
    current_bar: BarPosition,
    fit: FrameFit,
    trade_offs: Outcome[TradeOffs],
) -> str:
    """A self-contained page: the computed setup on both frames, then Claude's trade-offs."""
    rows = "\n".join(
        f"<tr><td>{label}</td><td>{now}</td><td>{new}</td></tr>"
        for label, now, new in (
            (
                "Saddle height",
                f"{round(fit.saddle_height_mm)} mm",
                f"{round(fit.saddle_height_mm)} mm",
            ),
            ("Saddle setback", f"{round(fit.setback_mm)} mm", f"{round(fit.setback_mm)} mm"),
            ("Stem", _stem(current), _stem(fit.cockpit)),
            ("Spacers", f"{current.spacer_stack_mm:g} mm", f"{fit.cockpit.spacer_stack_mm:g} mm"),
            (
                "Bar ahead of the BB",
                f"{round(current_bar.forward_mm)} mm",
                f"{round(fit.bar.forward_mm)} mm",
            ),
            ("Bar above the BB", f"{round(current_bar.up_mm)} mm", f"{round(fit.bar.up_mm)} mm"),
        )
    )
    remaining = f"{fit.remaining_mm:.1f}"
    distance = (
        f"<p>The bar lands {remaining} mm from where it is now.</p>"
        if _close_enough(fit.remaining_mm)
        else f'<p class="flag">The closest stem and spacers leave the bar {remaining} mm from '
        "where it is now.</p>"
    )
    if (explained := trade_offs.value) is None:
        problem = escape(str(trade_offs.problem))
        claude = f'<p class="flag">Claude\'s explanation is unavailable: {problem}.</p>'
    else:
        items = "\n".join(f"<li>{escape(item)}</li>" for item in explained.items)
        claude = (
            f"<p>{escape(explained.summary)}</p>\n<ul>\n{items}\n</ul>\n"
            f"<p>Explained by Claude ({escape(explained.model)}); every number comes from "
            "BikeFit's geometry.</p>"
        )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>BikeFit: fit onto {escape(new_name)}</title>
<style>
body {{ font-family: -apple-system, system-ui, sans-serif; max-width: 48rem; margin: 2rem auto; }}
table {{ border-collapse: collapse; }}
th, td {{ padding: 0.2rem 0.8rem; text-align: left; }}
.flag {{ padding: 0.5rem 0.8rem; background: #fff3cd; border-left: 4px solid #d39e00; }}
</style>
</head>
<body>
<h1>Fit onto {escape(new_name)}</h1>
<table>
<tr><th>Setting</th><th>Now, on {escape(current_name)}</th><th>On {escape(new_name)}</th></tr>
{rows}
</table>
{distance}
<h2>Trade-offs</h2>
{claude}
</body>
</html>
"""


def _stem(cockpit: Cockpit) -> str:
    return f"{cockpit.stem_length_mm:g} mm at {cockpit.stem_angle_deg:g}°"
