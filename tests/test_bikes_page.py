from pathlib import Path

import pytest
from PySide6.QtWidgets import QFormLayout, QLabel

from bikefit.app import BikesPage, MainWindow
from bikefit.bike import Bike, Geometry
from bikefit.presets import install_presets
from bikefit.storage import Storage
from bikefit.tracking import Side

pytestmark = pytest.mark.usefixtures("qapp")


@pytest.fixture
def presets(tmp_path: Path) -> Path:
    directory = tmp_path / "presets"
    install_presets(directory)
    return directory


def enter(page: BikesPage, name: str, side: Side, preset: str, **geometry: str) -> None:
    page.new_button.click()
    page.name.setText(name)
    page.side.setCurrentIndex(page.side.findData(side))
    page.preset.setCurrentIndex(page.preset.findData(preset))
    for field, text in geometry.items():
        page.geometry_fields[field].setText(text)
    page.save_button.click()


def listed(page: BikesPage) -> list[str]:
    return [page.bikes.item(i).text() for i in range(page.bikes.count())]


def test_two_bikes_are_listed_with_their_side_and_preset_after_a_restart(
    tmp_path: Path, presets: Path
) -> None:  # AC-2
    path = tmp_path / "bikefit.db"
    with Storage(path) as storage:
        window = MainWindow(storage, tmp_path)
        enter(window.bikes, "Terravox Evo", Side.LEFT, "gravel", stack_mm="582")
        assert window.bikes.status.text() == "Saved."
        enter(window.bikes, "Road", Side.RIGHT, "road-aggressive")
        window.close()

    with Storage(path) as storage:
        restarted = MainWindow(storage, tmp_path)  # keep a reference; Qt deletes the page with it
        assert listed(restarted.bikes) == [
            "Terravox Evo (left, gravel)",
            "Road (right, road-aggressive)",
        ]
        assert storage.load_bikes() == {
            1: Bike("Terravox Evo", Side.LEFT, "gravel", Geometry(stack_mm=582)),
            2: Bike("Road", Side.RIGHT, "road-aggressive", Geometry()),
        }


def test_geometry_takes_a_decimal_comma_and_leaves_empty_fields_unknown(
    tmp_path: Path, presets: Path
) -> None:  # FR-4
    with Storage(tmp_path / "bikefit.db") as storage:
        page = BikesPage(storage, presets)

        enter(page, "Small", Side.LEFT, "gravel", head_tube_angle_deg="69,5", reach_mm=" 383 ")

        assert storage.load_bikes()[1].geometry == Geometry(head_tube_angle_deg=69.5, reach_mm=383)


def test_selecting_a_bike_shows_it_and_saving_edits_it_in_place(
    tmp_path: Path, presets: Path
) -> None:  # FR-4
    with Storage(tmp_path / "bikefit.db") as storage:
        page = BikesPage(storage, presets)
        enter(page, "Terravox Evo", Side.LEFT, "gravel", wheelbase_mm="1067", bb_drop_mm="75")
        enter(page, "Road", Side.RIGHT, "road-aggressive")

        page.bikes.setCurrentRow(0)
        assert page.name.text() == "Terravox Evo"
        assert page.side.currentData() == Side.LEFT
        assert page.preset.currentData() == "gravel"
        assert page.geometry_fields["wheelbase_mm"].text() == "1067"
        assert page.geometry_fields["stack_mm"].text() == ""
        page.geometry_fields["wheelbase_mm"].setText("1068")
        page.save_button.click()

        assert storage.load_bikes()[1].geometry == Geometry(wheelbase_mm=1068, bb_drop_mm=75)
        assert listed(page) == ["Terravox Evo (left, gravel)", "Road (right, road-aggressive)"]
        assert page.bikes.currentRow() == 0


def test_new_bike_clears_the_form(tmp_path: Path, presets: Path) -> None:
    with Storage(tmp_path / "bikefit.db") as storage:
        page = BikesPage(storage, presets)
        enter(page, "Terravox Evo", Side.RIGHT, "gravel", stack_mm="582")

        page.new_button.click()

        assert page.name.text() == ""
        assert page.geometry_fields["stack_mm"].text() == ""
        assert page.bikes.currentItem() is None
        assert page.status.text() == ""


@pytest.mark.parametrize(
    ("name", "geometry", "message"),
    [
        ("", {}, "Not saved: name is required."),
        ("Bike", {"stack_mm": "58 cm"}, "Not saved: stack must be a number, not '58 cm'."),
        ("Bike", {"head_tube_angle_deg": "110"}, "Not saved: head tube angle must be between"),
        (
            "Bike",
            {"wheelbase_mm": "1.067"},
            "Not saved: wheelbase: write 1067 without a thousands separator, not '1.067'.",
        ),
        ("Bike", {"wheelbase_mm": "1,067"}, "Not saved: wheelbase: write 1067 without"),
    ],
)
def test_an_invalid_bike_is_not_saved_and_says_why(
    tmp_path: Path, presets: Path, name: str, geometry: dict[str, str], message: str
) -> None:
    with Storage(tmp_path / "bikefit.db") as storage:
        page = BikesPage(storage, presets)

        enter(page, name, Side.LEFT, "gravel", **geometry)

        assert page.status.text().startswith(message)
        assert storage.load_bikes() == {}


def test_a_second_bike_with_the_same_name_is_not_saved(tmp_path: Path, presets: Path) -> None:
    with Storage(tmp_path / "bikefit.db") as storage:
        page = BikesPage(storage, presets)
        enter(page, "Terravox Evo", Side.LEFT, "gravel")

        enter(page, "Terravox Evo", Side.RIGHT, "gravel")

        assert page.status.text() == "Not saved: a bike named 'Terravox Evo' already exists."
        assert listed(page) == ["Terravox Evo (left, gravel)"]


def test_a_bike_keeps_a_preset_whose_file_was_removed(tmp_path: Path, presets: Path) -> None:
    with Storage(tmp_path / "bikefit.db") as storage:
        storage.add_bike(Bike("Old", Side.LEFT, "track", Geometry()))
        page = BikesPage(storage, presets)

        page.bikes.setCurrentRow(0)
        page.save_button.click()

        assert page.preset.currentText() == "track (file missing)"
        assert storage.load_bikes()[1].preset == "track"


def test_geometry_fields_are_labelled_with_their_units(tmp_path: Path, presets: Path) -> None:
    with Storage(tmp_path / "bikefit.db") as storage:
        page = BikesPage(storage, presets)
        (form,) = page.findChildren(QFormLayout)
        labels = [form.labelForField(box) for box in page.geometry_fields.values()]

    assert all(isinstance(label, QLabel) for label in labels)
    texts = [label.text() for label in labels if isinstance(label, QLabel)]

    assert texts == [
        "Stack (mm)",
        "Reach (mm)",
        "Seat tube angle (°)",
        "Head tube angle (°)",
        "Head tube length (mm)",
        "Wheelbase (mm)",
        "BB drop (mm)",
        "Seat tube length (mm)",
        "Fork rake/offset (mm)",
    ]


def test_saving_again_after_adding_edits_the_same_bike(tmp_path: Path, presets: Path) -> None:
    with Storage(tmp_path / "bikefit.db") as storage:
        page = BikesPage(storage, presets)
        enter(page, "Teravox", Side.LEFT, "gravel")

        page.name.setText("Terravox Evo")
        page.save_button.click()

        assert storage.load_bikes() == {1: Bike("Terravox Evo", Side.LEFT, "gravel", Geometry())}
        assert listed(page) == ["Terravox Evo (left, gravel)"]
