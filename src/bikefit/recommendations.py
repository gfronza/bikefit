"""Claude's ranked setup changes for a test (FR-29, FR-30).

Claude reads the measured numbers; it never measures anything itself.
"""

import json
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from enum import StrEnum
from typing import Any

from bikefit.bar_position import Cockpit
from bikefit.bike import Geometry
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
from bikefit.comparison import FitTestSummary, combine
from bikefit.metrics import Metric, Summary
from bikefit.presets import Preset
from bikefit.profile import Profile
from bikefit.setup_snapshot import Setup

# NFR-9 caps Claude at US$0.50 a test: 20,000 output tokens are US$0.40 on Opus 5.5.
MAX_TOKENS = 20000


class Parameter(StrEnum):
    """The setup a rider can change and BikeFit records."""

    SADDLE_HEIGHT = "saddle_height"
    SADDLE_SETBACK = "saddle_setback"
    STEM_LENGTH = "stem_length"
    STEM_ANGLE = "stem_angle"
    SPACER_STACK = "spacer_stack"
    CRANK_LENGTH = "crank_length"


class Direction(StrEnum):
    INCREASE = "increase"
    DECREASE = "decrease"


# How each change reads to the rider, increase first; {amount} carries its unit.
ACTIONS = {
    Parameter.SADDLE_HEIGHT: ("Raise the saddle by {amount}", "Lower the saddle by {amount}"),
    Parameter.SADDLE_SETBACK: (
        "Move the saddle back by {amount}",
        "Move the saddle forward by {amount}",
    ),
    Parameter.STEM_LENGTH: ("Fit a stem {amount} longer", "Fit a stem {amount} shorter"),
    Parameter.STEM_ANGLE: ("Angle the stem up by {amount}", "Angle the stem down by {amount}"),
    Parameter.SPACER_STACK: ("Add {amount} of spacers", "Remove {amount} of spacers"),
    Parameter.CRANK_LENGTH: ("Fit cranks {amount} longer", "Fit cranks {amount} shorter"),
}

SYSTEM = """You're an experienced bike fitter reviewing one test from BikeFit, a fitting app. \
BikeFit filmed the rider from the side, pedalling on a trainer at a steady power, and measured \
joint angles over many pedal strokes. Every number you get was measured or typed in: take it as \
correct, and don't estimate anything that wasn't measured. Metrics are in degrees, except \
kops: how far the knee is ahead (+) or behind (-) the pedal spindle at 3 o'clock, in mm.

Recommend setup changes that would bring metrics outside their target range back inside it, \
most important first. For each, give the parameter, the direction, the amount, a short reason \
the rider can follow, and the metrics it addresses. Amounts are in mm, or degrees for \
stem_angle; prefer a step the rider can test and judge over the whole correction at once.

Mark exactly one recommendation as the next change: the one to make before the next test. \
Fitters change one thing at a time so each test shows its effect, and they settle saddle height \
before setback, and setback before the bar position. Weigh the rider's flexibility and injury \
notes. If no change is warranted, return an empty list.

Directions: increase saddle_setback moves the saddle back; increase stem_angle and \
spacer_stack raise the bar.

When a recommendation moves the bar (stem_length, stem_angle or spacer_stack), also give \
bar_target: the bar move you're after from where it is now, forward_mm (negative brings the \
bar closer to the rider) and up_mm (negative lowers it), with two or three stem and spacer \
combinations that reach it; stem_angle_deg is against the line square to the steerer, \
negative pointing down. BikeFit computes where each combination puts the bar. Otherwise set \
bar_target to null.

When test.same_setup_tests is above 1, the rider tested this setup that many times in a row: \
each metric's median is then the median of the medians of the tests_combined tests that \
measured it, this_test_median is this test's own, and range_over_tests spans those medians. \
Differences inside that range are run-to-run variation in how the rider sat and held the bar, \
not an effect of the setup: base recommendations on the combined median."""

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "recommendations": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "parameter": {"type": "string", "enum": [p.value for p in Parameter]},
                    "direction": {"type": "string", "enum": [d.value for d in Direction]},
                    "amount": {"type": "number", "description": "Above 0."},
                    "reason": {"type": "string"},
                    "metrics": {
                        "type": "array",
                        "items": {"type": "string", "enum": [m.name.lower() for m in Metric]},
                        "minItems": 1,
                    },
                    "next_change": {"type": "boolean"},
                },
                "required": [
                    "parameter",
                    "direction",
                    "amount",
                    "reason",
                    "metrics",
                    "next_change",
                ],
                "additionalProperties": False,
            },
        },
        "bar_target": {
            "anyOf": [
                {"type": "null"},
                {
                    "type": "object",
                    "properties": {
                        "forward_mm": {"type": "number"},
                        "up_mm": {"type": "number"},
                        "options": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "stem_length_mm": {"type": "number"},
                                    "stem_angle_deg": {"type": "number"},
                                    "spacer_stack_mm": {"type": "number"},
                                    "note": {"type": "string"},
                                },
                                "required": [
                                    "stem_length_mm",
                                    "stem_angle_deg",
                                    "spacer_stack_mm",
                                    "note",
                                ],
                                "additionalProperties": False,
                            },
                            "minItems": 1,
                        },
                    },
                    "required": ["forward_mm", "up_mm", "options"],
                    "additionalProperties": False,
                },
            ]
        },
    },
    "required": ["recommendations", "bar_target"],
    "additionalProperties": False,
}


