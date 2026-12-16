"""The live view window (FR-12, NFR-1)."""

import threading
import time
from collections.abc import Callable
from contextlib import ExitStack
from pathlib import Path
from typing import Protocol, override

from cv2.typing import MatLike
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QCloseEvent, QImage, QPixmap
from PySide6.QtWidgets import QLabel, QSizePolicy, QVBoxLayout, QWidget

from bikefit.camera import ContinuityCamera, FrameHandler
from bikefit.errors import BikefitError
from bikefit.fit_test import TrackerFactory
from bikefit.live import LineUp, LiveFrame, LiveTracking, Meter
from bikefit.mediapipe_tracker import MediaPipeTracker
from bikefit.recorder import RecordingDone
from bikefit.tracking import Side


class Camera(Protocol):
    def start(self) -> None: ...

    def stop(self) -> None: ...

    def record(self, path: Path, seconds: float, on_done: RecordingDone) -> None: ...


type CameraFactory = Callable[[FrameHandler], Camera]


class LiveView(QWidget):
    """The iPhone feed with the filmed-side skeleton and rolling angles drawn over it."""

    finished = Signal()
    """Closed and with its camera and tracker released; emitted once, on the UI thread."""
    started = Signal()
    """The camera runs; emitted once, on the UI thread."""
    _frame_ready = Signal()
    _failed = Signal(str)
    _stack_closed = Signal()
    _camera_started = Signal()
    _still_taken = Signal(object, object, float)

    def __init__(
        self,
        side: Side,
        make_camera: CameraFactory = ContinuityCamera,
        track_with: TrackerFactory = MediaPipeTracker,
        line_up: LineUp | None = None,
    ) -> None:
        super().__init__()
        self.setWindowTitle("BikeFit live view")
        self._line_up = line_up
        self.resize(1280, 760)
        self._side = side
        self._make_camera = make_camera
        self._track_with = track_with
        self._lock = threading.Lock()
        self._latest: LiveFrame | None = None
        self._camera: Camera | None = None
        self._still_wanted: Callable[[MatLike, float], None] | None = None
        self._closing = False
        self._stopping = False
        self._started = False
        self._released = False
        self._finished = False
        self._stack = ExitStack()
        self.meter = Meter()
        self.picture = QLabel("Starting the iPhone camera…")
        self.picture.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.picture.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.picture.setMinimumSize(320, 180)
        self.status = QLabel()
        self.line_up_note = QLabel("" if line_up is None else line_up.note)
        self.line_up_note.setWordWrap(True)
        self.line_up_note.setVisible(line_up is not None)
        layout = QVBoxLayout(self)
        layout.addWidget(self.picture, stretch=1)
        layout.addWidget(self.line_up_note)
        layout.addWidget(self.status)
        self._frame_ready.connect(self._show, Qt.ConnectionType.QueuedConnection)
        self._failed.connect(self._fail)
        self._stack_closed.connect(self._released_now, Qt.ConnectionType.QueuedConnection)
        self._camera_started.connect(self.started, Qt.ConnectionType.QueuedConnection)
        self._still_taken.connect(self._hand_over_still, Qt.ConnectionType.QueuedConnection)
        self._watchdog = QTimer(self)
        self._watchdog.setInterval(500)
        self._watchdog.timeout.connect(self._check_feed)
        self._watchdog.start()

    def start(self) -> None:
        """Load the tracker and start the camera off the UI thread; both take seconds."""
        threading.Thread(target=self._start, daemon=True).start()

    def _start(self) -> None:
        try:
            tracker = self._stack.enter_context(self._track_with(self._side))
            tracking = LiveTracking(
                tracker,
                self._deliver,
                self._tracking_failed,
                None if self._line_up is None else self._line_up.calibration,
            )
            tracking.start()
            self._stack.callback(tracking.stop)

            def arrived(frame: MatLike, captured_s: float) -> None:
                with self._lock:
                    wanted, self._still_wanted = self._still_wanted, None
                if wanted is not None:  # copied before tracking draws over the frame
                    self._still_taken.emit(wanted, frame.copy(), captured_s)
                tracking.offer(frame, captured_s)

            camera = self._make_camera(arrived)
            camera.start()
            self._stack.callback(camera.stop)  # stops first: callbacks run last-in, first-out
        except BikefitError as err:
            self._stop_from_start_thread()
            self._failed.emit(str(err))
            return
        except Exception as err:
            self._stop_from_start_thread()
            self._failed.emit(f"unexpected {type(err).__name__}: {err}")
            raise  # the thread's excepthook prints the traceback
        with self._lock:
            self._started = True
            self._camera = camera
            stop_now = self._closing or self._stopping
        if stop_now:  # closed or failed while the camera was starting
            self._stop_from_start_thread()
        else:
            self._camera_started.emit()

    def take_still(self, then: Callable[[MatLike, float], None]) -> None:
        """Hand the next camera frame, without the overlay, and its capture time to `then`."""
        with self._lock:
            self._still_wanted = then

    def _hand_over_still(
        self, then: Callable[[MatLike, float], None], frame: MatLike, captured_s: float
    ) -> None:
        then(frame, captured_s)

    def record(self, path: Path, seconds: float, on_done: RecordingDone) -> None:
        with self._lock:
            camera = self._camera
        assert camera is not None, "record only once the camera has started"
        camera.record(path, seconds, on_done)

    def _stop_from_start_thread(self) -> None:
        # Until start-up ends, only this thread touches the stack.
        self._stack.close()
        self._stack_closed.emit()

    def _tracking_failed(self, err: Exception) -> None:
        self._failed.emit(f"tracking failed: {type(err).__name__}: {err}")

    def _deliver(self, frame: LiveFrame) -> None:
        """On the tracking thread: keep only the newest frame and wake the UI once for it."""
        with self._lock:
            waiting = self._latest is not None
            self._latest = frame
        if not waiting:
            self._frame_ready.emit()

    def _show(self) -> None:
        with self._lock:
            frame, self._latest = self._latest, None
        if frame is None:
            return
        height, width = frame.image.shape[:2]
        image = QImage(frame.image.data, width, height, 3 * width, QImage.Format.Format_BGR888)
        self.picture.setPixmap(
            QPixmap.fromImage(image).scaled(
                self.picture.size(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )
        self.meter.shown(frame.captured_s, frame.pose is not None)
        self._frame_shown(frame)
        latency = self.meter.latencies_ms[-1]
        rider = "" if frame.pose is not None else "; rider not found"
        self.status.setText(
            f"{self.meter.rate_fps():.0f} fps shown, {latency:.0f} ms behind{rider}"
        )

    def _frame_shown(self, frame: LiveFrame) -> None:
        """On the UI thread, for each frame shown; for views that follow the rider."""

    def _check_feed(self) -> None:
        """A stalled iPhone mustn't leave a frozen frame that looks live."""
        if (last := self.meter.last_shown_s) is None or self._released:
            return
        if (silent := time.perf_counter() - last) >= 1:
            self.status.setText(f"No frames from the iPhone for {silent:.0f} s.")

    def _fail(self, message: str) -> None:
        self.picture.setText(f"Live view stopped: {message}.")
        self.status.clear()
        with self._lock:
            self._stopping = True
            started = self._started
        if started:  # otherwise the starting thread stops everything when it's done
            self._release()

    def _release(self) -> None:
        """On the UI thread, once the starting thread is done with the stack."""
        self._stack.close()
        self._released_now()

    def _released_now(self) -> None:
        self._released = True
        self._finish_if_done()

    def _finish_if_done(self) -> None:
        if self._released and self._closing and not self._finished:
            self._finished = True
            self.finished.emit()

    @override
    def closeEvent(self, event: QCloseEvent) -> None:
        with self._lock:
            self._closing = True
            started = self._started
        if started:  # otherwise the starting thread closes when it's done
            self._release()
        self._finish_if_done()
        super().closeEvent(event)
