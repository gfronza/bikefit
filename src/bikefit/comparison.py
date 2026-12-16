import statistics
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from bikefit.calibration import BikeMeasurements
from bikefit.metrics import Metric, Summary
from bikefit.setup_snapshot import Setup

# Setup fields a comparison shows (FR-26), with their units.
SETUP_FIELDS = {
    "test_power_w": ("Test power", "W"),
    "stem_length_mm": ("Stem length", "mm"),
    "stem_angle_deg": ("Stem angle", "°"),
    "spacer_stack_mm": ("Spacer stack", "mm"),
    "crank_length_mm": ("Crank length", "mm"),
    "saddle_model": ("Saddle model", ""),
    "notes": ("Notes", ""),
    "camera_distance_mm": ("Camera distance", "mm"),
}
# FR-27 counts changes that move the rider: test power has its own warning (FR-22.b), notes
# describe a test rather than change it, and camera distance belongs to the capture.
POSITION_FIELDS = tuple(
    name for name in SETUP_FIELDS if name not in ("test_power_w", "notes", "camera_distance_mm")
)
MAX_POWER_DIFFERENCE_W = 5
# Measured from calibration clicks (FR-10), shown to the whole mm.
MEASURED_FIELDS = {
    "saddle_height_mm": "Saddle height",
    "setback_mm": "Saddle setback",
    "reach_mm": "Saddle-to-hood reach",
    "drop_mm": "Saddle-to-hood drop",
}
# Measured to the bar click, which moved from the top of the hood to its tip (FR-7 amendment).
BAR_FIELDS = ("reach_mm", "drop_mm")
# Clicks are good to 5 mm (NFR-4), so a smaller move may be click noise, not a change.
MEASURED_CHANGE_MM = 5


@dataclass(frozen=True, slots=True)
class FitTestSummary:
    """What a comparison needs from a test."""

    created_at: datetime
    setup: Setup
    measurements: BikeMeasurements
    metrics: Mapping[Metric, Summary]


@dataclass(frozen=True, slots=True)
class Combined:
    """A metric's medians over tests at one setup (FR-26 amendment)."""

    median: float
    """The median of the tests' medians, to 0.1 as reports show it."""
    low: float
    high: float
    tests: int
    """How many tests measured the metric, this one included."""


def measured_change(name: str, before: BikeMeasurements, after: BikeMeasurements) -> int | None:
    """A measured field's change as the two values are shown, or None when the bar was
    clicked at different points, so reach and drop can't be compared."""
    if name in BAR_FIELDS and before.bar_point != after.bar_point:
        return None
    after_mm: int = round(getattr(after, name))
    before_mm: int = round(getattr(before, name))
    return after_mm - before_mm


def not_comparable(after: BikeMeasurements) -> str:
    return f"not comparable ({after.bar_point.value} now)"


def changed_position_fields(
    before: Setup, after: Setup, measured_before: BikeMeasurements, measured_after: BikeMeasurements
) -> list[str]:
    """Labels of the fields that moved the rider, measured ones first."""
    measured = [
        label
        for name, label in MEASURED_FIELDS.items()
        if abs(measured_change(name, measured_before, measured_after) or 0) > MEASURED_CHANGE_MM
    ]
    typed = [
        SETUP_FIELDS[name][0]
        for name in POSITION_FIELDS
        if getattr(before, name) != getattr(after, name)
    ]
    return measured + typed


def multiple_changes_warning(
    before: Setup, after: Setup, measured_before: BikeMeasurements, measured_after: BikeMeasurements
) -> str | None:
    """FR-27: with two changes at once, neither one's effect can be told apart."""
    changed = changed_position_fields(before, after, measured_before, measured_after)
    if len(changed) < 2:
        return None
    labels = ", ".join(label.lower() for label in changed)
    return (
        f"{len(changed)} setup fields changed since the previous test ({labels}); "
        "their effects can't be told apart."
    )


def power_mismatch_warning(
    before: Setup, after: Setup, reference: str = "the previous test"
) -> str | None:
    """FR-22.b: angles change with effort, so tests at different powers don't compare.
    `reference` names the test `before` came from."""
    if abs(after.test_power_w - before.test_power_w) <= MAX_POWER_DIFFERENCE_W:
        return None
    return (
        f"Test power differs from {reference} ({before.test_power_w} W, now "
        f"{after.test_power_w} W); joint angles change with effort, so compare with care."
    )


def same_setup_run(
    latest_first: Iterable[FitTestSummary], setup: Setup, measured: BikeMeasurements
) -> tuple[FitTestSummary, ...]:
    """The bike's latest tests with this test's setup, oldest first (FR-26 amendment).

    Each is compared with this test, not with its neighbour, so moves under 5 mm can't add
    up along the run. `latest_first` is read only up to the first test that differs.
    """
    run = []
    for test in latest_first:
        if (
            changed_position_fields(test.setup, setup, test.measurements, measured)
            or abs(test.setup.test_power_w - setup.test_power_w) > MAX_POWER_DIFFERENCE_W
        ):
            break
        run.append(test)
    return tuple(reversed(run))


def combine(
    run: Sequence[FitTestSummary], medians: Mapping[Metric, float]
) -> dict[Metric, Combined]:
    """Each of this test's medians combined with the run's, as the reports show them."""
    combined = {}
    for metric, median in medians.items():
        shown = [round(t.metrics[metric].median, 1) for t in run if metric in t.metrics]
        shown.append(round(median, 1))
        # Rounded so the report and Claude classify the same value: two tests give midpoints.
        combined[metric] = Combined(
            round(statistics.median(shown), 1), min(shown), max(shown), len(shown)
        )
    return combined
