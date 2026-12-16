import json
import sqlite3
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import anthropic
import httpx2
import pytest
from test_claude import error, unreachable
from test_storage import CALIBRATION

from bikefit.bar_position import Cockpit
from bikefit.bike import Bike, Geometry
from bikefit.calibration import BikeMeasurements
from bikefit.claude import FALLBACK_BETA, ClaudeCall, Outcome, save_api_key
from bikefit.comparison import FitTestSummary
from bikefit.errors import StorageError
from bikefit.fit_test import AnalysisRecord, FitTest, recommend_for
from bikefit.metrics import Metric, Summary
from bikefit.presets import Preset, Range
from bikefit.profile import Discipline, Profile
from bikefit.recommendations import (
    SCHEMA,
    SYSTEM,
    BarTarget,
    ComponentOption,
    Direction,
    Parameter,
    Recommendation,
    Recommendations,
    fit_facts,
    from_json,
    recommend,
    to_json,
)
from bikefit.report import RECOMMENDATIONS_SLOT, complete_report
from bikefit.setup_snapshot import Setup
from bikefit.storage import MIGRATIONS, Storage
from bikefit.tracking import Side, TrackerInfo

NOW = datetime(2026, 12, 14, 9, 30, tzinfo=UTC)
MODEL = "claude-opus-5-5"
FACTS = '{"metrics": []}'

type Respond = Callable[[httpx2.Request], httpx2.Response]

GOOD: dict[str, Any] = {
    "recommendations": [
        {
            "parameter": "saddle_height",
            "direction": "increase",
            "amount": 5,
            "reason": "The knee is too bent at the bottom of the stroke.",
            "metrics": ["knee_bdc"],
            "next_change": True,
        },
        {
            "parameter": "stem_length",
            "direction": "decrease",
            "amount": 10,
            "reason": "A shorter reach opens the hip.",
            "metrics": ["hip_tdc", "torso"],
            "next_change": False,
        },
    ],
    "bar_target": None,
}
GOOD_ITEMS = (
    Recommendation(
        Parameter.SADDLE_HEIGHT,
        Direction.INCREASE,
        5.0,
        "The knee is too bent at the bottom of the stroke.",
        (Metric.KNEE_BDC,),
        next_change=True,
    ),
    Recommendation(
        Parameter.STEM_LENGTH,
        Direction.DECREASE,
        10.0,
        "A shorter reach opens the hip.",
        (Metric.HIP_TDC, Metric.TORSO),
        next_change=False,
    ),
)


def streamed(
    answer: object,
    model: str = MODEL,
    stop: str = "end_turn",
    usage: tuple[int, int] = (100, 20),
    iterations: list[dict[str, Any]] | None = None,
) -> Respond:
    """A streamed Messages API answer, as server-sent events."""
    text = answer if isinstance(answer, str) else json.dumps(answer)

    def respond(request: httpx2.Request) -> httpx2.Response:
        def event(name: str, data: dict[str, Any]) -> str:
            return f"event: {name}\ndata: {json.dumps(data)}\n\n"

        final_usage: dict[str, Any] = {"output_tokens": usage[1]}
        if iterations is not None:
            final_usage["iterations"] = iterations
        start: dict[str, Any] = {
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "model": model,
            "content": [],
            "stop_reason": None,
            "stop_sequence": None,
            "usage": {"input_tokens": usage[0], "output_tokens": 1},
        }
        body = "".join(
            (
                event("message_start", {"type": "message_start", "message": start}),
                event(
                    "content_block_start",
                    {
                        "type": "content_block_start",
                        "index": 0,
                        "content_block": {"type": "text", "text": ""},
                    },
                ),
                event(
                    "content_block_delta",
                    {
                        "type": "content_block_delta",
                        "index": 0,
                        "delta": {"type": "text_delta", "text": text},
                    },
                ),
                event("content_block_stop", {"type": "content_block_stop", "index": 0}),
                event(
                    "message_delta",
                    {
                        "type": "message_delta",
                        "delta": {"stop_reason": stop, "stop_sequence": None},
                        "usage": final_usage,
                    },
                ),
                event("message_stop", {"type": "message_stop"}),
            )
        )
        return httpx2.Response(
            200, content=body.encode(), headers={"content-type": "text/event-stream"}
        )

    return respond


