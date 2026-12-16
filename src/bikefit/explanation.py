"""Claude explains what changed between two tests the rider picks (FR-33).

Code decides which setup fields and classifications changed; Claude explains each of them.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from html import escape
from typing import Any

from bikefit.claude import (
    ClaudeCall,
    ClientFactory,
    Outcome,
    UnusableAnswer,
    ask_json,
    client_for,
    settle,
)
from bikefit.comparison import (
    MEASURED_CHANGE_MM,
    MEASURED_FIELDS,
    SETUP_FIELDS,
    FitTestSummary,
    measured_change,
    power_mismatch_warning,
)
from bikefit.metrics import Metric
from bikefit.presets import Classification, Preset

MAX_TOKENS = 20000  # within NFR-9's US$0.50 at Opus 5.5 output prices
FIELD_LABELS = {**MEASURED_FIELDS, **{name: label for name, (label, _) in SETUP_FIELDS.items()}}

SYSTEM = """You're an experienced bike fitter explaining to a rider what changed between two \
of their tests in BikeFit, a fitting app that films the rider from the side on a trainer and \
measures joint angles. Every number was measured or typed in: take it as correct, and don't \
estimate anything that wasn't measured. Metrics are in degrees, except kops: how far the \
knee is ahead (+) or behind (-) the pedal spindle at 3 o'clock, in mm. Reach and drop are \
measured to the point each test's reach_and_drop_to names.

Start with a short summary. Then explain every setup field listed as changed: what the change \
does to the rider's position. Then explain every metric whose classification against its \
target changed: which of the setup changes most likely caused it, or say plainly when none of \
them accounts for it (cadence, power and stroke-to-stroke spread also move angles). Explain \
each listed item once, and no others. Speak to the rider as "you"."""


@dataclass(frozen=True, slots=True)
class ClassificationChange:
    metric: Metric
    before: Classification | None
    """None when the earlier test didn't measure the metric."""
    after: Classification | None


@dataclass(frozen=True, slots=True)
class Explanation:
    model: str
    summary: str
    fields: tuple[tuple[str, str], ...]
    """Each changed setup field with Claude's explanation, in `changed_fields` order."""
    classifications: tuple[tuple[ClassificationChange, str], ...]


def changed_fields(earlier: FitTestSummary, later: FitTestSummary) -> list[str]:
    """FR-33: every setup field that changed, measured ones first. A measured field moves
    only past click noise (FR-27 amendment)."""
    measured = [
        name
        for name in MEASURED_FIELDS
        if abs(measured_change(name, earlier.measurements, later.measurements) or 0)
        > MEASURED_CHANGE_MM
    ]
    typed = [
        name for name in SETUP_FIELDS if getattr(earlier.setup, name) != getattr(later.setup, name)
    ]
    return measured + typed


def classification_changes(
    earlier: FitTestSummary, later: FitTestSummary, preset: Preset
) -> list[ClassificationChange]:
    """FR-33: every metric whose classification against `preset` differs between the tests."""
    changes = []
    for metric in Metric:
        if (target := preset.ranges.get(metric)) is None:
            continue
        # Classify medians as the report shows them.
        before, after = (
            None
            if (summary := test.metrics.get(metric)) is None
            else target.classify(round(summary.median, 1))
            for test in (earlier, later)
        )
        if before != after:
            changes.append(ClassificationChange(metric, before, after))
    return changes


def explain_tests(
    earlier: FitTestSummary,
    later: FitTestSummary,
    preset: Preset,
    model: str,
    now: Callable[[], datetime],
    make_client: ClientFactory = client_for,
) -> Outcome[Explanation]:
    """Ask Claude to explain the differences; on failure, say why instead of raising."""
    fields = changed_fields(earlier, later)
    classifications = classification_changes(earlier, later, preset)

    def ask() -> tuple[Explanation, tuple[ClaudeCall, ...]]:
        answer = ask_json(
            purpose="test explanation",
            system=SYSTEM,
            content=_facts(earlier, later, preset, fields, classifications),
            schema=_schema(),
            max_tokens=MAX_TOKENS,
            model=model,
            now=now,
            make_client=make_client,
        )
        try:
            explanation = _parse(answer.data, answer.model, fields, classifications)
        except (ValueError, KeyError, TypeError) as err:
            raise UnusableAnswer(f"Claude's answer can't be used ({err})", answer.calls) from err
        return explanation, answer.calls

    return settle(ask)


def _facts(
    earlier: FitTestSummary,
    later: FitTestSummary,
    preset: Preset,
    fields: list[str],
    classifications: list[ClassificationChange],
) -> str:
    def test(summary: FitTestSummary) -> dict[str, Any]:
        return {
            "date": f"{summary.created_at:%Y-%m-%d}",
            "setup": {name: _value(summary, name) for name in FIELD_LABELS},
            "reach_and_drop_to": summary.measurements.bar_point.value,
            "metrics": {
                metric.name.lower(): round(value.median, 1)
                for metric, value in summary.metrics.items()
            },
        }

    facts = {
        "targets": {
            metric.name.lower(): [target.low, target.high]
            for metric, target in preset.ranges.items()
        },
        "earlier_test": test(earlier),
        "later_test": test(later),
        "changed_setup_fields": [
            {
                "field": name,
                "name": FIELD_LABELS[name],
                "before": _value(earlier, name),
                "after": _value(later, name),
            }
            for name in fields
        ],
        "changed_classifications": [
            {
                "metric": change.metric.name.lower(),
                "name": change.metric.value,
                "before": None if change.before is None else change.before.value,
                "after": None if change.after is None else change.after.value,
            }
            for change in classifications
        ],
        "power_warning": power_mismatch_warning(earlier.setup, later.setup),
    }
    return json.dumps(facts, indent=1, ensure_ascii=False)


