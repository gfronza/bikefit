"""Live view (FR-12): the newest frame's pose and rolling angles, and how fast they're shown."""

import statistics
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

import cv2
from cv2.typing import MatLike

from bikefit.calibration import Calibration, Point
from bikefit.metrics import facing, interior_angle, torso_angle
from bikefit.tracking import Joint, Pose, Tracker

WINDOW_S = 3.0
"""Rolling angles cover the last few strokes, so they hold still enough to read."""

BONES = (
    (Joint.SHOULDER, Joint.ELBOW),
    (Joint.ELBOW, Joint.WRIST),
    (Joint.SHOULDER, Joint.HIP),
    (Joint.HIP, Joint.KNEE),
    (Joint.KNEE, Joint.ANKLE),
    (Joint.ANKLE, Joint.HEEL),
    (Joint.HEEL, Joint.FOOT),
    (Joint.ANKLE, Joint.FOOT),
)


@dataclass(frozen=True, slots=True)
class RollingAngles:
    """Over the last `WINDOW_S` seconds of confident poses; None when there were none."""

    knee_open_deg: float | None
    """The most open knee, about BDC."""
    knee_closed_deg: float | None
    """The most closed knee, about TDC."""
    hip_closed_deg: float | None
    torso_deg: float | None
    """Against the image horizontal: live view has no calibration."""


@dataclass(frozen=True, slots=True)
class LineUp:
    """The bike's latest test's clicks, to put the camera back where it was (FR-12 amendment)."""

    calibration: Calibration
    tested_at: datetime
    camera_distance_mm: float | None

    @property
    def note(self) -> str:
        distance = (
            ""
            if self.camera_distance_mm is None
            else f", with the camera {self.camera_distance_mm:g} mm from the bike"
        )
        return (
            f"Green: the points clicked for your {self.tested_at:%Y-%m-%d %H:%M} test{distance}. "
            "Move the camera until the axles, BB, saddle and "
            f"{self.calibration.bar_point.value} sit on them."
        )


LINE_UP_COLOUR = (0, 200, 0)  # BGR green: apart from the skeleton's yellow and red


@dataclass(frozen=True, slots=True)
class LiveFrame:
    image: MatLike
    """The camera frame with the skeleton and rolling angles drawn on it."""
    pose: Pose | None
    angles: RollingAngles
    captured_s: float
    """`time.perf_counter()` when the camera captured the frame."""


class AngleWindow:
    """Rolling knee, hip and torso angles over the last `window_s` seconds."""

    def __init__(self, window_s: float = WINDOW_S) -> None:
        self._window_s = window_s
        self._poses: deque[tuple[float, Pose]] = deque()

    def add(self, pose: Pose | None, at_s: float) -> RollingAngles:
        if pose is not None:
            self._poses.append((at_s, pose))
        while self._poses and self._poses[0][0] < at_s - self._window_s:
            self._poses.popleft()
        poses = [pose for _, pose in self._poses]
        knees = _angles(poses, Joint.HIP, Joint.KNEE, Joint.ANKLE)
        hips = _angles(poses, Joint.SHOULDER, Joint.HIP, Joint.KNEE)
        torso = [p for p in poses if _confident(p, Joint.SHOULDER, Joint.HIP, Joint.WRIST)]
        forward = facing(torso) if torso else 1.0
        return RollingAngles(
            knee_open_deg=max(knees, default=None),
            knee_closed_deg=min(knees, default=None),
            hip_closed_deg=min(hips, default=None),
            torso_deg=statistics.fmean(torso_angle(p, forward) for p in torso) if torso else None,
        )


class LiveTracking:
    """Tracks only the newest frame on its own thread: a slow frame never queues up latency."""

    def __init__(
        self,
        tracker: Tracker,
        on_frame: Callable[[LiveFrame], None],
        on_error: Callable[[Exception], None],
        line_up: Calibration | None = None,
    ) -> None:
        self._tracker = tracker
        self._line_up = line_up
        self._on_frame = on_frame
        self._on_error = on_error
        self._window = AngleWindow()
        self._newest: tuple[MatLike, float] | None = None
        self._ready = threading.Condition()
        self._stopped = False
        self._thread = threading.Thread(target=self._run, name="bikefit-live-tracking", daemon=True)
        self._last_ms = -1

    def start(self) -> None:
        self._thread.start()

    def offer(self, frame: MatLike, captured_s: float) -> None:
        """Called on the camera thread for every frame; replaces any frame not yet tracked."""
        with self._ready:
            self._newest = (frame, captured_s)
            self._ready.notify()

    def stop(self) -> None:
        with self._ready:
            self._stopped = True
            self._ready.notify()
        if self._thread.is_alive():
            self._thread.join(timeout=5)

    def _run(self) -> None:
        while True:
            with self._ready:
                while self._newest is None and not self._stopped:
                    self._ready.wait()
                if self._stopped:
                    return
                assert self._newest is not None
                frame, captured_s = self._newest
                self._newest = None
            try:
                self._on_frame(self._track(frame, captured_s))
            except Exception as err:
                self._on_error(err)  # otherwise the view freezes with the camera still running
                raise  # the thread's excepthook prints the traceback

    def _track(self, frame: MatLike, captured_s: float) -> LiveFrame:
        # The video-mode tracker needs strictly increasing timestamps.
        self._last_ms = max(self._last_ms + 1, round(captured_s * 1000))
        pose = self._tracker.track(frame, self._last_ms / 1000)
        angles = self._window.add(pose, captured_s)
        if self._line_up is not None:
            draw_line_up(frame, self._line_up)
        draw(frame, pose, angles)
        return LiveFrame(frame, pose, angles, captured_s)


