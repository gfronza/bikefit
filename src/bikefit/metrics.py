import bisect
import math
import statistics
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum

import numpy as np

from bikefit.kops import KopsGeometry
from bikefit.strokes import BDC_SEARCH_TURNS, STROKE_JOINTS, Stroke
from bikefit.tracking import Joint, Pose

MAX_IGNORED_SHARE = 0.10
# Landmark jitter would otherwise widen the ankle range (FR-17 amendment).
ANKLE_SMOOTHING_S = 0.040


class Metric(StrEnum):
    KNEE_BDC = "Knee angle at BDC"
    KNEE_TDC = "Knee angle at TDC"
    HIP_TDC = "Hip angle at TDC (minimum)"
    TORSO = "Torso angle (stroke mean)"
    SHOULDER = "Shoulder angle (stroke mean)"
    ELBOW = "Elbow angle (stroke mean)"
    ANKLE_BDC = "Ankle angle at BDC"
    ANKLE_RANGE = "Ankle range"
    KOPS = "KOPS offset"

    @property
    def unit(self) -> str:
        return "mm" if self is Metric.KOPS else "°"

    @property
    def suffix(self) -> str:
        """The unit as written after a number: 12°, but 12 mm."""
        return self.unit if self.unit == "°" else f" {self.unit}"

    def shown(self, value: float, signed: bool = False) -> str:
        """The value to one decimal with its unit, as reports show it."""
        return f"{value:{'+' if signed else ''}.1f}{self.suffix}"


@dataclass(frozen=True, slots=True)
class KeyFrames:
    """Indices into the capture's frames."""

    bdc: int
    tdc: int
    three_oclock: int


@dataclass(frozen=True, slots=True)
class Summary:
    median: float
    iqr: float


# Every joint some metric uses; the heel is drawn but never measured.
METRIC_JOINTS = frozenset(Joint) - {Joint.HEEL}


def stroke_metrics(
    timestamps_s: Sequence[float],
    poses: Sequence[Pose | None],
    stroke: Stroke,
    road_tilt_deg: float = 0.0,
    kops: KopsGeometry | None = None,
) -> tuple[dict[Metric, float], KeyFrames] | None:
    """FR-17 metrics for one stroke, or None when FR-19 drops it.

    A stroke is dropped when some measured joint is missing or low-confidence in more than
    10% of its frames, when the foot is unsure at BDC, or when anything is unsure within
    the BDC search window around either boundary: BDC may then lie in the gap, cutting the
    stroke short. Each metric uses only frames where its own joints are confident.
    Torso is against road horizontal, `road_tilt_deg` from image horizontal (positive when
    the front axle is higher); uncalibrated, that's 0 and "horizontal" is the image's x axis.
    The KOPS offset needs `kops`, and a confident knee at 3 o'clock; otherwise it's left out.
    """
    in_stroke = [i for i, t in enumerate(timestamps_s) if stroke.start_s <= t < stroke.end_s]
    for joint in METRIC_JOINTS:
        ignored = sum(1 for i in in_stroke if not _confident(poses, i, joint))
        if ignored > MAX_IGNORED_SHARE * len(in_stroke):
            return None
    if not _boundaries_are_certain(timestamps_s, poses, stroke):
        return None
    bdc = in_stroke[0]
    if not _confident(poses, bdc, Joint.FOOT):
        return None

    def frames_with(*joints: Joint) -> list[Pose]:
        return [pose for i in in_stroke if (pose := _confident_pose(poses, i, *joints))]

    def interior(a: Joint, vertex: Joint, b: Joint) -> list[float]:
        return [interior_angle(pose, a, vertex, b) for pose in frames_with(a, vertex, b)]

    pose_at = {i: pose for i in in_stroke if (pose := poses[i]) is not None}
    forward = facing(frames_with(Joint.WRIST, Joint.HIP))
    tdc = min(
        (i for i in in_stroke if _confident(poses, i, *STROKE_JOINTS)),
        key=lambda i: _distance(pose_at[i], Joint.ANKLE, Joint.HIP),
    )
    # The ankle, not the toe: toes point down late in the downstroke (SPEC amendment).
    three_oclock = max(
        (i for i in in_stroke if _confident(poses, i, Joint.ANKLE)),
        key=lambda i: forward * pose_at[i][Joint.ANKLE].x,
    )
    ankle_frames = [
        i for i in in_stroke if _confident(poses, i, Joint.KNEE, Joint.ANKLE, Joint.FOOT)
    ]
    ankle = _running_median(
        [timestamps_s[i] for i in ankle_frames],
        [interior_angle(pose_at[i], Joint.KNEE, Joint.ANKLE, Joint.FOOT) for i in ankle_frames],
        ANKLE_SMOOTHING_S,
    )
    metrics = {
        Metric.KNEE_BDC: interior_angle(pose_at[bdc], Joint.HIP, Joint.KNEE, Joint.ANKLE),
        Metric.KNEE_TDC: interior_angle(pose_at[tdc], Joint.HIP, Joint.KNEE, Joint.ANKLE),
        Metric.HIP_TDC: min(interior(Joint.SHOULDER, Joint.HIP, Joint.KNEE)),
        Metric.TORSO: statistics.fmean(
            torso_angle(pose, forward) for pose in frames_with(Joint.SHOULDER, Joint.HIP)
        )
        - road_tilt_deg,
        Metric.SHOULDER: statistics.fmean(interior(Joint.HIP, Joint.SHOULDER, Joint.ELBOW)),
        Metric.ELBOW: statistics.fmean(interior(Joint.SHOULDER, Joint.ELBOW, Joint.WRIST)),
        Metric.ANKLE_BDC: interior_angle(pose_at[bdc], Joint.KNEE, Joint.ANKLE, Joint.FOOT),
        Metric.ANKLE_RANGE: max(ankle) - min(ankle),
    }
    if kops is not None and _confident(poses, three_oclock, Joint.KNEE):
        knee = pose_at[three_oclock][Joint.KNEE]
        metrics[Metric.KOPS] = kops.offset_mm((knee.x, knee.y))
    return metrics, KeyFrames(bdc=bdc, tdc=tdc, three_oclock=three_oclock)


