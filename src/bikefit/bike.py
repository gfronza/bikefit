import math
from dataclasses import dataclass, fields

from bikefit.errors import BikeError
from bikefit.tracking import Side


@dataclass(frozen=True, slots=True)
class Geometry:
    """One frame size's geometry (FR-3 fields). None means the field isn't known."""

    stack_mm: float | None = None
    reach_mm: float | None = None
    seat_tube_angle_deg: float | None = None
    head_tube_angle_deg: float | None = None
    head_tube_length_mm: float | None = None
    wheelbase_mm: float | None = None
    bb_drop_mm: float | None = None
    """Negative when the BB sits above the axle line."""
    seat_tube_length_mm: float | None = None
    fork_offset_mm: float | None = None

    def __post_init__(self) -> None:
        for field in fields(self):
            value = getattr(self, field.name)
            if value is None:
                continue
            label = GEOMETRY_LABELS[field.name]
            if not math.isfinite(value):
                raise BikeError(f"{label} must be a number")
            if field.name.endswith("_deg") and not 0 < value < 90:
                raise BikeError(f"{label} must be between 0 and 90°")
            if field.name.endswith("_mm") and field.name != "bb_drop_mm" and value <= 0:
                raise BikeError(f"{label} must be above 0 mm")


GEOMETRY_LABELS = {
    "stack_mm": "stack",
    "reach_mm": "reach",
    "seat_tube_angle_deg": "seat tube angle",
    "head_tube_angle_deg": "head tube angle",
    "head_tube_length_mm": "head tube length",
    "wheelbase_mm": "wheelbase",
    "bb_drop_mm": "BB drop",
    "seat_tube_length_mm": "seat tube length",
    "fork_offset_mm": "fork rake/offset",
}


@dataclass(frozen=True, slots=True)
class Bike:
    """FR-2. `preset` names a target preset file; it's checked when a report uses it."""

    name: str
    side: Side
    preset: str
    geometry: Geometry

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise BikeError("name is required")
        if not self.preset:
            raise BikeError("a target preset is required")