def _value(summary: FitTestSummary, name: str) -> float | str | None:
    if name in MEASURED_FIELDS:
        measured: float = getattr(summary.measurements, name)
        return round(measured)
    value: float | str | None = getattr(summary.setup, name)
    return value


def _schema() -> dict[str, Any]:
    def explained(key: str, values: list[str]) -> dict[str, Any]:
        return {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    key: {"type": "string", "enum": values},
                    "explanation": {"type": "string"},
                },
                "required": [key, "explanation"],
                "additionalProperties": False,
            },
        }

    return {
        "type": "object",
        "properties": {
            "summary": {"type": "string"},
            "setup_changes": explained("field", list(FIELD_LABELS)),
            "classification_changes": explained("metric", [m.name.lower() for m in Metric]),
        },
        "required": ["summary", "setup_changes", "classification_changes"],
        "additionalProperties": False,
    }


def _parse(
    data: Any, model: str, fields: list[str], classifications: list[ClassificationChange]
) -> Explanation:
    """The answer must explain exactly what changed, so the page names every change (AC-32)."""
    by_field = _explained(data["setup_changes"], "field", lambda name: name)
    by_metric = _explained(
        data["classification_changes"], "metric", lambda name: Metric[name.upper()]
    )
    if set(by_field) != set(fields):
        raise ValueError(f"setup fields explained {sorted(by_field)}, changed {sorted(fields)}")
    changed_metrics = {change.metric for change in classifications}
    if set(by_metric) != changed_metrics:
        raise ValueError(
            f"metrics explained {sorted(m.name for m in by_metric)},"
            f" changed {sorted(m.name for m in changed_metrics)}"
        )
    return Explanation(
        model=model,
        summary=str(data["summary"]).strip(),
        fields=tuple((name, by_field[name]) for name in fields),
        classifications=tuple((change, by_metric[change.metric]) for change in classifications),
    )


def _explained[K](entries: Any, key: str, read: Callable[[str], K]) -> dict[K, str]:
    if not isinstance(entries, list):
        raise TypeError(f"{key} explanations must be a list")
    explained: dict[K, str] = {}
    for entry in entries:
        # Structured outputs don't guarantee the case of enum values.
        name = read(str(entry[key]).lower())
        if name in explained:
            raise ValueError(f"{entry[key]} is explained twice")
        explained[name] = str(entry["explanation"]).strip()
    return explained


def render_explanation(
    bike_name: str,
    earlier: FitTestSummary,
    later: FitTestSummary,
    preset: Preset,
    explanation: Explanation,
) -> str:
    """A self-contained page, like the report: Claude's text is escaped, nothing external."""
    warning = power_mismatch_warning(earlier.setup, later.setup)
    flag = "" if warning is None else f'<p class="flag">{escape(warning)}</p>\n'
    field_rows = "\n".join(
        f"<tr><td>{escape(FIELD_LABELS[name])}</td><td>{_shown(earlier, name)}</td>"
        f"<td>{_shown(later, name)}</td><td>{escape(text)}</td></tr>"
        for name, text in explanation.fields
    )
    metric_rows = "\n".join(
        f"<tr><td>{escape(change.metric.value)}</td><td>{_class(change.before)}</td>"
        f"<td>{_class(change.after)}</td><td>{escape(text)}</td></tr>"
        for change, text in explanation.classifications
    )
    fields = (
        "<table><tr><th>Field</th><th>Before</th><th>After</th><th>What it does</th></tr>\n"
        f"{field_rows}\n</table>"
        if explanation.fields
        else "<p>No setup field changed.</p>"
    )
    metrics = (
        "<table><tr><th>Metric</th><th>Before</th><th>After</th><th>Why</th></tr>\n"
        f"{metric_rows}\n</table>"
        if explanation.classifications
        else "<p>No metric changed classification.</p>"
    )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>BikeFit: what changed</title>
<style>
body {{ font-family: -apple-system, system-ui, sans-serif; max-width: 48rem; margin: 2rem auto; }}
table {{ border-collapse: collapse; }}
th, td {{ padding: 0.2rem 0.8rem; text-align: left; vertical-align: top; }}
.flag {{ padding: 0.5rem 0.8rem; background: #fff3cd; border-left: 4px solid #d39e00; }}
</style>
</head>
<body>
<h1>What changed</h1>
<p>{escape(bike_name)}: test of {earlier.created_at:%Y-%m-%d %H:%M} against test of \
{later.created_at:%Y-%m-%d %H:%M}.</p>
{flag}<p>{escape(explanation.summary)}</p>
<h2>Setup changes</h2>
{fields}
<h2>Classification changes</h2>
<p>Both tests judged against the {escape(preset.name)} targets as they are now.</p>
{metrics}
<p>Explained by Claude ({escape(explanation.model)}); every number comes from BikeFit's \
measurements.</p>
</body>
</html>
"""


def _shown(summary: FitTestSummary, name: str) -> str:
    value = _value(summary, name)
    if value is None or value == "":
        return "not recorded"
    unit = "mm" if name in MEASURED_FIELDS else SETUP_FIELDS[name][1]
    return escape(f"{value:g} {unit}".strip() if isinstance(value, int | float) else value)


def _class(classification: Classification | None) -> str:
    return "not measured" if classification is None else classification.value
