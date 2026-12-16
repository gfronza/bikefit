from pathlib import Path

import numpy as np
import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication, QToolButton, QWidget

from bikefit.app import ProfilePage
from bikefit.calibration import Point
from bikefit.guide_widgets import CameraSetupGuide, GuideDialog
from bikefit.guides import CAMERA_SETUP, GUIDES, ILLUSTRATIONS, click_example
from bikefit.guides import guide as with_changes
from bikefit.storage import Storage

pytestmark = pytest.mark.usefixtures("qapp")


def test_every_guided_measurement_has_a_complete_guide() -> None:  # AC-45
    assert set(GUIDES) == {
        "height_mm",
        "inseam_mm",
        "hip_width_mm",
        "stem_length_mm",
        "stem_angle_deg",
        "spacer_stack_mm",
        "crank_length_mm",
        "wheelbase_mm",
        "camera_distance_mm",
        "test_power_w",
        "tape_saddle_height_mm",
        "tape_setback_mm",
    }
    for name, guide in GUIDES.items():
        assert QSvgRenderer(str(guide.picture)).isValid(), name
        assert 0 < len(guide.instructions.split()) <= 120, name
        assert guide.unit, name
        assert guide.low < guide.high, name


def test_every_bundled_drawing_is_used_and_renders() -> None:
    clicks = {f"click_{point.name.lower()}" for point in Point}
    setup = {f"setup_{part}" for part in ("distance_height", "square", "framing", "lighting")}
    setup.add("setup_clothing")
    used = {guide.illustration for guide in GUIDES.values()} | clicks | setup
    bundled = {path.stem for path in ILLUSTRATIONS.glob("*.svg")}

    assert bundled == used
    for path in ILLUSTRATIONS.glob("*.svg"):
        assert QSvgRenderer(str(path)).isValid(), path.name


@pytest.mark.parametrize(
    ("name", "value", "warning"),
    [
        ("stem_length_mm", 300, "Stem length 300 mm is outside the typical 60 to 150 mm"),
        ("stem_length_mm", 100, None),
        ("stem_length_mm", 150, None),
        ("stem_angle_deg", -17, None),
        ("stem_angle_deg", -20, "Stem angle -20° is outside the typical -17 to 35°"),
        ("test_power_w", 49, "Power 49 W is outside the typical 50 to 500 W"),
    ],
)
def test_a_value_outside_its_typical_range_is_flagged(
    name: str, value: float, warning: str | None
) -> None:  # FR-45
    assert GUIDES[name].warning(value) == warning


def test_a_changed_range_replaces_the_default() -> None:  # FR-45
    changed = {"stem_length_mm": (60.0, 320.0)}

    assert with_changes("stem_length_mm", changed).warning(300) is None
    assert with_changes("stem_length_mm", changed).warning(330) == (
        "Stem length 330 mm is outside the typical 60 to 320 mm"
    )
    assert with_changes("crank_length_mm", changed) == GUIDES["crank_length_mm"]


def help_buttons(page: QWidget) -> dict[str, QToolButton]:
    return {
        button.objectName().removeprefix("help:"): button
        for button in page.findChildren(QToolButton)
        if button.objectName().startswith("help:")
    }


def opened_guide() -> GuideDialog:
    (dialog,) = [w for w in QApplication.topLevelWidgets() if isinstance(w, GuideDialog)]
    return dialog


def test_the_profile_fields_open_their_guides(tmp_path: Path) -> None:  # FR-42
    with Storage(tmp_path / "bikefit.db") as storage:
        page = ProfilePage(storage)
        buttons = help_buttons(page)
        assert set(buttons) == {"height_mm", "inseam_mm", "hip_width_mm", "test_power_w"}

        buttons["inseam_mm"].click()

        dialog = opened_guide()
        assert dialog.windowTitle() == "How to measure: inseam"
        assert dialog.instructions.text() == GUIDES["inseam_mm"].instructions
        assert dialog.facts.text() == "Unit: mm. Typical range: 600 to 1000 mm."
        assert dialog.picture.renderer().isValid()
        dialog.close()


def test_a_profile_value_outside_its_range_is_saved_only_when_confirmed(tmp_path: Path) -> None:
    asked: list[str] = []
    answer = [False]

    def confirm(parent: QWidget, question: str) -> bool:
        asked.append(question)
        return answer[0]

    with Storage(tmp_path / "bikefit.db") as storage:
        page = ProfilePage(storage, confirm=confirm)
        page.height_mm.setValue(2500)  # 250 cm: a typo for 1700?
        page.inseam_mm.setValue(800)
        page.target_cadence_rpm.setValue(90)
        page.test_power_w.setValue(180)
        page.save_button.click()

        assert asked == [
            "Height 2500 mm is outside the typical 1400 to 2100 mm.\n\nKeep these values?"
        ]
        assert page.status.text() == "Not saved: check the values outside their typical range."
        assert storage.load_profile() is None

        answer[0] = True
        page.save_button.click()

        assert page.status.text() == "Saved."
        profile = storage.load_profile()
        assert profile is not None
        assert profile.height_mm == 2500
        page.target_cadence_rpm.setValue(85)
        page.save_button.click()  # the confirmed height isn't questioned again
        assert len(asked) == 2
        assert page.status.text() == "Saved."


