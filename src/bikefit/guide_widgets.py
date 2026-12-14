"""Help controls that open a measurement's guide (FR-42), and the typical-range check (FR-45)."""

from collections.abc import Callable, Mapping

from PySide6.QtCore import Qt
from PySide6.QtSvgWidgets import QSvgWidget
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from bikefit.guides import GUIDES, Guide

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


def with_help(field: QWidget, name: str) -> QWidget:
    """The field with a help control beside it that opens GUIDES[name]."""
    guide = GUIDES[name]
    button = QToolButton()
    button.setText("?")
    button.setObjectName(f"help:{name}")
    button.setToolTip(f"How to measure {guide.title.lower()}")
    button.clicked.connect(lambda: GuideDialog(guide, field).show())
    row = QWidget()
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(field, stretch=1)
    layout.addWidget(button)
    return row


def confirm_typical(parent: QWidget, values: Mapping[str, float | None], confirm: Confirm) -> bool:
    """False when the rider declines to keep a value outside its typical range."""
    warnings = [
        warning
        for name, value in values.items()
        if value is not None and (warning := GUIDES[name].warning(value)) is not None
    ]
    if not warnings:
        return True
    return confirm(parent, ".\n".join(warnings) + ".\n\nKeep these values?")
