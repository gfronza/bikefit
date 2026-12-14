import itertools
from pathlib import Path

import numpy as np
import pytest

import bikefit.video
from bikefit.errors import ClipError
from bikefit.video import frame_at, iter_frames, read_clip

FIXTURES = Path(__file__).parent / "fixtures"
# 2 s on a 240 fps clock with 2 of every 8 frames missing, like a real iPhone slo-mo original.
HEVC_240 = FIXTURES / "hevc_240fps_dropped.mov"


@pytest.mark.parametrize(
    ("name", "fps", "frames", "expected_frames"),
    [
        ("hevc_240fps_dropped.mov", 240, 360, 480),  # AC-14
        ("hevc_240fps_mostly_dropped.mov", 240, 206, 480),
        ("h264_30fps.mp4", 30, 15, 15),
        ("h264_29.97fps.mp4", 30000 / 1001, 15, 15),
    ],
)
def test_reads_native_frame_rate_and_every_frame(
    name: str, fps: float, frames: int, expected_frames: int
) -> None:
    clip = read_clip(FIXTURES / name)

    assert clip.fps == pytest.approx(fps, rel=1e-6)
    assert (clip.frame_count, clip.expected_frames) == (frames, expected_frames)
    assert (clip.width, clip.height) == (160, 90)


def test_timestamps_keep_the_gaps_left_by_dropped_frames() -> None:
    clip = read_clip(HEVC_240)

    # Clock slots 1 and 2 are missing, so the second frame sits at slot 3.
    assert clip.timestamps_s[:4] == pytest.approx([0, 3 / 240, 4 / 240, 5 / 240])


def test_dropped_frames_count_missing_clock_slots() -> None:
    assert read_clip(HEVC_240).dropped_frames == 120


def test_duration_spans_the_capture_clock_not_the_frame_count() -> None:
    assert read_clip(HEVC_240).duration_s == pytest.approx(2.0)


def test_rejects_a_file_that_is_not_video(tmp_path: Path) -> None:
    fake = tmp_path / "notes.mov"
    fake.write_text("not a video")

    with pytest.raises(ClipError, match=r"notes\.mov"):
        read_clip(fake)


def test_rejects_a_missing_file(tmp_path: Path) -> None:
    with pytest.raises(ClipError, match="no such file"):
        read_clip(tmp_path / "absent.mov")


def test_rejects_formats_other_than_mov_and_mp4(tmp_path: Path) -> None:
    still = tmp_path / "frame.jpg"
    still.write_bytes(HEVC_240.read_bytes())

    with pytest.raises(ClipError, match="MOV or MP4"):
        read_clip(still)


def test_rejects_a_truncated_clip(tmp_path: Path) -> None:
    data = HEVC_240.read_bytes()
    half = tmp_path / "half.mov"
    half.write_bytes(data[: len(data) // 2])

    with pytest.raises(ClipError, match="truncated or damaged"):
        read_clip(half)


def test_accepts_a_clip_at_the_frame_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bikefit.video, "MAX_FRAMES", 360)

    assert read_clip(HEVC_240).frame_count == 360


def test_rejects_a_clip_past_the_frame_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bikefit.video, "MAX_FRAMES", 359)

    with pytest.raises(ClipError, match="longer than 359 frames"):
        read_clip(HEVC_240)


def test_rejects_frames_less_than_a_millisecond_apart() -> None:
    with pytest.raises(ClipError, match="less than 1 ms apart"):
        read_clip(FIXTURES / "h264_close_frames.mp4")


def test_frame_at_gives_the_first_frame_at_or_after_a_time() -> None:
    clip = read_clip(FIXTURES / "hevc_240fps_dropped.mov")
    second = next(itertools.islice(iter_frames(clip), 1, None))

    # Frames 1 and 2 of the capture clock were dropped: the next frame is at 3/240 s.
    timestamp_s, frame = frame_at(clip, 1 / 240)

    assert timestamp_s == pytest.approx(3 / 240)
    assert np.array_equal(frame, second)


@pytest.mark.parametrize("time_s", [-0.1, 2.5])
def test_frame_at_rejects_times_outside_the_clip(time_s: float) -> None:
    clip = read_clip(FIXTURES / "hevc_240fps_dropped.mov")

    with pytest.raises(ClipError, match="has no frame at"):
        frame_at(clip, time_s)
