import math
import subprocess
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import cast

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from bikefit.background import Job
from bikefit.calibration import Calibration
from bikefit.calibration_view import PointClicker, click_points
from bikefit.camera import HEIGHT, WIDTH, ContinuityCamera
from bikefit.claude import ClientFactory, Outcome, client_for
from bikefit.clips import delete_clip
from bikefit.comparison import FitTestSummary, same_setup_run
from bikefit.errors import BikeError, BikefitError, FormError, PresetError, StorageError
from bikefit.explanation import Explanation, explain_tests, render_explanation
from bikefit.fit_test import (
    AnalysisRecord,
    FitTest,
    Progress,
    TrackerFactory,
    analyze_for_test,
    recommend_for,
    store_clip,
)
from bikefit.forms import parse_number
from bikefit.frame_fit import TradeOffs, explain_fit, fit_onto, render_frame_fit
from bikefit.guide_widgets import (
    CameraSetupGuide,
    Confirm,
    ask,
    confirm_typical,
    show_camera_setup,
    with_help,
)
from bikefit.guided_view import GuidedCapture, GuidedTest
from bikefit.live import LineUp
from bikefit.live_view import CameraFactory, LiveView
from bikefit.mediapipe_tracker import MediaPipeTracker
from bikefit.position import RiderPosition
from bikefit.presets import Preset, load_preset
from bikefit.recommendations import Recommendations
from bikefit.report import complete_report, key_frames
from bikefit.setup_fields import SetupCorrection, SetupFields, guided
from bikefit.setup_snapshot import Setup
from bikefit.side_by_side import MAX_TESTS, Column, render_side_by_side
from bikefit.storage import Storage
from bikefit.trends import render_trends
from bikefit.video import Clip, frame_at, read_clip

type ClipChooser = Callable[[QWidget], Path | None]

RECORDINGS = "recordings"  # guided captures, until their test keeps a copy


def choose_clip(parent: QWidget) -> Path | None:
    path, _ = QFileDialog.getOpenFileName(
        parent, "Import a clip", "", "Video (*.mov *.MOV *.mp4 *.MP4)"
    )
    return Path(path) if path else None


def reveal_in_finder(path: Path) -> None:
    """Select the file in a Finder window; raises CalledProcessError if Finder can't."""
    subprocess.run(["/usr/bin/open", "-R", str(path)], check=True, capture_output=True, text=True)


def now() -> datetime:
    return datetime.now().astimezone()


_HAS_CLIP_ROLE = Qt.ItemDataRole.UserRole + 1


