from collections.abc import Callable
from typing import override

import cv2
from cv2.typing import MatLike
from PySide6.QtCore import QEventLoop, QPointF, QRectF, QSizeF, Qt, Signal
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
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication, QWidget

from bikefit.calibration import Pixel, Point
from bikefit.guides import click_example

type PointClicker = Callable[[MatLike], dict[Point, Pixel] | None]

PROMPT_HEIGHT = 36
EXAMPLE = QSizeF(200, 150)  # beside the frame; the frame's default width leaves room for it
HINTS = {
    Point.REAR_AXLE: " (the trainer's axle on a direct-drive trainer)",
    # Where the tape check measures to, so click and tape heights compare (NFR-4).
    Point.SADDLE_TOP: " (where the seat tube's line meets the top of the saddle)",
    Point.BAR: " (front corner of the brake hood, ahead of your hand)",
}
MARKER = QColor(255, 40, 200)  # magenta: rare on bikes and rooms
MAGNIFIER = QSizeF(200, 200)  # under the example
ZOOM = 4  # screen pixels per frame pixel in the magnifier
NUDGES = {
    Qt.Key.Key_Left: (-1, 0),
    Qt.Key.Key_Right: (1, 0),
    Qt.Key.Key_Up: (0, -1),
    Qt.Key.Key_Down: (0, 1),
}


class CalibrationView(QWidget):
    """Shows a still frame and collects the six calibration clicks in `Point` order."""

    closed = Signal()

    def __init__(self, frame: MatLike, max_size: tuple[int, int] = (1080, 760)) -> None:
        super().__init__()
        height, width = frame.shape[:2]
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        self._image = QImage(rgb.data, width, height, 3 * width, QImage.Format.Format_RGB888).copy()
        self._scale = min(1.0, max_size[0] / width, max_size[1] / height)
        self._shown = QRectF(0, 0, round(width * self._scale), round(height * self._scale))
        self._examples = {point: QSvgRenderer(str(click_example(point))) for point in Point}
        self._clicks: list[Pixel] = []
        self._magnified: Pixel | None = None
        """The frame point at the magnifier's centre: the pointer's, or the last click's."""
        self.accepted = False
        self.setWindowTitle("BikeFit calibration")
        self.setMouseTracking(True)
        self.setFixedSize(
            round(self._shown.width() + EXAMPLE.width()),
            round(max(self._shown.height(), EXAMPLE.height() + MAGNIFIER.height())) + PROMPT_HEIGHT,
        )

    @property
    def example_area(self) -> QRectF:
        return QRectF(self._shown.topRight(), EXAMPLE)

    @property
    def magnifier_area(self) -> QRectF:
        return QRectF(self.example_area.bottomLeft(), MAGNIFIER)

    def asked(self) -> Point | None:
        """The point the next click sets, or None once all six are in."""
        return list(Point)[len(self._clicks)] if len(self._clicks) < len(Point) else None

    def points(self) -> dict[Point, Pixel] | None:
        """The clicked points in frame pixels, once all six are in and Enter was pressed."""
        return dict(zip(Point, self._clicks, strict=True)) if self.accepted else None

    def prompt(self) -> str:
        if (point := self.asked()) is not None:
            return (
                f"Click the {point.value}{HINTS.get(point, '')}: "
                f"{len(self._clicks) + 1} of {len(Point)}. Arrow keys move the last point;"
                " Backspace undoes."
            )
        return "All six points set. Enter saves; arrow keys move the last point; Backspace undoes."

    @override
    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        position = event.position()
        if self._shown.contains(position):
            self._magnified = (position.x() / self._scale, position.y() / self._scale)
            self.update()

    @override
    def mousePressEvent(self, event: QMouseEvent) -> None:
        position = event.position()
        if len(self._clicks) < len(Point) and self._shown.contains(position):
            self._clicks.append((position.x() / self._scale, position.y() / self._scale))
            self._magnified = self._clicks[-1]
            self.update()

    @override
    def keyPressEvent(self, event: QKeyEvent) -> None:
        if (nudge := NUDGES.get(Qt.Key(event.key()))) is not None and self._clicks:
            x, y = self._clicks[-1]
            self._clicks[-1] = self._magnified = (x + nudge[0], y + nudge[1])
            self.update()
        elif event.key() == Qt.Key.Key_Backspace and self._clicks:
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
        painter.fillRect(self.rect(), Qt.GlobalColor.white)
        painter.drawImage(self._shown, self._image)
        if (asked := self.asked()) is not None:
            self._examples[asked].render(painter, self.example_area)
        painter.setClipRect(self._shown)  # a label near the edge mustn't cover the example
        painter.setPen(QPen(MARKER, 2))
        for point, (x, y) in zip(Point, self._clicks, strict=False):
            centre = QPointF(x * self._scale, y * self._scale)
            painter.drawEllipse(centre, 6, 6)
            painter.drawLine(centre - QPointF(12, 0), centre + QPointF(12, 0))
            painter.drawLine(centre - QPointF(0, 12), centre + QPointF(0, 12))
            painter.drawText(centre + QPointF(10, -10), point.value)
        painter.setClipping(False)
        self._paint_magnifier(painter)
        prompt_top = self.height() - PROMPT_HEIGHT
        painter.fillRect(0, prompt_top, self.width(), PROMPT_HEIGHT, Qt.GlobalColor.black)
        painter.setPen(Qt.GlobalColor.white)
        painter.drawText(
            QRectF(10, prompt_top, self.width() - 20, PROMPT_HEIGHT),
            Qt.AlignmentFlag.AlignVCenter,
            self.prompt(),
        )
        painter.end()

    def _paint_magnifier(self, painter: QPainter) -> None:
        area = self.magnifier_area
        painter.fillRect(area, Qt.GlobalColor.darkGray)  # beyond the frame's edge
        if self._magnified is None:
            return
        centre = QPointF(*self._magnified)
        half = QPointF(area.width(), area.height()) / (2 * ZOOM)
        source = QRectF(centre - half, centre + half)
        visible = source.intersected(QRectF(self._image.rect()))
        if visible.isEmpty():
            return
        target = QRectF(
            area.topLeft() + (visible.topLeft() - source.topLeft()) * ZOOM, visible.size() * ZOOM
        )
        painter.drawImage(target, self._image, visible)  # unsmoothed, so frame pixels stay sharp
        painter.save()
        painter.setClipRect(area)
        painter.setPen(QPen(MARKER, 1))
        middle = area.center()
        for dx, dy in NUDGES.values():  # a gap in the middle leaves the aimed-at pixel visible
            step = QPointF(dx, dy)
            painter.drawLine(middle + step * 2 * ZOOM, middle + step * 6 * ZOOM)
        for x, y in self._clicks:
            painter.drawEllipse(middle + (QPointF(x, y) - centre) * ZOOM, 6, 6)
        painter.restore()


def click_points(
    frame: MatLike, max_size: tuple[int, int] = (1080, 760)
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
