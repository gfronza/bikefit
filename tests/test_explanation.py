import json
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

import pytest
from test_recommendations import MODEL, FakeClaude, streamed

from bikefit.calibration import BarPoint, BikeMeasurements
from bikefit.claude import ClaudeCall, save_api_key
from bikefit.comparison import FitTestSummary
from bikefit.explanation import (
    FIELD_LABELS,
    MAX_TOKENS,
    SYSTEM,
    ClassificationChange,
    Explanation,
    changed_fields,
    classification_changes,
    explain_tests,
    render_explanation,
)
from bikefit.metrics import Metric, Summary
from bikefit.presets import Classification, Preset, Range
from bikefit.setup_snapshot import Setup

NOW = datetime(2026, 12, 14, 9, 30, tzinfo=UTC)
PRESET = Preset(
    "gravel", "Gravel endurance", {Metric.KNEE_BDC: Range(140, 150), Metric.TORSO: Range(35, 45)}
)
EARLIER = FitTestSummary(
    datetime(2026, 12, 1, 18, 0, tzinfo=UTC),
    Setup(180, stem_length_mm=100),
    BikeMeasurements(700.4, 60.0, 540.0, 80.0),
    {Metric.KNEE_BDC: Summary(136.0, 3.0), Metric.TORSO: Summary(40.0, 2.0)},
)
# Saddle 8 mm higher, so the knee opens into its range (AC-32).
LATER = replace(
    EARLIER,
    created_at=datetime(2026, 12, 14, 9, 30, tzinfo=UTC),
    measurements=BikeMeasurements(707.6, 60.0, 540.0, 80.0),
    metrics={Metric.KNEE_BDC: Summary(142.0, 3.0), Metric.TORSO: Summary(40.0, 2.0)},
)
KNEE_OPENED = ClassificationChange(Metric.KNEE_BDC, Classification.BELOW, Classification.WITHIN)
ANSWER: dict[str, Any] = {
    "summary": "You raised the saddle, and your knee now opens into its range.",
    "setup_changes": [
        {"field": "saddle_height_mm", "explanation": "A higher saddle extends the leg."}
    ],
    "classification_changes": [
        {"metric": "knee_bdc", "explanation": "The higher saddle opened the knee at BDC."}
    ],
}


def test_measured_fields_change_past_click_noise_and_typed_fields_on_any_edit() -> None:
    later = replace(
        EARLIER,
        setup=Setup(200, stem_length_mm=90, saddle_model="Argo", notes="new cleats"),
        measurements=BikeMeasurements(705.0, 66.0, 540.0, 74.0),
    )

    assert changed_fields(EARLIER, later) == [
        "setback_mm",
        "drop_mm",
        "test_power_w",
        "stem_length_mm",
        "saddle_model",
        "notes",
    ]


def test_classifications_are_compared_as_the_report_shows_them() -> None:
    later = replace(
        EARLIER,
        metrics={
            Metric.KNEE_BDC: Summary(139.96, 3.0),  # shown as 140.0: within
            Metric.ELBOW: Summary(150.0, 5.0),  # no target
        },
    )

    assert classification_changes(EARLIER, later, PRESET) == [
        ClassificationChange(Metric.KNEE_BDC, Classification.BELOW, Classification.WITHIN),
        ClassificationChange(Metric.TORSO, Classification.WITHIN, None),
    ]


def test_the_explanation_names_the_changed_field_and_classification() -> None:  # AC-32
    save_api_key("sk-ant-test")
    claude = FakeClaude(streamed(ANSWER))

    outcome = explain_tests(EARLIER, LATER, PRESET, MODEL, lambda: NOW, claude.client)

    assert outcome.value == Explanation(
        MODEL,
        "You raised the saddle, and your knee now opens into its range.",
        (("saddle_height_mm", "A higher saddle extends the leg."),),
        ((KNEE_OPENED, "The higher saddle opened the knee at BDC."),),
    )
    assert outcome.calls == (ClaudeCall(NOW, "test explanation", MODEL, 100, 20),)
    facts = json.loads(claude.body()["messages"][0]["content"])
    assert facts["changed_setup_fields"] == [
        {"field": "saddle_height_mm", "name": "Saddle height", "before": 700, "after": 708}
    ]
    assert facts["changed_classifications"] == [
        {"metric": "knee_bdc", "name": "Knee angle at BDC", "before": "below", "after": "within"}
    ]
    page = render_explanation("Terravox Evo", EARLIER, LATER, PRESET, outcome.value)
    assert (
        "<tr><td>Saddle height</td><td>700 mm</td><td>708 mm</td>"
        "<td>A higher saddle extends the leg.</td></tr>"
    ) in page
    assert (
        "<tr><td>Knee angle at BDC</td><td>below</td><td>within</td>"
        "<td>The higher saddle opened the knee at BDC.</td></tr>"
    ) in page


def answer_with(**changes: Any) -> dict[str, Any]:
    return ANSWER | changes


@pytest.mark.parametrize(
    ("answer", "problem"),
    [
        (
            answer_with(setup_changes=[]),
            "setup fields explained [], changed ['saddle_height_mm']",
        ),
        (
            answer_with(
                setup_changes=[
                    *ANSWER["setup_changes"],
                    {"field": "stem_length_mm", "explanation": "Shorter."},
                ]
            ),
            "setup fields explained ['saddle_height_mm', 'stem_length_mm'],"
            " changed ['saddle_height_mm']",
        ),
        (
            answer_with(classification_changes=[]),
            "metrics explained [], changed ['KNEE_BDC']",
        ),
        (
            answer_with(setup_changes=ANSWER["setup_changes"] * 2),
            "saddle_height_mm is explained twice",
        ),
    ],
)
def test_an_answer_must_explain_exactly_what_changed(answer: object, problem: str) -> None:
    save_api_key("sk-ant-test")

    outcome = explain_tests(
        EARLIER, LATER, PRESET, MODEL, lambda: NOW, FakeClaude(streamed(answer)).client
    )

    assert outcome.value is None
    assert outcome.problem == f"Claude's answer can't be used ({problem})"
    assert len(outcome.calls) == 1