def test_the_profile_uses_ranges_changed_in_settings(tmp_path: Path) -> None:  # FR-45
    asked: list[str] = []

    def confirm(parent: QWidget, question: str) -> bool:
        asked.append(question)
        return False

    with Storage(tmp_path / "bikefit.db") as storage:
        page = ProfilePage(storage, confirm=confirm)
        storage.set_typical_ranges(  # saved in Settings while the page is open
            {
                "height_mm": (1, 9001),
                "inseam_mm": (2, 9002),
                "test_power_w": (3, 9003),
                "hip_width_mm": (4, 9004),
            }
        )
        for button in help_buttons(page).values():
            button.click()
            dialog = opened_guide()
            facts = dialog.facts.text()
            dialog.close()
            QApplication.sendPostedEvents()  # let the closed dialog be deleted
            assert facts in {
                "Unit: mm. Typical range: 1 to 9001 mm.",
                "Unit: mm. Typical range: 2 to 9002 mm.",
                "Unit: W. Typical range: 3 to 9003 W.",
                "Unit: mm. Typical range: 4 to 9004 mm.",
            }, facts
        page.height_mm.setValue(2500)
        page.inseam_mm.setValue(1100)
        page.hip_width_mm.setValue(600)
        page.target_cadence_rpm.setValue(90)
        page.test_power_w.setValue(600)

        page.save_button.click()

        assert asked == []
        assert page.status.text() == "Saved."


def test_the_camera_setup_guide_covers_each_part_of_the_setup() -> None:  # FR-44
    parent = QWidget()  # Qt deletes the guide with its parent
    guide = CameraSetupGuide(parent)

    assert [label.text().split("<br>")[0] for label in guide.steps] == [
        "<b>Distance and height</b>",
        "<b>Square to the bike</b>",
        "<b>Framing</b>",
        "<b>Lighting</b>",
        "<b>Clothing</b>",
    ]
    for step in CAMERA_SETUP:
        assert QSvgRenderer(str(step.picture)).isValid(), step.title
        assert len(step.instructions.split()) <= 120


def accent_dot(path: Path) -> tuple[float, float]:
    """Where the drawing's filled highlight dot sits, rendered at 400x300."""
    image = QImage(400, 300, QImage.Format.Format_RGB32)
    image.fill(Qt.GlobalColor.white)
    painter = QPainter(image)
    QSvgRenderer(str(path)).render(painter)
    painter.end()
    accent = np.zeros((300, 400), dtype=bool)
    for y in range(300):
        for x in range(400):
            colour = image.pixelColor(x, y)
            accent[y, x] = colour.red() > 190 and 40 < colour.green() < 110 and colour.blue() < 60
    # Only the filled dot holds a solid 5x5 block; the ring and leader lines are thinner.
    solid = [
        (x, y)
        for y in range(2, 298)
        for x in range(2, 398)
        if accent[y - 2 : y + 3, x - 2 : x + 3].all()
    ]
    assert solid, f"no highlight in {path.name}"
    return (sum(x for x, _ in solid) / len(solid), sum(y for _, y in solid) / len(solid))


@pytest.mark.parametrize(
    ("point", "name", "at"),
    [
        (Point.REAR_AXLE, "click_rear_axle.svg", (102.6, 212.0)),
        (Point.FRONT_AXLE, "click_front_axle.svg", (274.2, 212.0)),
        (Point.BB, "click_bb.svg", (176.7, 223.7)),
        (Point.SADDLE_TOP, "click_saddle_top.svg", (141.7, 105.5)),
        (Point.SADDLE_NOSE, "click_saddle_nose.svg", (157.2, 105.9)),
        (Point.BAR, "click_bar.svg", (268.0, 121.7)),
    ],
)
def test_each_calibration_example_circles_its_own_point(
    point: Point, name: str, at: tuple[float, float]
) -> None:  # AC-46: the drawn bike's points, scaled into the page
    assert click_example(point) == ILLUSTRATIONS / name
    x, y = accent_dot(click_example(point))
    assert abs(x - at[0]) < 3 and abs(y - at[1]) < 3, (x, y)


def test_a_guides_dialog_shows_that_guides_drawing(tmp_path: Path) -> None:
    assert {name: guide.illustration for name, guide in GUIDES.items()} == {
        "height_mm": "height",
        "inseam_mm": "inseam",
        "hip_width_mm": "hip_width",
        "test_power_w": "power",
        "stem_length_mm": "stem_length",
        "stem_angle_deg": "stem_angle",
        "spacer_stack_mm": "spacer_stack",
        "crank_length_mm": "crank_length",
        "wheelbase_mm": "wheelbase",
        "camera_distance_mm": "camera_distance",
        "tape_saddle_height_mm": "tape_check",
        "tape_setback_mm": "tape_check",
    }
    parent = QWidget()  # Qt deletes the dialog with its parent
    dialog = GuideDialog(GUIDES["inseam_mm"], parent)
    shown = dialog.picture.grab().toImage().convertToFormat(QImage.Format.Format_RGB32)
    expected = QImage(shown.size(), QImage.Format.Format_RGB32)
    expected.fill(Qt.GlobalColor.white)
    painter = QPainter(expected)
    QSvgRenderer(str(ILLUSTRATIONS / "inseam.svg")).render(painter)
    painter.end()

    assert shown.size().toTuple() == (400, 300)
    assert shown == expected
