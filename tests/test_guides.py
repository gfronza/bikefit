from pathlib import Path

import pytest
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication, QToolButton, QWidget

from bikefit.app import ProfilePage
from bikefit.calibration import Point
from bikefit.guide_widgets import CameraSetupGuide, GuideDialog
from bikefit.guides import CAMERA_SETUP, GUIDES, ILLUSTRATIONS
from bikefit.storage import Storage

pytestmark = pytest.mark.usefixtures("qapp")


def test_every_guided_measurement_has_a_complete_guide() -> None:  # AC-45
    assert set(GUIDES) == {
        "height_mm",
        "inseam_mm",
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
        assert set(buttons) == {"height_mm", "inseam_mm", "test_power_w"}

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
