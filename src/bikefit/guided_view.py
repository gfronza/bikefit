"""The guided test window (FR-13): calibrate, ERG prompt, warm-up, then a self-stopping capture."""

import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import cast, override

from cv2.typing import MatLike
from PySide6.QtCore import QTimer, Signal
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QLabel, QPushButton, QVBoxLayout

from bikefit.calibration import Calibration
from bikefit.calibration_view import PointClicker
from bikefit.camera import ContinuityCamera
from bikefit.errors import CalibrationError, CameraError
from bikefit.fit_test import TrackerFactory
from bikefit.guided import Durations
from bikefit.live import LineUp, LiveFrame
from bikefit.live_view import CameraFactory, LiveView
from bikefit.mediapipe_tracker import MediaPipeTracker
from bikefit.position import PositionWindow, RiderPosition, cues, position_of
from bikefit.recorder import Recorded
from bikefit.tracking import Pose, Side


@dataclass(frozen=True, slots=True)
class GuidedCapture:
    calibration: Calibration
    """From a still taken before the capture, so its `frame_s` is negative."""
    recorded: Recorded
    position: RiderPosition | None = None
    """Where the rider sat and held the bar while recording (FR-13 amendment)."""


TICK_S = 1.0
MAX_CAPTURED_POSES = 60 * 600  # ten minutes at 60 fps
# The camera's clock ends a recording; if its frames stop coming, this many seconds past the
# end the window gives up instead of telling the rider to keep pedalling for good.
GRACE_S = 5


def minutes(seconds: int) -> str:
    return f"{seconds // 60}:{seconds % 60:02d}"


