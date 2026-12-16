import math
import shutil
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager, nullcontext
from datetime import UTC, datetime
from pathlib import Path
from typing import override

import numpy as np
import pytest
from cv2.typing import MatLike
from PySide6.QtWidgets import QApplication

from bikefit.calibration import Calibration, Point
from bikefit.camera import FrameHandler
from bikefit.errors import CameraError
from bikefit.live import (
    LINE_UP_COLOUR,
    AngleWindow,
    LineUp,
    LiveFrame,
    LiveTracking,
    Meter,
    RollingAngles,
    angle_lines,
    draw_line_up,
)
from bikefit.live_view import LiveView
from bikefit.recorder import Recorded, RecordingDone
from bikefit.tracking import Joint, Landmark, Pose, Side, Tracker, TrackerInfo


def rider(knee_deg: float, hip_deg: float = 120.0, visible: float = 0.9) -> Pose:
    """A rider facing image right: hip at (500, 500), thigh straight down to the knee."""
    hip, knee = (500.0, 500.0), (500.0, 900.0)
    # Interior knee angle between thigh (pointing up from the knee) and shank.
    shank = math.radians(knee_deg)
    ankle = (knee[0] + 400 * math.sin(shank), knee[1] - 400 * math.cos(shank))
    # Interior hip angle between the torso and the thigh (pointing down from the hip).
    trunk = math.radians(hip_deg)
    shoulder = (hip[0] + 400 * math.sin(trunk), hip[1] + 400 * math.cos(trunk))
    points = {
        Joint.HIP: hip,
        Joint.KNEE: knee,
        Joint.ANKLE: ankle,
        Joint.SHOULDER: shoulder,
        Joint.ELBOW: (shoulder[0] + 100, shoulder[1] + 100),
        Joint.WRIST: (shoulder[0] + 200, shoulder[1] + 150),
        Joint.HEEL: (ankle[0] - 20, ankle[1] + 10),
        Joint.FOOT: (ankle[0] + 80, ankle[1] + 10),
    }
    return {joint: Landmark(x, y, visible) for joint, (x, y) in points.items()}


def test_rolling_angles_span_the_last_strokes() -> None:  # FR-12
    window = AngleWindow(window_s=3.0)
    for i, (knee, hip) in enumerate(((70, 130), (110, 125), (145, 120), (100, 128))):
        window.add(rider(knee, hip), at_s=float(i))

    angles = window.add(None, at_s=3.0)

    assert angles.knee_open_deg == pytest.approx(145)
    assert angles.knee_closed_deg == pytest.approx(70)
    assert angles.hip_closed_deg == pytest.approx(120)
    # Each shoulder is ahead of the hip, (hip angle - 90)° above level: 40, 35, 30, 38.
    assert angles.torso_deg == pytest.approx(35.75)


def test_poses_older_than_the_window_drop_out() -> None:
    window = AngleWindow(window_s=3.0)
    window.add(rider(150), at_s=0.0)

    angles = window.add(rider(120), at_s=3.5)

    assert (angles.knee_open_deg, angles.knee_closed_deg) == pytest.approx((120, 120))


def test_unconfident_or_missing_poses_give_no_angles() -> None:
    window = AngleWindow()
    window.add(None, at_s=0.0)

    assert window.add(rider(140, visible=0.2), at_s=0.1) == RollingAngles(None, None, None, None)
    assert angle_lines(RollingAngles(None, None, None, None)) == [
        "Knee -- open, -- closed",
        "Hip -- closed",
        "Torso --",
    ]


def test_angle_lines_round_to_whole_degrees() -> None:
    assert angle_lines(RollingAngles(145.4, 69.6, 60.2, 30.0)) == [
        "Knee 145° open, 70° closed",
        "Hip 60° closed",
        "Torso 30°",
    ]


class GatedTracker:
    """Waits on `gate` for each frame, so frames pile up while it's busy."""

    def __init__(self) -> None:
        self.gate = threading.Semaphore(0)
        self.entered = threading.Event()
        self.seen: list[tuple[int, float]] = []

    @property
    def info(self) -> TrackerInfo:
        return TrackerInfo("fake", "fake", "1", {})

    def track(self, frame: MatLike, timestamp_s: float) -> Pose | None:
        self.entered.set()
        self.gate.acquire()
        self.seen.append((int(frame[0, 0, 0]), timestamp_s))
        return rider(140)


def frame(marker: int) -> MatLike:
    image = np.zeros((1440, 1920, 3), dtype=np.uint8)  # the iPhone feed's 4:3 format
    image[0, 0, 0] = marker
    return image


def wait_for(condition: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 10
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.005)
        QApplication.processEvents()


