import sys
from pathlib import Path

from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFormLayout,
    QLabel,
    QMainWindow,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QWidget,
)

from bikefit.errors import BikefitError
from bikefit.profile import Discipline, Profile
from bikefit.storage import DEFAULT_PATH, Storage


def _spin_box(suffix: str, maximum: int) -> QSpinBox:
    box = QSpinBox()
    box.setRange(0, maximum)
    box.setSuffix(f" {suffix}")
    box.setSpecialValueText("not set")  # shown at 0
    return box


class ProfilePage(QWidget):
    """Edits the rider profile (FR-1) and saves it to storage."""

    def __init__(self, storage: Storage) -> None:
        super().__init__()
        self._storage = storage
        self.height_mm = _spin_box("mm", 3000)
        self.inseam_mm = _spin_box("mm", 2000)
        self.target_cadence_rpm = _spin_box("rpm", 200)
        self.test_power_w = _spin_box("W", 2000)
        self.discipline = QComboBox()
        for discipline in Discipline:
            self.discipline.addItem(discipline.value.capitalize(), discipline)
        self.flexibility_notes = QPlainTextEdit()
        self.injury_notes = QPlainTextEdit()
        self.save_button = QPushButton("Save profile")
        self.status = QLabel()
        form = QFormLayout(self)
        form.addRow("Height", self.height_mm)
        form.addRow("Inseam", self.inseam_mm)
        form.addRow("Target cadence", self.target_cadence_rpm)
        form.addRow("Standard test power", self.test_power_w)
        form.addRow("Discipline", self.discipline)
        form.addRow("Flexibility notes", self.flexibility_notes)
        form.addRow("Injury notes", self.injury_notes)
        form.addRow(self.save_button, self.status)
        self.save_button.clicked.connect(self.save)
        if (profile := storage.load_profile()) is not None:
            self._show(profile)

    def save(self) -> None:
        try:
            profile = Profile(
                height_mm=self.height_mm.value(),
                inseam_mm=self.inseam_mm.value(),
                target_cadence_rpm=self.target_cadence_rpm.value(),
                test_power_w=self.test_power_w.value(),
                discipline=Discipline(self.discipline.currentData()),  # Qt hands back a str
                flexibility_notes=self.flexibility_notes.toPlainText(),
                injury_notes=self.injury_notes.toPlainText(),
            )
            self._storage.save_profile(profile)
        except BikefitError as err:
            self.status.setText(f"Not saved: {err}.")
            return
        self.status.setText("Saved.")

    def _show(self, profile: Profile) -> None:
        self.height_mm.setValue(profile.height_mm)
        self.inseam_mm.setValue(profile.inseam_mm)
        self.target_cadence_rpm.setValue(profile.target_cadence_rpm)
        self.test_power_w.setValue(profile.test_power_w)
        self.discipline.setCurrentIndex(self.discipline.findData(profile.discipline))
        self.flexibility_notes.setPlainText(profile.flexibility_notes)
        self.injury_notes.setPlainText(profile.injury_notes)


class MainWindow(QMainWindow):
    def __init__(self, storage: Storage) -> None:
        super().__init__()
        self.setWindowTitle("BikeFit")
        self.profile = ProfilePage(storage)
        tabs = QTabWidget()
        tabs.addTab(self.profile, "Profile")
        self.setCentralWidget(tabs)


def main(data_path: Path = DEFAULT_PATH) -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    try:
        storage = Storage(data_path)
    except BikefitError as err:
        print(f"bikefit: {err}", file=sys.stderr)
        return 1
    with storage:
        window = MainWindow(storage)
        window.show()
        return app.exec()
