"""The manual fields of a setup snapshot (FR-5), for a new test and for correcting a saved one."""

from collections.abc import Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QSpinBox,
    QWidget,
)

from bikefit.errors import BikefitError
from bikefit.forms import parse_number
from bikefit.guide_widgets import with_help
from bikefit.guides import Ranges
from bikefit.setup_snapshot import Setup

# The manual setup fields typed as measurements, with their labels.
MEASUREMENTS = {
    "stem_length_mm": "stem length (mm)",
    "stem_angle_deg": "stem angle (°)",
    "spacer_stack_mm": "spacer stack (mm)",
    "crank_length_mm": "crank length (mm)",
    "camera_distance_mm": "camera distance (mm)",
}


def guided(setup: Setup | None) -> dict[str, float | None]:
    """The setup's guided measurements; a test power of 0 means not set."""
    if setup is None:
        return {}
    typed: dict[str, float | None] = {name: getattr(setup, name) for name in MEASUREMENTS}
    typed["test_power_w"] = setup.test_power_w or None
    return typed


class SetupFields:
    """The fields, added as rows to a form that may hold other rows too."""

    def __init__(self, ranges: Callable[[], Ranges]) -> None:
        self._ranges = ranges
        self.test_power_w = QSpinBox()
        self.test_power_w.setRange(0, 2000)
        self.test_power_w.setSuffix(" W")
        self.test_power_w.setSpecialValueText("not set")
        self.measurements = {name: QLineEdit() for name in MEASUREMENTS}
        self.saddle_model = QLineEdit()
        self.notes = QPlainTextEdit()

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow("Test power", with_help(self.test_power_w, "test_power_w", self._ranges))
        for name, box in self.measurements.items():
            label = MEASUREMENTS[name]
            form.addRow(f"{label[0].upper()}{label[1:]}", with_help(box, name, self._ranges))
        form.addRow("Saddle model", self.saddle_model)
        form.addRow("Notes", self.notes)

    def setup(self) -> Setup:
        return Setup(
            test_power_w=self.test_power_w.value(),
            saddle_model=self.saddle_model.text().strip(),
            notes=self.notes.toPlainText(),
            **self._measured(),
        )

    def show(self, setup: Setup | None) -> None:
        """Every field but test power, which a new test fills in from elsewhere (FR-13.a)."""
        for name, box in self.measurements.items():
            value = None if setup is None else getattr(setup, name)
            box.setText("" if value is None else f"{value:g}")
        self.saddle_model.setText("" if setup is None else setup.saddle_model)
        self.notes.setPlainText("" if setup is None else setup.notes)

    def shows(self, setup: Setup) -> bool:
        """Whether every field but test power reads as `setup`'s value, however it was typed."""
        try:
            measured = self._measured()
        except BikefitError:
            return False
        return (
            all(getattr(setup, name) == value for name, value in measured.items())
            and self.saddle_model.text().strip() == setup.saddle_model
            and self.notes.toPlainText() == setup.notes
        )

    def _measured(self) -> dict[str, float | None]:
        return {
            name: parse_number(box.text(), MEASUREMENTS[name].split(" (")[0])
            for name, box in self.measurements.items()
        }


class SetupCorrection(QDialog):
    """Correct a saved test's manual fields (FR-5 amendment). `save` stores a setup and says
    why it didn't, or returns None once it did."""

    def __init__(
        self,
        parent: QWidget,
        title: str,
        setup: Setup,
        ranges: Callable[[], Ranges],
        save: Callable[[Setup], str | None],
    ) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.setWindowTitle(f"Correct the setup of {title}")
        self._save = save
        self.fields = SetupFields(ranges)
        self.fields.show(setup)
        self.fields.test_power_w.setValue(setup.test_power_w)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        form = QFormLayout(self)
        self.fields.add_rows(form)
        form.addRow(self.status)
        form.addRow(self.buttons)
        self.buttons.accepted.connect(self.save)
        self.buttons.rejected.connect(self.reject)

    def save(self) -> None:
        try:
            setup = self.fields.setup()
        except BikefitError as err:
            self.status.setText(f"Not saved: {err}.")
            return
        if (problem := self._save(setup)) is not None:
            self.status.setText(problem)
            return
        self.accept()