def test_only_the_newest_frame_is_tracked() -> None:  # NFR-1: no queue builds up
    tracker = GatedTracker()
    shown: list[LiveFrame] = []
    errors: list[Exception] = []
    tracking = LiveTracking(tracker, shown.append, errors.append)
    tracking.start()
    tracking.offer(frame(1), 10.0)
    wait_for(tracker.entered.is_set)
    for marker in (2, 3, 4):  # arrive while frame 1 is being tracked
        tracking.offer(frame(marker), 10.0 + marker / 60)
    tracker.gate.release()
    wait_for(lambda: len(shown) == 1)
    tracker.gate.release()
    wait_for(lambda: len(shown) == 2)
    tracking.stop()

    assert [marker for marker, _ in tracker.seen] == [1, 4]  # 2 and 3 were never tracked
    assert shown[-1].captured_s == pytest.approx(10.0 + 4 / 60)
    time.sleep(0.1)
    assert len(shown) == 2  # a tracked frame isn't tracked and shown again
    assert errors == []


def test_tracker_timestamps_strictly_increase() -> None:
    tracker = GatedTracker()
    shown: list[LiveFrame] = []
    errors: list[Exception] = []
    tracking = LiveTracking(tracker, shown.append, errors.append)
    tracking.start()
    for count, captured in enumerate((5.0, 5.0, 4.9), start=1):  # equal or out of order
        tracker.gate.release()
        tracking.offer(frame(count), captured)
        wait_for(lambda: len(shown) == count)  # noqa: B023  # runs before the loop moves on
    tracking.stop()

    stamps = [stamp for _, stamp in tracker.seen]
    assert stamps == sorted(set(stamps)) and len(stamps) == 3


def test_every_shown_frame_carries_the_skeleton_and_angles() -> None:  # AC-12
    tracker = GatedTracker()
    tracker.gate.release()
    shown: list[LiveFrame] = []
    errors: list[Exception] = []
    tracking = LiveTracking(tracker, shown.append, errors.append)
    tracking.start()
    tracking.offer(frame(0), 1.0)
    wait_for(lambda: len(shown) == 1)
    tracking.stop()

    image = shown[0].image
    knee = shown[0].pose[Joint.KNEE] if shown[0].pose else None
    assert knee is not None
    assert image[round(knee.y), round(knee.x)].tolist() == [0, 0, 255]  # joint marker
    assert image[40:60, 20:400].max() == 255  # the angle text's top line
    assert shown[0].angles.knee_open_deg == pytest.approx(140)


def mirrored(pose: Pose, width: float = 1920) -> Pose:
    return {j: Landmark(width - p.x, p.y, p.visibility) for j, p in pose.items()}


def test_a_rider_facing_left_gets_the_same_torso_angle() -> None:  # the user films the left
    right, left = AngleWindow(), AngleWindow()

    facing_left = left.add(mirrored(rider(140)), 0.0)

    assert facing_left.torso_deg == pytest.approx(30)
    assert facing_left.knee_open_deg == pytest.approx(right.add(rider(140), 0.0).knee_open_deg)


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_a_tracker_error_is_reported_not_swallowed() -> None:
    class Broken(GatedTracker):
        @override
        def track(self, frame: MatLike, timestamp_s: float) -> Pose | None:
            raise RuntimeError("graph failed")

    shown: list[LiveFrame] = []
    errors: list[Exception] = []
    tracking = LiveTracking(Broken(), shown.append, errors.append)
    tracking.start()
    tracking.offer(frame(1), 1.0)
    wait_for(lambda: bool(errors))
    tracking.stop()

    assert [str(err) for err in errors] == ["graph failed"]
    assert shown == []


def test_the_meter_takes_the_median_and_worst_latency() -> None:
    now = [10.0]
    meter = Meter(clock=lambda: now[0])
    for latency in (0.050, 0.070, 0.200):
        now[0] += 0.4
        meter.shown(captured_s=now[0] - latency, rider_found=True)

    assert meter.summary().startswith("2.5 fps shown; latency median 70 ms, worst 200 ms;")
    assert meter.rate_fps() == 3
    now[0] += 0.9  # only the last frame is under a second old
    assert meter.rate_fps() == 1


def test_the_meter_measures_rate_and_latency_from_capture() -> None:  # NFR-1
    now = [100.0]
    meter = Meter(clock=lambda: now[0])
    for i in range(30):
        now[0] = 100.0 + (i + 1) / 30
        meter.shown(captured_s=now[0] - 0.120, rider_found=i % 10 != 0)

    assert meter.rate_fps() == 30
    assert meter.latencies_ms == pytest.approx([120.0] * 30)
    assert meter.summary() == (
        "30.0 fps shown; latency median 120 ms, worst 120 ms; rider found in 27 of 30 frames"
    )


