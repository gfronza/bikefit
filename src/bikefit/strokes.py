import itertools
import statistics
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from bikefit.tracking import Joint, Pose

# A pedal circle is ~0.7 thigh lengths tall; a still, jittering ankle moves a few pixels.
MIN_TRAVEL_THIGHS = 0.3
# BDC is searched for this far either side of where the angle completes a turn; windows of
# neighbouring turns can't overlap.
BDC_SEARCH_TURNS = 0.25
# Slower than 30 rpm means the rider stopped pedalling during the "stroke".
MAX_STROKE_S = 2.0
# Stroke detection only uses samples where these are confident.
STROKE_JOINTS = (Joint.HIP, Joint.KNEE, Joint.ANKLE)


@dataclass(frozen=True, slots=True)
class Stroke:
    """One crank revolution, from BDC (ankle farthest from the hip) to the next."""

    start_s: float
    end_s: float

    @property
    def cadence_rpm(self) -> float:
        return 60 / (self.end_s - self.start_s)


def detect_strokes(
    timestamps_s: Sequence[float], poses: Sequence[Pose | None]
) -> tuple[Stroke, ...]:
    """Split a capture into strokes by the ankle's angle around the centre of its path.

    The angle is measured from the direction pointing away from the hip and unwrapped, so
    whole turns can be counted; a turn ends the first time the angle reaches it, so rocking
    back can't split a stroke. Each boundary then moves to the nearby frame where the ankle
    is farthest from the hip: BDC as the spec defines it, which on a real, non-circular
    ankle path is off the line through the centre. A turn only counts if the ankle really
    travelled a pedal circle, which rules out jitter while not pedalling. Low-confidence
    samples are left out, so a misplaced ankle can't add or split turns.
    """
    tracked = [
        (t, pose)
        for t, pose in zip(timestamps_s, poses, strict=True)
        if pose is not None and all(pose[j].confident for j in STROKE_JOINTS)
    ]
    if len(tracked) < 2:
        return ()
    t = np.array([time for time, _ in tracked])
    x, y = _coordinates(tracked, Joint.ANKLE)
    hip_x, hip_y = _coordinates(tracked, Joint.HIP)
    knee_x, knee_y = _coordinates(tracked, Joint.KNEE)
    turn_ends = _turn_ends(t, x, y, float(np.median(hip_x)), float(np.median(hip_y)))
    if len(turn_ends) < 2:
        return ()
    from_hip = np.hypot(x - hip_x, y - hip_y)
    half_window = BDC_SEARCH_TURNS * float(np.median(np.diff(turn_ends)))
    boundaries = [_farthest_from_hip(t, from_hip, end, half_window) for end in turn_ends]
    min_travel = MIN_TRAVEL_THIGHS * float(np.median(np.hypot(hip_x - knee_x, hip_y - knee_y)))
    strokes = (Stroke(start, end) for start, end in itertools.pairwise(boundaries))
    return tuple(
        stroke
        for stroke in strokes
        if stroke.end_s - stroke.start_s <= MAX_STROKE_S
        and np.ptp(y[(t >= stroke.start_s) & (t <= stroke.end_s)]) >= min_travel
    )


def _coordinates(
    tracked: Sequence[tuple[float, Pose]], joint: Joint
) -> tuple[np.ndarray, np.ndarray]:
    return (
        np.array([pose[joint].x for _, pose in tracked]),
        np.array([pose[joint].y for _, pose in tracked]),
    )


def _turn_ends(
    t: np.ndarray, x: np.ndarray, y: np.ndarray, hip_x: float, hip_y: float
) -> list[float]:
    """Times the ankle's angle, measured from the direction away from the hip, completes
    each whole turn."""
    centre_x, centre_y = _centre(x), _centre(y)
    ux, uy = centre_x - hip_x, centre_y - hip_y
    dx, dy = x - centre_x, y - centre_y
    turns = np.unwrap(np.arctan2(ux * dy - uy * dx, ux * dx + uy * dy)) / (2 * np.pi)
    if turns[-1] < turns[0]:
        turns = -turns
    # searchsorted needs a sorted array; it also makes each turn end at its first arrival.
    reached = np.maximum.accumulate(turns)
    return [
        _crossing_time(t, reached, k)
        for k in range(int(np.ceil(reached[0])), int(np.floor(reached[-1])) + 1)
    ]


def _centre(values: np.ndarray) -> float:
    # Mid-range rather than median: the foot dwells longer on parts of the circle, which
    # would drag a median off centre; percentiles keep stray landmarks out.
    low, high = np.percentile(values, [5, 95])
    return float((low + high) / 2)


def _farthest_from_hip(
    t: np.ndarray, from_hip: np.ndarray, near_s: float, half_window_s: float
) -> float:
    window = np.abs(t - near_s) <= half_window_s
    return float(t[window][np.argmax(from_hip[window])])


def _crossing_time(t: np.ndarray, reached: np.ndarray, turn: int) -> float:
    after = int(np.searchsorted(reached, turn, side="left"))
    if after == 0:
        return float(t[0])
    before = after - 1
    fraction = (turn - reached[before]) / (reached[after] - reached[before])
    return float(t[before] + fraction * (t[after] - t[before]))


def median_cadence_rpm(strokes: Sequence[Stroke]) -> float | None:
    if not strokes:
        return None
    return statistics.median(stroke.cadence_rpm for stroke in strokes)