class FakeClaude:
    """The Claude API, answering each request with the next response in line."""

    def __init__(self, *responses: Respond) -> None:
        self._responses = list(responses)
        self.requests: list[httpx2.Request] = []

    def client(self, key: str) -> anthropic.Anthropic:
        transport = httpx2.MockTransport(self._handle)
        return anthropic.Anthropic(
            api_key=key,
            max_retries=0,
            http_client=anthropic.DefaultHttpxClient(transport=transport),
        )

    def body(self, index: int = -1) -> dict[str, Any]:
        result: dict[str, Any] = json.loads(self.requests[index].content)
        return result

    def _handle(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        assert self._responses, "an unexpected Claude call"
        return self._responses.pop(0)(request)


def test_recommendations_are_ranked_with_one_next_change() -> None:  # AC-29, FR-35
    save_api_key("sk-ant-test")
    claude = FakeClaude(streamed(GOOD))

    outcome = recommend(FACTS, MODEL, lambda: NOW, claude.client)

    assert outcome.value == Recommendations(MODEL, GOOD_ITEMS)
    assert outcome.problem is None
    assert outcome.calls == (ClaudeCall(NOW, "recommendations", MODEL, 100, 20),)
    body = claude.body()
    assert body["model"] == MODEL
    assert body["system"] == SYSTEM
    assert body["messages"] == [{"role": "user", "content": FACTS}]
    assert body["output_config"] == {
        "effort": "high",
        "format": {"type": "json_schema", "schema": SCHEMA},
    }
    assert body["fallbacks"] == "default"
    assert FALLBACK_BETA in claude.requests[0].headers["anthropic-beta"]


def test_an_empty_answer_means_no_changes() -> None:
    save_api_key("sk-ant-test")

    outcome = recommend(
        FACTS,
        MODEL,
        lambda: NOW,
        FakeClaude(streamed({"recommendations": [], "bar_target": None})).client,
    )

    assert outcome.value == Recommendations(MODEL, ())
    assert outcome.problem is None


def test_enum_values_are_read_whatever_their_case() -> None:
    save_api_key("sk-ant-test")
    entry = GOOD["recommendations"][0] | {
        "parameter": "Saddle_Height",
        "direction": "Increase",
        "metrics": ["Knee_BDC"],
    }

    outcome = recommend(
        FACTS,
        MODEL,
        lambda: NOW,
        FakeClaude(streamed({"recommendations": [entry], "bar_target": None})).client,
    )

    assert outcome.value == Recommendations(MODEL, GOOD_ITEMS[:1])


def with_first(**changes: object) -> dict[str, Any]:
    first, second = GOOD["recommendations"]
    return {"recommendations": [first | changes, second], "bar_target": None}


@pytest.mark.parametrize(
    ("answer", "problem"),
    [
        (with_first(next_change=False), "exactly one recommendation must be the next change"),
        (
            {"recommendations": [GOOD["recommendations"][0]] * 2, "bar_target": None},
            "exactly one recommendation must be the next change",
        ),
        (with_first(amount=0), "amount 0 must be a number above 0"),
        (with_first(amount=-5), "amount -5 must be a number above 0"),
        (with_first(amount="5"), "amount '5' must be a number above 0"),
        (with_first(metrics=[]), "each recommendation must address a metric"),
        (with_first(metrics=["saddle"]), "'SADDLE'"),
        (with_first(reason="  "), "each recommendation needs a reason"),
        (with_first(next_change="true"), "next_change 'true' must be true or false"),
        (with_first(parameter="cleats"), "'cleats' is not a valid Parameter"),
        ("not json", "Expecting value: line 1 column 1 (char 0)"),
    ],
)
def test_an_answer_that_makes_no_sense_is_refused_but_recorded(
    answer: object, problem: str
) -> None:  # FR-34, FR-35
    save_api_key("sk-ant-test")

    outcome = recommend(FACTS, MODEL, lambda: NOW, FakeClaude(streamed(answer)).client)

    assert outcome.value is None
    assert outcome.problem == f"Claude's answer can't be used ({problem})"
    assert outcome.calls == (ClaudeCall(NOW, "recommendations", MODEL, 100, 20),)


@pytest.mark.parametrize(
    ("stop", "problem"),
    [
        ("refusal", "Claude declined to answer"),
        ("max_tokens", "Claude's answer was cut off"),
    ],
)
def test_a_refused_or_cut_off_answer_says_so_and_is_recorded(stop: str, problem: str) -> None:
    save_api_key("sk-ant-test")

    outcome = recommend(FACTS, MODEL, lambda: NOW, FakeClaude(streamed(GOOD, stop=stop)).client)

    assert outcome.value is None
    assert outcome.problem == problem
    assert len(outcome.calls) == 1


def test_a_fallback_records_both_models() -> None:  # FR-35
    save_api_key("sk-ant-test")
    hops = [
        {"type": "message", "model": MODEL, "input_tokens": 90, "output_tokens": 3},
        {
            "type": "fallback_message",
            "model": "claude-opus-5",
            "input_tokens": 100,
            "output_tokens": 20,
        },
    ]
    claude = FakeClaude(streamed(GOOD, model="claude-opus-5", iterations=hops))

    outcome = recommend(FACTS, MODEL, lambda: NOW, claude.client)

    assert outcome.value == Recommendations("claude-opus-5", GOOD_ITEMS)
    assert outcome.calls == (
        ClaudeCall(NOW, "recommendations", MODEL, 90, 3),
        ClaudeCall(NOW, "recommendations", "claude-opus-5", 100, 20),
    )


@pytest.mark.parametrize(
    ("respond", "problem"),
    [
        (error(401, "authentication_error"), "the API key was refused"),
        (unreachable, "can't reach the Claude API; check the network connection"),
    ],
)
def test_a_failed_call_says_why_and_records_nothing(respond: Respond, problem: str) -> None:
    save_api_key("sk-ant-test")

    outcome = recommend(FACTS, MODEL, lambda: NOW, FakeClaude(respond).client)

    assert outcome == Outcome(None, problem, ())


def test_without_a_key_claude_isnt_asked() -> None:
    claude = FakeClaude()

    outcome = recommend(FACTS, MODEL, lambda: NOW, claude.client)

    assert outcome.problem == "no API key: save one in Settings or set ANTHROPIC_API_KEY"
    assert claude.requests == []


@pytest.mark.parametrize(
    ("parameter", "direction", "amount", "action"),
    [
        (Parameter.SADDLE_HEIGHT, Direction.INCREASE, 5, "Raise the saddle by 5 mm"),
        (Parameter.SADDLE_HEIGHT, Direction.DECREASE, 3, "Lower the saddle by 3 mm"),
        (Parameter.SADDLE_SETBACK, Direction.INCREASE, 4, "Move the saddle back by 4 mm"),
        (Parameter.SADDLE_SETBACK, Direction.DECREASE, 4, "Move the saddle forward by 4 mm"),
        (Parameter.STEM_LENGTH, Direction.INCREASE, 10, "Fit a stem 10 mm longer"),
        (Parameter.STEM_ANGLE, Direction.DECREASE, 6, "Angle the stem down by 6°"),
        (Parameter.SPACER_STACK, Direction.INCREASE, 10, "Add 10 mm of spacers"),
        (Parameter.SPACER_STACK, Direction.DECREASE, 5, "Remove 5 mm of spacers"),
        (Parameter.CRANK_LENGTH, Direction.DECREASE, 2.5, "Fit cranks 2.5 mm shorter"),
        (Parameter.SADDLE_HEIGHT, Direction.INCREASE, 4.96, "Raise the saddle by 5 mm"),
    ],
)
def test_each_change_reads_as_an_action(
    parameter: Parameter, direction: Direction, amount: float, action: str
) -> None:
    item = Recommendation(parameter, direction, amount, "why", (Metric.KNEE_BDC,), next_change=True)

    assert item.action == action


PRESET = Preset(
    "gravel",
    "Gravel endurance",
    {Metric.KNEE_BDC: Range(145, 155), Metric.TORSO: Range(35, 45)},
)
PROFILE = Profile(1700, 810, 90, 180, Discipline.GRAVEL, "Fictional: stiff.", "Fictional: sore.")


def test_claude_reads_the_tests_metrics_targets_setup_geometry_and_profile() -> None:  # FR-29
    facts = json.loads(
        fit_facts(
            {
                Metric.KNEE_BDC: Summary(144.96, 3.04),
                Metric.TORSO: Summary(40.0, 2.0),
                Metric.ELBOW: Summary(150.0, 5.0),
                Metric.KOPS: Summary(12.34, 4.0),
            },
            PRESET,
            Setup(180, stem_length_mm=100, stem_angle_deg=-6, saddle_model="Argo"),
            BikeMeasurements(720.4, 60.6, 540.0, 80.2),
            Geometry(stack_mm=582, reach_mm=403, wheelbase_mm=1067),
            PROFILE,
            88.6,
            12,
        )
    )

    assert facts == {
        "rider": {
            "height_mm": 1700,
            "inseam_mm": 810,
            "discipline": "gravel",
            "target_cadence_rpm": 90,
            "flexibility_notes": "Fictional: stiff.",
            "injury_notes": "Fictional: sore.",
        },
        "frame_geometry": {"stack_mm": 582, "reach_mm": 403, "wheelbase_mm": 1067},
        "setup": {
            "saddle_height_mm": 720,
            "saddle_setback_mm": 61,
            "saddle_to_hood_reach_mm": 540,
            "saddle_to_hood_drop_mm": 80,
            "reach_and_drop_to": "hood tip",
            "test_power_w": 180,
            "stem_length_mm": 100,
            "stem_angle_deg": -6,
            "saddle_model": "Argo",
        },
        "test": {"usable_strokes": 12, "cadence_rpm": 89, "same_setup_tests": 1},
        "targets": "gravel: Gravel endurance",
        "metrics": [
            {
                "metric": "knee_bdc",
                "name": "Knee angle at BDC",
                "unit": "°",
                "median": 145.0,
                "iqr": 3.0,
                "target": [145, 155],
                "versus_target": "within",
            },
            {
                "metric": "torso",
                "name": "Torso angle (stroke mean)",
                "unit": "°",
                "median": 40.0,
                "iqr": 2.0,
                "target": [35, 45],
                "versus_target": "within",
            },
            {
                "metric": "elbow",
                "name": "Elbow angle (stroke mean)",
                "unit": "°",
                "median": 150.0,
                "iqr": 5.0,
                "target": None,
                "versus_target": None,
            },
            {
                "metric": "kops",
                "name": "KOPS offset",
                "unit": "mm",
                "median": 12.3,
                "iqr": 4.0,
                "target": None,
                "versus_target": None,
            },
        ],
    }


def test_without_a_profile_claude_is_told_there_is_none() -> None:
    facts = json.loads(
        fit_facts({}, PRESET, Setup(180), BikeMeasurements(0, 0, 0, 0), Geometry(), None, None, 0)
    )

    assert facts["rider"] is None
    assert facts["test"] == {"usable_strokes": 0, "cadence_rpm": None, "same_setup_tests": 1}


def test_claude_reads_medians_combined_over_same_setup_tests() -> None:  # FR-29 amendment
    def earlier(knee: float) -> FitTestSummary:
        metrics = {Metric.KNEE_BDC: Summary(knee, 2.0)}
        return FitTestSummary(NOW, Setup(180), BikeMeasurements(0, 0, 0, 0), metrics)

    facts = json.loads(
        fit_facts(
            {Metric.KNEE_BDC: Summary(154.4, 3.2), Metric.KOPS: Summary(-28.0, 7.8)},
            PRESET,
            Setup(180),
            BikeMeasurements(0, 0, 0, 0),
            Geometry(),
            PROFILE,
            92.0,
            67,
            (earlier(149.4), earlier(156.0)),
        )
    )

    assert facts["test"]["same_setup_tests"] == 3
    knee, kops = facts["metrics"]
    assert knee == {
        "metric": "knee_bdc",
        "name": "Knee angle at BDC",
        "unit": "°",
        "median": 154.4,
        "iqr": 3.2,
        "this_test_median": 154.4,
        "range_over_tests": [149.4, 156.0],
        "tests_combined": 3,
        "target": [145, 155],
        "versus_target": "within",
    }
    # Earlier tests without a KOPS offset leave it as this test's own.
    assert (
        kops["median"],
        kops["this_test_median"],
        kops["range_over_tests"],
        kops["tests_combined"],
    ) == (-28.0, -28.0, [-28.0, -28.0], 1)


def test_the_combined_median_decides_the_classification() -> None:  # FR-29 amendment
    earlier = FitTestSummary(
        NOW, Setup(180), BikeMeasurements(0, 0, 0, 0), {Metric.KNEE_BDC: Summary(156.0, 2.0)}
    )

    facts = json.loads(
        fit_facts(
            {Metric.KNEE_BDC: Summary(154.0, 3.0)},
            PRESET,
            Setup(180),
            BikeMeasurements(0, 0, 0, 0),
            Geometry(),
            None,
            None,
            20,
            (earlier, earlier),
        )
    )

    (knee,) = facts["metrics"]
    assert (knee["median"], knee["this_test_median"], knee["versus_target"]) == (
        156.0,
        154.0,
        "above",
    )


SLOTTED = f"<body>\n<h2>Metrics</h2>\n{RECOMMENDATIONS_SLOT}\n<h2>Key positions</h2>\n</body>"


def test_the_report_shows_the_ranked_list_and_the_next_change() -> None:  # FR-29, FR-30
    marked_up = Recommendation(
        Parameter.CRANK_LENGTH,
        Direction.DECREASE,
        2.5,
        "Hip <closes> & pinches.",
        (Metric.HIP_TDC,),
        next_change=False,
    )

    html = complete_report(SLOTTED, Recommendations(MODEL, (*GOOD_ITEMS, marked_up)))

    assert html == (
        "<body>\n<h2>Metrics</h2>\n<h2>Recommendations</h2>\n"
        '<p class="next">Next change: Raise the saddle by 5 mm.</p>\n'
        "<ol>\n"
        "<li><strong>Raise the saddle by 5 mm</strong> (next change)"
        "<br>The knee is too bent at the bottom of the stroke."
        "<br>Addresses: Knee angle at BDC</li>\n"
        "<li><strong>Fit a stem 10 mm shorter</strong><br>A shorter reach opens the hip."
        "<br>Addresses: Hip angle at TDC (minimum), Torso angle (stroke mean)</li>\n"
        "<li><strong>Fit cranks 2.5 mm shorter</strong><br>Hip &lt;closes&gt; &amp; pinches."
        "<br>Addresses: Hip angle at TDC (minimum)</li>\n"
        "</ol>\n"
        f"<p>Suggested by Claude ({MODEL}) from the measurements above. "
        "Make the next change, then test again.</p>\n"
        "<h2>Key positions</h2>\n</body>"
    )


def test_the_next_change_need_not_rank_first() -> None:  # FR-30
    first, second = GOOD_ITEMS
    items = (replace(first, next_change=False), replace(second, next_change=True))

    html = complete_report(SLOTTED, Recommendations(MODEL, items))

    assert '<p class="next">Next change: Fit a stem 10 mm shorter.</p>' in html
    assert "<strong>Fit a stem 10 mm shorter</strong> (next change)" in html


def test_the_report_says_when_no_change_is_recommended() -> None:
    html = complete_report(SLOTTED, Recommendations(MODEL, ()))

    assert "<h2>Recommendations</h2>\n<p>No changes recommended.</p>\n" in html
    assert "<ol>" not in html


def test_missing_recommendations_are_marked_unavailable() -> None:  # FR-34
    html = complete_report(SLOTTED, None)

    assert (
        '<h2>Recommendations</h2>\n<p class="flag">Unavailable: Claude gave no recommendations '
        "for this analysis. Use Regenerate recommendations on the Test tab.</p>"
    ) in html
    assert RECOMMENDATIONS_SLOT not in html


def record(recommendations: Recommendations | None = None) -> AnalysisRecord:
    return AnalysisRecord(
        created_at=NOW,
        tracker=TrackerInfo("fake", "m", "1", {}),
        detected_strokes=3,
        usable_strokes=3,
        cadence_rpm=90.0,
        metrics={Metric.KNEE_BDC: Summary(140.0, 2.0)},
        report_html=SLOTTED,
        recommendations=recommendations,
    )


def test_recommendations_are_stored_with_their_analysis(tmp_path: Path) -> None:  # FR-34
    later = Recommendations("claude-opus-5", (replace(GOOD_ITEMS[1], next_change=True),))
    with Storage(tmp_path / "bikefit.db") as storage:
        bike_id = storage.add_bike(Bike("Terravox Evo", Side.LEFT, "gravel", Geometry()))
        test = FitTest(bike_id, NOW, "IMG.MOV", None, Setup(180), CALIBRATION)
        test_id = storage.add_test(test, record(Recommendations(MODEL, GOOD_ITEMS)))
        storage.add_analysis(test_id, record())
        storage.set_recommendations(test_id, later)

    with Storage(tmp_path / "bikefit.db") as storage:
        first, second = storage.analyses(test_id)
        assert first.recommendations == Recommendations(MODEL, GOOD_ITEMS)
        assert second.recommendations == later
        with pytest.raises(StorageError, match="test 99 has no analysis"):
            storage.set_recommendations(99, later)


def test_claude_isnt_asked_without_usable_strokes(tmp_path: Path) -> None:
    save_api_key("sk-ant-test")
    claude = FakeClaude()
    bike = Bike("Terravox Evo", Side.LEFT, "gravel", Geometry())
    no_strokes = replace(record(), usable_strokes=0, cadence_rpm=None, metrics={})

    outcome = recommend_for(
        no_strokes, bike, Setup(180), CALIBRATION, None, tmp_path, MODEL, lambda: NOW, claude.client
    )

    assert outcome == Outcome(None, "no usable strokes to base them on", ())
    assert claude.requests == []


def test_a_report_saved_before_recommendations_gets_them_when_regenerated(
    tmp_path: Path,
) -> None:  # FR-34
    path = tmp_path / "bikefit.db"
    old_report = SLOTTED.replace(RECOMMENDATIONS_SLOT + "\n", "")
    with sqlite3.connect(path, autocommit=True) as db:
        for statements in MIGRATIONS[:4]:
            for statement in statements:
                db.execute(statement)
        db.execute("PRAGMA user_version = 4")
        db.execute(
            "INSERT INTO analysis (test_id, created_at, tracker, detected_strokes,"
            " usable_strokes, cadence_rpm, metrics, report_html)"
            " VALUES (1, ?, ?, 3, 3, 90, '{}', ?)",
            (
                NOW.isoformat(),
                json.dumps({"name": "fake", "model": "m", "version": "1", "settings": {}}),
                old_report,
            ),
        )
    db.close()

    with Storage(path) as storage:
        storage.set_recommendations(1, Recommendations(MODEL, GOOD_ITEMS))
        analysis = storage.latest_analysis(1)

    assert complete_report(analysis.report_html, analysis.recommendations) == complete_report(
        SLOTTED, Recommendations(MODEL, GOOD_ITEMS)
    )


def test_a_recommendations_call_stays_within_the_cost_cap() -> None:  # NFR-9
    save_api_key("sk-ant-test")
    claude = FakeClaude(streamed(GOOD))

    recommend(FACTS, MODEL, lambda: NOW, claude.client)

    opus_output_usd_per_token = 20 / 1_000_000
    assert claude.body()["max_tokens"] * opus_output_usd_per_token <= 0.45  # leaves the input


BAR_TARGET: dict[str, Any] = {
    "forward_mm": -10,
    "up_mm": 5,
    "options": [
        {
            "stem_length_mm": 90,
            "stem_angle_deg": -6,
            "spacer_stack_mm": 20,
            "note": "Same stem, shorter.",
        },
        {"stem_length_mm": 100, "stem_angle_deg": 6, "spacer_stack_mm": 10, "note": "Flip <it>."},
    ],
}
OPTIONS = (
    ComponentOption(Cockpit(90, -6, 20), "Same stem, shorter."),
    ComponentOption(Cockpit(100, 6, 10), "Flip <it>."),
)


def test_claude_can_set_a_bar_target_with_component_options() -> None:  # FR-31.a
    save_api_key("sk-ant-test")
    claude = FakeClaude(streamed(GOOD | {"bar_target": BAR_TARGET}))

    outcome = recommend(FACTS, MODEL, lambda: NOW, claude.client)

    assert outcome.value == Recommendations(MODEL, GOOD_ITEMS, BarTarget(-10, 5, OPTIONS))
    assert "bar_target" in SCHEMA["required"]


def with_option(**changes: object) -> dict[str, Any]:
    first, second = BAR_TARGET["options"]
    return GOOD | {"bar_target": BAR_TARGET | {"options": [first | changes, second]}}


def test_a_slammed_stem_is_a_valid_option() -> None:
    save_api_key("sk-ant-test")

    outcome = recommend(
        FACTS, MODEL, lambda: NOW, FakeClaude(streamed(with_option(spacer_stack_mm=0))).client
    )

    assert outcome.value is not None and outcome.value.bar is not None
    assert outcome.value.bar.options[0].cockpit == Cockpit(90, -6, 0)


@pytest.mark.parametrize(
    ("answer", "problem"),
    [
        (with_option(stem_length_mm=0), "stem length 0 mm must be above 0"),
        (with_option(stem_angle_deg=95), "stem angle 95° must be between -90 and 90"),
        (with_option(spacer_stack_mm=-5), "spacer stack -5 mm can't be negative"),
        (with_option(spacer_stack_mm="10"), "'10' must be a number"),
        (
            GOOD | {"bar_target": BAR_TARGET | {"options": []}},
            "a bar target needs a stem and spacer combination",
        ),
        (GOOD | {"bar_target": BAR_TARGET | {"up_mm": True}}, "True must be a number"),
    ],
)
def test_an_impossible_component_option_is_refused(answer: object, problem: str) -> None:
    save_api_key("sk-ant-test")

    outcome = recommend(FACTS, MODEL, lambda: NOW, FakeClaude(streamed(answer)).client)

    assert outcome.problem == f"Claude's answer can't be used ({problem})"


@pytest.mark.parametrize(
    ("geometry", "setup", "head_tube", "current"),
    [
        (
            Geometry(head_tube_angle_deg=73),
            Setup(180, stem_length_mm=100, stem_angle_deg=-6, spacer_stack_mm=20),
            73,
            Cockpit(100, -6, 20),
        ),
        (Geometry(), Setup(180, stem_length_mm=100, stem_angle_deg=-6), None, None),
        (
            Geometry(head_tube_angle_deg=73),
            Setup(180, stem_length_mm=100, spacer_stack_mm=20),
            73,
            None,
        ),
        (
            Geometry(head_tube_angle_deg=73),
            Setup(180, stem_angle_deg=-6, spacer_stack_mm=20),
            73,
            None,
        ),
    ],
)
def test_the_target_keeps_what_the_solver_needs(
    tmp_path: Path,
    geometry: Geometry,
    setup: Setup,
    head_tube: float | None,
    current: Cockpit | None,
) -> None:
    save_api_key("sk-ant-test")
    claude = FakeClaude(streamed(GOOD | {"bar_target": BAR_TARGET}))
    bike = Bike("Terravox Evo", Side.LEFT, "gravel", geometry)

    outcome = recommend_for(
        record(), bike, setup, CALIBRATION, None, tmp_path, MODEL, lambda: NOW, claude.client
    )

    assert outcome.value is not None
    assert outcome.value.bar == BarTarget(-10, 5, OPTIONS, head_tube, current)


def test_the_report_places_each_option_against_the_target() -> None:  # AC-30, FR-31.a
    bar = BarTarget(-10, 5, OPTIONS, 73, Cockpit(100, -6, 20))

    html = complete_report(SLOTTED, Recommendations(MODEL, GOOD_ITEMS, bar))

    # Now: (92.3, 38.2); target (82.3, 43.2); 90 mm stem: (82.5, 36.3), 6.9 mm off;
    # 100 mm at +6° on 10 mm: (89.1, 48.6), 8.7 mm off.
    assert (
        "<h3>Bar position</h3>\n"
        "<p>Target: the bar 10 mm back and 5 mm up from where it is now. Positions are from the "
        "top of the head tube.</p>\n"
        "<table><tr><th>Option</th><th>Stem</th><th>Spacers</th><th>Ahead</th><th>Up</th>"
        "<th>From target</th><th>Why</th></tr>\n"
        "<tr><td>Now</td><td>100 mm at -6°</td><td>20 mm</td><td>92 mm</td><td>38 mm</td>"
        "<td>11 mm</td><td></td></tr>\n"
        "<tr><td>1</td><td>90 mm at -6°</td><td>20 mm</td><td>82 mm</td><td>36 mm</td>"
        "<td>7 mm</td><td>Same stem, shorter.</td></tr>\n"
        "<tr><td>2</td><td>100 mm at 6°</td><td>10 mm</td><td>89 mm</td><td>49 mm</td>"
        "<td>9 mm</td><td>Flip &lt;it&gt;.</td></tr>\n"
        "</table>\n"
    ) in html
    assert html.index("</ol>") < html.index("<h3>Bar position</h3>") < html.index("Suggested by")


@pytest.mark.parametrize(("head_tube", "current"), [(None, Cockpit(100, -6, 20)), (73, None)])
def test_without_the_head_tube_angle_or_cockpit_positions_are_not_computed(
    head_tube: float | None, current: Cockpit | None
) -> None:
    bar = BarTarget(8, -4, OPTIONS[:1], head_tube, current)

    html = complete_report(SLOTTED, Recommendations(MODEL, GOOD_ITEMS, bar))

    assert "<p>Target: the bar 8 mm forward and 4 mm down from where it is now." in html
    assert (
        "<p class=\"flag\">Bar positions need the bike's head tube angle and the test's stem "
        "length, stem angle and spacer stack.</p>"
    ) in html
    assert (
        "<tr><td>1</td><td>90 mm at -6°</td><td>20 mm</td><td>not computed</td><td></td><td></td>"
        "<td>Same stem, shorter.</td></tr>"
    ) in html


@pytest.mark.parametrize(
    "bar",
    [
        BarTarget(-10, 5, OPTIONS, 73, Cockpit(100, -6, 20)),
        BarTarget(-10, 5, OPTIONS, None, None),
        None,
    ],
)
def test_a_bar_target_survives_storage(tmp_path: Path, bar: BarTarget | None) -> None:
    stored = Recommendations(MODEL, GOOD_ITEMS, bar)
    with Storage(tmp_path / "bikefit.db") as storage:
        bike_id = storage.add_bike(Bike("Terravox Evo", Side.LEFT, "gravel", Geometry()))
        test_id = storage.add_test(
            FitTest(bike_id, NOW, "IMG.MOV", None, Setup(180), CALIBRATION), record(stored)
        )

        assert storage.latest_analysis(test_id).recommendations == stored


def test_recommendations_saved_before_bar_targets_still_load() -> None:
    saved = to_json(Recommendations(MODEL, GOOD_ITEMS))
    older = json.dumps({k: v for k, v in json.loads(saved).items() if k != "bar_target"})

    assert from_json(older) == Recommendations(MODEL, GOOD_ITEMS)
