from typing import override

import cv2
from cv2.typing import MatLike
from PySide6.QtCore import QEventLoop, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QCloseEvent,
    QColor,
    QImage,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
)
from PySide6.QtWidgets import QApplication, QWidget

from bikefit.calibration import Pixel, Point

PROMPT_HEIGHT = 36
HINTS = {Point.REAR_AXLE: " (the trainer's axle on a direct-drive trainer)"}
MARKER = QColor(255, 40, 200)  # magenta: rare on bikes and rooms


class CalibrationView(QWidget):
    """Shows a still frame and collects the six calibration clicks in `Point` order."""

    closed = Signal()

    def __init__(self, frame: MatLike, max_size: tuple[int, int] = (1280, 760)) -> None:
        super().__init__()
        height, width = frame.shape[:2]
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        self._image = QImage(rgb.data, width, height, 3 * width, QImage.Format.Format_RGB888).copy()
        self._scale = min(1.0, max_size[0] / width, max_size[1] / height)
        self._clicks: list[Pixel] = []
        self.accepted = False
        self.setWindowTitle("BikeFit calibration")
        self.setFixedSize(round(width * self._scale), round(height * self._scale) + PROMPT_HEIGHT)

    def points(self) -> dict[Point, Pixel] | None:
        """The clicked points in frame pixels, once all six are in and Enter was pressed."""
        return dict(zip(Point, self._clicks, strict=True)) if self.accepted else None

    def prompt(self) -> str:
        if len(self._clicks) < len(Point):
            point = list(Point)[len(self._clicks)]
            return (
                f"Click the {point.value}{HINTS.get(point, '')}: "
                f"{len(self._clicks) + 1} of {len(Point)}. Backspace undoes."
            )
        return "All six points set. Enter saves; Backspace undoes."

    @override
    def mousePressEvent(self, event: QMouseEvent) -> None:
        position = event.position()
        if len(self._clicks) < len(Point) and position.y() < self.height() - PROMPT_HEIGHT:
            self._clicks.append((position.x() / self._scale, position.y() / self._scale))
            self.update()

    @override
    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Backspace and self._clicks:
            self._clicks.pop()
            self.update()
        elif event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and len(self._clicks) == len(
            Point
        ):
            self.accepted = True
            self.close()

    @override
    def closeEvent(self, event: QCloseEvent) -> None:
        super().closeEvent(event)
        self.closed.emit()

    @override
    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        image_height = self.height() - PROMPT_HEIGHT
        painter.drawImage(QRectF(0, 0, self.width(), image_height), self._image)
        painter.setPen(QPen(MARKER, 2))
        for point, (x, y) in zip(Point, self._clicks, strict=False):
            centre = QPointF(x * self._scale, y * self._scale)
            painter.drawEllipse(centre, 6, 6)
            painter.drawLine(centre - QPointF(12, 0), centre + QPointF(12, 0))
            painter.drawLine(centre - QPointF(0, 12), centre + QPointF(0, 12))
            painter.drawText(centre + QPointF(10, -10), point.value)
        painter.fillRect(0, image_height, self.width(), PROMPT_HEIGHT, Qt.GlobalColor.black)
        painter.setPen(Qt.GlobalColor.white)
        painter.drawText(
            QRectF(10, image_height, self.width() - 20, PROMPT_HEIGHT),
            Qt.AlignmentFlag.AlignVCenter,
            self.prompt(),
        )
        painter.end()


def click_points(
    frame: MatLike, max_size: tuple[int, int] = (1280, 760)
) -> dict[Point, Pixel] | None:
    """Open the calibration window and wait; None if it's closed before saving.

    Waits in its own event loop, so it works from the command line and from inside the app.
    """
    _app = QApplication.instance() or QApplication([])  # a widget needs one; keep it alive
    view = CalibrationView(frame, max_size)
    view.setWindowModality(Qt.WindowModality.ApplicationModal)
    waiting = QEventLoop()
    view.closed.connect(waiting.quit)
    view.show()
    waiting.exec()
    return view.points()