@dataclass(frozen=True, slots=True)
class Recommendation:
    parameter: Parameter
    direction: Direction
    amount: float
    """mm, or degrees for the stem angle; always above 0."""
    reason: str
    metrics: tuple[Metric, ...]
    next_change: bool

    @property
    def action(self) -> str:
        unit = "°" if self.parameter is Parameter.STEM_ANGLE else " mm"
        increase, decrease = ACTIONS[self.parameter]
        template = increase if self.direction is Direction.INCREASE else decrease
        return template.format(amount=f"{round(self.amount, 1):g}{unit}")


@dataclass(frozen=True, slots=True)
class ComponentOption:
    cockpit: Cockpit
    note: str


@dataclass(frozen=True, slots=True)
class BarTarget:
    """FR-31.a: where Claude wants the bar, and stem and spacer combinations to put it there."""

    forward_mm: float
    """The move from the current bar; negative brings it closer to the rider."""
    up_mm: float
    options: tuple[ComponentOption, ...]
    head_tube_angle_deg: float | None = None
    """The bike's, when the target was set; the solver needs it."""
    current: Cockpit | None = None
    """The test's stem and spacers; None when any of them wasn't recorded."""


@dataclass(frozen=True, slots=True)
class Recommendations:
    model: str
    """The model that wrote them."""
    items: tuple[Recommendation, ...]
    """Most important first. Exactly one is the next change, unless there are none."""
    bar: BarTarget | None = None


def fit_facts(
    metrics: Mapping[Metric, Summary],
    preset: Preset,
    setup: Setup,
    measured: BikeMeasurements,
    geometry: Geometry,
    profile: Profile | None,
    cadence_rpm: float | None,
    usable_strokes: int,
    same_setup: Sequence[FitTestSummary] = (),
) -> str:
    """FR-29's inputs as the JSON Claude reads: metrics, targets, setup, geometry, profile.
    With `same_setup`, each median is combined over those tests and this one."""
    combined = combine(same_setup, {m: s.median for m, s in metrics.items()})
    rows = []
    for metric, summary in metrics.items():
        target = preset.ranges.get(metric)
        median = round(summary.median, 1)  # as the report shows it
        row: dict[str, Any] = {
            "metric": metric.name.lower(),
            "name": metric.value,
            "unit": metric.unit,
            "median": median,
            "iqr": round(summary.iqr, 1),
        }
        if same_setup:
            both = combined[metric]
            median = both.median
            row |= {
                "median": median,
                "this_test_median": row["median"],
                "range_over_tests": [both.low, both.high],
                "tests_combined": both.tests,
            }
        row |= {
            "target": None if target is None else [target.low, target.high],
            "versus_target": None if target is None else target.classify(median).value,
        }
        rows.append(row)
    facts = {
        "rider": None
        if profile is None
        else {
            "height_mm": profile.height_mm,
            "inseam_mm": profile.inseam_mm,
            "discipline": profile.discipline.value,
            "target_cadence_rpm": profile.target_cadence_rpm,
            "flexibility_notes": profile.flexibility_notes,
            "injury_notes": profile.injury_notes,
        },
        "frame_geometry": {k: v for k, v in asdict(geometry).items() if v is not None},
        "setup": {
            "saddle_height_mm": round(measured.saddle_height_mm),
            "saddle_setback_mm": round(measured.setback_mm),
            "saddle_to_hood_reach_mm": round(measured.reach_mm),
            "saddle_to_hood_drop_mm": round(measured.drop_mm),
            "reach_and_drop_to": measured.bar_point.value,
            **{k: v for k, v in asdict(setup).items() if v not in (None, "")},
        },
        "test": {
            "usable_strokes": usable_strokes,
            "cadence_rpm": None if cadence_rpm is None else round(cadence_rpm),
            "same_setup_tests": len(same_setup) + 1,
        },
        "targets": f"{preset.name}: {preset.description}",
        "metrics": rows,
    }
    return json.dumps(facts, indent=1, ensure_ascii=False)