def draw(image: MatLike, pose: Pose | None, angles: RollingAngles) -> None:
    """The filmed-side skeleton and the rolling angles, drawn in place."""
    scale = image.shape[1] / 1920  # by width, so 16:9 and 4:3 frames look alike
    if pose is not None:
        for a, b in BONES:
            if pose[a].confident and pose[b].confident:
                start = (round(pose[a].x), round(pose[a].y))
                end = (round(pose[b].x), round(pose[b].y))
                cv2.line(image, start, end, (0, 255, 255), max(1, round(4 * scale)))
        for landmark in pose.values():
            if landmark.confident:
                centre = (round(landmark.x), round(landmark.y))
                cv2.circle(image, centre, max(2, round(7 * scale)), (0, 0, 255), -1)
    for row, text in enumerate(angle_lines(angles)):
        at = (round(20 * scale), round((50 + 45 * row) * scale))
        for colour, thickness in (((0, 0, 0), 6), ((255, 255, 255), 2)):
            cv2.putText(
                image, text, at, cv2.FONT_HERSHEY_SIMPLEX, 1.2 * scale, colour,
                max(1, round(thickness * scale)), cv2.LINE_AA,
            )  # fmt: skip


def draw_line_up(image: MatLike, calibration: Calibration) -> None:
    """The clicked points and axle line, scaled from the frame they were clicked on."""
    height, width = image.shape[:2]
    clicked_width, clicked_height = calibration.frame_size or (width, height)

    def at(point: Point) -> tuple[int, int]:
        x, y = calibration.points[point]
        return round(x * width / clicked_width), round(y * height / clicked_height)

    scale = width / 1920
    thickness = max(1, round(3 * scale))
    cv2.line(image, at(Point.REAR_AXLE), at(Point.FRONT_AXLE), LINE_UP_COLOUR, thickness)
    for point in Point:
        cv2.circle(image, at(point), max(4, round(16 * scale)), LINE_UP_COLOUR, thickness)
        cv2.circle(image, at(point), max(1, round(3 * scale)), LINE_UP_COLOUR, -1)


def angle_lines(angles: RollingAngles) -> list[str]:
    def degrees(value: float | None) -> str:
        return "--" if value is None else f"{value:.0f}°"

    return [
        f"Knee {degrees(angles.knee_open_deg)} open, {degrees(angles.knee_closed_deg)} closed",
        f"Hip {degrees(angles.hip_closed_deg)} closed",
        f"Torso {degrees(angles.torso_deg)}",
    ]


class Meter:
    """NFR-1: how many frames are shown per second, and how long after the camera captured them."""

    def __init__(self, clock: Callable[[], float] = time.perf_counter) -> None:
        self._clock = clock
        self._shown: deque[float] = deque()
        self.latencies_ms: list[float] = []
        self.started_s = clock()
        self.last_shown_s: float | None = None
        self.count = 0
        self.without_rider = 0

    def shown(self, captured_s: float, rider_found: bool) -> None:
        now = self._clock()
        self.count += 1
        self.without_rider += not rider_found
        self.latencies_ms.append(1000 * (now - captured_s))
        del self.latencies_ms[:-36000]  # ten minutes at 60 fps
        self.last_shown_s = now
        self._shown.append(now)
        while self._shown[0] < now - 1:
            self._shown.popleft()

    def rate_fps(self) -> float:
        """Frames shown in the last second."""
        now = self._clock()
        return sum(1 for at in self._shown if at >= now - 1)

    def summary(self) -> str:
        elapsed = self._clock() - self.started_s
        if not self.latencies_ms or elapsed <= 0:
            return "no frames shown"
        ordered = sorted(self.latencies_ms)
        return (
            f"{self.count / elapsed:.1f} fps shown; latency median "
            f"{statistics.median(ordered):.0f} ms, worst {ordered[-1]:.0f} ms; rider found in "
            f"{self.count - self.without_rider} of {self.count} frames"
        )


def _confident(pose: Pose, *joints: Joint) -> bool:
    return all(pose[joint].confident for joint in joints)


def _angles(poses: list[Pose], a: Joint, vertex: Joint, b: Joint) -> list[float]:
    return [interior_angle(p, a, vertex, b) for p in poses if _confident(p, a, vertex, b)]
