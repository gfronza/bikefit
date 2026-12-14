import sqlite3
from pathlib import Path

import pytest

from bikefit import storage
from bikefit.bike import Bike, Geometry
from bikefit.errors import ProfileError, StorageError
from bikefit.profile import Discipline, Profile
from bikefit.storage import Storage
from bikefit.tracking import Side

PROFILE = Profile(
    height_mm=1700,
    inseam_mm=800,
    target_cadence_rpm=90,
    test_power_w=180,
    discipline=Discipline.GRAVEL,
    flexibility_notes="Fictional: stiff; can't reach the floor.",
    injury_notes="Fictional: sore — 'quoted' text for the test.",
)


def test_a_fresh_database_has_no_profile(tmp_path: Path) -> None:
    with Storage(tmp_path / "data" / "bikefit.db") as storage:
        assert storage.load_profile() is None


def test_the_profile_survives_reopening_the_database(tmp_path: Path) -> None:  # AC-1
    path = tmp_path / "bikefit.db"
    with Storage(path) as storage:
        storage.save_profile(PROFILE)

    with Storage(path) as storage:
        assert storage.load_profile() == PROFILE


def test_saving_again_replaces_the_one_profile(tmp_path: Path) -> None:
    path = tmp_path / "bikefit.db"
    changed = Profile(1800, 850, 95, 200, Discipline.ROAD, "", "")
    with Storage(path) as storage:
        storage.save_profile(PROFILE)
        storage.save_profile(changed)

    with Storage(path) as storage:
        assert storage.load_profile() == changed
    assert sqlite3.connect(path).execute("SELECT COUNT(*) FROM profile").fetchone() == (1,)


def test_refuses_a_database_from_a_newer_bikefit(tmp_path: Path) -> None:
    path = tmp_path / "bikefit.db"
    Storage(path).close()
    with sqlite3.connect(path) as db:
        db.execute("PRAGMA user_version = 99")

    with pytest.raises(StorageError, match="schema version 99"):
        Storage(path)


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"height_mm": 0}, "height is required"),
        ({"inseam_mm": 0}, "inseam is required"),
        ({"target_cadence_rpm": 0}, "target cadence is required"),
        ({"test_power_w": 0}, "standard test power is required"),
        ({"inseam_mm": 1700}, "inseam must be shorter than height"),
    ],
)
def test_rejects_incomplete_or_impossible_profiles(changes: dict[str, int], message: str) -> None:
    fields = {
        "height_mm": 1700,
        "inseam_mm": 800,
        "target_cadence_rpm": 90,
        "test_power_w": 180,
    } | changes
    with pytest.raises(ProfileError, match=message):
        Profile(**fields, discipline=Discipline.ROAD, flexibility_notes="", injury_notes="")


def test_a_failed_migration_leaves_no_part_of_itself_behind(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "bikefit.db"
    Storage(path).close()
    shipped = len(storage.MIGRATIONS)
    broken = ("CREATE TABLE added (x)", "INSERT INTO missing VALUES (1)")
    monkeypatch.setattr("bikefit.storage.MIGRATIONS", (*storage.MIGRATIONS, broken))

    with pytest.raises(sqlite3.OperationalError, match="no such table: missing"):
        Storage(path)

    with sqlite3.connect(path) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (shipped,)
        tables = {name for (name,) in db.execute("SELECT name FROM sqlite_master")}
    assert "added" not in tables


def test_a_failed_save_raises_instead_of_passing_silently(tmp_path: Path) -> None:
    path = tmp_path / "bikefit.db"
    Storage(path).close()
    path.chmod(0o444)

    with Storage(path) as read_only, pytest.raises(StorageError, match="can't save the profile"):
        read_only.save_profile(PROFILE)


# Sense Terravox Evo, size M, from the manufacturer's table.
TERRAVOX = Bike(
    name="Terravox Evo",
    side=Side.LEFT,
    preset="gravel",
    geometry=Geometry(
        stack_mm=582,
        reach_mm=403,
        seat_tube_angle_deg=74,
        head_tube_angle_deg=70,
        head_tube_length_mm=140,
        wheelbase_mm=1067,
        bb_drop_mm=75,
        seat_tube_length_mm=510,
        fork_offset_mm=42,
    ),
)
ROAD = Bike("Road", Side.RIGHT, "road-aggressive", Geometry(stack_mm=550.5, wheelbase_mm=990))


def test_bikes_survive_reopening_the_database(tmp_path: Path) -> None:  # AC-2
    path = tmp_path / "bikefit.db"
    with Storage(path) as storage:
        first = storage.add_bike(TERRAVOX)
        second = storage.add_bike(ROAD)

    with Storage(path) as storage:
        assert storage.load_bikes() == {first: TERRAVOX, second: ROAD}


def test_editing_a_bike_changes_only_that_bike(tmp_path: Path) -> None:  # FR-4
    edited = Bike("Terravox Evo M", Side.RIGHT, "road-endurance", Geometry(reach_mm=413))
    with Storage(tmp_path / "bikefit.db") as storage:
        terravox = storage.add_bike(TERRAVOX)
        road = storage.add_bike(ROAD)

        storage.update_bike(terravox, edited)

        assert storage.load_bikes() == {terravox: edited, road: ROAD}


def test_bike_names_are_unique(tmp_path: Path) -> None:
    with Storage(tmp_path / "bikefit.db") as storage:
        storage.add_bike(TERRAVOX)
        road = storage.add_bike(ROAD)

        with pytest.raises(StorageError, match="a bike named 'Terravox Evo' already exists"):
            storage.add_bike(TERRAVOX)
        with pytest.raises(StorageError, match="a bike named 'Terravox Evo' already exists"):
            storage.update_bike(road, TERRAVOX)
        assert storage.load_bikes()[road] == ROAD


def test_a_profile_only_database_gains_bikes_when_reopened(tmp_path: Path) -> None:
    path = tmp_path / "bikefit.db"
    with sqlite3.connect(path) as db:
        for statement in storage.MIGRATIONS[0]:
            db.execute(statement)
        db.execute("PRAGMA user_version = 1")
        db.execute("INSERT INTO profile VALUES (1, 1700, 800, 90, 180, 'gravel', '', '')")

    with Storage(path) as reopened:
        assert reopened.load_profile() == Profile(1700, 800, 90, 180, Discipline.GRAVEL, "", "")
        assert reopened.add_bike(TERRAVOX) == 1


def test_a_failed_bike_save_raises_instead_of_passing_silently(tmp_path: Path) -> None:
    path = tmp_path / "bikefit.db"
    with Storage(path) as writable:
        terravox = writable.add_bike(TERRAVOX)
    path.chmod(0o444)

    with Storage(path) as read_only:
        with pytest.raises(StorageError, match="can't save Road: attempt to write a readonly"):
            read_only.add_bike(ROAD)
        with pytest.raises(StorageError, match="can't save Road: attempt to write a readonly"):
            read_only.update_bike(terravox, ROAD)