class GuidedTest(LiveView):
    """The live view with one step at a time and the button that moves on."""

    captured = Signal(object)
    """A GuidedCapture, on the UI thread, just before the window closes."""
    _recorded = Signal(object)

    def __init__(
        self,
        side: Side,
        wheelbase_mm: float,
        power_w: int,
        durations: Durations,
        recording: Path,
        click: PointClicker,
        make_camera: CameraFactory = ContinuityCamera,
        track_with: TrackerFactory = MediaPipeTracker,
        line_up: LineUp | None = None,
        position_before: RiderPosition | None = None,
    ) -> None:
        super().__init__(side, make_camera, track_with, line_up)
        self.setWindowTitle("BikeFit guided test")
        self._wheelbase_mm = wheelbase_mm
        self._power_w = power_w
        self._durations = durations
        self._recording = recording
        self._click = click
        self._position_before = position_before
        self._calibration: Calibration | None = None
        self._still_s = 0.0
        self._recent = PositionWindow()
        self._captured_poses: list[Pose] | None = None
        """Collected only while recording."""
        self._recording_from_s = 0.0
        self._left_s = 0
        self._gave_up = False
        self.step = QLabel()
        self.step.setWordWrap(True)
        self.action = QPushButton()
        self.action.setEnabled(False)  # until the camera runs
        layout = cast(QVBoxLayout, self.layout())
        layout.insertWidget(0, self.step)
        layout.addWidget(self.action)
        self._countdown = QTimer(self)
        self._countdown.setInterval(round(TICK_S * 1000))
        self._countdown.timeout.connect(self._tick)
        self._next: Callable[[], None] = self._calibrate
        self._on_tick: Callable[[], None] = self._warm_up_tick
        self.action.clicked.connect(lambda: self._next())
        self.started.connect(lambda: self.action.setEnabled(True))
        self._recorded.connect(self._capture_ended)
        self._ask_to_calibrate()

    def _ask_to_calibrate(self, before: str = "") -> None:
        self.step.setText(
            f"{before}Step 1 of 3: get off the bike so the saddle and bar are in view"
            + (
                ""
                if self._line_up is None
                else ", move the camera until the bike sits on the green points"
            )
            + ", then press Calibrate and click the six points."
        )
        self.action.setText("Calibrate")
        self._next = self._calibrate

    def _calibrate(self) -> None:
        self.action.setEnabled(False)
        self.take_still(self._calibrate_on)

    def _calibrate_on(self, frame: MatLike, captured_s: float) -> None:
        self.action.setEnabled(True)
        if (points := self._click(frame)) is None:
            self._ask_to_calibrate("Calibration closed before saving. ")
            return
        height, width = frame.shape[:2]
        try:
            # Its still's time is set once the recording's start is known.
            self._calibration = Calibration(
                points, self._wheelbase_mm, 0.0, frame_size=(width, height)
            )
        except CalibrationError as err:
            self._ask_to_calibrate(f"Not calibrated: {err}. ")
            return
        self._still_s = captured_s
        self.step.setText(
            f"Step 2 of 3: set the trainer to ERG at {self._power_w} W, get on and start "
            "pedalling, then press Start warm-up."
        )
        self.action.setText("Start warm-up")
        self._next = self._warm_up

    def _warm_up(self) -> None:
        self.action.setEnabled(False)
        self.action.setText("Warming up")
        self._left_s = self._durations.warm_up_s
        if self._left_s == 0:
            self._record()
            return
        self._show_warm_up()
        self._on_tick = self._warm_up_tick
        self._countdown.start()

    def _show_warm_up(self) -> None:
        self.step.setText(
            f"Warm-up: {minutes(self._left_s)} left at {self._power_w} W. "
            "Recording starts on its own." + self._position_cues()
        )

    def _position_cues(self) -> str:
        """FR-13 amendment: sit and hold the bar as in the bike's last test."""
        if self._position_before is None or self._calibration is None:
            return ""
        now = self._recent.position(self._calibration) or RiderPosition(None, None, None)
        lines = cues(now, self._position_before)
        return "".join(f"\n{line}" for line in lines)

    @override
    def _frame_shown(self, frame: LiveFrame) -> None:
        self._recent.add(frame.pose, frame.captured_s)
        if frame.pose is None:
            return
        if self._captured_poses is not None and len(self._captured_poses) < MAX_CAPTURED_POSES:
            self._captured_poses.append(frame.pose)

    def _tick(self) -> None:
        self._left_s -= 1
        self._on_tick()

    def _warm_up_tick(self) -> None:
        if self._left_s > 0:
            self._show_warm_up()
        else:
            self._countdown.stop()
            self._record()

    def _record(self) -> None:
        self.action.setText("Recording")
        self._left_s = self._durations.capture_s
        self._captured_poses = []
        self._recording_from_s = time.perf_counter()
        try:
            self.record(self._recording, self._durations.capture_s, self._recorded.emit)
        except CameraError as err:
            self._capture_ended(err)
            return
        self._show_recording()
        self._on_tick = self._recording_tick
        self._countdown.start()

    def _recording_tick(self) -> None:
        if self._left_s < -GRACE_S:
            self._fail("no frames came from the iPhone to end the recording")
            return
        self._show_recording()

    def _show_recording(self) -> None:
        left = max(self._left_s, 0)  # the camera's clock decides the end, not this countdown
        self.step.setText(f"Recording: {minutes(left)} left. Keep pedalling at {self._power_w} W.")

    @override
    def _fail(self, message: str) -> None:
        self._countdown.stop()
        self.action.setEnabled(False)
        self._gave_up = True
        self.step.setText(f"Stopped: {message}. Close this window and start again.")
        super()._fail(message)

    @override
    def closeEvent(self, event: QCloseEvent) -> None:
        self._countdown.stop()  # a warm-up must not start recording from a closed window
        super().closeEvent(event)

    def _capture_ended(self, result: object) -> None:
        self._countdown.stop()
        if self._gave_up:
            return  # the step already says why; stopping the camera only abandoned the file
        if isinstance(result, CameraError):
            self.step.setText(f"Recording failed: {result}. Close this window and start again.")
            return
        assert isinstance(result, Recorded)
        assert self._calibration is not None, "recording starts only once calibrated"
        # The still came before the capture; the clip's own frames hide the saddle under the rider.
        calibration = replace(
            self._calibration, frame_s=round(self._still_s - self._recording_from_s, 2)
        )
        position = position_of(self._captured_poses or [], calibration)
        self.step.setText(f"Recorded {result.frames} frames. The Test tab analyzes them now.")
        self.captured.emit(GuidedCapture(calibration, result, position))
        self.close()
