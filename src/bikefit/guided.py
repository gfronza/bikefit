"""The guided test's timing (FR-13)."""

from dataclasses import dataclass

from bikefit.errors import FormError


@dataclass(frozen=True, slots=True)
class Durations:
    warm_up_s: int = 120
    capture_s: int = 45

    def __post_init__(self) -> None:
        if not 0 <= self.warm_up_s <= 1800:
            raise FormError("the warm-up must be 0 to 1800 s")
        if not 10 <= self.capture_s <= 300:
            raise FormError("the capture must be 10 to 300 s")
