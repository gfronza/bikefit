"""Help controls that open a measurement's guide (FR-42), and the typical-range check (FR-45)."""

from collections.abc import Callable, Mapping

from PySide6.QtCore import Qt
from PySide6.QtSvgWidgets import QSvgWidget
from PySide6.QtWidgets import (
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from bikefit.guides import CAMERA_SETUP, GUIDES, Guide, Ranges, guide

type Confirm = Callable[[QWidget, str], bool]


def ask(parent: QWidget, question: str) -> bool:
    answer = QMessageBox.question(parent, "BikeFit", question)
    return answer == QMessageBox.StandardButton.Yes


class GuideDialog(QDialog):
    def __init__(self, guide: Guide, parent: QWidget) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(f"How to measure: {guide.title.lower()}")
        self.picture = QSvgWidget(str(guide.picture))
        self.picture.setFixedSize(400, 300)
        self.instructions = QLabel(guide.instructions)
        self.instructions.setWordWrap(True)
        self.facts = QLabel(f"Unit: {guide.unit}. Typical range: {guide.typical}.")
        layout = QVBoxLayout(self)
        layout.addWidget(self.picture)
        layout.addWidget(self.instructions)
        layout.addWidget(self.facts)


class CameraSetupGuide(QDialog):
    """How to place and light the camera (FR-44)."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("Camera setup")
        self.steps: list[QLabel] = []
        inner = QWidget()
        rows = QGridLayout(inner)
        for row, step in enumerate(CAMERA_SETUP):
            picture = QSvgWidget(str(step.picture))
            picture.setFixedSize(320, 240)
            words = QLabel(f"<b>{step.title}</b><br>{step.instructions}")
            words.setWordWrap(True)
            rows.addWidget(picture, row, 0)
            rows.addWidget(words, row, 1)
            self.steps.append(words)
        scroll = QScrollArea()
        scroll.setWidget(inner)
        scroll.setWidgetResizable(True)
        self.done_button = QPushButton("Done")
        self.done_button.clicked.connect(self.accept)
        layout = QVBoxLayout(self)
        layout.addWidget(scroll)
        layout.addWidget(self.done_button)
        self.resize(760, 620)


def show_camera_setup(parent: QWidget) -> None:
    """Show the camera-setup guide and wait until the rider closes it."""
    CameraSetupGuide(parent).exec()


def with_help(field: QWidget, name: str, ranges: Callable[[], Ranges]) -> QWidget:
    """The field with a help control beside it that opens its guide, with the typical range
    `ranges` gives when it's opened."""
    button = QToolButton()
    button.setText("?")
    button.setObjectName(f"help:{name}")
    button.setToolTip(f"How to measure {GUIDES[name].title.lower()}")
    button.clicked.connect(lambda: GuideDialog(guide(name, ranges()), field).show())
    row = QWidget()
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(field, stretch=1)
    layout.addWidget(button)
    return row


def confirm_typical(
    parent: QWidget,
    values: Mapping[str, float | None],
    confirm: Confirm,
    ranges: Ranges,
    kept: Mapping[str, float | None] | None = None,
) -> bool:
    """False when the rider declines to keep a value outside its typical range.

    Values equal to `kept`, the ones already saved, were confirmed then and aren't asked again.
    """
    kept = kept or {}
    warnings = [
        warning
        for name, value in values.items()
        if value is not None
        and value != kept.get(name)
        and (warning := guide(name, ranges).warning(value)) is not None
    ]
    if not warnings:
        return True
    return confirm(parent, ".\n".join(warnings) + ".\n\nKeep these values?")
