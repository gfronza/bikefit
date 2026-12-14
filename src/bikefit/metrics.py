import math
import statistics
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum

import numpy as np

from bikefit.strokes import Stroke
from bikefit.tracking import Joint, Pose


class Metric(StrEnum):
    KNEE_BDC = "Knee angle at BDC"
    KNEE_TDC = "Knee angle at TDC"
    HIP_TDC = "Hip angle at TDC (minimum)"
    TORSO = "Torso angle (stroke mean)"
    SHOULDER = "Shoulder angle (stroke mean)"
    ELBOW = "Elbow angle (stroke mean)"
    ANKLE_BDC = "Ankle angle at BDC"
    ANKLE_RANGE = "Ankle range"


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


def stroke_metrics(
    timestamps_s: Sequence[float], poses: Sequence[Pose | None], stroke: Stroke
) -> tuple[dict[Metric, float], KeyFrames]:
    """FR-17 metrics for one stroke. Uncalibrated, "horizontal" is the image's x axis."""
    tracked = {
        i: pose
        for i, (t, pose) in enumerate(zip(timestamps_s, poses, strict=True))
        if pose is not None and stroke.start_s <= t < stroke.end_s
    }
    frames = list(tracked)
    forward = _forward(tracked.values())
    bdc = frames[0]  # strokes start at BDC
    tdc = min(frames, key=lambda i: _distance(tracked[i], Joint.ANKLE, Joint.HIP))
    # The ankle, not the toe: toes point down late in the downstroke (SPEC amendment).
    three_oclock = max(frames, key=lambda i: forward * tracked[i][Joint.ANKLE].x)
    knee = {i: _interior(tracked[i], Joint.HIP, Joint.KNEE, Joint.ANKLE) for i in frames}
    ankle = {i: _interior(tracked[i], Joint.KNEE, Joint.ANKLE, Joint.FOOT) for i in frames}
    metrics = {
        Metric.KNEE_BDC: knee[bdc],
        Metric.KNEE_TDC: knee[tdc],
        Metric.HIP_TDC: min(
            _interior(p, Joint.SHOULDER, Joint.HIP, Joint.KNEE) for p in tracked.values()
        ),
        Metric.TORSO: statistics.fmean(_torso(p, forward) for p in tracked.values()),
        Metric.SHOULDER: statistics.fmean(
            _interior(p, Joint.HIP, Joint.SHOULDER, Joint.ELBOW) for p in tracked.values()
        ),
        Metric.ELBOW: statistics.fmean(
            _interior(p, Joint.SHOULDER, Joint.ELBOW, Joint.WRIST) for p in tracked.values()
        ),
        Metric.ANKLE_BDC: ankle[bdc],
        Metric.ANKLE_RANGE: max(ankle.values()) - min(ankle.values()),
    }
    return metrics, KeyFrames(bdc=bdc, tdc=tdc, three_oclock=three_oclock)


def summarize(per_stroke: Sequence[Mapping[Metric, float]]) -> dict[Metric, Summary]:
    summaries = {}
    for metric in Metric:
        q1, median, q3 = np.percentile([m[metric] for m in per_stroke], [25, 50, 75])
        summaries[metric] = Summary(median=float(median), iqr=float(q3 - q1))
    return summaries


def _forward(poses: Iterable[Pose]) -> float:
    """+1 if the rider faces image right, -1 if left: the hands are ahead of the hip."""
    return 1.0 if statistics.median(p[Joint.WRIST].x - p[Joint.HIP].x for p in poses) > 0 else -1.0


def _interior(pose: Pose, a: Joint, vertex: Joint, b: Joint) -> float:
    ax, ay = pose[a].x - pose[vertex].x, pose[a].y - pose[vertex].y
    bx, by = pose[b].x - pose[vertex].x, pose[b].y - pose[vertex].y
    return math.degrees(abs(math.atan2(ax * by - ay * bx, ax * bx + ay * by)))


def _torso(pose: Pose, forward: float) -> float:
    """Hip-to-shoulder line against horizontal: 0 is flat, 90 upright."""
    up = pose[Joint.HIP].y - pose[Joint.SHOULDER].y
    ahead = forward * (pose[Joint.SHOULDER].x - pose[Joint.HIP].x)
    return math.degrees(math.atan2(up, ahead))


def _distance(pose: Pose, a: Joint, b: Joint) -> float:
    return math.dist((pose[a].x, pose[a].y), (pose[b].x, pose[b].y))
