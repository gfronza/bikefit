import time
from pathlib import Path
from typing import Any

import CoreMedia as CM
import numpy as np
import pytest
import Quartz

from bikefit.errors import CameraError
from bikefit.recorder import ClipWriter, Recorded, TimedRecording
from bikefit.video import read_clip

WIDTH, HEIGHT = 320, 180


def sample_buffer(tick: int, shade: int) -> Any:
    """A BGRA frame of one grey shade, stamped `tick` sixtieths of a second into the host clock."""
    status, pixels = Quartz.CVPixelBufferCreate(
        None, WIDTH, HEIGHT, Quartz.kCVPixelFormatType_32BGRA, None, None
    )
    assert status == 0
    Quartz.CVPixelBufferLockBaseAddress(pixels, 0)
    row = Quartz.CVPixelBufferGetBytesPerRow(pixels)
    memory = Quartz.CVPixelBufferGetBaseAddress(pixels).as_buffer(row * HEIGHT)
    np.frombuffer(memory, dtype=np.uint8)[:] = shade
    Quartz.CVPixelBufferUnlockBaseAddress(pixels, 0)
    status, description = CM.CMVideoFormatDescriptionCreateForImageBuffer(None, pixels, None)
    assert status == 0
    timing = CM.CMSampleTimingInfo(
        CM.CMTimeMake(1, 60), CM.CMTimeMake(5000 + tick, 60), CM.kCMTimeInvalid
    )
    status, buffer = CM.CMSampleBufferCreateReadyWithImageBuffer(
        None, pixels, description, timing, None
    )
    assert status == 0
    return buffer


def test_a_recording_keeps_every_frame_and_its_timing(tmp_path: Path) -> None:  # AC-13
    path = tmp_path / "guided.mov"
    writer = ClipWriter(path, WIDTH, HEIGHT)
    ticks = [*range(30), *range(40, 90)]  # the camera skipped ten frames
    for tick in ticks:
        writer.append(sample_buffer(tick, 200))
        time.sleep(1 / 60)  # as fast as the camera sends them; faster, the encoder drops some
    writer.finish()

    clip = read_clip(path)
    assert (clip.width, clip.height, clip.fps) == (WIDTH, HEIGHT, 60)
    assert clip.frame_count == len(ticks) == writer.frames
    assert writer.dropped == 0
    assert clip.timestamps_s[0] == 0
    assert clip.timestamps_s[30] == pytest.approx(40 / 60)  # the gap is kept, not closed up
    assert clip.dropped_frames == 10


def test_a_recording_with_no_frames_fails(tmp_path: Path) -> None:
    writer = ClipWriter(tmp_path / "empty.mov", WIDTH, HEIGHT)

    with pytest.raises(CameraError, match="no frames arrived to record"):
        writer.finish()


def test_a_timed_recording_stops_itself_after_its_duration(tmp_path: Path) -> None:  # AC-13
    path = tmp_path / "guided.mov"
    results: list[Recorded | CameraError] = []
    recording = TimedRecording(path, ClipWriter(path, WIDTH, HEIGHT), 1.0, results.append)

    over = []
    for tick in range(61):
        over.append(recording.add(sample_buffer(tick, 90), 100 + tick / 60))
        time.sleep(1 / 60)
    recording.finish()

    assert over == [False] * 60 + [True]  # the frame a full second after the first isn't kept
    assert results == [Recorded(path, frames=60, dropped=0)]
    assert read_clip(path).frame_count == 60


def test_an_abandoned_recording_leaves_no_file(tmp_path: Path) -> None:
    path = tmp_path / "guided.mov"
    results: list[Recorded | CameraError] = []
    recording = TimedRecording(path, ClipWriter(path, WIDTH, HEIGHT), 45.0, results.append)
    recording.add(sample_buffer(0, 90), 100.0)

    recording.abandon("the camera stopped before the recording ended")

    assert [str(r) for r in results] == ["the camera stopped before the recording ended"]
    assert not path.exists()


def test_a_recording_stopped_as_it_ends_reports_once(tmp_path: Path) -> None:
    path = tmp_path / "guided.mov"
    results: list[Recorded | CameraError] = []
    recording = TimedRecording(path, ClipWriter(path, WIDTH, HEIGHT), 45.0, results.append)
    recording.add(sample_buffer(0, 90), 100.0)

    recording.abandon("the camera stopped before the recording ended")
    recording.finish()

    assert [str(r) for r in results] == ["the camera stopped before the recording ended"]
