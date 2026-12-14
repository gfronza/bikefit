import itertools
import statistics
from collections.abc import Generator, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import cv2
from cv2.typing import MatLike

from bikefit.errors import ClipError

# Ten minutes at 240 fps: far past the 45 s test protocol, so hitting it means a wrong file.
MAX_FRAMES = 240 * 60 * 10
SUFFIXES = frozenset({".mov", ".mp4"})
# Below the two-tick gap of a skipped frame, above one-tick jitter (9 vs 10 ticks on iPhones).
SINGLE_TICK_SPREAD = 1.5
# Decoders may drop a frame or two at the end; a bigger shortfall means a broken file.
FRAME_SHORTFALL_TOLERANCE = 0.01


@dataclass(frozen=True, slots=True)
class Clip:
    """A decoded clip. Time frames by `timestamps_s`: the camera may skip clock slots."""

    path: Path
    fps: float
    width: int
    height: int
    timestamps_s: tuple[float, ...]

    @property
    def frame_count(self) -> int:
        return len(self.timestamps_s)

    @property
    def expected_frames(self) -> int:
        """Frames the capture clock ticked for, dropped ones included."""
        return round((self.timestamps_s[-1] - self.timestamps_s[0]) * self.fps) + 1

    @property
    def dropped_frames(self) -> int:
        return self.expected_frames - self.frame_count

    @property
    def duration_s(self) -> float:
        return self.expected_frames / self.fps


@contextmanager
def _capture(path: Path) -> Generator[cv2.VideoCapture]:
    capture = cv2.VideoCapture(str(path))
    try:
        yield capture
    finally:
        capture.release()


def _native_rate(timestamps_s: list[float]) -> float:
    # A gap spans one clock tick, or several when the camera skips ticks, so the tick is the
    # median of the shortest gaps; the median absorbs one-tick jitter. Rounding strips float
    # noise from millisecond timestamps (1/240 s would read as 239.99999999999997).
    intervals = [later - earlier for earlier, later in itertools.pairwise(timestamps_s)]
    shortest = min(intervals)
    one_tick = [interval for interval in intervals if interval <= SINGLE_TICK_SPREAD * shortest]
    return round(1 / statistics.median(one_tick), 6)


def read_clip(path: Path) -> Clip:
    """Decode every frame of a clip at its native frame rate and describe it."""
    if path.suffix.lower() not in SUFFIXES:
        raise ClipError(f"{path}: expected a MOV or MP4 file")
    if not path.is_file():
        raise ClipError(f"{path}: no such file")
    with _capture(path) as capture:
        if not capture.isOpened():
            raise ClipError(f"{path}: not a readable video")
        declared_frames = capture.get(cv2.CAP_PROP_FRAME_COUNT)
        timestamps_s: list[float] = []
        width = height = 0
        # OpenCV can't tell end of file from a decode error, so the frame count check below
        # catches the latter.
        while len(timestamps_s) <= MAX_FRAMES:
            ok, frame = capture.read()
            if not ok:
                break
            if not timestamps_s:
                # Decoded shape, not container metadata, so rotated clips report what we see.
                height, width = frame.shape[:2]
            timestamps_s.append(capture.get(cv2.CAP_PROP_POS_MSEC) / 1000)
    frame_count = len(timestamps_s)
    if frame_count > MAX_FRAMES:
        raise ClipError(f"{path}: longer than {MAX_FRAMES} frames")
    if frame_count < declared_frames * (1 - FRAME_SHORTFALL_TOLERANCE):
        raise ClipError(
            f"{path}: decoded {frame_count} of {declared_frames:.0f} frames;"
            " the file may be truncated or damaged"
        )
    if frame_count < 2 or timestamps_s[-1] <= timestamps_s[0]:
        raise ClipError(f"{path}: not a video (needs at least two timestamped frames)")
    # The pose tracker takes strictly increasing whole-millisecond timestamps.
    if any(later - earlier < 0.001 for earlier, later in itertools.pairwise(timestamps_s)):
        raise ClipError(f"{path}: has frames less than 1 ms apart")
    return Clip(
        path=path,
        fps=_native_rate(timestamps_s),
        width=width,
        height=height,
        timestamps_s=tuple(timestamps_s),
    )


def iter_frames(clip: Clip) -> Iterator[MatLike]:
    """Decode the clip's frames again, in the order of `clip.timestamps_s`."""
    with _capture(clip.path) as capture:
        for _ in clip.timestamps_s:
            ok, frame = capture.read()
            if not ok:
                raise ClipError(f"{clip.path}: changed since it was first read")
            yield frame


def frame_at(clip: Clip, time_s: float) -> tuple[float, MatLike]:
    """The first frame captured at or after `time_s`, with its timestamp."""
    if not 0 <= time_s <= clip.timestamps_s[-1]:
        raise ClipError(
            f"{clip.path.name} has no frame at {time_s:g} s; it ends at "
            f"{clip.timestamps_s[-1]:.2f} s"
        )
    for timestamp_s, frame in zip(clip.timestamps_s, iter_frames(clip), strict=True):
        if timestamp_s >= time_s:
            return timestamp_s, frame
    raise AssertionError("unreachable: the last timestamp is at or after time_s")
