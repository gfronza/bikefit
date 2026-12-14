import itertools
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import cv2
from cv2.typing import MatLike

from bikefit.metrics import KeyFrames, Metric, stroke_metrics
from bikefit.strokes import Stroke, detect_strokes
from bikefit.tracking import Joint, Pose, Tracker, TrackerInfo
from bikefit.video import Clip, iter_frames

SAMPLE_COUNT = 6
SAMPLE_MAX_WIDTH = 960
SKELETON_BGR = (0, 255, 0)
_CHAINS = (
    (Joint.SHOULDER, Joint.ELBOW, Joint.WRIST),
    (Joint.SHOULDER, Joint.HIP, Joint.KNEE, Joint.ANKLE, Joint.HEEL, Joint.FOOT, Joint.ANKLE),
)


@dataclass(frozen=True, slots=True)
class SampleFrame:
    timestamp_s: float
    jpeg: bytes


@dataclass(frozen=True, slots=True)
class KeyFrame:
    label: str
    timestamp_s: float
    jpeg: bytes


@dataclass(frozen=True, slots=True)
class Analysis:
    tracker: TrackerInfo
    poses: tuple[Pose | None, ...]
    """One entry per frame, aligned with `Clip.timestamps_s`."""
    samples: tuple[SampleFrame, ...]
    strokes: tuple[Stroke, ...]
    stroke_metrics: tuple[Mapping[Metric, float], ...]
    """One entry per stroke."""
    key_frames: tuple[KeyFrame, ...]
    """BDC, TDC and 3 o'clock of the middle stroke, skeleton drawn."""

    @property
    def tracked_frames(self) -> int:
        return sum(pose is not None for pose in self.poses)


def analyze(clip: Clip, tracker: Tracker) -> Analysis:
    """Track the rider, split pedal strokes, measure each, and keep skeleton frames."""
    last = clip.frame_count - 1
    sample_at = {round(i * last / (SAMPLE_COUNT - 1)) for i in range(SAMPLE_COUNT)}
    poses: list[Pose | None] = []
    samples: list[SampleFrame] = []
    for index, (timestamp_s, frame) in enumerate(
        zip(clip.timestamps_s, iter_frames(clip), strict=True)
    ):
        pose = tracker.track(frame, timestamp_s)
        poses.append(pose)
        if index in sample_at:
            samples.append(SampleFrame(timestamp_s, _sample_jpeg(frame, pose, clip)))
    strokes = detect_strokes(clip.timestamps_s, poses)
    measured = [stroke_metrics(clip.timestamps_s, poses, stroke) for stroke in strokes]
    middle = measured[len(measured) // 2][1] if measured else None
    return Analysis(
        tracker=tracker.info,
        poses=tuple(poses),
        samples=tuple(samples),
        strokes=strokes,
        stroke_metrics=tuple(metrics for metrics, _ in measured),
        key_frames=() if middle is None else _key_frames(clip, poses, middle),
    )


def _key_frames(
    clip: Clip, poses: Sequence[Pose | None], frames: KeyFrames
) -> tuple[KeyFrame, ...]:
    labelled = (("BDC", frames.bdc), ("TDC", frames.tdc), ("3 o'clock", frames.three_oclock))
    wanted = {index for _, index in labelled}
    jpegs: dict[int, bytes] = {}
    for index, frame in enumerate(iter_frames(clip)):
        if index in wanted:
            jpegs[index] = _sample_jpeg(frame, poses[index], clip)
            if len(jpegs) == len(wanted):
                break
    return tuple(KeyFrame(label, clip.timestamps_s[i], jpegs[i]) for label, i in labelled)


def _sample_jpeg(frame: MatLike, pose: Pose | None, clip: Clip) -> bytes:
    image = frame.copy()
    if pose is not None:
        thickness = max(2, clip.width // 300)
        for chain in _CHAINS:
            points = [(round(pose[j].x), round(pose[j].y)) for j in chain]
            for start, end in itertools.pairwise(points):
                cv2.line(image, start, end, SKELETON_BGR, thickness, cv2.LINE_AA)
            for point in points:
                cv2.circle(image, point, 2 * thickness, SKELETON_BGR, -1, cv2.LINE_AA)
    if clip.width > SAMPLE_MAX_WIDTH:
        height = round(clip.height * SAMPLE_MAX_WIDTH / clip.width)
        image = cv2.resize(image, (SAMPLE_MAX_WIDTH, height), interpolation=cv2.INTER_AREA)
    ok, jpeg = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 85])
    assert ok, "JPEG encoding of a decoded frame cannot fail"
    return jpeg.tobytes()
