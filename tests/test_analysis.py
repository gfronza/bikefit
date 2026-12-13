from pathlib import Path

import cv2
import numpy as np
import pytest
from cv2.typing import MatLike

from bikefit.analysis import analyze
from bikefit.tracking import Joint, Landmark, Pose, TrackerInfo
from bikefit.video import Clip, read_clip

FIXTURES = Path(__file__).parent / "fixtures"
INFO = TrackerInfo(name="fake", model="fixed", version="1", settings={"side": "left"})


class FixedPoseTracker:
    """Puts the knee at the frame centre and records the timestamp it was given as the hip x."""

    info = INFO

    def track(self, frame: MatLike, timestamp_s: float) -> Pose | None:
        height, width = frame.shape[:2]
        centre = Landmark(x=width / 2, y=height / 2, visibility=1.0)
        joints: dict[Joint, Landmark] = dict.fromkeys(Joint, centre)
        joints[Joint.HIP] = Landmark(x=timestamp_s, y=0.0, visibility=1.0)
        return joints


class NoRiderTracker:
    info = INFO

    def track(self, frame: MatLike, timestamp_s: float) -> Pose | None:
        return None


@pytest.fixture(scope="module")
def clip_240() -> Clip:
    return read_clip(FIXTURES / "hevc_240fps_dropped.mov")


def test_tracks_every_frame_at_its_own_timestamp(clip_240: Clip) -> None:
    analysis = analyze(clip_240, FixedPoseTracker())

    assert len(analysis.poses) == 360
    second = analysis.poses[1]
    assert second is not None
    # The second frame follows two dropped ones, so it sits three ticks in.
    assert second[Joint.HIP].x == pytest.approx(3 / 240)


def test_keeps_six_evenly_spaced_samples_including_first_and_last(clip_240: Clip) -> None:
    analysis = analyze(clip_240, FixedPoseTracker())

    # Frames 0, 72, 144, 215, 287 and 359 of 360, in 1/2400 s ticks (frame 215 is a tick late).
    ticks = [round(sample.timestamp_s * 2400) for sample in analysis.samples]
    assert ticks == [0, 960, 1920, 2871, 3830, 4790]


def test_sample_frames_show_the_skeleton(clip_240: Clip) -> None:
    analysis = analyze(clip_240, FixedPoseTracker())

    image = cv2.imdecode(np.frombuffer(analysis.samples[0].jpeg, np.uint8), cv2.IMREAD_COLOR)
    assert image is not None
    blue, green, red = (int(c) for c in image[45, 80])  # knee at the centre of 160x90
    assert green > 200 and blue < 80 and red < 80


def test_frames_without_a_rider_count_as_untracked(clip_240: Clip) -> None:
    analysis = analyze(clip_240, NoRiderTracker())

    assert analysis.tracked_frames == 0
    assert len(analysis.samples) == 6
