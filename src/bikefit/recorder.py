"""Writes the camera's own frames to a QuickTime file, timed by their capture timestamps.

AVCaptureMovieFileOutput hides its start-up frames behind an edit list, which the clip reader
rightly rejects (OQ-4); writing the sample buffers ourselves leaves no edit list.
"""

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import AVFoundation as AVF
import CoreMedia as CM
from Foundation import NSURL

from bikefit.errors import CameraError

FINISH_TIMEOUT_S = 30.0
READY_WAIT_S = 0.05  # three frames at 60 fps; the encoder briefly falls behind


class ClipWriter:
    """HEVC in a QuickTime file. Call `append` from one thread, then `finish` once."""

    def __init__(self, path: Path, width: int, height: int) -> None:
        url = NSURL.fileURLWithPath_(str(path))
        writer, error = AVF.AVAssetWriter.assetWriterWithURL_fileType_error_(
            url, AVF.AVFileTypeQuickTimeMovie, None
        )
        if writer is None:
            raise CameraError(f"can't record to {path.name}: {error}")
        settings = {
            AVF.AVVideoCodecKey: AVF.AVVideoCodecTypeHEVC,
            AVF.AVVideoWidthKey: width,
            AVF.AVVideoHeightKey: height,
        }
        self._input = AVF.AVAssetWriterInput.assetWriterInputWithMediaType_outputSettings_(
            AVF.AVMediaTypeVideo, settings
        )
        self._input.setExpectsMediaDataInRealTime_(True)
        writer.addInput_(self._input)
        if not writer.startWriting():
            raise CameraError(f"can't record to {path.name}: {writer.error()}")
        self._writer = writer
        self._started = False
        self.frames = 0
        self.dropped = 0

    def append(self, buffer: Any) -> None:
        """Add one sample buffer. A frame the encoder can't take soon is dropped and counted."""
        if not self._started:
            self._writer.startSessionAtSourceTime_(
                CM.CMSampleBufferGetPresentationTimeStamp(buffer)
            )
            self._started = True
        deadline = time.monotonic() + READY_WAIT_S
        while not self._input.isReadyForMoreMediaData():
            if time.monotonic() > deadline:
                self.dropped += 1
                return
            time.sleep(0.001)
        if not self._input.appendSampleBuffer_(buffer):
            raise CameraError(f"recording failed: {self._writer.error()}")
        self.frames += 1

    def cancel(self) -> None:
        self._writer.cancelWriting()

    def finish(self) -> None:
        """Close the file; blocks until it's written."""
        if self.frames == 0:
            self.cancel()
            raise CameraError("no frames arrived to record")
        self._input.markAsFinished()
        done = threading.Event()
        self._writer.finishWritingWithCompletionHandler_(done.set)
        if not done.wait(FINISH_TIMEOUT_S):
            raise CameraError(f"the recording didn't finish within {FINISH_TIMEOUT_S:g} s")
        if self._writer.status() != AVF.AVAssetWriterStatusCompleted:
            raise CameraError(f"recording failed: {self._writer.error()}")


@dataclass(frozen=True, slots=True)
class Recorded:
    path: Path
    frames: int
    dropped: int


type RecordingDone = Callable[[Recorded | CameraError], None]


class TimedRecording:
    """Records frames whose timestamps fall within `seconds` of the first one, then stops."""

    def __init__(self, path: Path, writer: ClipWriter, seconds: float, on_done: RecordingDone):
        assert seconds > 0, "a recording needs a duration"
        self._path = path
        self._writer = writer
        self._seconds = seconds
        self._on_done = on_done
        self._end_s: float | None = None
        self._failure: CameraError | None = None
        self._lock = threading.Lock()
        self._reported = False

    def add(self, buffer: Any, stamp_s: float) -> bool:
        """Record a frame captured at `stamp_s`; True once the recording is over."""
        if self._end_s is None:
            self._end_s = stamp_s + self._seconds
        if stamp_s >= self._end_s:
            return True
        try:
            self._writer.append(buffer)
        except CameraError as err:
            self._failure = err
            return True
        return False

    def finish(self) -> None:
        """Close the file and report; call once, after `add` returned True."""
        if not self._claim():
            return  # abandoned while its last frame came in
        try:
            if self._failure is not None:
                raise self._failure
            self._writer.finish()
        except CameraError as err:
            self._path.unlink(missing_ok=True)
            self._on_done(err)
            return
        self._on_done(Recorded(self._path, self._writer.frames, self._writer.dropped))

    def abandon(self, reason: str) -> None:
        if not self._claim():
            return  # already finishing
        self._writer.cancel()
        self._path.unlink(missing_ok=True)
        self._on_done(CameraError(reason))

    def _claim(self) -> bool:
        """True for the one caller that gets to close the writer and report."""
        # A stop can race the last frame; only one of them may touch the writer.
        with self._lock:
            claimed, self._reported = not self._reported, True
        return claimed
