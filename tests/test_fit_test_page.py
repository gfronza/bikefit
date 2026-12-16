import dataclasses
import json
import re
import shutil
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import nullcontext
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, override

import httpx2
import pytest
from cv2.typing import MatLike
from PySide6.QtCore import Qt, QUrl
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QTabWidget, QToolButton
from test_analysis import FIXTURES, INFO, CirclingAnkleTracker
from test_claude import unreachable
from test_clips import stored
from test_live import FakeCamera, wait_for
from test_recommendations import GOOD, GOOD_ITEMS, MODEL, FakeClaude, record, streamed
from test_storage import ANALYSIS, CALIBRATION, a_test

from bikefit import guided_view as guided_view_module
from bikefit.app import MainWindow
from bikefit.bike import Bike, Geometry
from bikefit.calibration import BarPoint, Calibration, Pixel, Point
from bikefit.camera import FrameHandler
from bikefit.claude import ClaudeCall, save_api_key
from bikefit.clips import clip_usage_bytes, delete_clip
from bikefit.errors import StorageError
from bikefit.fit_test import FitTest
from bikefit.fit_test_page import FitTestPage, reveal_in_finder
from bikefit.guide_widgets import CameraSetupGuide, GuideDialog
from bikefit.guided import Durations
from bikefit.guided_view import GuidedCapture, GuidedTest
from bikefit.guides import GUIDES
from bikefit.live_view import LiveView
from bikefit.metrics import Metric, Summary
from bikefit.position import RiderPosition, position_of
from bikefit.presets import install_presets
from bikefit.profile import Discipline, Profile
from bikefit.recommendations import Recommendations
from bikefit.report import complete_report, figure
from bikefit.setup_fields import MEASUREMENTS, SetupCorrection
from bikefit.setup_snapshot import Setup
from bikefit.storage import Storage
from bikefit.tracking import Joint, Landmark, Pose, Side, Tracker, TrackerInfo
from bikefit.video import read_clip

pytestmark = pytest.mark.usefixtures("qapp")

NOW = datetime(2026, 12, 14, 9, 30, tzinfo=UTC)
TERRAVOX = Bike("Terravox Evo", Side.LEFT, "gravel", Geometry(wheelbase_mm=1067))
# Axles 80 px apart and level.
CLICKS = {point: (100.0 + 80 * i, 300.0) for i, point in enumerate(Point)}


class Fakes:
    """Stands in for the file dialog, calibration window, tracker, clock and browser."""

    def __init__(self, clip: Path | None) -> None:
        self.clip = clip
        self.clicks: dict[Point, Pixel] | None = CLICKS
        self.clicked_frames: list[MatLike] = []
        self.opened: list[QUrl] = []
        self.revealed: list[Path] = []
        self.tracker: Tracker = CirclingAnkleTracker()
        self.now = NOW
        self.answer = True
        self.asked: list[str] = []
        self.claude = FakeClaude()

    def choose(self, parent: object) -> Path | None:
        return self.clip

    def click(self, frame: MatLike) -> dict[Point, Pixel] | None:
        self.clicked_frames.append(frame)
        return self.clicks

    def confirm(self, parent: object, question: str) -> bool:
        self.asked.append(question)
        return self.answer

    def track_with(self, side: Side) -> nullcontext[Tracker]:
        return nullcontext(self.tracker)


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    directory = tmp_path / "BikeFit"
    install_presets(directory / "presets")
    return directory


@pytest.fixture
def storage(data_dir: Path) -> Iterator[Storage]:
    with Storage(data_dir / "bikefit.db") as opened:
        yield opened


@pytest.fixture
def fakes(tmp_path: Path) -> Fakes:
    clip = tmp_path / "IMG_0001.MOV"
    shutil.copy(FIXTURES / "hevc_240fps_dropped.mov", clip)
    return Fakes(clip)


def page_for(
    storage: Storage,
    data_dir: Path,
    fakes: Fakes,
    reveal: Callable[[Path], None] | None = None,
) -> FitTestPage:
    return FitTestPage(
        storage,
        data_dir,
        choose=fakes.choose,
        click=fakes.click,
        track_with=fakes.track_with,
        clock=lambda: fakes.now,
        open_url=fakes.opened.append,
        reveal=reveal or fakes.revealed.append,
        confirm=fakes.confirm,
        make_client=lambda key: fakes.claude.client(key),
    )


def wait_idle(page: FitTestPage) -> None:
    """Let the event loop run until background work has reported back."""
    deadline = time.monotonic() + 20
    while not page.import_button.isEnabled():
        assert time.monotonic() < deadline, "background work never ended"
        time.sleep(0.005)  # releases the GIL to the worker; QTest.qWait doesn't
        QApplication.processEvents()


def imported_and_calibrated(page: FitTestPage) -> None:
    page.import_button.click()
    wait_idle(page)
    page.calibrate_button.click()