class FitTestPage(QWidget):
    """Import a clip into a bike, calibrate, analyze and save the test (FR-5, FR-6, FR-37)."""

    def __init__(
        self,
        storage: Storage,
        data_dir: Path,
        choose: ClipChooser = choose_clip,
        click: PointClicker = click_points,
        track_with: TrackerFactory = MediaPipeTracker,
        clock: Callable[[], datetime] = now,
        open_url: Callable[[QUrl], object] = QDesktopServices.openUrl,
        reveal: Callable[[Path], None] = reveal_in_finder,
        confirm: Confirm = ask,
        make_client: ClientFactory = client_for,
        make_camera: CameraFactory = ContinuityCamera,
        show_setup: Callable[[QWidget], None] = show_camera_setup,
    ) -> None:
        super().__init__()
        self._make_client = make_client
        self._make_camera = make_camera
        self._setup_guide = show_setup
        self._live: LiveView | None = None
        self._confirm = confirm
        self._storage = storage
        self._data_dir = data_dir
        self._choose = choose
        self._click = click
        self._track_with = track_with
        self._clock = clock
        self._open_url = open_url
        self._reveal = reveal
        self._clip: Clip | None = None
        self._calibration: Calibration | None = None
        self._position: RiderPosition | None = None
        """From the guided capture the page's calibration came with."""
        self._job: Job | None = None
        # What the page last filled in itself, so a refresh never overwrites the rider's typing.
        self._prefilled_wheelbase = ""
        self._prefilled_power = 0
        for left in (data_dir / RECORDINGS).glob("*.mov"):  # the app quit before saving them
            left.unlink()

        self.bike = QComboBox()
        self.import_button = QPushButton("Import clip…")
        self.clip_label = QLabel("No clip imported.")
        self.setup_fields = SetupFields(storage.typical_ranges)
        self.wheelbase_mm = QLineEdit()
        self.frame_s = QDoubleSpinBox()
        self.frame_s.setSuffix(" s")
        self.frame_s.setValue(1.0)
        self.calibrate_button = QPushButton("Calibrate…")
        self.calibration_label = QLabel("Not calibrated.")
        self.calibration_label.setWordWrap(True)
        self.analyze_button = QPushButton("Analyze and save")
        self.live_button = QPushButton("Live view")
        self.setup_button = QPushButton("Camera setup")
        self.guided_button = QPushButton("Guided test")
        self.progress = QProgressBar()
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.claude_status = QLabel()
        self.claude_status.setWordWrap(True)
        self.tests = QListWidget()
        self.report_button = QPushButton("View report")
        self.report_button.setToolTip(
            f"Select one test for its report, or up to {MAX_TESTS} to compare side by side."
        )
        self.trends_button = QPushButton("View trends")
        self.reanalyze_button = QPushButton("Re-analyze")
        self.regenerate_button = QPushButton("Regenerate recommendations")
        self.explain_button = QPushButton("Explain differences")
        self.explain_button.setToolTip("Select two tests (⌘-click) to compare.")
        self.tests.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        self.correct_setup_button = QPushButton("Correct setup…")
        self.show_clip_button = QPushButton("Show clip in Finder")
        self.delete_clip_button = QPushButton("Delete clip")
        self.new_frame = QComboBox()
        self.new_frame.setToolTip(
            "Add the new frame on the Bikes tab with its stack, reach and HTA."
        )
        self.fit_frame_button = QPushButton("Fit onto frame")

        form = QFormLayout()
        form.addRow("Bike", self.bike)
        cameras = QHBoxLayout()
        for button in (self.guided_button, self.live_button, self.setup_button):
            cameras.addWidget(button)
        form.addRow(cameras)
        form.addRow(self.import_button, self.clip_label)
        self.setup_fields.add_rows(form)
        form.addRow(
            "Wheelbase (mm)", with_help(self.wheelbase_mm, "wheelbase_mm", storage.typical_ranges)
        )
        form.addRow("Calibration frame at", self.frame_s)
        form.addRow(self.calibrate_button, self.calibration_label)
        form.addRow(self.analyze_button, self.progress)
        form.addRow(self.status)
        form.addRow(self.claude_status)
        history = QVBoxLayout()
        history.addWidget(QLabel("Tests of this bike"))
        history.addWidget(self.tests)
        history.addWidget(self.report_button)
        history.addWidget(self.trends_button)
        history.addWidget(self.reanalyze_button)
        history.addWidget(self.regenerate_button)
        history.addWidget(self.explain_button)
        history.addWidget(self.correct_setup_button)
        history.addWidget(self.show_clip_button)
        history.addWidget(self.delete_clip_button)
        history.addWidget(self.new_frame)
        history.addWidget(self.fit_frame_button)
        layout = QHBoxLayout(self)
        layout.addLayout(form, stretch=1)
        layout.addLayout(history)

        self.bike.currentIndexChanged.connect(self._bike_changed)
        self.import_button.clicked.connect(self.import_clip)
        self.live_button.clicked.connect(self.show_live_view)
        self.guided_button.clicked.connect(self.start_guided_test)
        self.setup_button.clicked.connect(lambda: CameraSetupGuide(self).show())
        self.calibrate_button.clicked.connect(self.calibrate)
        self.analyze_button.clicked.connect(self.analyze_and_save)
        self.report_button.clicked.connect(self.view_report)
        self.trends_button.clicked.connect(self.view_trends)
        self.reanalyze_button.clicked.connect(self.reanalyze)
        self.regenerate_button.clicked.connect(self.regenerate)
        self.explain_button.clicked.connect(self.explain_differences)
        self.tests.itemSelectionChanged.connect(self._update_buttons)
        self.correct_setup_button.clicked.connect(self.correct_setup)
        self.show_clip_button.clicked.connect(self.show_clip)
        self.delete_clip_button.clicked.connect(self.delete_clip)
        self.fit_frame_button.clicked.connect(self.fit_new_frame)
        self.wheelbase_mm.textChanged.connect(self._wheelbase_changed)
        self.refresh_bikes()
        self._update_buttons()

    def refresh_bikes(self) -> None:
        """Re-read the bikes, keeping the chosen one if it still exists."""
        chosen = self.bike.currentData()
        self.bike.blockSignals(True)
        self.bike.clear()
        for bike_id, bike in self._storage.load_bikes().items():
            self.bike.addItem(bike.name, bike_id)
        self.bike.setCurrentIndex(max(0, self.bike.findData(chosen)))
        self.bike.blockSignals(False)
        if self.bike.currentData() != chosen:
            self._bike_changed()
        elif chosen is not None:
            self._update_prefill(chosen)
            self._list_frames()
            # Clips may have been pruned on another tab.
            item = self._selected_test()
            self._list_tests(None if item is None else item.data(Qt.ItemDataRole.UserRole))
        self._update_buttons()

    def import_clip(self) -> None:
        if (path := self._choose(self)) is None:
            return
        self._forget_clip()
        self._drop_calibration()
        self.clip_label.setText(f"Reading {path.name}…")
        self._run(lambda progress: read_clip(path), self._clip_read)

    def calibrate(self) -> None:
        assert self._clip is not None, "the button needs a clip"
        try:
            wheelbase_mm = parse_number(self.wheelbase_mm.text(), "wheelbase")
            if wheelbase_mm is None:
                raise FormError("type the wheelbase from the bike's geometry")
            if not self._wheelbase_confirmed(wheelbase_mm):
                self.status.setText("Not calibrated: check the wheelbase.")
                return
            frame_s, frame = frame_at(self._clip, self.frame_s.value())
            if (points := self._click(frame)) is None:
                self.status.setText("Calibration closed before saving; nothing changed.")
                return
            height, width = frame.shape[:2]
            self._calibration = Calibration(
                points, wheelbase_mm, frame_s, frame_size=(width, height)
            )
        except BikefitError as err:
            self._drop_calibration()
            self.status.setText(f"Not calibrated: {err}.")
            return
        self._show_calibration(f"at {frame_s:.2f} s")
        self.status.clear()
        self._update_buttons()

    def _wheelbase_confirmed(self, wheelbase_mm: float) -> bool:
        bike_id = self.bike.currentData()
        tests = {} if bike_id is None else self._storage.load_tests(bike_id)
        kept = {"wheelbase_mm": tests[max(tests)].calibration.wheelbase_mm} if tests else {}
        ranges = self._storage.typical_ranges()
        return confirm_typical(self, {"wheelbase_mm": wheelbase_mm}, self._confirm, ranges, kept)

    def _show_calibration(self, where: str) -> None:
        assert self._calibration is not None
        warning = self._calibration.level_warning
        measured = self._calibration.measurements
        self.calibration_label.setText(
            f"Calibrated {where}: {self._calibration.mm_per_px:.3f} mm/px. "
            f"Saddle height {round(measured.saddle_height_mm)} mm, setback "
            f"{round(measured.setback_mm)} mm, reach {round(measured.reach_mm)} mm, drop "
            f"{round(measured.drop_mm)} mm." + ("" if warning is None else f" {warning}")
        )

    def analyze_and_save(self) -> None:
        clip, calibration, bike_id = self._clip, self._calibration, self.bike.currentData()
        position = self._position
        assert clip is not None and calibration is not None and bike_id is not None
        try:
            setup = self.setup_fields.setup()
        except BikefitError as err:
            self.status.setText(f"Not analyzed: {err}.")
            return
        last = self._storage.last_setup(bike_id)
        ranges = self._storage.typical_ranges()
        if not confirm_typical(self, guided(setup), self._confirm, ranges, guided(last)):
            self.status.setText("Not analyzed: check the values outside their typical range.")
            return
        bike = self._storage.load_bikes()[bike_id]
        profile = self._storage.load_profile()
        previous = self._previous_test(bike_id, before=None)
        same_setup = self._same_setup(bike_id, None, setup, calibration)
        created_at = self._clock()

        def work(progress: Progress) -> tuple[AnalysisRecord, str]:
            record = analyze_for_test(
                clip,
                bike,
                setup,
                calibration,
                profile,
                previous,
                self._data_dir / "presets",
                self._track_with,
                self._clock,
                progress,
                same_setup=same_setup,
            )
            return record, store_clip(clip.path, self._data_dir / "clips")

        def save(result: object) -> None:
            record, clip_file = cast(tuple[AnalysisRecord, str], result)
            test = FitTest(
                bike_id, created_at, clip.path.name, clip_file, setup, calibration, position
            )
            try:
                test_id = self._storage.add_test(test, record)
            except StorageError as err:
                (self._data_dir / "clips" / clip_file).unlink()
                self.status.setText(f"Not saved: {err}.")
                return
            self._list_tests(select=test_id)
            self.status.setText(
                f"Saved: {record.usable_strokes} usable of {record.detected_strokes} strokes."
            )
            if self._clip is clip and clip.path.parent == self._data_dir / RECORDINGS:
                # The test keeps its own copy; analyzing again reads that one.
                self._clip = replace(clip, path=self._data_dir / "clips" / clip_file)
                clip.path.unlink()
            self._ask_claude(test_id)

        self.status.setText("Analyzing…")
        self._run(work, save)

    def reanalyze(self) -> None:
        """FR-38: a new analysis version from the stored clip, earlier ones kept."""
        item = self._selected_test()
        bike_id = self.bike.currentData()
        assert item is not None and bike_id is not None, "the button needs a test"
        test_id = item.data(Qt.ItemDataRole.UserRole)
        test = self._storage.load_tests(bike_id)[test_id]
        assert test.clip_file is not None, "the button needs a stored clip"
        path = self._data_dir / "clips" / test.clip_file
        bike = self._storage.load_bikes()[bike_id]
        profile = self._storage.load_profile()
        previous = self._previous_test(bike_id, before=test_id)
        same_setup = self._same_setup(bike_id, test_id, test.setup, test.calibration)

        def work(progress: Progress) -> AnalysisRecord:
            return analyze_for_test(
                read_clip(path),
                bike,
                test.setup,
                test.calibration,
                profile,
                previous,
                self._data_dir / "presets",
                self._track_with,
                self._clock,
                progress,
                clip_name=test.clip_name,
                same_setup=same_setup,
            )

        def save(result: object) -> None:
            record = cast(AnalysisRecord, result)
            try:
                self._storage.add_analysis(test_id, record)
            except StorageError as err:
                self.status.setText(f"Not saved: {err}.")
                return
            self.status.setText(
                f"Re-analyzed: {record.usable_strokes} usable of {record.detected_strokes}"
                " strokes. Earlier analyses are kept."
            )
            self._ask_claude(test_id)

        self.status.setText("Re-analyzing…")
        self._run(work, save)

    def regenerate(self) -> None:
        """FR-34: ask Claude again for the latest analysis of a test, without the clip."""
        item = self._selected_test()
        assert item is not None, "the button needs a test"
        self._ask_claude(item.data(Qt.ItemDataRole.UserRole))

    def _ask_claude(self, test_id: int) -> None:
        """Recommendations for a saved test's latest analysis. The test is saved first, so a
        slow or failed call never costs the measurements."""
        bike_id = self.bike.currentData()
        assert bike_id is not None, "a saved test needs its bike"
        test = self._storage.load_tests(bike_id)[test_id]
        record = self._storage.latest_analysis(test_id)
        bike = self._storage.load_bikes()[bike_id]
        profile = self._storage.load_profile()
        model = self._storage.model_id()
        same_setup = self._same_setup(bike_id, test_id, test.setup, test.calibration)

        def work(progress: Progress) -> Outcome[Recommendations]:
            # Runs on the worker thread: everything it reads was loaded above.
            return recommend_for(
                record,
                bike,
                test.setup,
                test.calibration,
                profile,
                self._data_dir / "presets",
                model,
                self._clock,
                self._make_client,
                same_setup,
            )

        def save(result: object) -> None:
            outcome = cast(Outcome[Recommendations], result)
            self._record(outcome)
            if outcome.value is None:
                return
            try:
                self._storage.set_recommendations(test_id, outcome.value)
            except StorageError as err:
                self.claude_status.setText(f"Recommendations not saved: {err}.")

        self.claude_status.setText("Asking Claude for recommendations…")
        self._run(work, save)

    def _record(self, outcome: Outcome[Recommendations]) -> None:
        if not self._record_calls(outcome):
            return
        if outcome.value is None:
            self.claude_status.setText(
                f"No recommendations: {outcome.problem}. Regenerate them once that's fixed."
            )
        else:
            self.claude_status.setText("Recommendations are in the report.")

    def _record_calls(self, outcome: Outcome[object]) -> bool:
        """Log what Claude was paid for (FR-35); False, with the reason shown, if it can't be."""
        try:
            for call in outcome.calls:
                self._storage.add_claude_call(call)
        except StorageError as err:
            self.claude_status.setText(f"Claude call not recorded: {err}.")
            return False
        return True

    def explain_differences(self) -> None:
        """FR-33: Claude explains what changed between the two selected tests."""
        bike_id = self.bike.currentData()
        selected = sorted(
            item.data(Qt.ItemDataRole.UserRole) for item in self.tests.selectedItems()
        )
        assert bike_id is not None and len(selected) == 2, "the button needs two tests"
        earlier, later = (self._summary(bike_id, test_id) for test_id in selected)
        bike = self._storage.load_bikes()[bike_id]
        model = self._storage.model_id()

        def work(progress: Progress) -> tuple[Preset, Outcome[Explanation]]:
            preset = load_preset(self._data_dir / "presets", bike.preset)
            outcome = explain_tests(earlier, later, preset, model, self._clock, self._make_client)
            return preset, outcome

        def show(result: object) -> None:
            preset, outcome = cast(tuple[Preset, Outcome[Explanation]], result)
            if not self._record_calls(outcome):
                return
            if outcome.value is None:
                self.claude_status.setText(f"No explanation: {outcome.problem}.")
                return
            page = render_explanation(bike.name, earlier, later, preset, outcome.value)
            self._open_page(f"explanation-{selected[0]}-{selected[1]}.html", page)
            self.claude_status.setText("Explanation opened.")

        self.claude_status.setText("Asking Claude to explain the differences…")
        self._run(work, show)

    def fit_new_frame(self) -> None:
        """FR-32: the selected test's position on the chosen frame, with Claude's trade-offs."""
        item = self._selected_test()
        bike_id, frame_id = self.bike.currentData(), self.new_frame.currentData()
        assert item is not None and frame_id is not None, "the button needs a test and a frame"
        test_id = item.data(Qt.ItemDataRole.UserRole)
        bikes = self._storage.load_bikes()
        current, new = bikes[bike_id], bikes[frame_id]
        test = self._storage.load_tests(bike_id)[test_id]
        try:
            now, bar, fit = fit_onto(current, test.setup, test.calibration.measurements, new)
        except BikeError as err:
            self.claude_status.setText(f"Can't fit onto {new.name}: {err}.")
            return
        model = self._storage.model_id()

        def work(progress: Progress) -> Outcome[TradeOffs]:
            return explain_fit(
                current.geometry, now, new.geometry, fit, model, self._clock, self._make_client
            )

        def show(result: object) -> None:
            outcome = cast(Outcome[TradeOffs], result)
            if not self._record_calls(outcome):
                return
            page = render_frame_fit(current.name, new.name, now, bar, fit, outcome)
            self._open_page(f"frame-fit-{test_id}-bike-{frame_id}.html", page)
            self.claude_status.setText(
                "Fit opened."
                if outcome.value is not None
                else f"Fit opened without Claude's trade-offs: {outcome.problem}."
            )

        self.claude_status.setText("Asking Claude about the trade-offs…")
        self._run(work, show)

    def start_guided_test(self) -> None:
        """FR-13: calibrate on a live still, ERG prompt, warm-up, then a timed capture."""
        bike_id = self.bike.currentData()
        assert bike_id is not None, "the button needs a bike"
        profile = self._storage.load_profile()
        try:
            if profile is None:
                raise FormError("save your profile and its standard test power first")
            wheelbase_mm = parse_number(self.wheelbase_mm.text(), "wheelbase")
            if wheelbase_mm is None:
                raise FormError("type the wheelbase from the bike's geometry")
        except BikefitError as err:
            self.status.setText(f"Can't start the guided test: {err}.")
            return
        if not self._wheelbase_confirmed(wheelbase_mm):
            self.status.setText("Can't start the guided test: check the wheelbase.")
            return
        if not self._storage.load_tests(bike_id):
            self._setup_guide(self)  # AC-47: before a bike's first test
        self.setup_fields.test_power_w.setValue(profile.test_power_w)  # FR-13.a
        recordings = self._data_dir / RECORDINGS
        recordings.mkdir(parents=True, exist_ok=True)
        view = GuidedTest(
            self._storage.load_bikes()[bike_id].side,
            wheelbase_mm,
            profile.test_power_w,
            self._storage.durations(),
            recordings / f"guided-{self._clock():%Y%m%d-%H%M%S}.mov",
            self._click,
            self._make_camera,
            self._track_with,
            self._line_up(bike_id),
            self._position_before(bike_id),
        )
        view.captured.connect(self._guided_captured)
        self._open_live(view)

    def _guided_captured(self, result: object) -> None:
        assert isinstance(result, GuidedCapture)
        self._forget_clip()
        self._drop_calibration()
        self.status.setText("Reading the recording…")

        def read(clip: object) -> None:
            self._clip_read(clip)
            self._calibration, self._position = result.calibration, result.position
            self._show_calibration("on a still taken before the capture")
            self.analyze_and_save()

        self._run(lambda progress: read_clip(result.recorded.path), read)

    def show_live_view(self) -> None:
        """FR-12: the iPhone feed with the bike's filmed side tracked."""
        bike_id = self.bike.currentData()
        assert bike_id is not None, "the button needs a bike"
        side = self._storage.load_bikes()[bike_id].side
        self._open_live(LiveView(side, self._make_camera, self._track_with, self._line_up(bike_id)))

    def _position_before(self, bike_id: int) -> RiderPosition | None:
        """FR-13 amendment: from the bike's latest test that recorded one."""
        tests = self._storage.load_tests(bike_id).values()
        return next((t.position for t in reversed(tests) if t.position is not None), None)

    def _line_up(self, bike_id: int) -> LineUp | None:
        """FR-12 amendment: the bike's latest test, to put the camera back where it was."""
        for test in reversed(self._storage.load_tests(bike_id).values()):
            # Older calibrations don't say, and guided tests, which they mostly are, are 4:3.
            width, height = test.calibration.frame_size or (WIDTH, HEIGHT)
            if width * HEIGHT == height * WIDTH:
                return LineUp(test.calibration, test.created_at, test.setup.camera_distance_mm)
        return None

    def _open_live(self, view: LiveView) -> None:
        self._live = view
        view.finished.connect(self._live_finished)
        view.show()
        view.start()
        self._update_buttons()

    def _live_finished(self) -> None:
        # Deleted here, on the UI thread: the view's worker threads may hold the last reference.
        assert self._live is not None
        self._live.deleteLater()
        self._live = None
        self._update_buttons()

    def _summary(self, bike_id: int, test_id: int) -> FitTestSummary:
        test = self._storage.load_tests(bike_id)[test_id]
        metrics = self._storage.latest_analysis(test_id).metrics
        return FitTestSummary(test.created_at, test.setup, test.calibration.measurements, metrics)

    def _previous_test(self, bike_id: int, before: int | None) -> FitTestSummary | None:
        """The bike's test made before test `before`, or its latest test for a new one."""
        tests = self._storage.load_tests(bike_id)
        if not (earlier := [i for i in tests if before is None or i < before]):
            return None
        return self._summary(bike_id, max(earlier))

    def _same_setup(
        self, bike_id: int, before: int | None, setup: Setup, calibration: Calibration
    ) -> tuple[FitTestSummary, ...]:
        """The latest tests before test `before` (or all, for a new one) at this setup."""
        earlier = sorted(
            (i for i in self._storage.load_tests(bike_id) if before is None or i < before),
            reverse=True,
        )
        # Lazy, so only the run's reports and one more are read from the database.
        summaries = (self._summary(bike_id, test_id) for test_id in earlier)
        return same_setup_run(summaries, setup, calibration.measurements)

    def view_report(self) -> None:
        """One test's report, or 2 to 3 tests side by side (FR-26 amendment)."""
        selected = sorted(
            item.data(Qt.ItemDataRole.UserRole) for item in self.tests.selectedItems()
        )
        assert 1 <= len(selected) <= MAX_TESTS, "the button needs 1 to 3 tests"
        if len(selected) == 1:
            record = self._storage.latest_analysis(selected[0])
            self._open_page(
                f"test-{selected[0]}.html",
                complete_report(record.report_html, record.recommendations),
            )
            return
        bike_id = self.bike.currentData()
        columns = [
            Column(
                self._summary(bike_id, test_id),
                key_frames(self._storage.latest_analysis(test_id).report_html),
            )
            for test_id in selected
        ]
        preset_name = self._storage.load_bikes()[bike_id].preset
        self.status.clear()
        try:
            preset: Preset | None = load_preset(self._data_dir / "presets", preset_name)
        except PresetError as err:
            preset = None
            self.status.setText(f"Side by side opened without target ranges: {err}.")
        self._open_page(
            f"side-by-side-{'-'.join(map(str, selected))}.html",
            render_side_by_side(self.bike.currentText(), columns, preset),
        )

    def correct_setup(self) -> None:
        """FR-5 amendment: fix a saved test's manual fields; its report stays as made."""
        item = self._selected_test()
        bike_id = self.bike.currentData()
        assert item is not None and bike_id is not None, "the button needs a test"
        test_id = item.data(Qt.ItemDataRole.UserRole)
        before = self._storage.load_tests(bike_id)[test_id].setup

        def save(setup: Setup) -> str | None:
            ranges = self._storage.typical_ranges()
            if not confirm_typical(dialog, guided(setup), self._confirm, ranges, guided(before)):
                return "Not saved: check the values outside their typical range."
            try:
                self._storage.correct_setup(test_id, setup)
            except StorageError as err:
                return f"Not saved: {err}."
            self._setup_corrected(bike_id, test_id, before, setup)
            return None

        dialog = SetupCorrection(self, item.text(), before, self._storage.typical_ranges, save)
        dialog.show()

    def _setup_corrected(self, bike_id: int, test_id: int, before: Setup, after: Setup) -> None:
        # The new-test form shows the latest test's setup (FR-6); keep anything typed over it.
        tests = self._storage.load_tests(bike_id)
        fields = self.setup_fields
        if test_id == max(tests):
            if fields.test_power_w.value() == before.test_power_w:
                fields.test_power_w.setValue(after.test_power_w)
                self._prefilled_power = after.test_power_w
            if fields.shows(before):
                fields.show(after)
        self._list_tests(select=test_id)
        self.status.setText(
            "Setup corrected. The report shows the old setup until the test is re-analyzed."
            if tests[test_id].clip_file is not None
            else "Setup corrected. The report keeps the old setup, since the clip is deleted."
        )

    def show_clip(self) -> None:
        item = self._selected_test()
        bike_id = self.bike.currentData()
        assert item is not None and bike_id is not None, "the button needs a test"
        test = self._storage.load_tests(bike_id)[item.data(Qt.ItemDataRole.UserRole)]
        assert test.clip_file is not None, "the button needs a stored clip"
        self.status.clear()
        try:
            self._reveal(self._data_dir / "clips" / test.clip_file)
        except subprocess.CalledProcessError as err:
            self.status.setText(f"Couldn't show the clip in Finder: {err.stderr.strip()}")

    def delete_clip(self) -> None:
        item = self._selected_test()
        assert item is not None, "the button needs a test"
        test_id = item.data(Qt.ItemDataRole.UserRole)
        question = f"Delete the clip of {item.text()}? The test and its report are kept."
        if not self._confirm(self, question):
            return
        try:
            delete_clip(self._storage, self._data_dir / "clips", test_id)
        except StorageError as err:
            self.status.setText(f"Couldn't delete the clip: {err}")
        else:
            self.status.setText("Clip deleted; the test and its report are kept.")
        self._list_tests(select=test_id)

    def view_trends(self) -> None:
        bike_id = self.bike.currentData()
        assert bike_id is not None, "the button needs a bike with tests"
        history = [
            (test.created_at, self._storage.latest_analysis(test_id).metrics)
            for test_id, test in self._storage.load_tests(bike_id).items()
        ]
        preset_name = self._storage.load_bikes()[bike_id].preset
        self.status.clear()
        try:
            preset: Preset | None = load_preset(self._data_dir / "presets", preset_name)
        except PresetError as err:
            preset = None
            self.status.setText(f"Trends opened without target ranges: {err}.")
        self._open_page(
            f"trends-bike-{bike_id}.html",
            render_trends(self.bike.currentText(), history, preset),
        )

    def _open_page(self, name: str, html: str) -> None:
        reports = self._data_dir / "reports"
        reports.mkdir(parents=True, exist_ok=True)
        path = reports / name
        path.write_text(html, encoding="utf-8")
        self._open_url(QUrl.fromLocalFile(str(path)))

    def _bike_changed(self) -> None:
        bike_id = self.bike.currentData()
        # The calibration's scale came from the previous bike's wheelbase.
        self._drop_calibration()
        self.setup_fields.show(
            None if bike_id is None else self._storage.last_setup(bike_id)
        )  # FR-6
        self._prefilled_wheelbase, self._prefilled_power = self._prefill_for(bike_id)
        self.wheelbase_mm.setText(self._prefilled_wheelbase)
        self.setup_fields.test_power_w.setValue(self._prefilled_power)
        self._list_frames()
        self._list_tests()

    def _list_frames(self) -> None:
        """The other bikes, as frames to fit the selected test onto (FR-32)."""
        chosen = self.new_frame.currentData()
        self.new_frame.clear()
        for bike_id, bike in self._storage.load_bikes().items():
            if bike_id != self.bike.currentData():
                self.new_frame.addItem(bike.name, bike_id)
        self.new_frame.setCurrentIndex(max(0, self.new_frame.findData(chosen)))

    def _prefill_for(self, bike_id: int | None) -> tuple[str, int]:
        """The wheelbase text and test power a new test of this bike starts from."""
        if bike_id is None:
            return "", 0
        wheelbase = self._storage.load_bikes()[bike_id].geometry.wheelbase_mm
        if (last := self._storage.last_setup(bike_id)) is not None:
            power = last.test_power_w
        else:
            profile = self._storage.load_profile()
            power = 0 if profile is None else profile.test_power_w
        return ("" if wheelbase is None else f"{wheelbase:g}"), power

    def _update_prefill(self, bike_id: int) -> None:
        """Take up geometry or profile edits made on another tab, unless the rider typed over
        the values this page filled in."""
        wheelbase, power = self._prefill_for(bike_id)
        if self.wheelbase_mm.text() == self._prefilled_wheelbase:
            self.wheelbase_mm.setText(wheelbase)
        if self.setup_fields.test_power_w.value() == self._prefilled_power:
            self.setup_fields.test_power_w.setValue(power)
        self._prefilled_wheelbase, self._prefilled_power = wheelbase, power

    def _wheelbase_changed(self, text: str) -> None:
        if self._calibration is None:
            return
        try:
            unchanged = parse_number(text, "wheelbase") == self._calibration.wheelbase_mm
        except BikefitError:
            unchanged = False
        if not unchanged:  # the calibration's scale came from the old wheelbase (FR-8)
            self._drop_calibration()

    def _forget_clip(self) -> None:
        """Drop the page's clip; a guided recording no test kept goes with it."""
        if self._clip is not None and self._clip.path.parent == self._data_dir / RECORDINGS:
            self._clip.path.unlink(missing_ok=True)
        self._clip = None

    def _drop_calibration(self) -> None:
        self._calibration = None
        self._position = None
        self.calibration_label.setText("Not calibrated.")
        self._update_buttons()

    def _clip_read(self, result: object) -> None:
        assert isinstance(result, Clip)
        self._clip = result
        self.clip_label.setText(
            f"{result.path.name}: {result.fps:g} fps, {result.duration_s:.1f} s,"
            f" {result.width} x {result.height}"
        )
        # Two decimals shown; round inwards so both ends are frames frame_at can find.
        first, last = result.timestamps_s[0], result.timestamps_s[-1]
        self.frame_s.setRange(math.ceil(first * 100) / 100, math.floor(last * 100) / 100)
        self.frame_s.setValue(1.0)
        self.status.clear()

    def _list_tests(self, select: int | None = None) -> None:
        self.tests.clear()
        bike_id = self.bike.currentData()
        tests = {} if bike_id is None else self._storage.load_tests(bike_id)
        for test_id, test in tests.items():
            clip = test.clip_name if test.clip_file is not None else f"{test.clip_name} (deleted)"
            item = QListWidgetItem(
                f"{test.created_at:%Y-%m-%d %H:%M} · {clip} · {test.setup.test_power_w} W"
            )
            item.setData(Qt.ItemDataRole.UserRole, test_id)
            item.setData(_HAS_CLIP_ROLE, test.clip_file is not None)
            self.tests.addItem(item)
            if test_id == select:
                self.tests.setCurrentItem(item)
        self._update_buttons()

    def _run(self, work: Callable[[Progress], object], done: Callable[[object], None]) -> None:
        job = Job()
        job.progressed.connect(self._progressed)
        job.succeeded.connect(lambda result: self._finish(done, result))
        job.failed.connect(self._failed)
        self._job = job  # keep it alive until it reports back
        self.progress.setRange(0, 0)  # busy until the first progress report
        self._update_buttons()
        job.start(work)

    def _progressed(self, done: int, total: int) -> None:
        self.progress.setRange(0, total)
        self.progress.setValue(done)

    def _finish(self, done: Callable[[object], None], result: object) -> None:
        self._job = None
        self.progress.setRange(0, 1)
        self.progress.setValue(1)
        done(result)
        self._update_buttons()

    def _failed(self, message: str) -> None:
        self._job = None
        self.progress.setRange(0, 1)
        self.progress.reset()
        if self._clip is None:
            self.clip_label.setText("No clip imported.")
        self.status.setText(f"Failed: {message}.")
        self._update_buttons()

    def _selected_test(self) -> QListWidgetItem | None:
        """The one selected test that single-test actions apply to; None unless exactly one
        is selected, since with several the last-clicked row isn't visibly the target."""
        selected = self.tests.selectedItems()
        return selected[0] if len(selected) == 1 else None

    def _update_buttons(self) -> None:
        # A guided test saves to the bike it started on, with this page's clip and calibration.
        idle = self._job is None and not isinstance(self._live, GuidedTest)
        has_bike = self.bike.currentData() is not None
        self.bike.setEnabled(idle)
        self.import_button.setEnabled(idle)
        self.live_button.setEnabled(has_bike and self._live is None)  # one camera user at a time
        self.guided_button.setEnabled(idle and has_bike and self._live is None)
        # A guided clip has the rider on the bike throughout; its calibration came from a still.
        from_still = self._calibration is not None and self._calibration.frame_s < 0
        self.calibrate_button.setEnabled(idle and self._clip is not None and not from_still)
        self.frame_s.setEnabled(self._clip is not None and not from_still)
        self.analyze_button.setEnabled(
            idle and has_bike and self._clip is not None and self._calibration is not None
        )
        self.report_button.setEnabled(1 <= len(self.tests.selectedItems()) <= MAX_TESTS)
        self.trends_button.setEnabled(self.tests.count() > 0)
        item = self._selected_test()
        has_clip = item is not None and bool(item.data(_HAS_CLIP_ROLE))
        self.reanalyze_button.setEnabled(idle and has_clip)  # AC-35: not without the clip
        self.correct_setup_button.setEnabled(idle and item is not None)
        self.show_clip_button.setEnabled(has_clip)
        self.delete_clip_button.setEnabled(idle and has_clip)
        self.regenerate_button.setEnabled(idle and item is not None)
        self.explain_button.setEnabled(idle and len(self.tests.selectedItems()) == 2)
        self.fit_frame_button.setEnabled(idle and item is not None and self.new_frame.count() > 0)
