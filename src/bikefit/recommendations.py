"""Claude's ranked setup changes for a test (FR-29, FR-30).

Claude reads the measured numbers; it never measures anything itself.
"""

import json
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any

import anthropic

from bikefit.bike import Geometry
from bikefit.calibration import BikeMeasurements
from bikefit.claude import (
    ClaudeCall,
    ClientFactory,
    UnusableAnswer,
    calls_in,
    client_for,
    explain,
    require_key,
)
from bikefit.errors import ClaudeError
from bikefit.metrics import Metric, Summary
from bikefit.presets import Preset
from bikefit.profile import Profile
from bikefit.setup_snapshot import Setup

# NFR-9 caps Claude at US$0.50 a test: 20,000 output tokens are US$0.40 on Opus 5.5.
MAX_TOKENS = 20000
FALLBACK_BETA = "server-side-fallback-2026-07-01"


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
correct, and don't estimate anything that wasn't measured.

Recommend setup changes that would bring metrics outside their target range back inside it, \
most important first. For each, give the parameter, the direction, the amount, a short reason \
the rider can follow, and the metrics it addresses. Amounts are in mm, or degrees for \
stem_angle; prefer a step the rider can test and judge over the whole correction at once.

Mark exactly one recommendation as the next change: the one to make before the next test. \
Fitters change one thing at a time so each test shows its effect, and they settle saddle height \
before setback, and setback before the bar position. Weigh the rider's flexibility and injury \
notes. If no change is warranted, return an empty list.

Directions: increase saddle_setback moves the saddle back; increase stem_angle and \
spacer_stack raise the bar."""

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
        }
    },
    "required": ["recommendations"],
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
class Recommendations:
    model: str
    """The model that wrote them."""
    items: tuple[Recommendation, ...]
    """Most important first. Exactly one is the next change, unless there are none."""


@dataclass(frozen=True, slots=True)
class Outcome:
    recommendations: Recommendations | None
    problem: str | None
    """Why there are no recommendations (FR-34); None when there are."""
    calls: tuple[ClaudeCall, ...]
    """What Claude was paid for, to record even when the answer is unusable (FR-35)."""


def fit_facts(
    metrics: Mapping[Metric, Summary],
    preset: Preset,
    setup: Setup,
    measured: BikeMeasurements,
    geometry: Geometry,
    profile: Profile | None,
    cadence_rpm: float | None,
    usable_strokes: int,
) -> str:
    """FR-29's inputs as the JSON Claude reads: metrics, targets, setup, geometry, profile."""
    rows = []
    for metric, summary in metrics.items():
        target = preset.ranges.get(metric)
        median = round(summary.median, 1)  # as the report shows it
        rows.append(
            {
                "metric": metric.name.lower(),
                "name": metric.value,
                "median_deg": median,
                "iqr_deg": round(summary.iqr, 1),
                "target_deg": None if target is None else [target.low, target.high],
                "versus_target": None if target is None else target.classify(median).value,
            }
        )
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
            "saddle_to_bar_reach_mm": round(measured.reach_mm),
            "saddle_to_bar_drop_mm": round(measured.drop_mm),
            **{k: v for k, v in asdict(setup).items() if v not in (None, "")},
        },
        "test": {
            "usable_strokes": usable_strokes,
            "cadence_rpm": None if cadence_rpm is None else round(cadence_rpm),
        },
        "targets": f"{preset.name}: {preset.description}",
        "metrics": rows,
    }
    return json.dumps(facts, indent=1, ensure_ascii=False)


def recommend(
    facts: str, model: str, now: Callable[[], datetime], make_client: ClientFactory = client_for
) -> Outcome:
    """Ask Claude; on any failure, say why instead of raising, so the test is still saved."""
    try:
        recommendations, calls = _ask(facts, model, now, make_client)
    except UnusableAnswer as err:
        return Outcome(None, str(err), err.calls)
    except ClaudeError as err:
        return Outcome(None, str(err), ())
    return Outcome(recommendations, None, calls)


def _ask(
    facts: str, model: str, now: Callable[[], datetime], make_client: ClientFactory
) -> tuple[Recommendations, tuple[ClaudeCall, ...]]:
    try:
        with make_client(require_key()).beta.messages.stream(
            model=model,
            max_tokens=MAX_TOKENS,
            system=SYSTEM,
            messages=[{"role": "user", "content": facts}],
            output_config={
                "effort": "high",
                "format": {"type": "json_schema", "schema": SCHEMA},
            },
            # A declined request is re-run on another model rather than lost.
            betas=[FALLBACK_BETA],
            fallbacks="default",
        ) as stream:
            message = stream.get_final_message()
    except anthropic.APIError as err:
        raise explain(err, model) from err
    calls = calls_in(message, "recommendations", now)
    if message.stop_reason == "refusal":
        raise UnusableAnswer("Claude declined to recommend changes", calls)
    if message.stop_reason == "max_tokens":
        raise UnusableAnswer("Claude's answer was cut off", calls)
    text = "".join(block.text for block in message.content if block.type == "text")
    try:
        items = parse_items(json.loads(text)["recommendations"])
    except (ValueError, KeyError, TypeError) as err:
        raise UnusableAnswer(f"Claude's answer can't be used ({err})", calls) from err
    return Recommendations(message.model, items), calls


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
        }
    )


def from_json(text: str) -> Recommendations:
    data = json.loads(text)
    return Recommendations(str(data["model"]), parse_items(data["recommendations"]))