class FakeCamera:
    """Sends `count` blue frames from its own thread once started, captured `age_s` ago.

    A recording copies `clip` to its path `delay_s` later, as if the iPhone had filmed it.
    Without a clip it fails; `stall` keeps it waiting for frames until the camera stops.
    """

    def __init__(
        self,
        on_frame: FrameHandler,
        count: int = 20,
        fail: str = "",
        age_s: float = 0.0,
        clip: Path | None = None,
        delay_s: float = 0.0,
        stall: bool = False,
        record_fails: str = "",
    ) -> None:
        self._on_frame = on_frame
        self._count = count
        self._fail = fail
        self._age_s = age_s
        self._clip = clip
        self._delay_s = delay_s
        self._stall = stall
        self._record_fails = record_fails
        self._waiting: RecordingDone | None = None
        self.stopped = threading.Event()
        self.recordings: list[tuple[Path, float]] = []

    def start(self) -> None:
        if self._fail:
            raise CameraError(self._fail)
        threading.Thread(target=self._send, daemon=True).start()

    def _send(self) -> None:
        for i in range(self._count):
            if self.stopped.is_set():
                return
            image = frame(i)
            image[:, :, 0] = 255  # blue in BGR
            self._on_frame(image, time.perf_counter() - self._age_s)
            time.sleep(1 / 60)

    def stop(self) -> None:
        self.stopped.set()
        if (waiting := self._waiting) is not None:
            self._waiting = None
            waiting(CameraError("the camera stopped before the recording ended"))

    def record(self, path: Path, seconds: float, on_done: RecordingDone) -> None:
        if self._record_fails:
            raise CameraError(self._record_fails)
        self.recordings.append((path, seconds))
        if self._stall:
            self._waiting = on_done
            return

        def film() -> None:
            time.sleep(self._delay_s)
            if self._clip is None:
                on_done(CameraError("the encoder failed"))
                return
            shutil.copy(self._clip, path)
            on_done(Recorded(path, frames=round(seconds * 60), dropped=0))

        threading.Thread(target=film, daemon=True).start()


class InstantTracker(GatedTracker):
    @override
    def track(self, frame: MatLike, timestamp_s: float) -> Pose | None:
        return rider(140)


@pytest.fixture
def cameras() -> Iterator[list[FakeCamera]]:
    made: list[FakeCamera] = []
    yield made
    for camera in made:
        camera.stop()


def tracker_factory() -> Callable[[Side], AbstractContextManager[Tracker]]:
    return lambda side: nullcontext(InstantTracker())


def test_the_live_view_shows_the_tracked_feed(
    qapp: QApplication, cameras: list[FakeCamera]
) -> None:
    def make(on_frame: FrameHandler) -> FakeCamera:
        cameras.append(FakeCamera(on_frame, age_s=0.150))
        return cameras[-1]

    view = LiveView(Side.LEFT, make, tracker_factory())
    finished: list[bool] = []
    view.finished.connect(lambda: finished.append(True))
    view.show()
    view.start()
    wait_for(lambda: view.meter.count >= 5)

    picture = view.picture.pixmap().toImage()
    corner = picture.pixelColor(picture.width() - 5, picture.height() - 5)
    assert (corner.red(), corner.green(), corner.blue()) == (0, 0, 255)  # BGR shown as blue
    assert view.status.text().endswith(" ms behind")
    assert min(view.meter.latencies_ms) >= 150  # counted from capture, not arrival
    assert view.meter.without_rider == 0
    view.close()
    assert cameras[0].stopped.is_set()
    wait_for(lambda: finished == [True])
    assert "bikefit-live-tracking" not in [t.name for t in threading.enumerate()]


def test_a_stalled_feed_says_so(qapp: QApplication, cameras: list[FakeCamera]) -> None:
    def make(on_frame: FrameHandler) -> FakeCamera:
        cameras.append(FakeCamera(on_frame, count=10))
        return cameras[-1]

    view = LiveView(Side.LEFT, make, tracker_factory())
    view.show()
    view.start()

    wait_for(lambda: view.status.text().startswith("No frames from the iPhone for "))
    view.close()


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_a_tracker_error_stops_the_view_and_its_camera(
    qapp: QApplication, cameras: list[FakeCamera]
) -> None:
    class Broken(InstantTracker):
        @override
        def track(self, frame: MatLike, timestamp_s: float) -> Pose | None:
            raise RuntimeError("graph failed")

    def make(on_frame: FrameHandler) -> FakeCamera:
        cameras.append(FakeCamera(on_frame, count=600))
        return cameras[-1]

    view = LiveView(Side.LEFT, make, lambda side: nullcontext(Broken()))
    view.show()
    view.start()
    wait_for(lambda: view.picture.text().startswith("Live view stopped"))

    assert view.picture.text() == "Live view stopped: tracking failed: RuntimeError: graph failed."
    wait_for(cameras[0].stopped.is_set)
    view.close()


