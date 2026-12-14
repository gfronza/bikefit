import re
import sys
from dataclasses import fields
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from bikefit.bike import GEOMETRY_LABELS, Bike, Geometry
from bikefit.errors import BikeError, BikefitError
from bikefit.presets import install_presets
from bikefit.profile import Discipline, Profile
from bikefit.storage import DEFAULT_PATH, Storage
from bikefit.tracking import Side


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


GEOMETRY_UNITS = {"mm": "mm", "deg": "°"}


class BikesPage(QWidget):
    """Lists the bikes and edits one at a time (FR-2, FR-4)."""

    def __init__(self, storage: Storage, presets_dir: Path) -> None:
        super().__init__()
        self._storage = storage
        self._editing: int | None = None
        self.bikes = QListWidget()
        self.new_button = QPushButton("New bike")
        self.name = QLineEdit()
        self.side = QComboBox()
        for side in Side:
            self.side.addItem(side.value.capitalize(), side)
        self.preset = QComboBox()
        for path in sorted(presets_dir.glob("*.yaml")):
            self.preset.addItem(path.stem, path.stem)
        # Empty means not known (FR-3.a), which a spin box can't show for BB drop's full range.
        self.geometry_fields = {field.name: QLineEdit() for field in fields(Geometry)}
        self.save_button = QPushButton("Save bike")
        self.status = QLabel()

        form = QFormLayout()
        form.addRow("Name", self.name)
        form.addRow("Filmed side", self.side)
        form.addRow("Target preset", self.preset)
        for name, box in self.geometry_fields.items():
            unit = GEOMETRY_UNITS[name.rsplit("_", 1)[1]]
            label = GEOMETRY_LABELS[name]
            form.addRow(f"{label[0].upper()}{label[1:]} ({unit})", box)
        form.addRow(self.save_button, self.status)
        column = QVBoxLayout()
        column.addWidget(self.bikes)
        column.addWidget(self.new_button)
        layout = QHBoxLayout(self)
        layout.addLayout(column)
        layout.addLayout(form, stretch=1)

        self.new_button.clicked.connect(self.new)
        self.save_button.clicked.connect(self.save)
        self.bikes.currentItemChanged.connect(self._select)
        self._list()

    def new(self) -> None:
        self.bikes.setCurrentRow(-1)
        self._editing = None
        self.name.clear()
        self.side.setCurrentIndex(0)
        self.preset.setCurrentIndex(0)
        for box in self.geometry_fields.values():
            box.clear()
        self.status.clear()
        self.name.setFocus()

    def save(self) -> None:
        try:
            bike = Bike(
                name=self.name.text().strip(),
                side=Side(self.side.currentData()),  # Qt hands back a str
                preset=self.preset.currentData() or "",
                geometry=Geometry(
                    **{
                        name: _number(box.text(), name)
                        for name, box in self.geometry_fields.items()
                    }
                ),
            )
            if self._editing is None:
                self._editing = self._storage.add_bike(bike)
            else:
                self._storage.update_bike(self._editing, bike)
        except BikefitError as err:
            self.status.setText(f"Not saved: {err}.")
            return
        self._list(select=self._editing)
        self.status.setText("Saved.")

    def _list(self, select: int | None = None) -> None:
        self.bikes.blockSignals(True)
        self.bikes.clear()
        for bike_id, bike in self._storage.load_bikes().items():
            item = QListWidgetItem(f"{bike.name} ({bike.side.value}, {bike.preset})")
            item.setData(Qt.ItemDataRole.UserRole, bike_id)
            self.bikes.addItem(item)
            if bike_id == select:
                self.bikes.setCurrentItem(item)
        self.bikes.blockSignals(False)

    def _select(self, item: QListWidgetItem | None) -> None:
        if item is None:
            return
        bike_id = item.data(Qt.ItemDataRole.UserRole)
        bike = self._storage.load_bikes()[bike_id]
        self._editing = bike_id
        self.name.setText(bike.name)
        self.side.setCurrentIndex(self.side.findData(bike.side))
        if self.preset.findData(bike.preset) < 0:
            self.preset.addItem(f"{bike.preset} (file missing)", bike.preset)
        self.preset.setCurrentIndex(self.preset.findData(bike.preset))
        for name, box in self.geometry_fields.items():
            value = getattr(bike.geometry, name)
            box.setText("" if value is None else f"{value:g}")
        self.status.clear()


# "1.067" is 1067 in a pt-BR table but 1.067 elsewhere; no geometry value needs 3 decimals.
THOUSANDS = re.compile(r"\d{1,3}([.,]\d{3})+")


def _number(text: str, field: str) -> float | None:
    """A typed geometry value; a decimal comma is accepted, as many geometry tables use one."""
    if not (text := text.strip()):
        return None
    if THOUSANDS.fullmatch(text):
        raise BikeError(
            f"{GEOMETRY_LABELS[field]}: write {text.replace(',', '').replace('.', '')}"
            f" without a thousands separator, not {text!r}"
        )
    try:
        return float(text.replace(",", "."))
    except ValueError as err:
        raise BikeError(f"{GEOMETRY_LABELS[field]} must be a number, not {text!r}") from err


class MainWindow(QMainWindow):
    def __init__(self, storage: Storage, presets_dir: Path) -> None:
        super().__init__()
        self.setWindowTitle("BikeFit")
        self.profile = ProfilePage(storage)
        self.bikes = BikesPage(storage, presets_dir)
        tabs = QTabWidget()
        tabs.addTab(self.profile, "Profile")
        tabs.addTab(self.bikes, "Bikes")
        self.setCentralWidget(tabs)


def main(data_path: Path = DEFAULT_PATH) -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    try:
        storage = Storage(data_path)
        presets_dir = data_path.parent / "presets"
        install_presets(presets_dir)
    except BikefitError as err:
        print(f"bikefit: {err}", file=sys.stderr)
        return 1
    with storage:
        window = MainWindow(storage, presets_dir)
        window.show()
        return app.exec()
