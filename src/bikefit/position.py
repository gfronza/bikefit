"""Where the rider sits and holds the bar (FR-13 amendment), to repeat it from test to test.

Measured from the live tracker against the test's calibration, so a warm-up compares like with
like: the same tracker and, lined up as before, the same camera.
"""

import json
import statistics
from collections import deque
from collections.abc import Iterable
from dataclasses import asdict, dataclass

from bikefit.calibration import Calibration, Point
from bikefit.tracking import Joint, Pose

SEAT_TOLERANCE_MM = 10
HANDS_TOLERANCE_MM = 25
WARM_UP_WINDOW_S = 3.0


@dataclass(frozen=True, slots=True)
class RiderPosition:
    """Medians over a capture, along road horizontal and vertical; None when never tracked."""

    seat_mm: float | None
    """The hip ahead (+) or behind (-) of the saddle nose."""
    hands_forward_mm: float | None
    """The wrist ahead (+) or behind (-) of the hood tip."""
    hands_up_mm: float | None
    """The wrist above (+) or below (-) the hood tip."""


def position_of(poses: Iterable[Pose], calibration: Calibration) -> RiderPosition | None:
    """Where the rider sat and held the bar over `poses`, or None if neither was tracked."""
    seats, hands = [], []
    for pose in poses:
        if (hip := pose[Joint.HIP]).confident:
            seats.append(calibration.offset_mm((hip.x, hip.y), Point.SADDLE_NOSE)[0])
        if (wrist := pose[Joint.WRIST]).confident:
            hands.append(calibration.offset_mm((wrist.x, wrist.y), Point.BAR))
    if not seats and not hands:
        return None
    return RiderPosition(
        statistics.median(seats) if seats else None,
        statistics.median(forward for forward, _ in hands) if hands else None,
        statistics.median(up for _, up in hands) if hands else None,
    )


class PositionWindow:
    """The rider's poses over the last `window_s` seconds, for a warm-up's cues."""

    def __init__(self, window_s: float = WARM_UP_WINDOW_S) -> None:
        self._window_s = window_s
        self._poses: deque[tuple[float, Pose]] = deque()

    def add(self, pose: Pose, at_s: float) -> None:
        self._poses.append((at_s, pose))
        while self._poses[0][0] < at_s - self._window_s:
            self._poses.popleft()

    def position(self, calibration: Calibration) -> RiderPosition | None:
        return position_of((pose for _, pose in self._poses), calibration)


def cues(now: RiderPosition, before: RiderPosition) -> list[str]:
    """What to change to sit and hold the bar as `before`, or that it already matches."""
    lines = []
    if now.seat_mm is not None and before.seat_mm is not None:
        forward = before.seat_mm - now.seat_mm
        if abs(forward) > SEAT_TOLERANCE_MM:
            way = "forward" if forward > 0 else "back"
            lines.append(f"Sit about {_about(forward)} mm further {way} on the saddle.")
        else:
            lines.append("Seat: as in your last test.")
    if (
        now.hands_forward_mm is not None
        and now.hands_up_mm is not None
        and before.hands_forward_mm is not None
        and before.hands_up_mm is not None
    ):
        forward = before.hands_forward_mm - now.hands_forward_mm
        up = before.hands_up_mm - now.hands_up_mm
        moves = [
            f"{_about(distance)} mm {ahead if distance > 0 else behind}"
            for distance, ahead, behind in ((forward, "forward", "back"), (up, "up", "down"))
            if abs(distance) > HANDS_TOLERANCE_MM
        ]
        lines.append(
            f"Move your hands about {' and '.join(moves)}."
            if moves
            else "Hands: as in your last test."
        )
    return lines


def _about(distance_mm: float) -> int:
    """To the nearest 5 mm: the cue is a nudge, and the scale is approximate."""
    return 5 * round(abs(distance_mm) / 5)


def position_to_json(position: RiderPosition) -> str:
    return json.dumps(asdict(position))


def position_from_json(text: str) -> RiderPosition:
    return RiderPosition(**json.loads(text))
