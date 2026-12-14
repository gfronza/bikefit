import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")  # no display in tests

from collections.abc import Callable, Iterator

import numpy as np
import pytest
from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from bikefit.calibration import Point
from bikefit.calibration_view import CalibrationView, click_points

# A 640x360 frame shown at half size, so every click maps back to twice its position.
FRAME = np.zeros((360, 640, 3), np.uint8)
CLICKS = [
    QPoint(20, 150),
    QPoint(300, 150),
    QPoint(160, 140),
    QPoint(130, 40),
    QPoint(150, 38),
    QPoint(260, 50),
]


@pytest.fixture(scope="module", autouse=True)
def app() -> Iterator[QApplication]:
    existing = QApplication.instance()
    yield existing if isinstance(existing, QApplication) else QApplication([])


@pytest.fixture
def view() -> CalibrationView:
    view = CalibrationView(FRAME, max_size=(320, 400))
    view.show()
    return view


def click(view: CalibrationView, at: QPoint) -> None:
    QTest.mouseClick(view, Qt.MouseButton.LeftButton, pos=at)


def test_maps_six_clicks_back_to_frame_pixels_in_order(view: CalibrationView) -> None:
    for at in CLICKS:
        click(view, at)
    QTest.keyClick(view, Qt.Key.Key_Return)

    assert not view.isVisible()
    points = view.points()
    assert points is not None
    assert list(points) == list(Point)
    assert points[Point.REAR_AXLE] == (40.0, 300.0)
    assert points[Point.BAR] == (520.0, 100.0)


def test_asks_for_each_point_by_name(view: CalibrationView) -> None:
    assert view.prompt().startswith("Click the rear axle (the trainer's axle")
    assert "1 of 6" in view.prompt()
    click(view, CLICKS[0])
    assert view.prompt().startswith("Click the front axle: 2 of 6")


def test_backspace_undoes_the_last_click(view: CalibrationView) -> None:
    for at in CLICKS:
        click(view, at)
    QTest.keyClick(view, Qt.Key.Key_Backspace)
    click(view, QPoint(250, 60))
    QTest.keyClick(view, Qt.Key.Key_Return)

    points = view.points()
    assert points is not None
    assert points[Point.BAR] == (500.0, 120.0)


def test_enter_does_nothing_until_all_six_are_set(view: CalibrationView) -> None:
    for at in CLICKS[:5]:
        click(view, at)
    QTest.keyClick(view, Qt.Key.Key_Return)

    assert view.points() is None
    assert view.isVisible()


def test_extra_clicks_and_clicks_on_the_prompt_bar_are_ignored(view: CalibrationView) -> None:
    click(view, QPoint(100, 190))  # prompt bar, below the 180 px tall image
    for at in [*CLICKS, QPoint(5, 5)]:
        click(view, at)
    QTest.keyClick(view, Qt.Key.Key_Return)

    points = view.points()
    assert points is not None
    assert points[Point.REAR_AXLE] == (40.0, 300.0)
    assert points[Point.BAR] == (520.0, 100.0)


def test_closing_without_saving_gives_no_points(view: CalibrationView) -> None:
    for at in CLICKS:
        click(view, at)
    view.close()

    assert view.points() is None


def test_shows_the_frame_in_its_true_colours() -> None:
    frame = np.zeros((360, 640, 3), np.uint8)
    frame[:] = (255, 0, 0)  # pure blue, in OpenCV's BGR order
    view = CalibrationView(frame, max_size=(320, 400))
    view.show()

    pixel = view.grab().toImage().pixelColor(100, 100)

    assert (pixel.red(), pixel.green(), pixel.blue()) == (0, 0, 255)


def drive(actions: Callable[[CalibrationView], object]) -> None:
    """Run `actions` on the calibration window once `click_points` has opened it, and close
    it after 5 s regardless, so a window that never closes fails the test instead of hanging."""

    def views() -> list[CalibrationView]:
        return [w for w in QApplication.topLevelWidgets() if isinstance(w, CalibrationView)]

    def act() -> None:
        view = views()[-1]
        view.show()
        actions(view)

    def close_all() -> None:
        for view in views():
            view.close()

    QTimer.singleShot(0, act)
    QTimer.singleShot(5000, close_all)


def test_click_points_waits_for_the_rider_and_returns_their_clicks() -> None:
    def click_all_and_save(view: CalibrationView) -> None:
        for at in CLICKS:
            click(view, at)
        QTest.keyClick(view, Qt.Key.Key_Return)

    drive(click_all_and_save)
    points = click_points(FRAME, max_size=(320, 400))

    assert points is not None
    assert points[Point.REAR_AXLE] == (40.0, 300.0)
    assert points[Point.BAR] == (520.0, 100.0)


def test_click_points_gives_nothing_when_the_window_is_closed() -> None:
    drive(lambda view: view.close())

    assert click_points(FRAME, max_size=(320, 400)) is None
