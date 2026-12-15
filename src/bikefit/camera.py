"""The iPhone's Continuity Camera through AVFoundation (OQ-4): 4:3 at 60 fps, effects off.

OpenCV can't select this feed at 60 fps, so this small helper talks to AVFoundation through
PyObjC. Frames arrive on a capture queue thread, not the UI thread.
"""

import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Self

import AVFoundation as AVF
import CoreMedia as CM
import cv2
import libdispatch
import numpy as np
import Quartz
from cv2.typing import MatLike

from bikefit.errors import CameraError
from bikefit.recorder import ClipWriter, RecordingDone, TimedRecording

# 4:3 fits the whole bike and rider from closer than 16:9; 1x is the widest view apps get.
WIDTH, HEIGHT = 1920, 1440
FPS = 60
# Some sessions come up at 30 fps for their whole life (OQ-4 spike); a restart fixes it.
RATE_CHECK_S = 2.0
MIN_RATE_SHARE = 0.9
STARTS = 3

type FrameHandler = Callable[[MatLike, float], None]
"""Gets each BGR frame and when the iPhone captured it, in `time.perf_counter()` seconds, on
the capture thread. Over Wi-Fi a frame arrived 40-130 ms after capture (53 ms median)."""


class _Delegate(AVF.NSObject):  # type: ignore[misc]  # PyObjC classes are untyped
    handler: Callable[[Any], None]

    def captureOutput_didOutputSampleBuffer_fromConnection_(
        self, _output: Any, buffer: Any, _connection: Any
    ) -> None:
        self.handler(buffer)


