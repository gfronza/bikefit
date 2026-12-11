from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import cv2

from bikefit.errors import ClipError

# Ten minutes at 240 fps: far past the 45 s test protocol, so hitting it means a wrong file.
MAX_FRAMES = 240 * 60 * 10
SUFFIXES = frozenset({".mov", ".mp4"})
# Half the 0.1% gap between 29.97 and 30 fps, yet wide enough for timestamp rounding.
RATE_SNAP_TOLERANCE = 0.0005
# Decoders may drop a frame or two at the end; a bigger shortfall means a broken file.
FRAME_SHORTFALL_TOLERANCE = 0.01


@dataclass(frozen=True, slots=True)
class Clip:
    path: Path
    fps: float
    width: int
    height: int
    frame_count: int

    @property
    def duration_s(self) -> float:
        return self.frame_count / self.fps


@contextmanager
def _capture(path: Path) -> Iterator[cv2.VideoCapture]:
    capture = cv2.VideoCapture(str(path))
    try:
        yield capture
    finally:
        capture.release()


def _native_rate(frame_count: int, first_ms: float, last_ms: float) -> float:
    # The container's average rate is skewed by decoder delay, and QuickTime's 600-tick
    # timescale can't store 1/240 s, so measure from timestamps and snap to a whole rate.
    measured = (frame_count - 1) * 1000 / (last_ms - first_ms)
    nearest = round(measured)
    if abs(measured - nearest) <= RATE_SNAP_TOLERANCE * nearest:
        return float(nearest)
    return measured


def read_clip(path: Path) -> Clip:
    """Decode every frame of a clip at its native frame rate and describe it."""
    if path.suffix.lower() not in SUFFIXES:
        raise ClipError(f"{path}: expected a MOV or MP4 file")
    if not path.is_file():
        raise ClipError(f"{path}: no such file")
    with _capture(path) as capture:
        if not capture.isOpened():
            raise ClipError(f"{path}: not a readable video")
        expected_frames = capture.get(cv2.CAP_PROP_FRAME_COUNT)
        frame_count = 0
        width = height = 0
        first_ms = last_ms = 0.0
        # OpenCV can't tell end of file from a decode error, so the frame count check below
        # catches the latter.
        while frame_count <= MAX_FRAMES:
            ok, frame = capture.read()
            if not ok:
                break
            last_ms = capture.get(cv2.CAP_PROP_POS_MSEC)
            if frame_count == 0:
                first_ms = last_ms
                # Decoded shape, not container metadata, so rotated clips report what we see.
                height, width = frame.shape[:2]
            frame_count += 1
    if frame_count > MAX_FRAMES:
        raise ClipError(f"{path}: longer than {MAX_FRAMES} frames")
    if frame_count < expected_frames * (1 - FRAME_SHORTFALL_TOLERANCE):
        raise ClipError(
            f"{path}: decoded {frame_count} of {expected_frames:.0f} frames;"
            " the file may be truncated or damaged"
        )
    if frame_count < 2 or last_ms <= first_ms:
        raise ClipError(f"{path}: not a video (needs at least two timestamped frames)")
    return Clip(
        path=path,
        fps=_native_rate(frame_count, first_ms, last_ms),
        width=width,
        height=height,
        frame_count=frame_count,
    )
