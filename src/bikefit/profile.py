from dataclasses import dataclass
from enum import StrEnum

from bikefit.errors import ProfileError


class Discipline(StrEnum):
    ROAD = "road"
    GRAVEL = "gravel"


@dataclass(frozen=True, slots=True)
class Profile:
    """The one rider profile (FR-1)."""

    height_mm: int
    inseam_mm: int
    target_cadence_rpm: int
    test_power_w: int
    discipline: Discipline
    flexibility_notes: str
    injury_notes: str
    hip_width_mm: int | None = None
    """Sets the KOPS body-plane offset (FR-11); None when not measured."""

    def __post_init__(self) -> None:
        for label, value in (
            ("height", self.height_mm),
            ("inseam", self.inseam_mm),
            ("target cadence", self.target_cadence_rpm),
            ("standard test power", self.test_power_w),
        ):
            if value <= 0:
                raise ProfileError(f"{label} is required")
        if self.inseam_mm >= self.height_mm:
            raise ProfileError("inseam must be shorter than height")
        if self.hip_width_mm is not None and self.hip_width_mm <= 0:
            raise ProfileError("hip width must be above 0 mm")