class ContinuityCamera:
    """The first Continuity Camera found, at 1920x1440 and 60 fps, with its video effects off."""

    def __init__(self, on_frame: FrameHandler) -> None:
        self._on_frame = on_frame
        self._lock = threading.Lock()
        self._stamps: list[float] = []
        self._recording: TimedRecording | None = None
        self._session: Any = None
        self._delegate = _Delegate.alloc().init()
        self._delegate.handler = self._arrived
        self._queue = libdispatch.dispatch_queue_create(b"bikefit.camera", None)

    def start(self) -> None:
        """Start the feed and check it runs at 60 fps; blocks for a few seconds."""
        device = _iphone()
        # Center Stage crops and follows the rider, which would change the calibration's scale.
        AVF.AVCaptureDevice.setCenterStageControlMode_(AVF.AVCaptureCenterStageControlModeApp)
        AVF.AVCaptureDevice.setCenterStageEnabled_(False)
        rate = 0.0
        for _ in range(STARTS):
            self._open(device)
            if (rate := self._measured_rate()) >= MIN_RATE_SHARE * FPS:
                return
            self.stop()
        raise CameraError(f"the iPhone sends {rate:.0f} fps instead of {FPS}; restart it")

    def record(self, path: Path, seconds: float, on_done: RecordingDone) -> None:
        """Record the next `seconds` of the feed to `path`; `on_done` runs on another thread."""
        writer = ClipWriter(path, WIDTH, HEIGHT)
        with self._lock:
            if self._recording is not None:
                writer.cancel()
                raise CameraError("a recording is already running")
            self._recording = TimedRecording(path, writer, seconds, on_done)

    def stop(self) -> None:
        if self._session is not None:
            self._session.stopRunning()
            self._session = None
        libdispatch.dispatch_sync(self._queue, lambda: None)  # let a frame in hand finish
        with self._lock:
            recording, self._recording = self._recording, None
        if recording is not None:
            recording.abandon("the camera stopped before the recording ended")

    def __enter__(self) -> Self:
        self.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.stop()

    def _open(self, device: Any) -> None:
        session = AVF.AVCaptureSession.alloc().init()
        camera_input, error = AVF.AVCaptureDeviceInput.deviceInputWithDevice_error_(device, None)
        if camera_input is None:
            raise CameraError(f"can't open the iPhone camera: {error}")
        session.addInput_(camera_input)
        output = AVF.AVCaptureVideoDataOutput.alloc().init()
        output.setVideoSettings_(
            {Quartz.kCVPixelBufferPixelFormatTypeKey: Quartz.kCVPixelFormatType_32BGRA}
        )
        output.setAlwaysDiscardsLateVideoFrames_(True)
        output.setSampleBufferDelegate_queue_(self._delegate, self._queue)
        session.addOutput_(output)
        ok, error = device.lockForConfiguration_(None)
        if not ok:
            raise CameraError(f"can't configure the iPhone camera: {error}")
        try:
            device.setActiveFormat_(_format(device))
            duration = CM.CMTimeMake(1, FPS)
            device.setActiveVideoMinFrameDuration_(duration)
            device.setActiveVideoMaxFrameDuration_(duration)
            with self._lock:
                self._stamps = []
            # The lock must outlast startRunning, or the session resets the format to a preset.
            session.startRunning()
        finally:
            device.unlockForConfiguration()
        self._session = session

    def _measured_rate(self) -> float:
        time.sleep(RATE_CHECK_S)
        with self._lock:
            stamps = self._stamps[-round(RATE_CHECK_S * FPS) :]
        if len(stamps) < 2:
            return 0.0
        return (len(stamps) - 1) / (stamps[-1] - stamps[0])

    def _arrived(self, buffer: Any) -> None:
        stamp = CM.CMTimeGetSeconds(CM.CMSampleBufferGetPresentationTimeStamp(buffer))
        # The timestamp is the capture time on the host clock; carry it over to perf_counter.
        host_now = CM.CMTimeGetSeconds(CM.CMClockGetTime(CM.CMClockGetHostTimeClock()))
        captured = time.perf_counter() - (host_now - stamp)
        pixels = CM.CMSampleBufferGetImageBuffer(buffer)
        Quartz.CVPixelBufferLockBaseAddress(pixels, Quartz.kCVPixelBufferLock_ReadOnly)
        try:
            height = Quartz.CVPixelBufferGetHeight(pixels)
            row = Quartz.CVPixelBufferGetBytesPerRow(pixels)
            base = Quartz.CVPixelBufferGetBaseAddress(pixels)
            raw = np.frombuffer(base.as_buffer(row * height), dtype=np.uint8)
            bgra = raw.reshape(height, row // 4, 4)[:, : Quartz.CVPixelBufferGetWidth(pixels)]
            frame = cv2.cvtColor(bgra, cv2.COLOR_BGRA2BGR)  # a copy: the buffer is reused
        finally:
            Quartz.CVPixelBufferUnlockBaseAddress(pixels, Quartz.kCVPixelBufferLock_ReadOnly)
        with self._lock:
            self._stamps.append(stamp)
            del self._stamps[: -round(RATE_CHECK_S * FPS) * 2]
            recording = self._recording
        if recording is not None and recording.add(buffer, stamp):
            with self._lock:
                self._recording = None
            # Writing the file's end takes a moment; the live feed shouldn't stall for it.
            threading.Thread(target=recording.finish, name="bikefit-recording").start()
        self._on_frame(frame, captured)


def _iphone() -> Any:
    found = AVF.AVCaptureDeviceDiscoverySession.discoverySessionWithDeviceTypes_mediaType_position_(
        [AVF.AVCaptureDeviceTypeContinuityCamera, AVF.AVCaptureDeviceTypeExternal],
        AVF.AVMediaTypeVideo,
        AVF.AVCaptureDevicePositionUnspecified,
    )
    for device in found.devices():
        if device.isContinuityCamera():
            return device
    raise CameraError(
        "no iPhone camera found: lock the iPhone, keep it still, and turn on Wi-Fi and Bluetooth"
    )


def _format(device: Any) -> Any:
    for candidate in device.formats():
        size = CM.CMVideoFormatDescriptionGetDimensions(candidate.formatDescription())
        rates = [r.maxFrameRate() for r in candidate.videoSupportedFrameRateRanges()]
        if (size.width, size.height) == (WIDTH, HEIGHT) and max(rates) >= FPS:
            return candidate
    raise CameraError(f"the iPhone offers no {WIDTH}x{HEIGHT} format at {FPS} fps")
