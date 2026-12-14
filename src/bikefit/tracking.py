from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from cv2.typing import MatLike


class Side(StrEnum):
    LEFT = "left"
    RIGHT = "right"


class Joint(StrEnum):
    SHOULDER = "shoulder"
    ELBOW = "elbow"
    WRIST = "wrist"
    HIP = "hip"
    KNEE = "knee"
    ANKLE = "ankle"
    HEEL = "heel"
    FOOT = "foot"


MIN_CONFIDENCE = 0.5


@dataclass(frozen=True, slots=True)
class Landmark:
    x: float
    y: float
    visibility: float

    @property
    def confident(self) -> bool:
        """FR-19: samples below this confidence are ignored."""
        return self.visibility >= MIN_CONFIDENCE


type Pose = Mapping[Joint, Landmark]
"""Filmed-side joints in pixel coordinates of the decoded frame."""


@dataclass(frozen=True, slots=True)
class TrackerInfo:
    """What produced an analysis, so results stay comparable across re-analyses (FR-39)."""

    name: str
    model: str
    version: str
    settings: Mapping[str, str]


class Tracker(Protocol):
    @property
    def info(self) -> TrackerInfo: ...

    def track(self, frame: MatLike, timestamp_s: float) -> Pose | None:
        """Find the filmed-side joints in a BGR frame; None when no rider is found."""
        ...
