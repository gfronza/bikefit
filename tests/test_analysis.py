import math
from pathlib import Path
from typing import override

import cv2
import numpy as np
import pytest
from cv2.typing import MatLike

from bikefit.analysis import analyze
from bikefit.strokes import median_cadence_rpm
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


PHASE_TURNS = 0.3


class CirclingAnkleTracker:
    """Ankle turns once every 0.5 s of capture time, with the hip up and behind it and the
    hands ahead (image left). BDCs fall at 0.197, 0.697, 1.197 and 1.697 s, so each has its
    whole search window inside the 2 s clip."""

    info = INFO

    @staticmethod
    def ankle(timestamp_s: float) -> tuple[float, float]:
        angle = 2 * math.pi * (timestamp_s / 0.5 - PHASE_TURNS)
        return 80 + 25 * math.sin(angle), 60 + 25 * math.cos(angle)

    def track(self, frame: MatLike, timestamp_s: float) -> Pose | None:
        joints = dict.fromkeys(Joint, Landmark(x=40.0, y=0.0, visibility=1.0))
        joints[Joint.WRIST] = Landmark(x=0.0, y=20.0, visibility=1.0)
        joints[Joint.KNEE] = Landmark(x=60.0, y=40.0, visibility=1.0)
        x, y = self.ankle(timestamp_s)
        joints[Joint.ANKLE] = Landmark(x=x, y=y, visibility=1.0)
        return joints


class UnsureKneeTracker(CirclingAnkleTracker):
    """Low knee confidence for 0.1 s, a fifth of the second stroke, clear of its BDCs."""

    @override
    def track(self, frame: MatLike, timestamp_s: float) -> Pose | None:
        joints = dict(super().track(frame, timestamp_s) or {})
        if 0.85 <= timestamp_s < 0.95:
            joints[Joint.KNEE] = Landmark(x=60.0, y=40.0, visibility=0.2)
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


def test_splits_strokes_by_capture_time_not_frame_number(clip_240: Clip) -> None:
    analysis = analyze(clip_240, CirclingAnkleTracker())

    # 2 s at 0.5 s per turn: 3 whole strokes at 120 rpm. A quarter of the frames are
    # dropped, so timing by frame number would read 160 rpm.
    assert len(analysis.strokes) == 3
    assert median_cadence_rpm(analysis.strokes) == pytest.approx(120, abs=1)


def test_measures_every_stroke_and_shows_the_middle_ones_key_positions(clip_240: Clip) -> None:
    analysis = analyze(clip_240, CirclingAnkleTracker())

    assert len(analysis.usable) == 3
    bdc, tdc, three = analysis.key_frames
    assert [bdc.label, tdc.label, three.label] == ["BDC", "TDC", "3 o'clock"]
    # The hip sits 33.7° of crank behind straight down, so BDC is 0.094 turn into each
    # 0.5 s turn; TDC half a turn later; 3 o'clock (ankle farthest left) at 0.75 turn.
    # Within one frame gap: up to 3 ticks of 1/2400 s at 240 fps with drops.
    assert bdc.timestamp_s == analysis.strokes[1].start_s
    for frame, turn in ((bdc, 1 + 0.0936), (tdc, 1.5936), (three, 1.75)):
        expected_s = (turn + PHASE_TURNS) * 0.5
        assert frame.timestamp_s == pytest.approx(expected_s, abs=3 / 240), frame.label
        image = cv2.imdecode(np.frombuffer(frame.jpeg, np.uint8), cv2.IMREAD_COLOR)
        assert image is not None
        x, y = CirclingAnkleTracker.ankle(frame.timestamp_s)
        blue, green, red = (int(c) for c in image[round(y), round(x)])
        assert green > 200 and blue < 80 and red < 80, f"no skeleton at the {frame.label} ankle"


def test_drops_strokes_with_unsure_landmarks_and_scores_quality(clip_240: Clip) -> None:
    analysis = analyze(clip_240, UnsureKneeTracker())

    assert len(analysis.strokes) == 3
    assert [m.stroke for m in analysis.usable] == [analysis.strokes[0], analysis.strokes[2]]
    assert analysis.quality_pct == pytest.approx(200 / 3)
    assert analysis.low_confidence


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
