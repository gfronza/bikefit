import sqlite3
from pathlib import Path

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QTabWidget

from bikefit.app import MainWindow, ProfilePage, main
from bikefit.profile import Discipline
from bikefit.storage import Storage

pytestmark = pytest.mark.usefixtures("qapp")


def fill(page: ProfilePage) -> None:
    page.height_mm.setValue(1700)
    page.inseam_mm.setValue(800)
    page.hip_width_mm.setValue(300)
    page.target_cadence_rpm.setValue(90)
    page.test_power_w.setValue(180)
    page.discipline.setCurrentIndex(page.discipline.findData(Discipline.GRAVEL))
    page.flexibility_notes.setPlainText("Fictional: stiff.")
    page.injury_notes.setPlainText("Fictional: sore.")


def test_profile_shows_unchanged_after_a_restart(tmp_path: Path) -> None:  # AC-1
    path = tmp_path / "bikefit.db"
    with Storage(path) as storage:
        window = MainWindow(storage, tmp_path)
        fill(window.profile)
        window.profile.save_button.click()
        assert window.profile.status.text() == "Saved."
        window.close()

    with Storage(path) as storage:
        restarted = MainWindow(storage, tmp_path)  # keep a reference; Qt deletes the page with it
        page = restarted.profile
        assert page.height_mm.value() == 1700
        assert page.inseam_mm.value() == 800
        assert page.hip_width_mm.value() == 300
        assert page.target_cadence_rpm.value() == 90
        assert page.test_power_w.value() == 180
        assert page.discipline.currentData() == Discipline.GRAVEL
        assert page.flexibility_notes.toPlainText() == "Fictional: stiff."
        assert page.injury_notes.toPlainText() == "Fictional: sore."


def test_a_profile_without_hip_width_is_saved_without_one(tmp_path: Path) -> None:  # FR-1
    with Storage(tmp_path / "bikefit.db") as storage:
        page = ProfilePage(storage)
        fill(page)
        page.hip_width_mm.setValue(0)

        page.save_button.click()

        profile = storage.load_profile()
        assert profile is not None
        assert profile.hip_width_mm is None
        assert page.hip_width_mm.text() == "not set"


def test_a_fresh_install_shows_an_empty_profile(tmp_path: Path) -> None:
    with Storage(tmp_path / "bikefit.db") as storage:
        page = ProfilePage(storage)

        assert page.height_mm.text() == "not set"
        assert page.injury_notes.toPlainText() == ""


def test_an_incomplete_profile_is_not_saved_and_says_why(tmp_path: Path) -> None:
    path = tmp_path / "bikefit.db"
    with Storage(path) as storage:
        page = ProfilePage(storage)
        fill(page)
        page.test_power_w.setValue(0)
        page.save_button.click()

        assert page.status.text() == "Not saved: standard test power is required."
        assert storage.load_profile() is None


def test_the_app_launches_with_its_tabs_and_creates_its_data(tmp_path: Path) -> None:
    path = tmp_path / "BikeFit" / "bikefit.db"
    seen: list[str] = []

    def look_and_quit() -> None:
        window = next(w for w in QApplication.topLevelWidgets() if isinstance(w, MainWindow))
        tabs = window.centralWidget()
        assert isinstance(tabs, QTabWidget)
        seen.extend(tabs.tabText(i) for i in range(tabs.count()))
        seen.append(f"visible={window.isVisible()}")
        window.close()
        QApplication.quit()

    QTimer.singleShot(0, look_and_quit)
    QTimer.singleShot(5000, QApplication.quit)  # fail rather than hang

    assert main(path) == 0
    assert seen == ["Profile", "Bikes", "Test", "Settings", "visible=True"]
    assert path.exists()
    assert (tmp_path / "BikeFit" / "presets" / "gravel.yaml").exists()


def test_the_app_refuses_a_database_from_a_newer_bikefit(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "bikefit.db"
    Storage(path).close()
    with sqlite3.connect(path) as db:
        db.execute("PRAGMA user_version = 99")

    assert main(path) == 1
    assert "newer than this BikeFit" in capsys.readouterr().err


def test_a_failed_save_says_not_saved_instead_of_keeping_the_old_status(tmp_path: Path) -> None:
    path = tmp_path / "bikefit.db"
    with Storage(path) as storage:
        page = ProfilePage(storage)
        fill(page)
        page.save_button.click()
        assert page.status.text() == "Saved."
    path.chmod(0o444)

    with Storage(path) as read_only:
        page = ProfilePage(read_only)
        page.height_mm.setValue(1800)
        page.save_button.click()

        assert page.status.text().startswith("Not saved: can't save the profile:")