def test_enum_values_are_read_whatever_their_case() -> None:
    save_api_key("sk-ant-test")
    answer = answer_with(
        setup_changes=[{"field": "Saddle_Height_mm", "explanation": "Higher."}],
        classification_changes=[{"metric": "Knee_BDC", "explanation": "Opened."}],
    )

    outcome = explain_tests(
        EARLIER, LATER, PRESET, MODEL, lambda: NOW, FakeClaude(streamed(answer)).client
    )

    assert outcome.value is not None
    assert outcome.value.fields == (("saddle_height_mm", "Higher."),)


def test_the_page_escapes_claude_and_warns_of_a_power_mismatch() -> None:  # FR-22.b
    later = replace(LATER, setup=Setup(220, stem_length_mm=100, saddle_model="<Argo>"))
    explanation = Explanation(
        "claude-<x>",
        "Watch <script>this</script> & that.",
        (("test_power_w", "More <b>power</b>."), ("saddle_model", "New saddle.")),
        ((KNEE_OPENED, "<i>opened</i>"),),
    )

    page = render_explanation("Bike & co", EARLIER, later, PRESET, explanation)

    assert "<script" not in page
    assert "Watch &lt;script&gt;this&lt;/script&gt; &amp; that." in page
    assert "<td>More &lt;b&gt;power&lt;/b&gt;.</td>" in page
    assert "<td>not recorded</td><td>&lt;Argo&gt;</td>" in page
    assert "Bike &amp; co: test of 2026-12-01 18:00 against test of 2026-12-14 09:30." in page
    assert "Explained by Claude (claude-&lt;x&gt;)" in page
    assert ('<p class="flag">Test power differs from the previous test (180 W, now 220 W);') in page
    assert "<td>within</td><td>&lt;i&gt;opened&lt;/i&gt;</td>" in page
    assert "Both tests judged against the gravel targets as they are now." in page


def test_a_page_without_changes_says_so() -> None:
    page = render_explanation("Bike", EARLIER, EARLIER, PRESET, Explanation(MODEL, "Same.", (), ()))

    assert "<p>No setup field changed.</p>" in page
    assert "<p>No metric changed classification.</p>" in page
    assert 'class="flag"' not in page


def test_claude_gets_both_tests_in_order_and_a_matching_schema() -> None:  # FR-33
    save_api_key("sk-ant-test")
    later = replace(LATER, setup=Setup(220, stem_length_mm=100))
    answer = answer_with(
        setup_changes=[
            *ANSWER["setup_changes"],
            {"field": "test_power_w", "explanation": "More effort."},
        ]
    )
    claude = FakeClaude(streamed(answer))

    explain_tests(EARLIER, later, PRESET, MODEL, lambda: NOW, claude.client)

    body = claude.body()
    assert body["system"] == SYSTEM
    assert body["max_tokens"] == MAX_TOKENS
    assert body["fallbacks"] == "default"
    schema = body["output_config"]["format"]["schema"]
    assert body["output_config"] == {
        "effort": "high",
        "format": {"type": "json_schema", "schema": schema},
    }
    items = schema["properties"]
    assert items["setup_changes"]["items"]["properties"]["field"]["enum"] == list(FIELD_LABELS)
    assert items["classification_changes"]["items"]["properties"]["metric"]["enum"] == [
        metric.name.lower() for metric in Metric
    ]
    setup = {
        "saddle_height_mm": 700,
        "setback_mm": 60,
        "reach_mm": 540,
        "drop_mm": 80,
        "test_power_w": 180,
        "stem_length_mm": 100,
        "stem_angle_deg": None,
        "spacer_stack_mm": None,
        "crank_length_mm": None,
        "saddle_model": "",
        "notes": "",
        "camera_distance_mm": None,
    }
    assert json.loads(body["messages"][0]["content"]) == {
        "targets": {"knee_bdc": [140, 150], "torso": [35, 45]},
        "earlier_test": {
            "date": "2026-12-01",
            "setup": setup,
            "reach_and_drop_to": "hood tip",
            "metrics": {"knee_bdc": 136.0, "torso": 40.0},
        },
        "later_test": {
            "date": "2026-12-14",
            "setup": setup | {"saddle_height_mm": 708, "test_power_w": 220},
            "reach_and_drop_to": "hood tip",
            "metrics": {"knee_bdc": 142.0, "torso": 40.0},
        },
        "changed_setup_fields": [
            {"field": "saddle_height_mm", "name": "Saddle height", "before": 700, "after": 708},
            {"field": "test_power_w", "name": "Test power", "before": 180, "after": 220},
        ],
        "changed_classifications": [
            {
                "metric": "knee_bdc",
                "name": "Knee angle at BDC",
                "before": "below",
                "after": "within",
            }
        ],
        "power_warning": "Test power differs from the previous test (180 W, now 220 W);"
        " joint angles change with effort, so compare with care.",
    }


def test_reach_and_drop_clicked_at_different_points_dont_count_as_changed() -> None:
    # FR-7 amendment: the earlier test clicked the top of the hood, the later its tip.
    earlier = replace(
        EARLIER, measurements=BikeMeasurements(700.0, 60.0, 540.0, 80.0, BarPoint.HOOD_TOP)
    )
    later = replace(EARLIER, measurements=BikeMeasurements(700.0, 60.0, 580.0, 70.0))

    assert changed_fields(earlier, later) == []
