import math
from dataclasses import dataclass

from bikefit.errors import SetupError


@dataclass(frozen=True, slots=True)
class Setup:
    """The manual fields of a test's setup snapshot (FR-5); None means not recorded.

    The measured fields (saddle height, setback, reach, drop) come from calibration clicks.
    """

    test_power_w: int
    """The ERG target the trainer held during capture."""
    stem_length_mm: float | None = None
    stem_angle_deg: float | None = None
    """Negative for a stem angled down."""
    spacer_stack_mm: float | None = None
    crank_length_mm: float | None = None
    saddle_model: str = ""
    notes: str = ""
    camera_distance_mm: float | None = None
    """Lens to the bike's centre plane (FR-11); describes the capture, not the bike."""

    def __post_init__(self) -> None:
        if self.test_power_w <= 0:
            raise SetupError("test power is required")
        for label, value in (
            ("stem length", self.stem_length_mm),
            ("crank length", self.crank_length_mm),
            ("camera distance", self.camera_distance_mm),
        ):
            if value is not None and not (math.isfinite(value) and value > 0):
                raise SetupError(f"{label} must be above 0 mm")
        if self.spacer_stack_mm is not None and not (
            math.isfinite(self.spacer_stack_mm) and self.spacer_stack_mm >= 0
        ):
            raise SetupError("spacer stack can't be negative")
        if self.stem_angle_deg is not None and not (
            math.isfinite(self.stem_angle_deg) and -90 < self.stem_angle_deg < 90
        ):
            raise SetupError("stem angle must be between -90 and 90°")