def test_a_camera_that_cant_start_says_why_and_releases_the_tracker(qapp: QApplication) -> None:
    released: list[bool] = []

    @contextmanager
    def track_with(side: Side) -> Iterator[Tracker]:
        yield InstantTracker()
        released.append(True)

    view = LiveView(
        Side.LEFT,
        lambda on_frame: FakeCamera(on_frame, fail="no iPhone camera found"),
        track_with,
    )
    view.show()
    view.start()
    wait_for(lambda: view.picture.text().startswith("Live view stopped"))

    assert view.picture.text() == "Live view stopped: no iPhone camera found."
    wait_for(lambda: released == [True])
    assert "bikefit-live-tracking" not in [t.name for t in threading.enumerate()]
    view.close()


def test_closing_while_the_camera_starts_stops_it(qapp: QApplication) -> None:
    started, release = threading.Event(), threading.Event()
    made: list[FakeCamera] = []

    class SlowCamera(FakeCamera):
        def start(self) -> None:
            started.set()
            release.wait(10)
            super().start()

    def make(on_frame: FrameHandler) -> FakeCamera:
        made.append(SlowCamera(on_frame))
        return made[-1]

    view = LiveView(Side.LEFT, make, tracker_factory())
    view.show()
    view.start()
    wait_for(started.is_set)
    view.close()
    release.set()

    wait_for(lambda: made[0].stopped.is_set())


def line_up(frame_size: tuple[int, int] | None) -> Calibration:
    points = {point: (100.0 + 100 * i, 600.0) for i, point in enumerate(Point)}
    points[Point.BB] = (1000.0, 800.0)
    return Calibration(points, wheelbase_mm=1000, frame_s=0.0, frame_size=frame_size)


def test_the_line_up_is_scaled_from_the_frame_it_was_clicked_on() -> None:  # AC-12 amendment
    image = np.zeros((720, 960, 3), dtype=np.uint8)

    draw_line_up(image, line_up((1920, 1440)))

    assert image[400, 500].tolist() == list(LINE_UP_COLOUR)  # the BB, at half size
    assert image[800 // 2 - 40, 500].tolist() == [0, 0, 0]  # a point, not a blot
    assert image[300, 50].tolist() == list(LINE_UP_COLOUR)  # rear axle (100, 600) at half size


def test_a_line_up_from_before_frame_sizes_is_drawn_as_clicked() -> None:  # AC-12 amendment
    image = np.zeros((1440, 1920, 3), dtype=np.uint8)

    draw_line_up(image, line_up(None))

    assert image[800, 1000].tolist() == list(LINE_UP_COLOUR)


def tracked(reference: Calibration | None) -> MatLike:
    """The one frame a tracking thread shows, drawn with `reference` as its line-up."""
    tracker = GatedTracker()
    tracker.gate.release()
    shown: list[LiveFrame] = []
    errors: list[Exception] = []
    tracking = LiveTracking(tracker, shown.append, errors.append, reference)
    tracking.start()
    tracking.offer(frame(0), 1.0)
    wait_for(lambda: len(shown) == 1)
    tracking.stop()
    assert errors == []
    return shown[0].image


def test_tracked_frames_carry_the_line_up_only_when_there_is_one() -> None:  # FR-12 amendment
    assert tracked(line_up((1920, 1440)))[800, 1000].tolist() == list(LINE_UP_COLOUR)
    assert tracked(None)[800, 1000].tolist() == [0, 0, 0]


@pytest.mark.parametrize(
    ("distance", "named"),
    [(1930.0, ", with the camera 1930 mm from the bike."), (None, " test. Move")],
)
def test_the_line_up_names_its_test_and_camera_distance(distance: float | None, named: str) -> None:
    reference = LineUp(line_up(None), datetime(2026, 12, 16, 11, 22, tzinfo=UTC), distance)

    assert reference.note.startswith("Green: the points clicked for your 2026-12-16 11:22 test")
    assert named in reference.note
    assert reference.note.endswith("sit on them.")


def test_the_live_view_names_its_line_up(qapp: QApplication) -> None:
    reference = LineUp(line_up(None), datetime(2026, 12, 16, 11, 22, tzinfo=UTC), 1930.0)

    with_line_up = LiveView(Side.LEFT, line_up=reference)
    without = LiveView(Side.LEFT)

    assert with_line_up.line_up_note.text() == reference.note
    assert not with_line_up.line_up_note.isHidden()
    assert without.line_up_note.isHidden()