def recommend(
    facts: str, model: str, now: Callable[[], datetime], make_client: ClientFactory = client_for
) -> Outcome[Recommendations]:
    """Ask Claude; on any failure, say why instead of raising, so the test is still saved."""

    def ask() -> tuple[Recommendations, tuple[ClaudeCall, ...]]:
        answer = ask_json(
            purpose="recommendations",
            system=SYSTEM,
            content=facts,
            schema=SCHEMA,
            max_tokens=MAX_TOKENS,
            model=model,
            now=now,
            make_client=make_client,
        )
        try:
            recommendations = _parse(answer.model, answer.data)
        except (ValueError, KeyError, TypeError) as err:
            raise UnusableAnswer(f"Claude's answer can't be used ({err})", answer.calls) from err
        return recommendations, answer.calls

    return settle(ask)


def _parse(model: str, data: Any) -> Recommendations:
    return Recommendations(model, parse_items(data["recommendations"]), _bar(data["bar_target"]))


def _bar(data: Any) -> BarTarget | None:
    if data is None:
        return None
    if not (options := tuple(_option(entry) for entry in data["options"])):
        raise ValueError("a bar target needs a stem and spacer combination")
    return BarTarget(_number(data["forward_mm"]), _number(data["up_mm"]), options)


def _option(entry: Any) -> ComponentOption:
    cockpit = _cockpit(entry)
    if not cockpit.stem_length_mm > 0:
        raise ValueError(f"stem length {cockpit.stem_length_mm:g} mm must be above 0")
    if not -90 < cockpit.stem_angle_deg < 90:
        raise ValueError(f"stem angle {cockpit.stem_angle_deg:g}° must be between -90 and 90")
    if cockpit.spacer_stack_mm < 0:
        raise ValueError(f"spacer stack {cockpit.spacer_stack_mm:g} mm can't be negative")
    return ComponentOption(cockpit, str(entry["note"]).strip())


def _cockpit(entry: Any) -> Cockpit:
    return Cockpit(
        _number(entry["stem_length_mm"]),
        _number(entry["stem_angle_deg"]),
        _number(entry["spacer_stack_mm"]),
    )


def _number(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        raise TypeError(f"{value!r} must be a number")
    return float(value)


def parse_items(data: object) -> tuple[Recommendation, ...]:
    """Check an answer at the boundary: structured outputs fix its shape, not its sense."""
    if not isinstance(data, list):
        raise TypeError("recommendations must be a list")
    items = tuple(_item(entry) for entry in data)
    if items and sum(item.next_change for item in items) != 1:
        raise ValueError("exactly one recommendation must be the next change")
    return items


def _item(entry: Any) -> Recommendation:
    # Structured outputs don't guarantee the case of enum values.
    amount = entry["amount"]
    if isinstance(amount, bool) or not isinstance(amount, int | float) or not amount > 0:
        raise ValueError(f"amount {amount!r} must be a number above 0")
    if not (metrics := tuple(Metric[str(name).upper()] for name in entry["metrics"])):
        raise ValueError("each recommendation must address a metric")
    if not isinstance(next_change := entry["next_change"], bool):
        raise TypeError(f"next_change {next_change!r} must be true or false")
    if not (reason := str(entry["reason"]).strip()):
        raise ValueError("each recommendation needs a reason")
    return Recommendation(
        parameter=Parameter(str(entry["parameter"]).lower()),
        direction=Direction(str(entry["direction"]).lower()),
        amount=float(amount),
        reason=reason,
        metrics=metrics,
        next_change=next_change,
    )


def to_json(recommendations: Recommendations) -> str:
    return json.dumps(
        {
            "model": recommendations.model,
            "recommendations": [
                {
                    "parameter": item.parameter.value,
                    "direction": item.direction.value,
                    "amount": item.amount,
                    "reason": item.reason,
                    "metrics": [metric.name.lower() for metric in item.metrics],
                    "next_change": item.next_change,
                }
                for item in recommendations.items
            ],
            "bar_target": None if (bar := recommendations.bar) is None else _bar_json(bar),
        }
    )


def _bar_json(bar: BarTarget) -> dict[str, Any]:
    return {
        "forward_mm": bar.forward_mm,
        "up_mm": bar.up_mm,
        "options": [asdict(option.cockpit) | {"note": option.note} for option in bar.options],
        "head_tube_angle_deg": bar.head_tube_angle_deg,
        "current": None if bar.current is None else asdict(bar.current),
    }


def from_json(text: str) -> Recommendations:
    data = json.loads(text)
    recommendations = _parse(str(data["model"]), data | {"bar_target": None})
    if (stored := data.get("bar_target")) is None:  # absent in rows saved before FR-31.a
        return recommendations
    bar = _bar(stored)
    assert bar is not None
    current = None if stored["current"] is None else _cockpit(stored["current"])
    return replace(
        recommendations,
        bar=replace(bar, head_tube_angle_deg=stored["head_tube_angle_deg"], current=current),
    )
