import sqlite3
from pathlib import Path

import pytest

from bikefit import storage
from bikefit.errors import ProfileError, StorageError
from bikefit.profile import Discipline, Profile
from bikefit.storage import Storage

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
    broken = ("CREATE TABLE added (x)", "INSERT INTO missing VALUES (1)")
    monkeypatch.setattr("bikefit.storage.MIGRATIONS", (*storage.MIGRATIONS, broken))

    with pytest.raises(sqlite3.OperationalError, match="no such table: missing"):
        Storage(path)

    with sqlite3.connect(path) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (1,)
        tables = {name for (name,) in db.execute("SELECT name FROM sqlite_master")}
    assert "added" not in tables


def test_a_failed_save_raises_instead_of_passing_silently(tmp_path: Path) -> None:
    path = tmp_path / "bikefit.db"
    Storage(path).close()
    path.chmod(0o444)

    with Storage(path) as read_only, pytest.raises(StorageError, match="can't save the profile"):
        read_only.save_profile(PROFILE)
