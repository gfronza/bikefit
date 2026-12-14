"""Where the bar ends up for a stem and spacer stack (FR-31): plain trigonometry, no Claude."""

import math
from dataclasses import dataclass

from bikefit.errors import BikeError


@dataclass(frozen=True, slots=True)
class Cockpit:
    stem_length_mm: float
    stem_angle_deg: float
    """Against the line square to the steerer; negative points down, so -17° is level on a 73°
    head tube."""
    spacer_stack_mm: float
    """From the top of the head tube to the stem's centreline along the steerer."""


@dataclass(frozen=True, slots=True)
class BarPosition:
    """The stem's bar clamp: from the top of the head tube (the frame's stack and reach point),
    or from the BB centre where a function says so."""

    forward_mm: float
    up_mm: float

    def distance_to(self, other: BarPosition) -> float:
        return math.hypot(other.forward_mm - self.forward_mm, other.up_mm - self.up_mm)


def bar_position(head_tube_angle_deg: float, cockpit: Cockpit) -> BarPosition:
    """FR-31. The steerer leans back at the head tube angle; spacers raise the stem along it.
    A line square to the steerer points forward and up by 90° less the head tube angle."""
    if not 0 < head_tube_angle_deg < 90:
        raise BikeError("head tube angle must be between 0 and 90°")
    head_tube = math.radians(head_tube_angle_deg)
    stem = math.radians(90 - head_tube_angle_deg + cockpit.stem_angle_deg)
    return BarPosition(
        forward_mm=-cockpit.spacer_stack_mm * math.cos(head_tube)
        + cockpit.stem_length_mm * math.cos(stem),
        up_mm=cockpit.spacer_stack_mm * math.sin(head_tube)
        + cockpit.stem_length_mm * math.sin(stem),
    )
