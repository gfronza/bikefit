from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime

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
}
# FR-27 counts changes that move the rider: test power has its own warning (FR-22.b), and
# notes describe a test rather than change it.
POSITION_FIELDS = tuple(name for name in SETUP_FIELDS if name not in ("test_power_w", "notes"))
MAX_POWER_DIFFERENCE_W = 5


@dataclass(frozen=True, slots=True)
class PreviousTest:
    """What a comparison needs from the bike's previous test."""

    created_at: datetime
    setup: Setup
    metrics: Mapping[Metric, Summary]


def changed_position_fields(before: Setup, after: Setup) -> list[str]:
    return [name for name in POSITION_FIELDS if getattr(before, name) != getattr(after, name)]


def multiple_changes_warning(before: Setup, after: Setup) -> str | None:
    """FR-27: with two changes at once, neither one's effect can be told apart."""
    changed = changed_position_fields(before, after)
    if len(changed) < 2:
        return None
    labels = ", ".join(SETUP_FIELDS[name][0].lower() for name in changed)
    return (
        f"{len(changed)} setup fields changed since the previous test ({labels}); "
        "their effects can't be told apart."
    )


def power_mismatch_warning(before: Setup, after: Setup) -> str | None:
    """FR-22.b: angles change with effort, so tests at different powers don't compare."""
    if abs(after.test_power_w - before.test_power_w) <= MAX_POWER_DIFFERENCE_W:
        return None
    return (
        f"Test power differs from the previous test ({before.test_power_w} W, now "
        f"{after.test_power_w} W); joint angles change with effort, so compare with care."
    )