def test_a_test_is_analyzed_saved_and_its_report_viewable(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:  # FR-5, FR-37
    bike_id = storage.add_bike(TERRAVOX)
    page = page_for(storage, data_dir, fakes)
    assert page.wheelbase_mm.text() == "1067"
    page.setup_fields.test_power_w.setValue(180)
    page.setup_fields.measurements["stem_length_mm"].setText("100")
    page.setup_fields.measurements["stem_angle_deg"].setText("-6")
    page.setup_fields.saddle_model.setText("Fizik Argo")
    page.setup_fields.notes.setPlainText("First test.")

    imported_and_calibrated(page)
    shown: list[int] = []
    page.progress.valueChanged.connect(lambda value: shown.append(value) if value > 1 else None)
    assert page.clip_label.text() == "IMG_0001.MOV: 240 fps, 2.0 s, 160 x 90"
    assert page.calibration_label.text() == (
        "Calibrated at 1.00 s: 13.338 mm/px. Saddle height 1067 mm, setback -2134 mm,"
        " reach 1067 mm, drop 0 mm."
    )
    page.analyze_button.click()
    wait_idle(page)

    assert page.status.text() == "Saved: 3 usable of 3 strokes."
    ((test_id, test),) = storage.load_tests(bike_id).items()
    assert test.created_at == NOW
    assert test.clip_name == "IMG_0001.MOV"
    assert test.setup == Setup(
        test_power_w=180,
        stem_length_mm=100,
        stem_angle_deg=-6,
        saddle_model="Fizik Argo",
        notes="First test.",
    )
    assert test.calibration.points == CLICKS
    assert test.calibration.wheelbase_mm == 1067
    assert test.clip_file is not None
    stored = data_dir / "clips" / test.clip_file
    assert stored.read_bytes() == (FIXTURES / "hevc_240fps_dropped.mov").read_bytes()
    analysis = storage.latest_analysis(test_id)
    assert (analysis.tracker, analysis.usable_strokes) == (INFO, 3)
    frames = read_clip(FIXTURES / "hevc_240fps_dropped.mov").frame_count
    assert shown[-1] == frames  # every frame reported before the save
    assert len(shown) > 100
    assert page.tests.count() == 1
    assert page.tests.currentItem().text() == "2026-12-14 09:30 · IMG_0001.MOV · 180 W"

    page.report_button.click()

    (url,) = fakes.opened
    report = Path(url.toLocalFile())
    assert report == data_dir / "reports" / f"test-{test_id}.html"
    assert report.read_text(encoding="utf-8") == complete_report(analysis.report_html, None)
    assert "<dt>Targets</dt><dd>gravel: " in analysis.report_html


def test_a_new_test_starts_from_the_bikes_last_setup(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:  # AC-6
    terravox = storage.add_bike(TERRAVOX)
    road = storage.add_bike(Bike("Road", Side.RIGHT, "road-endurance", Geometry()))
    page = page_for(storage, data_dir, fakes)
    page.setup_fields.test_power_w.setValue(185)
    page.setup_fields.measurements["stem_length_mm"].setText("100")
    page.setup_fields.measurements["stem_angle_deg"].setText("-6")
    page.setup_fields.measurements["spacer_stack_mm"].setText("15")
    page.setup_fields.measurements["crank_length_mm"].setText("172,5")
    page.setup_fields.saddle_model.setText("Fizik Argo")
    page.setup_fields.notes.setPlainText("Saddle up 2 mm.")
    imported_and_calibrated(page)
    page.analyze_button.click()
    wait_idle(page)

    page.bike.setCurrentIndex(page.bike.findData(road))
    assert page.setup_fields.measurements["stem_length_mm"].text() == ""
    assert (page.setup_fields.saddle_model.text(), page.setup_fields.notes.toPlainText()) == (
        "",
        "",
    )
    assert page.tests.count() == 0
    page.bike.setCurrentIndex(page.bike.findData(terravox))

    assert {name: box.text() for name, box in page.setup_fields.measurements.items()} == {
        "stem_length_mm": "100",
        "stem_angle_deg": "-6",
        "spacer_stack_mm": "15",
        "crank_length_mm": "172.5",
        "camera_distance_mm": "",
    }
    assert page.setup_fields.saddle_model.text() == "Fizik Argo"
    assert page.setup_fields.notes.toPlainText() == "Saddle up 2 mm."
    assert page.setup_fields.test_power_w.value() == 185


def test_a_first_test_takes_its_power_from_the_profile(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:
    storage.save_profile(Profile(1700, 800, 90, 180, Discipline.GRAVEL, "", ""))
    storage.add_bike(TERRAVOX)

    page = page_for(storage, data_dir, fakes)

    assert page.setup_fields.test_power_w.value() == 180


def test_an_incomplete_setup_is_refused_before_analyzing(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:
    bike_id = storage.add_bike(TERRAVOX)
    page = page_for(storage, data_dir, fakes)
    imported_and_calibrated(page)

    page.analyze_button.click()

    assert page.status.text() == "Not analyzed: test power is required."
    page.setup_fields.test_power_w.setValue(180)
    page.setup_fields.measurements["spacer_stack_mm"].setText("15 mm")
    page.analyze_button.click()
    assert page.status.text() == "Not analyzed: spacer stack must be a number, not '15 mm'."
    assert page.import_button.isEnabled()
    assert storage.load_tests(bike_id) == {}


def test_a_setup_value_outside_its_range_is_kept_only_when_confirmed(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:  # AC-48
    bike_id = storage.add_bike(TERRAVOX)
    page = page_for(storage, data_dir, fakes)
    page.setup_fields.test_power_w.setValue(180)
    page.setup_fields.measurements["stem_length_mm"].setText("100")
    imported_and_calibrated(page)
    assert fakes.asked == []  # 100 mm and 1067 mm are typical

    page.setup_fields.measurements["stem_length_mm"].setText("300")
    fakes.answer = False
    page.analyze_button.click()

    assert fakes.asked == [
        "Stem length 300 mm is outside the typical 60 to 150 mm.\n\nKeep these values?"
    ]
    assert page.status.text() == "Not analyzed: check the values outside their typical range."
    assert storage.load_tests(bike_id) == {}
    fakes.answer = True
    page.analyze_button.click()
    wait_idle(page)
    ((_, test),) = storage.load_tests(bike_id).items()
    assert test.setup.stem_length_mm == 300
    assert (
        page.setup_fields.measurements["stem_length_mm"].text() == "300"
    )  # the next test starts from it
    imported_and_calibrated(page)
    page.analyze_button.click()  # and doesn't ask about it again
    wait_idle(page)
    assert len(fakes.asked) == 2
    assert len(storage.load_tests(bike_id)) == 2


def test_a_range_changed_in_settings_decides_the_warning_and_the_guide(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:  # AC-48 amendment
    bike_id = storage.add_bike(TERRAVOX)
    page = page_for(storage, data_dir, fakes)
    storage.set_typical_ranges({"stem_length_mm": (60, 320)})  # saved in Settings meanwhile
    help_button = page.findChild(QToolButton, "help:stem_length_mm")
    assert help_button is not None
    help_button.click()
    (guide,) = [w for w in QApplication.topLevelWidgets() if isinstance(w, GuideDialog)]
    assert guide.facts.text() == "Unit: mm. Typical range: 60 to 320 mm."
    guide.close()
    page.setup_fields.test_power_w.setValue(180)
    page.setup_fields.measurements["stem_length_mm"].setText("300")
    imported_and_calibrated(page)
    storage.set_typical_ranges({})  # restored in Settings

    fakes.answer = False
    page.analyze_button.click()

    assert fakes.asked == [
        "Stem length 300 mm is outside the typical 60 to 150 mm.\n\nKeep these values?"
    ]
    storage.set_typical_ranges({"stem_length_mm": (60, 320)})
    page.analyze_button.click()
    wait_idle(page)
    assert len(fakes.asked) == 1
    ((_, test),) = storage.load_tests(bike_id).items()
    assert test.setup.stem_length_mm == 300


def test_the_test_power_is_checked_against_its_range(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:
    storage.add_bike(TERRAVOX)
    page = page_for(storage, data_dir, fakes)
    page.setup_fields.test_power_w.setValue(1800)  # 180 W with an extra zero
    imported_and_calibrated(page)
    fakes.answer = False

    page.analyze_button.click()

    assert fakes.asked == ["Power 1800 W is outside the typical 50 to 500 W.\n\nKeep these values?"]


def test_a_wheelbase_outside_its_range_is_confirmed_before_clicking(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:
    storage.add_bike(TERRAVOX)
    page = page_for(storage, data_dir, fakes)
    page.import_button.click()
    wait_idle(page)
    page.wheelbase_mm.setText("106.7")  # cm typed as mm
    fakes.answer = False

    page.calibrate_button.click()

    assert fakes.asked == [
        "Wheelbase 106.7 mm is outside the typical 950 to 1250 mm.\n\nKeep these values?"
    ]
    assert page.status.text() == "Not calibrated: check the wheelbase."
    assert fakes.clicked_frames == []


def test_the_wheelbase_and_test_guides_use_ranges_changed_in_settings(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:  # FR-45
    storage.add_bike(TERRAVOX)
    page = page_for(storage, data_dir, fakes)
    storage.set_typical_ranges({"wheelbase_mm": (100, 1300), "test_power_w": (40, 900)})
    expected = {
        "wheelbase_mm": "Unit: mm. Typical range: 100 to 1300 mm.",
        "test_power_w": "Unit: W. Typical range: 40 to 900 W.",
    }
    for name, facts in expected.items():
        help_button = page.findChild(QToolButton, f"help:{name}")
        assert help_button is not None
        help_button.click()
        (guide,) = [w for w in QApplication.topLevelWidgets() if isinstance(w, GuideDialog)]
        assert guide.facts.text() == facts
        guide.close()
        QApplication.sendPostedEvents()
    page.import_button.click()
    wait_idle(page)
    page.wheelbase_mm.setText("106.7")

    page.calibrate_button.click()

    assert fakes.asked == []
    assert len(fakes.clicked_frames) == 1


def test_the_setup_fields_open_their_guides(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:  # FR-42
    page = page_for(storage, data_dir, fakes)
    buttons = {
        b.objectName().removeprefix("help:"): b
        for b in page.findChildren(QToolButton)
        if b.objectName().startswith("help:")
    }
    assert set(buttons) == {"test_power_w", "wheelbase_mm", *MEASUREMENTS}

    buttons["spacer_stack_mm"].click()

    (dialog,) = [w for w in QApplication.topLevelWidgets() if isinstance(w, GuideDialog)]
    assert dialog.instructions.text() == GUIDES["spacer_stack_mm"].instructions
    dialog.close()


def test_the_camera_setup_guide_opens_from_the_test_tab(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:  # AC-47
    page = page_for(storage, data_dir, fakes)

    page.setup_button.click()

    (guide,) = [w for w in QApplication.topLevelWidgets() if isinstance(w, CameraSetupGuide)]
    assert len(guide.steps) == 5
    guide.close()


def test_analysis_waits_for_a_clip_and_a_calibration(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:
    storage.add_bike(TERRAVOX)
    page = page_for(storage, data_dir, fakes)
    assert not page.calibrate_button.isEnabled()
    assert not page.analyze_button.isEnabled()

    page.import_button.click()
    wait_idle(page)
    assert page.calibrate_button.isEnabled()
    assert not page.analyze_button.isEnabled()

    fakes.clicks = None
    page.calibrate_button.click()
    assert page.status.text() == "Calibration closed before saving; nothing changed."
    assert not page.analyze_button.isEnabled()


def test_calibration_needs_a_wheelbase(storage: Storage, data_dir: Path, fakes: Fakes) -> None:
    storage.add_bike(Bike("No geometry", Side.LEFT, "gravel", Geometry()))
    page = page_for(storage, data_dir, fakes)
    page.import_button.click()
    wait_idle(page)

    page.calibrate_button.click()

    assert page.status.text() == "Not calibrated: type the wheelbase from the bike's geometry."
    assert fakes.clicked_frames == []
    page.wheelbase_mm.setText("1.067")
    page.calibrate_button.click()
    assert page.status.text().startswith("Not calibrated: wheelbase: write 1067 without")


def test_changing_bike_drops_the_calibration(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:
    storage.add_bike(TERRAVOX)
    road = storage.add_bike(Bike("Road", Side.RIGHT, "road-endurance", Geometry(wheelbase_mm=990)))
    page = page_for(storage, data_dir, fakes)
    imported_and_calibrated(page)
    assert page.analyze_button.isEnabled()

    page.bike.setCurrentIndex(page.bike.findData(road))

    assert page.wheelbase_mm.text() == "990"
    assert page.calibration_label.text() == "Not calibrated."
    assert not page.analyze_button.isEnabled()


def test_a_clip_that_cant_be_read_says_why(
    storage: Storage, data_dir: Path, fakes: Fakes, tmp_path: Path
) -> None:
    storage.add_bike(TERRAVOX)
    fakes.clip = tmp_path / "notes.mov"
    fakes.clip.write_text("not a video")
    page = page_for(storage, data_dir, fakes)

    page.import_button.click()
    wait_idle(page)

    assert page.status.text().startswith("Failed: ")
    assert "not a readable video" in page.status.text()
    assert page.clip_label.text() == "No clip imported."
    assert not page.calibrate_button.isEnabled()


def test_a_failed_analysis_saves_nothing(storage: Storage, data_dir: Path, fakes: Fakes) -> None:
    bike_id = storage.add_bike(Bike("Track", Side.LEFT, "track", Geometry(wheelbase_mm=990)))
    page = page_for(storage, data_dir, fakes)
    page.setup_fields.test_power_w.setValue(180)
    imported_and_calibrated(page)

    page.analyze_button.click()
    wait_idle(page)

    assert page.status.text().startswith("Failed: no preset named 'track'")
    assert storage.load_tests(bike_id) == {}
    assert not (data_dir / "clips").exists()
    assert page.analyze_button.isEnabled()


def test_a_test_that_cant_be_saved_leaves_no_stored_clip(
    storage: Storage, data_dir: Path, fakes: Fakes, monkeypatch: pytest.MonkeyPatch
) -> None:
    storage.add_bike(TERRAVOX)
    page = page_for(storage, data_dir, fakes)
    page.setup_fields.test_power_w.setValue(180)
    imported_and_calibrated(page)

    def disk_full(*args: object) -> int:
        raise StorageError("can't save the test: database or disk is full")

    monkeypatch.setattr(storage, "add_test", disk_full)
    page.analyze_button.click()
    wait_idle(page)

    assert page.status.text() == "Not saved: can't save the test: database or disk is full."
    assert list((data_dir / "clips").iterdir()) == []


class GatedTracker(CirclingAnkleTracker):
    """Holds the first frame until released, so a test can look at the page mid-analysis."""

    def __init__(self) -> None:
        self.started = threading.Event()
        self.release = threading.Event()

    def track(self, frame: MatLike, timestamp_s: float) -> Pose | None:
        self.started.set()
        assert self.release.wait(10), "never released"
        return super().track(frame, timestamp_s)


def test_the_page_stays_responsive_and_locked_while_analyzing(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:
    storage.add_bike(TERRAVOX)
    stored(storage, data_dir / "clips", "earlier.mov")
    gate = GatedTracker()
    fakes.tracker = gate
    page = page_for(storage, data_dir, fakes)
    page.setup_fields.test_power_w.setValue(180)
    imported_and_calibrated(page)
    page.tests.setCurrentRow(0)
    assert page.delete_clip_button.isEnabled()

    page.analyze_button.click()

    assert gate.started.wait(10)
    assert page.status.text() == "Analyzing…"
    for button in (
        page.import_button,
        page.calibrate_button,
        page.analyze_button,
        page.reanalyze_button,
        page.delete_clip_button,
    ):
        assert not button.isEnabled()
    assert not page.bike.isEnabled()
    gate.release.set()
    wait_idle(page)
    assert page.status.text() == "Saved: 3 usable of 3 strokes."


def test_bikes_added_elsewhere_appear_when_refreshed(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:
    page = page_for(storage, data_dir, fakes)
    assert page.bike.count() == 0

    storage.add_bike(TERRAVOX)
    page.refresh_bikes()

    assert page.bike.currentText() == "Terravox Evo"
    assert page.wheelbase_mm.text() == "1067"


def test_a_new_clip_needs_a_new_calibration(storage: Storage, data_dir: Path, fakes: Fakes) -> None:
    storage.add_bike(TERRAVOX)
    page = page_for(storage, data_dir, fakes)
    imported_and_calibrated(page)
    assert page.analyze_button.isEnabled()

    page.import_button.click()
    wait_idle(page)

    assert page.calibration_label.text() == "Not calibrated."
    assert not page.analyze_button.isEnabled()


def test_a_failed_recalibration_drops_the_old_one(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:
    storage.add_bike(TERRAVOX)
    page = page_for(storage, data_dir, fakes)
    imported_and_calibrated(page)

    fakes.clicks = {**CLICKS, Point.FRONT_AXLE: CLICKS[Point.REAR_AXLE]}
    page.calibrate_button.click()

    assert page.status.text().startswith("Not calibrated: ")
    assert page.calibration_label.text() == "Not calibrated."
    assert not page.analyze_button.isEnabled()


@pytest.mark.parametrize(("typed", "kept"), [("1067", True), ("1067,0", True), ("1070", False)])
def test_changing_the_wheelbase_drops_a_calibration_made_with_another(
    storage: Storage, data_dir: Path, fakes: Fakes, typed: str, kept: bool
) -> None:  # FR-8
    storage.add_bike(TERRAVOX)
    page = page_for(storage, data_dir, fakes)
    imported_and_calibrated(page)

    page.wheelbase_mm.setText(typed)

    assert page.analyze_button.isEnabled() == kept
    assert (page.calibration_label.text() == "Not calibrated.") != kept


def test_every_offered_calibration_time_has_a_frame(
    storage: Storage, data_dir: Path, fakes: Fakes, tmp_path: Path
) -> None:
    storage.add_bike(TERRAVOX)
    fakes.clip = tmp_path / "short.mp4"
    shutil.copy(FIXTURES / "h264_29.97fps.mp4", fakes.clip)
    page = page_for(storage, data_dir, fakes)
    page.import_button.click()
    wait_idle(page)

    for time_s in (page.frame_s.minimum(), page.frame_s.value(), page.frame_s.maximum()):
        page.frame_s.setValue(time_s)
        page.calibrate_button.click()
        assert page.calibration_label.text().startswith("Calibrated at "), time_s


def test_a_failed_import_stops_the_busy_indicator(
    storage: Storage, data_dir: Path, fakes: Fakes, tmp_path: Path
) -> None:
    storage.add_bike(TERRAVOX)
    fakes.clip = tmp_path / "notes.mov"
    fakes.clip.write_text("not a video")
    page = page_for(storage, data_dir, fakes)

    page.import_button.click()
    wait_idle(page)

    assert (page.progress.minimum(), page.progress.maximum()) == (0, 1)


def test_switching_tabs_keeps_typed_values_and_takes_up_edits_from_other_tabs(
    storage: Storage, data_dir: Path, tmp_path: Path
) -> None:
    bike_id = storage.add_bike(Bike("Terravox Evo", Side.LEFT, "gravel", Geometry()))
    window = MainWindow(storage, data_dir)
    tabs = window.centralWidget()
    assert isinstance(tabs, QTabWidget)
    page = window.fit_test
    page.setup_fields.measurements["stem_length_mm"].setText("100")
    assert (page.wheelbase_mm.text(), page.setup_fields.test_power_w.value()) == ("", 0)

    storage.update_bike(bike_id, TERRAVOX)  # as the Bikes tab would
    storage.save_profile(Profile(1700, 800, 90, 180, Discipline.GRAVEL, "", ""))
    storage.add_bike(Bike("Road", Side.RIGHT, "road-endurance", Geometry()))
    tabs.setCurrentWidget(window.bikes)
    tabs.setCurrentWidget(page)

    assert page.bike.currentText() == "Terravox Evo"
    assert [page.bike.itemText(i) for i in range(page.bike.count())] == ["Terravox Evo", "Road"]
    assert page.setup_fields.measurements["stem_length_mm"].text() == "100"
    assert (page.wheelbase_mm.text(), page.setup_fields.test_power_w.value()) == ("1067", 180)

    page.wheelbase_mm.setText("1070")
    page.setup_fields.test_power_w.setValue(200)
    tabs.setCurrentWidget(window.profile)
    tabs.setCurrentWidget(page)
    assert (page.wheelbase_mm.text(), page.setup_fields.test_power_w.value()) == ("1070", 200)


def test_the_saved_report_flags_power_and_cadence_off_the_profile(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:  # FR-22, FR-22.a
    storage.save_profile(Profile(1700, 800, 90, 180, Discipline.GRAVEL, "", ""))
    bike_id = storage.add_bike(TERRAVOX)
    page = page_for(storage, data_dir, fakes)
    page.setup_fields.test_power_w.setValue(200)
    imported_and_calibrated(page)

    page.analyze_button.click()
    wait_idle(page)

    (test_id,) = storage.load_tests(bike_id)
    report = storage.latest_analysis(test_id).report_html
    assert "Test power 200 W is more than 5 W off your standard 180 W" in report
    assert "Cadence 120 rpm is more than 5 rpm off your 90 rpm target" in report


def test_a_second_test_is_compared_with_the_first(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:  # FR-26
    bike_id = storage.add_bike(TERRAVOX)
    page = page_for(storage, data_dir, fakes)
    page.setup_fields.test_power_w.setValue(180)
    page.setup_fields.measurements["stem_length_mm"].setText("100")
    imported_and_calibrated(page)
    page.analyze_button.click()
    wait_idle(page)

    page.setup_fields.measurements["stem_length_mm"].setText("90")
    page.setup_fields.measurements["spacer_stack_mm"].setText("10")
    x, y = CLICKS[Point.SADDLE_TOP]
    fakes.clicks = {**CLICKS, Point.SADDLE_TOP: (x + 1, y)}  # 13 mm farther from the BB
    page.calibrate_button.click()
    page.analyze_button.click()
    wait_idle(page)

    page.setup_fields.measurements["spacer_stack_mm"].setText("5")
    page.analyze_button.click()
    wait_idle(page)

    first, second, third = (
        storage.latest_analysis(i).report_html for i in storage.load_tests(bike_id)
    )
    assert "Since the previous test" not in first
    (first_id, *_) = storage.load_tests(bike_id)
    knee = storage.latest_analysis(first_id).metrics[Metric.KNEE_BDC].median
    # The same fake rider each time: the previous median is carried over and unchanged.
    assert f"<td>Knee angle at BDC</td><td>{knee:.1f}°</td><td>{knee:.1f}°</td><td>+0.0°</td>" in (
        second
    )
    assert "<p>Previous test: 2026-12-14 09:30.</p>" in second
    assert "<td>Stem length</td><td>100 mm</td><td>90 mm</td><td>-10 mm</td>" in second
    # The second test's saddle height comes from its own clicks, the first's from the first.
    assert "<td>Saddle height</td><td>1067 mm</td><td>1080 mm</td><td>+13 mm</td>" in second
    assert (
        "3 setup fields changed since the previous test (saddle height, stem length, spacer stack)"
        in second
    )
    # The third test is compared with the second, not the first.
    assert "<td>Stem length</td><td>90 mm</td><td>90 mm</td><td>no change</td>" in third
    assert "<td>Spacer stack</td><td>10 mm</td><td>5 mm</td><td>-5 mm</td>" in third
    assert "setup fields changed" not in third


def test_trends_chart_every_test_of_the_bike(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:  # FR-28
    bike_id = storage.add_bike(TERRAVOX)
    page = page_for(storage, data_dir, fakes)
    assert not page.trends_button.isEnabled()
    page.setup_fields.test_power_w.setValue(180)
    imported_and_calibrated(page)
    page.analyze_button.click()
    wait_idle(page)
    # An hour later with the front axle clicked higher, so the torso angle differs.
    fakes.now = NOW + timedelta(hours=1)
    x, y = CLICKS[Point.FRONT_AXLE]
    fakes.clicks = {**CLICKS, Point.FRONT_AXLE: (x, y - 20)}
    page.calibrate_button.click()
    page.analyze_button.click()
    wait_idle(page)
    page.tests.setCurrentRow(-1)

    assert page.trends_button.isEnabled()
    page.trends_button.click()

    (url,) = fakes.opened
    trends = Path(url.toLocalFile())
    assert trends == data_dir / "reports" / f"trends-bike-{bike_id}.html"
    html = trends.read_text(encoding="utf-8")
    assert "<title>Trends for Terravox Evo</title>" in html
    first, second = (
        storage.latest_analysis(test_id).metrics[Metric.TORSO].median
        for test_id in storage.load_tests(bike_id)
    )
    assert f"{first:.1f}" != f"{second:.1f}"
    torso = html.split("<h2>Torso angle (stroke mean)</h2>")[1].split("</svg>")[0]
    assert re.findall(r"<title>(.*?)</title>", torso) == [
        f"2026-12-14 09:30: {first:.1f}°",
        f"2026-12-14 10:30: {second:.1f}°",
    ]
    assert '<h2>Torso angle (stroke mean)</h2>\n<p class="target">Target 45 to 58°</p>' in html
    assert "<rect " in torso  # the gravel preset's band

    # A preset the rider broke by hand still lets the trends open, without bands.
    (data_dir / "presets" / "gravel.yaml").write_text("ranges: [", encoding="utf-8")
    page.trends_button.click()
    assert "<rect " not in trends.read_text(encoding="utf-8")
    assert page.status.text().startswith("Trends opened without target ranges: ")

    (data_dir / "presets" / "gravel.yaml").unlink()  # the bundled preset comes back
    page.trends_button.click()
    assert "<rect " in trends.read_text(encoding="utf-8")
    assert page.status.text() == ""


def test_a_tests_clip_can_be_deleted_keeping_the_test_and_its_report(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:  # FR-37, AC-35
    bike_id = storage.add_bike(TERRAVOX)
    page = page_for(storage, data_dir, fakes)
    page.setup_fields.test_power_w.setValue(180)
    imported_and_calibrated(page)
    page.analyze_button.click()
    wait_idle(page)
    ((test_id, test),) = storage.load_tests(bike_id).items()
    clip = data_dir / "clips" / str(test.clip_file)
    assert page.delete_clip_button.isEnabled()

    fakes.answer = False
    page.delete_clip_button.click()
    assert clip.exists()

    fakes.answer = True
    page.delete_clip_button.click()

    assert fakes.asked == 2 * [
        "Delete the clip of 2026-12-14 09:30 · IMG_0001.MOV · 180 W?"
        " The test and its report are kept."
    ]
    assert not clip.exists()
    assert storage.load_tests(bike_id)[test_id].clip_file is None
    assert page.status.text() == "Clip deleted; the test and its report are kept."
    assert page.tests.currentItem().text() == "2026-12-14 09:30 · IMG_0001.MOV (deleted) · 180 W"
    assert not page.delete_clip_button.isEnabled()
    assert not page.show_clip_button.isEnabled()
    assert not page.reanalyze_button.isEnabled()  # AC-35
    page.report_button.click()
    (url,) = fakes.opened
    assert Path(url.toLocalFile()).read_text(encoding="utf-8") == (
        complete_report(storage.latest_analysis(test_id).report_html, None)
    )


def saved_test(storage: Storage, data_dir: Path, fakes: Fakes, stem: str, notes: str) -> int:
    """Analyze and save one test of the Terravox from the page, and return its id."""
    page = page_for(storage, data_dir, fakes)
    page.setup_fields.test_power_w.setValue(180)
    page.setup_fields.measurements["stem_length_mm"].setText(stem)
    page.setup_fields.notes.setPlainText(notes)
    imported_and_calibrated(page)
    page.analyze_button.click()
    wait_idle(page)
    return max(storage.load_tests(page.bike.currentData()))


def correcting(page: FitTestPage, row: int) -> SetupCorrection:
    page.tests.setCurrentRow(row)
    page.correct_setup_button.click()
    (dialog,) = [
        w
        for w in QApplication.topLevelWidgets()
        if isinstance(w, SetupCorrection) and w.isVisible()
    ]
    return dialog


def save_correction(dialog: SetupCorrection) -> None:
    save = dialog.buttons.button(QDialogButtonBox.StandardButton.Save)
    assert save is not None
    save.click()


def test_a_saved_tests_setup_is_corrected_without_a_new_test(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:  # AC-6 amendment
    bike_id = storage.add_bike(TERRAVOX)
    test_id = saved_test(storage, data_dir, fakes, stem="100", notes="a")
    report = storage.latest_analysis(test_id).report_html
    page = page_for(storage, data_dir, fakes)
    dialog = correcting(page, 0)
    assert dialog.windowTitle() == "Correct the setup of 2026-12-14 09:30 · IMG_0001.MOV · 180 W"
    assert dialog.fields.measurements["stem_length_mm"].text() == "100"
    assert dialog.fields.notes.toPlainText() == "a"
    assert dialog.fields.test_power_w.value() == 180

    dialog.fields.measurements["stem_length_mm"].setText("90")
    dialog.fields.notes.setPlainText("b")
    dialog.fields.test_power_w.setValue(175)
    save_correction(dialog)

    assert not dialog.isVisible()
    ((_, test),) = storage.load_tests(bike_id).items()
    assert (test.setup.stem_length_mm, test.setup.notes, test.setup.test_power_w) == (90, "b", 175)
    assert storage.latest_analysis(test_id).report_html == report
    assert len(storage.analyses(test_id)) == 1
    assert page.status.text() == (
        "Setup corrected. The report shows the old setup until the test is re-analyzed."
    )
    assert page.tests.currentItem().text() == "2026-12-14 09:30 · IMG_0001.MOV · 175 W"
    assert page.setup_fields.measurements["stem_length_mm"].text() == "90"  # FR-6 prefill
    assert page.setup_fields.notes.toPlainText() == "b"
    assert page.setup_fields.test_power_w.value() == 175


def test_a_correction_keeps_what_the_rider_typed_for_the_next_test(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:
    storage.add_bike(TERRAVOX)
    saved_test(storage, data_dir, fakes, stem="100", notes="a")
    page = page_for(storage, data_dir, fakes)
    page.setup_fields.measurements["stem_length_mm"].setText("110")  # the next test's stem
    page.setup_fields.test_power_w.setValue(200)
    dialog = correcting(page, 0)

    dialog.fields.notes.setPlainText("b")
    save_correction(dialog)

    assert page.setup_fields.measurements["stem_length_mm"].text() == "110"
    assert page.setup_fields.notes.toPlainText() == "a"
    assert page.setup_fields.test_power_w.value() == 200


def test_a_correction_reaches_the_form_the_test_was_saved_from(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:  # AC-6 amendment
    bike_id = storage.add_bike(TERRAVOX)  # no profile, so no power is prefilled
    page = page_for(storage, data_dir, fakes)
    page.setup_fields.test_power_w.setValue(200)
    page.setup_fields.measurements["crank_length_mm"].setText(" 172,5")  # as the rider types
    page.setup_fields.notes.setPlainText("a")
    imported_and_calibrated(page)
    page.analyze_button.click()
    wait_idle(page)
    dialog = correcting(page, 0)

    dialog.fields.notes.setPlainText("b")
    dialog.fields.test_power_w.setValue(210)
    save_correction(dialog)

    assert page.setup_fields.notes.toPlainText() == "b"
    assert page.setup_fields.measurements["crank_length_mm"].text() == "172.5"
    assert page.setup_fields.test_power_w.value() == 210
    imported_and_calibrated(page)
    fakes.now += timedelta(minutes=20)
    page.analyze_button.click()
    wait_idle(page)
    latest = storage.load_tests(bike_id)[max(storage.load_tests(bike_id))].setup
    assert (latest.notes, latest.test_power_w, latest.crank_length_mm) == ("b", 210, 172.5)


def test_correcting_a_test_without_its_clip_says_the_report_stays_as_made(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:
    storage.add_bike(TERRAVOX)
    test_id = saved_test(storage, data_dir, fakes, stem="100", notes="a")
    delete_clip(storage, data_dir / "clips", test_id)
    page = page_for(storage, data_dir, fakes)
    dialog = correcting(page, 0)

    dialog.fields.notes.setPlainText("b")
    save_correction(dialog)

    assert page.status.text() == (
        "Setup corrected. The report keeps the old setup, since the clip is deleted."
    )


def test_correcting_an_older_test_leaves_the_next_tests_prefill(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:
    bike_id = storage.add_bike(TERRAVOX)
    first = saved_test(storage, data_dir, fakes, stem="100", notes="a")
    fakes.now += timedelta(minutes=20)
    saved_test(storage, data_dir, fakes, stem="100", notes="a")
    page = page_for(storage, data_dir, fakes)
    dialog = correcting(page, 0)

    dialog.fields.measurements["stem_length_mm"].setText("90")
    save_correction(dialog)

    assert storage.load_tests(bike_id)[first].setup.stem_length_mm == 90
    assert page.setup_fields.measurements["stem_length_mm"].text() == "100"


def test_a_correction_outside_its_range_is_saved_only_when_confirmed(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:  # FR-45
    bike_id = storage.add_bike(TERRAVOX)
    saved_test(storage, data_dir, fakes, stem="300", notes="a")
    fakes.asked.clear()  # the 300 mm stem was confirmed when the test was saved
    page = page_for(storage, data_dir, fakes)
    dialog = correcting(page, 0)
    dialog.fields.measurements["crank_length_mm"].setText("17.5")  # cm typed as mm
    fakes.answer = False

    save_correction(dialog)

    assert fakes.asked == [
        "Crank length 17.5 mm is outside the typical 150 to 180 mm.\n\nKeep these values?"
    ]
    assert dialog.isVisible()
    assert dialog.status.text() == "Not saved: check the values outside their typical range."
    ((_, test),) = storage.load_tests(bike_id).items()
    assert test.setup.crank_length_mm is None
    fakes.answer = True
    save_correction(dialog)
    ((_, test),) = storage.load_tests(bike_id).items()
    assert test.setup.crank_length_mm == 17.5


def test_a_correction_that_isnt_a_number_is_refused(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:
    bike_id = storage.add_bike(TERRAVOX)
    saved_test(storage, data_dir, fakes, stem="100", notes="a")
    page = page_for(storage, data_dir, fakes)
    dialog = correcting(page, 0)
    dialog.fields.measurements["stem_length_mm"].setText("9o")

    save_correction(dialog)

    assert dialog.status.text() == "Not saved: stem length must be a number, not '9o'."
    ((_, test),) = storage.load_tests(bike_id).items()
    assert test.setup.stem_length_mm == 100
    dialog.close()


def test_a_tests_stored_clip_is_shown_in_finder(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:  # FR-37, AC-35
    stored(storage, data_dir / "clips", "a.mov")
    stored(storage, data_dir / "clips", "b.mov")
    page = page_for(storage, data_dir, fakes)
    assert not page.show_clip_button.isEnabled()

    page.status.setText("Couldn't show the clip in Finder: an earlier failure.")

    page.tests.setCurrentRow(1)
    page.show_clip_button.click()

    assert fakes.revealed == [data_dir / "clips" / "b.mov"]
    assert page.status.text() == ""


def test_a_clip_finder_cant_find_is_reported(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:
    stored(storage, data_dir / "clips", "a.mov")
    (data_dir / "clips" / "a.mov").unlink()  # removed by hand, so the test still points at it
    page = page_for(storage, data_dir, fakes, reveal=reveal_in_finder)
    page.tests.setCurrentRow(0)

    page.show_clip_button.click()

    assert page.status.text() == (
        f"Couldn't show the clip in Finder: The file {data_dir / 'clips' / 'a.mov'} does not exist."
    )


def test_clips_pruned_elsewhere_show_as_deleted_when_refreshed(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:
    bike_id = storage.add_bike(TERRAVOX)
    page = page_for(storage, data_dir, fakes)
    page.setup_fields.test_power_w.setValue(180)
    imported_and_calibrated(page)
    page.analyze_button.click()
    wait_idle(page)
    (test_id,) = storage.load_tests(bike_id)
    delete_clip(storage, data_dir / "clips", test_id)

    page.refresh_bikes()

    assert page.tests.currentItem().text().endswith("IMG_0001.MOV (deleted) · 180 W")
    assert not page.delete_clip_button.isEnabled()


def test_a_clip_that_cant_be_deleted_is_reported_and_the_test_no_longer_uses_it(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:
    storage.add_bike(TERRAVOX)
    test_id = stored(storage, data_dir / "clips", "a.mov")
    (data_dir / "clips" / "a.mov").unlink()
    (data_dir / "clips" / "a.mov").mkdir()  # unlink() refuses a folder
    page = page_for(storage, data_dir, fakes)
    page.tests.setCurrentRow(0)

    page.delete_clip_button.click()

    assert page.status.text().startswith(
        f"Couldn't delete the clip: can't delete the clip of test {test_id}:"
    )
    assert page.tests.currentItem().text().endswith("IMG_3069.MOV (deleted) · 180 W")
    assert not page.delete_clip_button.isEnabled()


def test_settings_shows_clips_saved_on_the_test_tab(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:  # NFR-10
    storage.add_bike(TERRAVOX)
    window = MainWindow(storage, data_dir)
    tabs = window.centralWidget()
    assert isinstance(tabs, QTabWidget)
    tabs.setCurrentWidget(window.settings)
    assert window.settings.usage.text() == "0 bytes"
    tabs.setCurrentWidget(window.fit_test)
    stored(storage, data_dir / "clips", "a.mov")  # as saving a test would

    tabs.setCurrentWidget(window.settings)

    assert clip_usage_bytes(data_dir / "clips") == 1000
    assert window.settings.usage.text() == "1.00 kB"


class RetunedTracker(CirclingAnkleTracker):
    """Finds the knee 4 px further forward, so its angles differ from the first analysis."""

    info = TrackerInfo(name="fake", model="tuned", version="2", settings={"side": "left", "x": "1"})

    @override
    def track(self, frame: MatLike, timestamp_s: float) -> Pose | None:
        joints = dict(super().track(frame, timestamp_s) or {})
        joints[Joint.KNEE] = Landmark(x=64.0, y=40.0, visibility=1.0)
        return joints


def test_a_test_is_re_analyzed_from_its_stored_clip_as_a_new_version(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:  # FR-38, AC-36
    bike_id = storage.add_bike(TERRAVOX)
    page = page_for(storage, data_dir, fakes)
    page.setup_fields.test_power_w.setValue(180)
    page.setup_fields.measurements["stem_length_mm"].setText("100")
    imported_and_calibrated(page)
    page.analyze_button.click()
    wait_idle(page)
    page.setup_fields.measurements["stem_length_mm"].setText("90")
    page.analyze_button.click()
    wait_idle(page)
    first_id, second_id = storage.load_tests(bike_id)
    # A new calibration on the page is for the next test, not for re-analyzing this one.
    x, y = CLICKS[Point.SADDLE_TOP]
    fakes.clicks = {**CLICKS, Point.SADDLE_TOP: (x + 3, y)}
    page.calibrate_button.click()
    fakes.clip = None  # re-analysis reads the stored copy, not the imported file
    fakes.tracker = RetunedTracker()
    # The profile as it is now: the tests ran at 180 W.
    storage.save_profile(Profile(1700, 800, 120, 200, Discipline.GRAVEL, "", ""))
    fakes.now = NOW + timedelta(days=3)

    page.tests.setCurrentRow(0)
    assert page.reanalyze_button.isEnabled()
    page.reanalyze_button.click()
    wait_idle(page)

    assert page.status.text() == "Re-analyzed: 3 usable of 3 strokes. Earlier analyses are kept."
    first, again = storage.analyses(first_id)
    assert (first.tracker, again.tracker) == (INFO, RetunedTracker.info)
    assert again.created_at == NOW + timedelta(days=3)
    assert again.usable_strokes == 3
    assert "<dt>Clip</dt><dd>IMG_0001.MOV</dd>" in again.report_html
    assert "<title>BikeFit report: IMG_0001.MOV</title>" in again.report_html
    assert "fake (tuned)" in again.report_html
    assert "<dt>Saddle height</dt><dd>1067 mm</dd>" in again.report_html
    # Its own setup, not the 90 mm stem still typed on the page.
    snapshot = again.report_html.split("<h2>Setup</h2>")[1].split("</table>")[0]
    assert "<td>Stem length</td><td>100 mm</td></tr>" in snapshot
    assert "Test power 180 W is more than 5 W off your standard 200 W" in again.report_html
    old_knee = first.metrics[Metric.KNEE_BDC].median
    new_knee = again.metrics[Metric.KNEE_BDC].median
    assert f"{old_knee:.1f}" != f"{new_knee:.1f}"
    # The first test still has no test before it, so nothing to compare with.
    assert "Since the previous test" not in again.report_html
    assert page.tests.currentItem().data(Qt.ItemDataRole.UserRole) == first_id
    assert len(storage.analyses(second_id)) == 1

    page.tests.setCurrentRow(1)
    page.reanalyze_button.click()
    wait_idle(page)

    second = storage.latest_analysis(second_id).report_html
    assert "<td>Stem length</td><td>100 mm</td><td>90 mm</td><td>-10 mm</td>" in second
    # Compared with the first test's newest analysis, made with the same tracker.
    assert (
        f"<td>Knee angle at BDC</td><td>{new_knee:.1f}°</td><td>{new_knee:.1f}°</td><td>+0.0°</td>"
        in second
    )
    page.report_button.click()
    assert Path(fakes.opened[-1].toLocalFile()).read_text(encoding="utf-8") == complete_report(
        second, None
    )


def test_re_analysis_of_a_clip_gone_from_disk_says_why(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:
    storage.add_bike(TERRAVOX)
    test_id = stored(storage, data_dir / "clips", "a.mov")
    (data_dir / "clips" / "a.mov").unlink()
    page = page_for(storage, data_dir, fakes)
    page.tests.setCurrentRow(0)

    page.reanalyze_button.click()
    wait_idle(page)

    assert page.status.text().startswith("Failed: ")
    assert "a.mov" in page.status.text()
    assert len(storage.analyses(test_id)) == 1


def shown_report(page: FitTestPage, fakes: Fakes) -> str:
    page.report_button.click()
    return Path(fakes.opened[-1].toLocalFile()).read_text(encoding="utf-8")


def test_a_saved_tests_report_has_claudes_recommendations(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:  # AC-29, FR-35, AC-38
    save_api_key("sk-ant-test")
    storage.set_model_id("claude-sonnet-5-5")
    fakes.claude = FakeClaude(streamed(GOOD, model="claude-sonnet-5-5"))
    bike_id = storage.add_bike(TERRAVOX)
    page = page_for(storage, data_dir, fakes)
    page.setup_fields.test_power_w.setValue(180)
    imported_and_calibrated(page)

    page.analyze_button.click()
    wait_idle(page)

    assert page.claude_status.text() == "Recommendations are in the report."
    (test_id,) = storage.load_tests(bike_id)
    analysis = storage.latest_analysis(test_id)
    assert analysis.recommendations == Recommendations("claude-sonnet-5-5", GOOD_ITEMS)
    assert storage.claude_calls() == [
        ClaudeCall(NOW, "recommendations", "claude-sonnet-5-5", 100, 20)
    ]
    body = fakes.claude.body()
    assert body["model"] == "claude-sonnet-5-5"
    facts = json.loads(body["messages"][0]["content"])
    knee = analysis.metrics[Metric.KNEE_BDC].median
    (knee_row,) = (row for row in facts["metrics"] if row["metric"] == "knee_bdc")
    assert knee_row["median"] == round(knee, 1)
    assert facts["setup"]["test_power_w"] == 180
    assert facts["frame_geometry"] == {"wheelbase_mm": 1067}
    assert '<p class="next">Next change: Raise the saddle by 5 mm.</p>' in shown_report(page, fakes)


def test_an_offline_test_is_saved_and_its_recommendations_regenerated_later(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:  # AC-33, FR-34
    save_api_key("sk-ant-test")
    fakes.claude = FakeClaude(unreachable, streamed(GOOD, stop="refusal"), streamed(GOOD))
    bike_id = storage.add_bike(TERRAVOX)
    page = page_for(storage, data_dir, fakes)
    page.setup_fields.test_power_w.setValue(180)
    imported_and_calibrated(page)
    assert not page.regenerate_button.isEnabled()

    page.analyze_button.click()
    wait_idle(page)

    assert page.status.text() == "Saved: 3 usable of 3 strokes."
    assert page.claude_status.text() == (
        "No recommendations: can't reach the Claude API; check the network connection."
        " Regenerate them once that's fixed."
    )
    (test_id,) = storage.load_tests(bike_id)
    assert storage.latest_analysis(test_id).recommendations is None
    assert storage.claude_calls() == []
    assert "Unavailable: Claude gave no recommendations" in shown_report(page, fakes)

    page.regenerate_button.click()
    assert page.claude_status.text() == "Asking Claude for recommendations…"
    assert not page.regenerate_button.isEnabled()
    wait_idle(page)
    assert page.claude_status.text() == (
        "No recommendations: Claude declined to answer. Regenerate them once that's fixed."
    )
    assert storage.latest_analysis(test_id).recommendations is None
    assert len(storage.claude_calls()) == 1  # a refusal is still paid for

    page.regenerate_button.click()
    wait_idle(page)

    assert page.claude_status.text() == "Recommendations are in the report."
    assert len(storage.analyses(test_id)) == 1
    assert storage.latest_analysis(test_id).recommendations == Recommendations(MODEL, GOOD_ITEMS)
    assert len(storage.claude_calls()) == 2
    report = shown_report(page, fakes)
    assert '<p class="next">Next change: Raise the saddle by 5 mm.</p>' in report
    assert "Unavailable" not in report


def test_a_re_analysis_gets_its_own_recommendations(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:  # FR-38
    save_api_key("sk-ant-test")
    later = {
        "recommendations": [GOOD["recommendations"][1] | {"next_change": True}],
        "bar_target": None,
    }
    fakes.claude = FakeClaude(streamed(GOOD), streamed(later))
    bike_id = storage.add_bike(TERRAVOX)
    page = page_for(storage, data_dir, fakes)
    page.setup_fields.test_power_w.setValue(180)
    imported_and_calibrated(page)
    page.analyze_button.click()
    wait_idle(page)

    page.reanalyze_button.click()
    wait_idle(page)

    (test_id,) = storage.load_tests(bike_id)
    first, second = storage.analyses(test_id)
    assert first.recommendations == Recommendations(MODEL, GOOD_ITEMS)
    assert second.recommendations is not None
    assert second.recommendations.items[0].action == "Fit a stem 10 mm shorter"
    assert len(storage.claude_calls()) == 2


def test_tests_at_the_same_setup_are_combined_in_the_report_and_for_claude(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:  # FR-26 and FR-29 amendments
    save_api_key("sk-ant-test")
    fakes.claude = FakeClaude(*(streamed(GOOD) for _ in range(4)))
    bike_id = storage.add_bike(TERRAVOX)
    page = page_for(storage, data_dir, fakes)
    page.setup_fields.test_power_w.setValue(180)
    page.setup_fields.measurements["stem_length_mm"].setText("100")
    imported_and_calibrated(page)
    page.analyze_button.click()
    wait_idle(page)
    page.setup_fields.measurements["stem_length_mm"].setText("90")
    for _ in range(2):
        page.analyze_button.click()
        wait_idle(page)

    _, second_id, third_id = storage.load_tests(bike_id)
    assert "Same setup" not in storage.latest_analysis(second_id).report_html
    third = storage.latest_analysis(third_id).report_html
    assert "<h2>Same setup</h2>" in third
    assert "also tested 1 time just before: 2026-12-14 09:30." in third
    facts = [json.loads(fakes.claude.body(i)["messages"][0]["content"]) for i in range(3)]
    assert [f["test"]["same_setup_tests"] for f in facts] == [1, 1, 2]
    (knee_row,) = (row for row in facts[2]["metrics"] if row["metric"] == "knee_bdc")
    assert knee_row["range_over_tests"] == [knee_row["median"], knee_row["median"]]

    # Re-analyzing the second test looks only at the tests before it.
    page.tests.setCurrentRow(1)
    page.reanalyze_button.click()
    wait_idle(page)

    assert "Same setup" not in storage.latest_analysis(second_id).report_html
    assert json.loads(fakes.claude.body()["messages"][0]["content"])["test"] == {
        "usable_strokes": 3,
        "cadence_rpm": facts[1]["test"]["cadence_rpm"],
        "same_setup_tests": 1,
    }


def test_the_test_is_saved_before_claude_answers(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:
    save_api_key("sk-ant-test")
    answer = threading.Event()

    def slow(request: httpx2.Request) -> httpx2.Response:
        assert answer.wait(10), "the test never let Claude answer"
        return streamed(GOOD)(request)

    fakes.claude = FakeClaude(slow)
    bike_id = storage.add_bike(TERRAVOX)
    page = page_for(storage, data_dir, fakes)
    page.setup_fields.test_power_w.setValue(180)
    imported_and_calibrated(page)

    page.analyze_button.click()
    deadline = time.monotonic() + 20
    while not fakes.claude.requests:
        assert time.monotonic() < deadline, "Claude was never asked"
        time.sleep(0.005)
        QApplication.processEvents()

    (test_id,) = storage.load_tests(bike_id)
    assert page.status.text() == "Saved: 3 usable of 3 strokes."
    assert page.claude_status.text() == "Asking Claude for recommendations…"
    assert not page.analyze_button.isEnabled()
    answer.set()
    wait_idle(page)
    assert storage.latest_analysis(test_id).recommendations == Recommendations(MODEL, GOOD_ITEMS)


def test_two_selected_tests_are_explained_with_claude(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:  # FR-33, AC-32
    save_api_key("sk-ant-test")
    fakes.claude = FakeClaude(
        streamed(
            {
                "summary": "A shorter stem.",
                "setup_changes": [{"field": "stem_length_mm", "explanation": "Less reach."}],
                "classification_changes": [{"metric": "knee_bdc", "explanation": "Not the stem."}],
            }
        )
    )
    bike_id = storage.add_bike(TERRAVOX)
    first = storage.add_test(
        FitTest(bike_id, NOW, "A.MOV", None, Setup(180, stem_length_mm=100), CALIBRATION),
        record(),  # knee 140.0: within the gravel 140-150
    )
    second = storage.add_test(
        FitTest(
            bike_id,
            NOW + timedelta(days=1),
            "B.MOV",
            None,
            Setup(180, stem_length_mm=90),
            CALIBRATION,
        ),
        replace(record(), metrics={Metric.KNEE_BDC: Summary(138.0, 2.0)}),
    )
    page = page_for(storage, data_dir, fakes)
    assert not page.explain_button.isEnabled()
    page.tests.item(1).setSelected(True)
    assert not page.explain_button.isEnabled()  # one test isn't a comparison
    page.tests.item(0).setSelected(True)
    assert page.explain_button.isEnabled()

    page.explain_button.click()
    wait_idle(page)

    assert page.claude_status.text() == "Explanation opened."
    (url,) = fakes.opened
    assert Path(url.toLocalFile()) == data_dir / "reports" / f"explanation-{first}-{second}.html"
    html = Path(url.toLocalFile()).read_text(encoding="utf-8")
    assert "<tr><td>Stem length</td><td>100 mm</td><td>90 mm</td><td>Less reach.</td></tr>" in html
    assert (
        "<tr><td>Knee angle at BDC</td><td>within</td><td>below</td><td>Not the stem.</td></tr>"
        in html
    )
    assert [call.purpose for call in storage.claude_calls()] == ["test explanation"]


def test_a_failed_explanation_says_why(storage: Storage, data_dir: Path, fakes: Fakes) -> None:
    save_api_key("sk-ant-test")
    fakes.claude = FakeClaude(unreachable)
    bike_id = storage.add_bike(TERRAVOX)
    for day in range(2):
        storage.add_test(
            FitTest(bike_id, NOW + timedelta(days=day), "A.MOV", None, Setup(180), CALIBRATION),
            record(),
        )
    page = page_for(storage, data_dir, fakes)
    page.tests.selectAll()

    page.explain_button.click()
    wait_idle(page)

    assert page.claude_status.text() == (
        "No explanation: can't reach the Claude API; check the network connection."
    )
    assert fakes.opened == []
    assert page.explain_button.isEnabled()


def three_tests(storage: Storage) -> None:
    bike_id = storage.add_bike(TERRAVOX)
    for day in range(3):
        storage.add_test(
            FitTest(bike_id, NOW + timedelta(days=day), "A.MOV", None, Setup(180), CALIBRATION),
            record(),
        )


def single_test_buttons(page: FitTestPage) -> list[bool]:
    return [button.isEnabled() for button in (page.regenerate_button, page.reanalyze_button)]


def test_single_test_actions_need_exactly_one_selected_test(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:
    three_tests(storage)
    page = page_for(storage, data_dir, fakes)
    page.tests.setCurrentRow(2)
    assert page.report_button.isEnabled() and page.regenerate_button.isEnabled()

    page.tests.item(0).setSelected(True)
    assert single_test_buttons(page) == [False, False]
    assert page.explain_button.isEnabled()
    page.tests.item(1).setSelected(True)
    assert not page.explain_button.isEnabled()  # three tests aren't a pair
    for row in range(3):
        page.tests.item(row).setSelected(False)  # a ⌘-click deselect leaves a current row
    assert page.tests.currentItem() is not None
    assert single_test_buttons(page) == [False, False]
    assert not page.explain_button.isEnabled()
    assert not page.report_button.isEnabled()


def test_view_report_puts_up_to_3_selected_tests_side_by_side(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:  # FR-26 amendment, AC-26
    three_tests(storage)
    for test_id in (1, 3):
        pictured = dataclasses.replace(
            storage.latest_analysis(test_id),
            report_html=f"<h2>Key positions</h2>\n{figure(f'BDC, {test_id}.00 s', b'bdc')}\n",
        )
        storage.add_analysis(test_id, pictured)
    page = page_for(storage, data_dir, fakes)
    for row in range(3):
        page.tests.item(row).setSelected(True)

    page.report_button.click()

    (url,) = fakes.opened
    path = Path(url.toLocalFile())
    assert path == data_dir / "reports" / "side-by-side-1-2-3.html"
    html = path.read_text(encoding="utf-8")
    assert "<title>Terravox Evo: tests side by side</title>" in html
    assert "<th>2026-12-14 09:30</th><th>2026-12-15 09:30</th><th>2026-12-16 09:30</th>" in html
    assert "Targets are from the gravel preset." in html
    # Each column has its own test's pictures, read from its stored report.
    for test_id in (1, 3):
        assert f"<figcaption>BDC, {test_id}.00 s</figcaption>" in html
    assert "<tr><th>BDC</th><td><figure>" in html and "</figure></td><td>no picture</td>" in html

    # A preset the rider broke by hand still lets the page open, without targets.
    (data_dir / "presets" / "gravel.yaml").write_text("ranges: [", encoding="utf-8")
    page.report_button.click()
    assert "Targets are from" not in path.read_text(encoding="utf-8")
    assert page.status.text().startswith("Side by side opened without target ranges: ")

    storage.add_test(
        FitTest(1, NOW + timedelta(days=3), "A.MOV", None, Setup(180), CALIBRATION), record()
    )
    page = page_for(storage, data_dir, fakes)
    for row in range(4):
        page.tests.item(row).setSelected(True)
    assert not page.report_button.isEnabled()  # at most 3 fit on screen
    assert "up to 3 to compare side by side" in page.report_button.toolTip()


def test_an_unusable_explanation_is_still_recorded_and_the_page_locked_meanwhile(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:  # FR-35
    save_api_key("sk-ant-test")
    answer = threading.Event()

    def slow(request: httpx2.Request) -> httpx2.Response:
        assert answer.wait(10), "the test never let Claude answer"
        return streamed({"summary": "?", "setup_changes": [], "classification_changes": []})(
            request
        )

    fakes.claude = FakeClaude(slow)
    three_tests(storage)
    storage.add_test(
        FitTest(
            1, NOW + timedelta(days=5), "B.MOV", None, Setup(180, stem_length_mm=90), CALIBRATION
        ),
        record(),
    )
    page = page_for(storage, data_dir, fakes)
    page.tests.setCurrentRow(2)
    page.tests.item(3).setSelected(True)

    page.explain_button.click()
    assert not page.explain_button.isEnabled()
    assert not page.import_button.isEnabled()
    answer.set()
    wait_idle(page)

    assert page.claude_status.text() == (
        "No explanation: Claude's answer can't be used (setup fields explained [],"
        " changed ['stem_length_mm'])."
    )
    assert fakes.opened == []
    assert [call.purpose for call in storage.claude_calls()] == ["test explanation"]


FRAMED = Bike(
    "Terravox Evo",
    Side.LEFT,
    "gravel",
    Geometry(stack_mm=600, reach_mm=400, head_tube_angle_deg=73, wheelbase_mm=1067),
)
NEXT_FRAME = Bike(
    "Next", Side.LEFT, "gravel", Geometry(stack_mm=650, reach_mm=420, head_tube_angle_deg=71)
)
COCKPIT_SETUP = Setup(180, stem_length_mm=100, stem_angle_deg=-6, spacer_stack_mm=20)


def test_a_test_is_fitted_onto_another_frame(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:  # FR-32, AC-31
    save_api_key("sk-ant-test")
    fakes.claude = FakeClaude(streamed({"summary": "Taller.", "trade_offs": ["Short stem."]}))
    bike_id = storage.add_bike(FRAMED)
    frame_id = storage.add_bike(NEXT_FRAME)
    test_id = storage.add_test(
        FitTest(bike_id, NOW, "A.MOV", None, COCKPIT_SETUP, CALIBRATION), record()
    )
    page = page_for(storage, data_dir, fakes)
    assert [page.new_frame.itemText(i) for i in range(page.new_frame.count())] == ["Next"]
    assert not page.fit_frame_button.isEnabled()  # no test selected
    page.tests.item(0).setSelected(True)

    page.fit_frame_button.click()
    assert not page.fit_frame_button.isEnabled()  # one paid call at a time
    wait_idle(page)

    assert page.claude_status.text() == "Fit opened."
    facts = json.loads(fakes.claude.body()["messages"][0]["content"])
    assert facts["current_frame"]["stack_mm"] == 600  # the test's own bike
    assert facts["new_frame"]["stack_mm"] == 650
    (url,) = fakes.opened
    path = Path(url.toLocalFile())
    assert path == data_dir / "reports" / f"frame-fit-{test_id}-bike-{frame_id}.html"
    html = path.read_text(encoding="utf-8")
    assert "<tr><td>Stem</td><td>100 mm at -6°</td><td>80 mm at -17°</td></tr>" in html
    assert "<p>Taller.</p>\n<ul>\n<li>Short stem.</li>\n</ul>" in html
    assert [call.purpose for call in storage.claude_calls()] == ["new-frame fit"]


def test_a_fit_without_claude_still_opens(storage: Storage, data_dir: Path, fakes: Fakes) -> None:
    bike_id = storage.add_bike(FRAMED)
    storage.add_bike(NEXT_FRAME)
    storage.add_test(FitTest(bike_id, NOW, "A.MOV", None, COCKPIT_SETUP, CALIBRATION), record())
    page = page_for(storage, data_dir, fakes)
    page.tests.item(0).setSelected(True)

    page.fit_frame_button.click()  # no API key
    wait_idle(page)

    assert page.claude_status.text().startswith("Fit opened without Claude's trade-offs: ")
    (url,) = fakes.opened
    assert "<td>80 mm at -17°</td>" in Path(url.toLocalFile()).read_text(encoding="utf-8")


def test_a_fit_needs_the_frames_geometry(storage: Storage, data_dir: Path, fakes: Fakes) -> None:
    bike_id = storage.add_bike(FRAMED)
    storage.add_bike(Bike("Next", Side.LEFT, "gravel", Geometry(stack_mm=650)))
    storage.add_test(FitTest(bike_id, NOW, "A.MOV", None, COCKPIT_SETUP, CALIBRATION), record())
    page = page_for(storage, data_dir, fakes)
    page.tests.item(0).setSelected(True)

    page.fit_frame_button.click()

    assert page.claude_status.text() == (
        "Can't fit onto Next: Next needs its stack, reach and head tube angle."
    )
    assert fakes.opened == []


def test_frames_to_fit_onto_are_the_other_bikes(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:
    bike_id = storage.add_bike(FRAMED)
    storage.add_test(FitTest(bike_id, NOW, "A.MOV", None, COCKPIT_SETUP, CALIBRATION), record())
    page = page_for(storage, data_dir, fakes)
    page.tests.item(0).setSelected(True)
    assert page.new_frame.count() == 0
    assert not page.fit_frame_button.isEnabled()

    storage.add_bike(NEXT_FRAME)
    page.refresh_bikes()

    assert page.new_frame.itemText(0) == "Next"
    page.tests.item(0).setSelected(True)
    assert page.fit_frame_button.isEnabled()

    storage.add_bike(replace(NEXT_FRAME, name="Later"))
    page.refresh_bikes()
    page.new_frame.setCurrentIndex(1)
    page.refresh_bikes()  # every tab switch refreshes

    assert page.new_frame.currentText() == "Later"


def test_live_view_tracks_the_bikes_filmed_side(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:  # FR-12
    sides: list[Side] = []
    cameras: list[FakeCamera] = []

    def track_with(side: Side) -> nullcontext[Tracker]:
        sides.append(side)
        return nullcontext(fakes.tracker)

    def make_camera(on_frame: FrameHandler) -> FakeCamera:
        cameras.append(FakeCamera(on_frame))
        return cameras[-1]

    page = FitTestPage(storage, data_dir, track_with=track_with, make_camera=make_camera)
    assert not page.live_button.isEnabled()  # no bike yet
    storage.add_bike(replace(TERRAVOX, side=Side.RIGHT))
    page.refresh_bikes()

    page.live_button.click()
    deadline = time.monotonic() + 10
    while not cameras or not sides:
        assert time.monotonic() < deadline, "the live view never started"
        time.sleep(0.005)
        QApplication.processEvents()

    assert sides == [Side.RIGHT]
    assert not page.live_button.isEnabled()  # one camera user at a time
    (view,) = [w for w in QApplication.topLevelWidgets() if isinstance(w, LiveView)]
    assert view.line_up_note.isHidden()  # the bike has no test to line up with
    view.close()
    deadline = time.monotonic() + 10
    while not page.live_button.isEnabled():
        assert time.monotonic() < deadline, "the live view was never released"
        time.sleep(0.005)
        QApplication.processEvents()
    assert cameras[0].stopped.is_set()


def guided_page(
    storage: Storage,
    data_dir: Path,
    fakes: Fakes,
    cameras: list[FakeCamera],
    guides: list[object],
    **camera: Any,
) -> FitTestPage:
    def make_camera(on_frame: FrameHandler) -> FakeCamera:
        settings = {"count": 100_000, "clip": fakes.clip, "delay_s": 0.3} | camera
        cameras.append(FakeCamera(on_frame, **settings))
        return cameras[-1]

    return FitTestPage(
        storage,
        data_dir,
        choose=fakes.choose,
        click=fakes.click,
        track_with=fakes.track_with,
        clock=lambda: fakes.now,
        confirm=fakes.confirm,
        make_client=lambda key: fakes.claude.client(key),
        make_camera=make_camera,
        show_setup=guides.append,
    )


def guided_view() -> GuidedTest:
    (view,) = open_guided_views()
    return view


def open_guided_views() -> list[GuidedTest]:
    widgets = QApplication.topLevelWidgets()
    return [w for w in widgets if isinstance(w, GuidedTest) and w.isVisible()]


def test_a_guided_test_calibrates_warms_up_records_and_saves_itself(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:  # AC-13, AC-13.a, AC-47
    bike_id = storage.add_bike(TERRAVOX)
    storage.save_profile(Profile(1700, 800, 90, 180, Discipline.GRAVEL, "", ""))
    storage.set_durations(Durations(warm_up_s=1, capture_s=30))
    cameras: list[FakeCamera] = []
    guides: list[object] = []
    page = guided_page(storage, data_dir, fakes, cameras, guides)
    page.setup_fields.test_power_w.setValue(200)

    page.guided_button.click()

    assert guides == [page]  # the bike's first test: the setup guide comes before calibrating
    assert page.setup_fields.test_power_w.value() == 180  # FR-13.a: the standard power
    assert not page.guided_button.isEnabled()
    assert not page.bike.isEnabled()  # the test is saved to the bike it started on
    assert not page.import_button.isEnabled()
    view = guided_view()
    assert view.step.text().startswith("Step 1 of 3: get off the bike")
    assert "green" not in view.step.text()  # no earlier test to line up with
    assert view.line_up_note.isHidden()
    wait_for(view.action.isEnabled)  # once the camera runs
    view.action.click()
    wait_for(lambda: bool(fakes.clicked_frames))
    (still,) = fakes.clicked_frames
    assert still.shape == (1440, 1920, 3)
    # The camera's own frame: blue all over, no skeleton or angles drawn on it.
    assert (still[:, :, 1:] == 0).all() and (still[1:, :, 0] == 255).all()
    assert view.step.text() == (
        "Step 2 of 3: set the trainer to ERG at 180 W, get on and start pedalling, then press"
        " Start warm-up."
    )
    view.action.click()
    warm_up_from = time.monotonic()
    assert view.step.text() == "Warm-up: 0:01 left at 180 W. Recording starts on its own."
    assert not view.action.isEnabled()
    wait_for(lambda: bool(cameras[0].recordings))
    assert 0.9 <= time.monotonic() - warm_up_from < 1.6
    assert view.step.text() == "Recording: 0:30 left. Keep pedalling at 180 W."
    assert not view.action.isEnabled()
    ((recording, seconds),) = cameras[0].recordings
    assert (recording.parent, seconds) == (data_dir / "recordings", 30)
    wait_for(lambda: page.status.text().startswith("Saved"))

    ((_, test),) = storage.load_tests(bike_id).items()
    assert test.setup.test_power_w == 180
    assert test.calibration.points == CLICKS
    assert test.calibration.frame_size == (1920, 1440)
    # FR-13 amendment: where the fake rider sat and held the bar while recording.
    rider = fakes.tracker.track(still, 0.0)
    assert rider is not None
    assert test.position == position_of([rider], test.calibration)
    assert test.position is not None and test.position.hands_up_mm is not None
    assert -2 < test.calibration.frame_s < 0  # the still came just before the capture
    assert page.calibration_label.text().startswith(
        "Calibrated on a still taken before the capture: "
    )
    assert test.clip_file is not None and fakes.clip is not None
    assert (data_dir / "clips" / test.clip_file).read_bytes() == fakes.clip.read_bytes()
    assert not recording.exists()  # the test keeps its own copy
    assert len(fakes.clicked_frames) == 1  # one still, one calibration
    wait_for(lambda: page.guided_button.isEnabled())  # the window closed itself
    assert page.bike.isEnabled()
    assert not page.calibrate_button.isEnabled()  # no clip frame shows the saddle unoccluded
    assert not page.frame_s.isEnabled()
    page.analyze_button.click()  # say, after fixing a typo in the setup: reads the kept copy
    wait_idle(page)
    assert page.status.text().startswith("Saved")
    assert len(storage.load_tests(bike_id)) == 2
    page.guided_button.click()
    assert guides == [page]  # not again for a bike with tests
    view = guided_view()
    # FR-12 amendment: lined up with the latest test, here the one analyzed again.
    assert "move the camera until the bike sits on the green points" in view.step.text()
    assert view.line_up_note.text().startswith(
        "Green: the points clicked for your 2026-12-14 09:30 test"
    )
    wait_for(view.action.isEnabled)
    view.action.click()
    wait_for(lambda: len(fakes.clicked_frames) == 2)
    # The still to calibrate on is the camera's own frame, without the line-up.
    still = fakes.clicked_frames[1]
    assert (still[:, :, 1:] == 0).all() and (still[1:, :, 0] == 255).all()
    wait_for(lambda: view.step.text().startswith("Step 2 of 3"))
    view.action.click()
    # The same fake rider, so the seat and hands match the last test's.
    assert view.step.text() == (
        "Warm-up: 0:01 left at 180 W. Recording starts on its own.\n"
        "Seat: as in your last guided test.\nHands: as in your last guided test."
    )
    view.close()


def test_a_guided_test_needs_the_standard_power_and_a_wheelbase(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:
    storage.add_bike(Bike("No geometry", Side.LEFT, "gravel", Geometry()))
    page = guided_page(storage, data_dir, fakes, [], [])

    page.guided_button.click()
    assert page.status.text() == (
        "Can't start the guided test: save your profile and its standard test power first."
    )
    storage.save_profile(Profile(1700, 800, 90, 180, Discipline.GRAVEL, "", ""))
    page.guided_button.click()
    assert page.status.text() == (
        "Can't start the guided test: type the wheelbase from the bike's geometry."
    )
    assert open_guided_views() == []


def test_closing_during_the_warm_up_records_nothing(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:
    storage.add_bike(TERRAVOX)
    storage.save_profile(Profile(1700, 800, 90, 180, Discipline.GRAVEL, "", ""))
    storage.set_durations(Durations(warm_up_s=1, capture_s=30))
    cameras: list[FakeCamera] = []
    page = guided_page(storage, data_dir, fakes, cameras, [])
    page.guided_button.click()
    view = guided_view()
    wait_for(view.action.isEnabled)
    view.action.click()
    wait_for(lambda: bool(fakes.clicked_frames))
    view.action.click()

    view.close()
    time.sleep(1.2)
    QApplication.processEvents()

    assert cameras[0].recordings == []
    wait_for(lambda: page.guided_button.isEnabled())


def test_a_failed_recording_says_so_and_saves_nothing(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:
    bike_id = storage.add_bike(TERRAVOX)
    storage.save_profile(Profile(1700, 800, 90, 180, Discipline.GRAVEL, "", ""))
    storage.set_durations(Durations(warm_up_s=0, capture_s=30))
    cameras: list[FakeCamera] = []

    def make_camera(on_frame: FrameHandler) -> FakeCamera:
        cameras.append(FakeCamera(on_frame, count=100_000))  # no clip: the recording fails
        return cameras[-1]

    page = FitTestPage(
        storage, data_dir, click=fakes.click, make_camera=make_camera, show_setup=lambda p: None
    )
    page.guided_button.click()
    view = guided_view()
    wait_for(view.action.isEnabled)
    view.action.click()
    wait_for(lambda: bool(fakes.clicked_frames))
    view.action.click()

    wait_for(lambda: view.step.text().startswith("Recording failed"))
    assert view.step.text() == (
        "Recording failed: the encoder failed. Close this window and start again."
    )
    assert storage.load_tests(bike_id) == {}
    view.close()


def test_closing_the_calibration_lets_the_rider_try_again(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:
    storage.add_bike(TERRAVOX)
    storage.save_profile(Profile(1700, 800, 90, 180, Discipline.GRAVEL, "", ""))
    page = guided_page(storage, data_dir, fakes, [], [])
    fakes.clicks = None
    page.guided_button.click()
    view = guided_view()
    wait_for(view.action.isEnabled)

    view.action.click()

    wait_for(lambda: view.step.text().startswith("Calibration closed before saving. Step 1"))
    assert view.action.text() == "Calibrate"
    assert view.action.isEnabled()
    view.close()


def test_a_guided_wheelbase_outside_its_range_is_confirmed_first(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:
    storage.add_bike(replace(TERRAVOX, geometry=Geometry(wheelbase_mm=1650)))
    storage.save_profile(Profile(1700, 800, 90, 180, Discipline.GRAVEL, "", ""))
    page = guided_page(storage, data_dir, fakes, [], [])
    fakes.answer = False

    page.guided_button.click()

    assert fakes.asked == [
        "Wheelbase 1650 mm is outside the typical 950 to 1250 mm.\n\nKeep these values?"
    ]
    assert page.status.text() == "Can't start the guided test: check the wheelbase."
    assert open_guided_views() == []


def started_guided_test(page: FitTestPage, fakes: Fakes) -> GuidedTest:
    """Through calibration, with the warm-up just started."""
    page.guided_button.click()
    view = guided_view()
    wait_for(view.action.isEnabled)
    view.action.click()
    wait_for(lambda: bool(fakes.clicked_frames))
    view.action.click()
    return view


def test_a_recording_with_no_frames_to_end_it_gives_up(
    storage: Storage, data_dir: Path, fakes: Fakes, monkeypatch: pytest.MonkeyPatch
) -> None:  # the iPhone's Wi-Fi drops mid-capture
    monkeypatch.setattr(guided_view_module, "TICK_S", 0.02)
    bike_id = storage.add_bike(TERRAVOX)
    storage.save_profile(Profile(1700, 800, 90, 180, Discipline.GRAVEL, "", ""))
    storage.set_durations(Durations(warm_up_s=0, capture_s=10))
    cameras: list[FakeCamera] = []
    page = guided_page(storage, data_dir, fakes, cameras, [], stall=True)

    view = started_guided_test(page, fakes)

    wait_for(lambda: view.step.text().startswith("Stopped"))
    assert view.step.text() == (
        "Stopped: no frames came from the iPhone to end the recording. Close this window and"
        " start again."
    )
    wait_for(cameras[0].stopped.is_set)
    assert storage.load_tests(bike_id) == {}
    view.close()


def test_a_recording_that_cant_start_says_why(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:
    storage.add_bike(TERRAVOX)
    storage.save_profile(Profile(1700, 800, 90, 180, Discipline.GRAVEL, "", ""))
    storage.set_durations(Durations(warm_up_s=0, capture_s=30))
    page = guided_page(storage, data_dir, fakes, [], [], record_fails="disk full")

    view = started_guided_test(page, fakes)

    assert view.step.text() == "Recording failed: disk full. Close this window and start again."
    view.close()


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_tracking_that_fails_during_the_warm_up_records_nothing(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:
    storage.add_bike(TERRAVOX)
    storage.save_profile(Profile(1700, 800, 90, 180, Discipline.GRAVEL, "", ""))
    storage.set_durations(Durations(warm_up_s=1, capture_s=30))
    broken = threading.Event()

    class Breaking(CirclingAnkleTracker):
        @override
        def track(self, frame: MatLike, timestamp_s: float) -> Pose | None:
            if broken.is_set():
                raise RuntimeError("graph failed")
            return super().track(frame, timestamp_s)

    fakes.tracker = Breaking()
    cameras: list[FakeCamera] = []
    page = guided_page(storage, data_dir, fakes, cameras, [])
    view = started_guided_test(page, fakes)

    broken.set()
    wait_for(lambda: view.step.text().startswith("Stopped"))
    time.sleep(1.5)
    QApplication.processEvents()

    assert cameras[0].recordings == []
    assert not view.action.isEnabled()
    view.close()


def test_a_guided_recording_no_test_kept_is_cleared_away(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:
    bike_id = storage.add_bike(replace(TERRAVOX, preset="missing"))  # the analysis fails
    storage.save_profile(Profile(1700, 800, 90, 180, Discipline.GRAVEL, "", ""))
    storage.set_durations(Durations(warm_up_s=0, capture_s=30))
    cameras: list[FakeCamera] = []
    page = guided_page(storage, data_dir, fakes, cameras, [])
    started_guided_test(page, fakes)
    wait_for(lambda: bool(cameras[0].recordings))
    ((recording, _),) = cameras[0].recordings
    wait_for(lambda: page.status.text().startswith("Failed"))

    assert recording.exists()  # kept while the page can still analyze it again
    assert storage.load_tests(bike_id) == {}
    page.import_button.click()  # another clip replaces it
    wait_idle(page)
    assert not recording.exists()

    leftover = data_dir / "recordings" / "guided-20261214-080000.mov"
    leftover.write_bytes(b"from a session that quit mid-analysis")
    guided_page(storage, data_dir, fakes, [], [])
    assert not leftover.exists()


def test_the_live_view_lines_up_with_the_bikes_latest_test(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:  # FR-12 amendment
    stored(storage, data_dir / "clips", "old.mov", days_ago=2)
    latest = stored(storage, data_dir / "clips", "new.mov")
    storage.correct_setup(latest, Setup(180, camera_distance_mm=1930.0))
    cameras: list[FakeCamera] = []
    page = guided_page(storage, data_dir, fakes, cameras, [])

    page.live_button.click()

    (view,) = [
        w for w in QApplication.topLevelWidgets() if isinstance(w, LiveView) and w.isVisible()
    ]
    assert view.line_up_note.text().startswith(
        "Green: the points clicked for your 2026-12-14 09:30 test, with the camera 1930 mm"
    )
    view.close()
    wait_for(page.live_button.isEnabled)


def test_a_calibration_keeps_the_imported_frames_size(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:  # FR-12 amendment
    bike_id = storage.add_bike(TERRAVOX)
    page = page_for(storage, data_dir, fakes)
    page.setup_fields.test_power_w.setValue(180)
    imported_and_calibrated(page)
    page.analyze_button.click()
    wait_idle(page)

    assert fakes.clip is not None
    clip = read_clip(fakes.clip)
    ((_, test),) = storage.load_tests(bike_id).items()
    assert test.calibration.frame_size == (clip.width, clip.height)


class NoRiderTracker(CirclingAnkleTracker):
    @override
    def track(self, frame: MatLike, timestamp_s: float) -> Pose | None:
        return None


def a_guided_view(
    fakes: Fakes, cameras: list[FakeCamera], tmp_path: Path, **kwargs: Any
) -> GuidedTest:
    def make_camera(on_frame: FrameHandler) -> FakeCamera:
        cameras.append(FakeCamera(on_frame, count=100_000, clip=fakes.clip, delay_s=0.3))
        return cameras[-1]

    view = GuidedTest(
        Side.LEFT,
        1067.0,
        180,
        kwargs.pop("durations", Durations(warm_up_s=60, capture_s=30)),
        tmp_path / "guided.mov",
        fakes.click,
        make_camera,
        fakes.track_with,
        **kwargs,
    )
    view.show()
    view.start()
    wait_for(view.action.isEnabled)
    return view


def test_a_warm_up_without_the_rider_tracked_says_so(
    fakes: Fakes, tmp_path: Path
) -> None:  # FR-13 amendment
    fakes.tracker = NoRiderTracker()
    cameras: list[FakeCamera] = []
    view = a_guided_view(
        fakes, cameras, tmp_path, position_before=RiderPosition(-30.0, -15.0, 20.0)
    )
    view.action.click()
    wait_for(lambda: view.step.text().startswith("Step 2 of 3"))

    view.action.click()

    assert view.step.text().endswith(
        "Recording starts on its own.\nSeat: not tracked yet.\nHands: not tracked yet."
    )
    view.close()
    cameras[0].stop()


def test_clicks_that_cant_calibrate_ask_again_before_the_warm_up(
    fakes: Fakes, tmp_path: Path
) -> None:
    fakes.clicks = {**CLICKS, Point.FRONT_AXLE: CLICKS[Point.REAR_AXLE]}
    cameras: list[FakeCamera] = []
    view = a_guided_view(fakes, cameras, tmp_path)

    view.action.click()
    wait_for(lambda: view.step.text().startswith("Not calibrated"))

    assert view.step.text().startswith(
        "Not calibrated: the two axle points are the same pixel. Step 1 of 3:"
    )
    assert view.action.text() == "Calibrate"
    view.close()
    cameras[0].stop()


def test_an_imported_test_after_a_guided_one_has_no_rider_position(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:  # FR-13 amendment: only a guided capture records one
    bike_id = storage.add_bike(TERRAVOX)
    storage.save_profile(Profile(1700, 800, 90, 180, Discipline.GRAVEL, "", ""))
    storage.set_durations(Durations(warm_up_s=0, capture_s=30))
    page = guided_page(storage, data_dir, fakes, [], [])
    page.guided_button.click()
    view = guided_view()
    wait_for(view.action.isEnabled)
    view.action.click()
    wait_for(lambda: view.step.text().startswith("Step 2 of 3"))
    view.action.click()
    wait_for(lambda: page.status.text().startswith("Saved"))
    wait_for(page.guided_button.isEnabled)

    imported_and_calibrated(page)
    page.analyze_button.click()
    wait_idle(page)

    guided, imported = storage.load_tests(bike_id).values()
    assert guided.position is not None
    assert imported.position is None


class MovableRider(CirclingAnkleTracker):
    """The fake rider, with the hip `hip_x` pixels across: move it to slide on the saddle."""

    hip_x = 40.0
    gone = False
    """Out of view: no pose at all."""

    @override
    def track(self, frame: MatLike, timestamp_s: float) -> Pose | None:
        if self.gone:
            return None
        pose = dict(super().track(frame, timestamp_s) or {})
        pose[Joint.HIP] = Landmark(self.hip_x, 0.0, 1.0)
        return pose


def calibrated_and_warming_up(view: GuidedTest) -> None:
    view.action.click()
    wait_for(lambda: view.step.text().startswith("Step 2 of 3"))
    view.action.click()


def where(rider: MovableRider) -> RiderPosition:
    """Where `rider` sits and holds the bar, measured against CLICKS as a guided test does."""
    pose = rider.track(None, 0.0)  # type: ignore[arg-type]  # the fake never reads the frame
    position = position_of([pose] if pose else [], Calibration(CLICKS, 1067.0, 0.0))
    assert position is not None
    return position


def test_the_warm_up_cues_follow_the_rider(fakes: Fakes, tmp_path: Path) -> None:
    rider = MovableRider()
    fakes.tracker = rider
    cameras: list[FakeCamera] = []
    view = a_guided_view(fakes, cameras, tmp_path, position_before=where(rider))
    calibrated_and_warming_up(view)
    assert "Seat: as in your last guided test." in view.step.text()

    rider.hip_x -= 2  # about 27 mm further back, at 1067 mm over 80 px

    wait_for(lambda: "Sit about 25 mm further forward on the saddle." in view.step.text())
    view.close()
    cameras[0].stop()


def test_the_position_saved_is_from_the_capture_only(fakes: Fakes, tmp_path: Path) -> None:
    rider = MovableRider()
    fakes.tracker = rider
    cameras: list[FakeCamera] = []
    view = a_guided_view(fakes, cameras, tmp_path, durations=Durations(warm_up_s=0, capture_s=30))
    captured: list[GuidedCapture] = []
    view.captured.connect(captured.append)
    view.action.click()
    wait_for(lambda: view.step.text().startswith("Step 2 of 3"))
    time.sleep(0.3)  # frames before the capture, at the first position
    rider.hip_x = 200.0

    view.action.click()  # no warm-up: recording starts now

    wait_for(lambda: bool(captured))
    (capture,) = captured
    assert capture.position is not None
    assert capture.position.seat_mm == pytest.approx(where(rider).seat_mm, abs=1)
    cameras[0].stop()


def test_the_cues_compare_with_the_latest_guided_test(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:  # FR-13 amendment
    bike_id = storage.add_bike(TERRAVOX)
    storage.save_profile(Profile(1700, 800, 90, 180, Discipline.GRAVEL, "", ""))
    rider = MovableRider()
    fakes.tracker = rider
    now = where(rider)
    assert now.seat_mm is not None
    for seat_mm in (now.seat_mm + 100, now.seat_mm):  # the latest matches
        test = replace(a_test(bike_id), position=replace(now, seat_mm=seat_mm))
        storage.add_test(test, ANALYSIS)
    cameras: list[FakeCamera] = []
    page = guided_page(storage, data_dir, fakes, cameras, [])
    page.guided_button.click()
    view = guided_view()
    wait_for(view.action.isEnabled)

    calibrated_and_warming_up(view)

    assert "Seat: as in your last guided test." in view.step.text()
    view.close()


def test_the_line_up_skips_a_test_filmed_in_another_shape(
    storage: Storage, data_dir: Path, fakes: Fakes
) -> None:  # FR-12 amendment
    bike_id = storage.add_bike(TERRAVOX)
    older = replace(CALIBRATION, bar_point=BarPoint.HOOD_TOP)  # no frame size: as clicked
    imported = replace(CALIBRATION, frame_size=(1920, 1080))
    for day, calibration in ((1, older), (2, imported)):
        test = replace(
            a_test(bike_id),
            created_at=datetime(2026, 12, day, 9, 0, tzinfo=UTC),
            calibration=calibration,
        )
        storage.add_test(test, ANALYSIS)
    page = guided_page(storage, data_dir, fakes, [], [])

    page.live_button.click()

    (view,) = [
        w for w in QApplication.topLevelWidgets() if isinstance(w, LiveView) and w.isVisible()
    ]
    assert view.line_up_note.text().startswith("Green: the points clicked for your 2026-12-01")
    assert view.line_up_note.text().endswith("saddle and top of the hood sit on them.")
    view.close()
    wait_for(page.live_button.isEnabled)


def test_a_rider_out_of_view_isnt_cued_from_older_poses(fakes: Fakes, tmp_path: Path) -> None:
    rider = MovableRider()
    fakes.tracker = rider
    cameras: list[FakeCamera] = []
    view = a_guided_view(fakes, cameras, tmp_path, position_before=where(rider))
    calibrated_and_warming_up(view)
    assert "Seat: as in your last guided test." in view.step.text()

    rider.gone = True  # off the bike for a moment

    wait_for(lambda: "Seat: not tracked yet." in view.step.text())
    view.close()
    cameras[0].stop()
