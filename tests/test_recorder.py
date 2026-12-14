import threading
import time
from pathlib import Path
from typing import Any

import CoreMedia as CM
import numpy as np
import pytest
import Quartz

from bikefit import camera
from bikefit.camera import ContinuityCamera
from bikefit.errors import CameraError
from bikefit.recorder import ClipWriter, Recorded, TimedRecording
from bikefit.video import read_clip

WIDTH, HEIGHT = 320, 180


def sample_buffer(tick: int, shade: int, width: int = WIDTH, height: int = HEIGHT) -> Any:
    """A BGRA frame of one grey shade, stamped `tick` sixtieths of a second into the host clock."""
    status, pixels = Quartz.CVPixelBufferCreate(
        None, width, height, Quartz.kCVPixelFormatType_32BGRA, None, None
    )
    assert status == 0
    Quartz.CVPixelBufferLockBaseAddress(pixels, 0)
    row = Quartz.CVPixelBufferGetBytesPerRow(pixels)
    memory = Quartz.CVPixelBufferGetBaseAddress(pixels).as_buffer(row * height)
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


def camera_frame(tick: int) -> Any:
    return sample_buffer(tick, 120, camera.WIDTH, camera.HEIGHT)


def send(iphone: ContinuityCamera, buffer: Any) -> None:
    """Deliver a frame the way AVFoundation does; no device is opened."""
    iphone._delegate.captureOutput_didOutputSampleBuffer_fromConnection_(None, buffer, None)


def test_the_camera_records_its_own_frames_and_stops_on_time(tmp_path: Path) -> None:  # AC-13
    shown: list[float] = []
    results: list[Recorded | CameraError] = []
    done = threading.Event()
    iphone = ContinuityCamera(lambda frame, captured_s: shown.append(captured_s))
    path = tmp_path / "guided.mov"

    def finished(result: Recorded | CameraError) -> None:
        results.append(result)
        done.set()

    iphone.record(path, 0.5, finished)
    for tick in range(40):
        send(iphone, camera_frame(tick))
        time.sleep(1 / 60)

    assert done.wait(10)
    assert results == [Recorded(path, frames=30, dropped=0)]
    assert read_clip(path).frame_count == 30
    assert len(shown) == 40  # the live view kept its feed while recording
    iphone.record(tmp_path / "next.mov", 0.5, results.append)  # the camera is free again
    iphone.stop()


def test_stopping_the_camera_mid_recording_reports_once_and_keeps_no_file(
    tmp_path: Path,
) -> None:
    results: list[Recorded | CameraError] = []
    iphone = ContinuityCamera(lambda frame, captured_s: None)
    path = tmp_path / "guided.mov"
    iphone.record(path, 5.0, results.append)
    send(iphone, camera_frame(0))

    with pytest.raises(CameraError, match="a recording is already running"):
        iphone.record(tmp_path / "second.mov", 5.0, results.append)
    iphone.stop()

    assert [str(result) for result in results] == ["the camera stopped before the recording ended"]
    assert not path.exists()
    assert not (tmp_path / "second.mov").exists()