def summarize(per_stroke: Sequence[Mapping[Metric, float]]) -> dict[Metric, Summary]:
    """Each metric over the strokes that have it; one no stroke has is left out."""
    summaries = {}
    for metric in Metric:
        if values := [m[metric] for m in per_stroke if metric in m]:
            q1, median, q3 = np.percentile(values, [25, 50, 75])
            summaries[metric] = Summary(median=float(median), iqr=float(q3 - q1))
    return summaries


def facing(poses: Iterable[Pose]) -> float:
    """+1 if the rider faces image right, -1 if left: the hands are ahead of the hip."""
    return 1.0 if statistics.median(p[Joint.WRIST].x - p[Joint.HIP].x for p in poses) > 0 else -1.0


def _running_median(times_s: list[float], values: list[float], window_s: float) -> list[float]:
    """Each value replaced by the median of those within half a window of it in time."""
    half = window_s / 2
    return [
        statistics.median(
            values[bisect.bisect_left(times_s, t - half) : bisect.bisect_right(times_s, t + half)]
        )
        for t in times_s
    ]


def _boundaries_are_certain(
    timestamps_s: Sequence[float], poses: Sequence[Pose | None], stroke: Stroke
) -> bool:
    """Whether every frame stroke detection searched for each BDC was there and confident.

    Near BDC the ankle's distance from the hip is flat over many frames, so the boundary can
    land several frames from a gap that hides the real BDC. A window running off either end
    of the clip is uncertain in the same way.
    """
    half_window = BDC_SEARCH_TURNS * (stroke.end_s - stroke.start_s)
    for boundary in (stroke.start_s, stroke.end_s):
        if boundary - half_window < timestamps_s[0] or boundary + half_window > timestamps_s[-1]:
            return False
        if not all(
            _confident(poses, i, *STROKE_JOINTS)
            for i, t in enumerate(timestamps_s)
            if abs(t - boundary) <= half_window
        ):
            return False
    return True


def _confident_pose(poses: Sequence[Pose | None], index: int, *joints: Joint) -> Pose | None:
    """The pose at `index` if it exists and every given joint is confident there."""
    if (pose := poses[index]) is None:
        return None
    return pose if all(pose[joint].confident for joint in joints) else None


def _confident(poses: Sequence[Pose | None], index: int, *joints: Joint) -> bool:
    return _confident_pose(poses, index, *joints) is not None


def interior_angle(pose: Pose, a: Joint, vertex: Joint, b: Joint) -> float:
    ax, ay = pose[a].x - pose[vertex].x, pose[a].y - pose[vertex].y
    bx, by = pose[b].x - pose[vertex].x, pose[b].y - pose[vertex].y
    return math.degrees(abs(math.atan2(ax * by - ay * bx, ax * bx + ay * by)))


def torso_angle(pose: Pose, forward: float) -> float:
    """Hip-to-shoulder line against horizontal: 0 is flat, 90 upright."""
    up = pose[Joint.HIP].y - pose[Joint.SHOULDER].y
    ahead = forward * (pose[Joint.SHOULDER].x - pose[Joint.HIP].x)
    return math.degrees(math.atan2(up, ahead))


def _distance(pose: Pose, a: Joint, b: Joint) -> float:
    return math.dist((pose[a].x, pose[a].y), (pose[b].x, pose[b].y))
