import dataclasses
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

from bikefit import storage
from bikefit.bike import Bike, Geometry
from bikefit.calibration import Calibration, Point
from bikefit.errors import ProfileError, StorageError
from bikefit.fit_test import AnalysisRecord, FitTest
from bikefit.metrics import Metric, Summary
from bikefit.position import RiderPosition
from bikefit.profile import Discipline, Profile
from bikefit.setup_snapshot import Setup
from bikefit.storage import Storage
from bikefit.tracking import Side, TrackerInfo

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
        ({"hip_width_mm": -300}, "hip width must be above 0 mm"),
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


def test_a_profile_saved_before_hip_width_loads_without_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "bikefit.db"
    with monkeypatch.context() as patched:
        hip_width = storage.MIGRATIONS.index(
            ("ALTER TABLE profile ADD COLUMN hip_width_mm INTEGER",)
        )
        patched.setattr("bikefit.storage.MIGRATIONS", storage.MIGRATIONS[:hip_width])
        Storage(path).close()
    with sqlite3.connect(path) as db:
        db.execute("INSERT INTO profile VALUES (1, 1700, 800, 90, 180, 'gravel', '', '')")

    with Storage(path) as opened:
        profile = opened.load_profile()

    assert profile is not None
    assert (profile.height_mm, profile.hip_width_mm) == (1700, None)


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


CALIBRATION = Calibration(
    points={point: (10.0 * i, 50.5) for i, point in enumerate(Point)},
    wheelbase_mm=1067,
    frame_s=1.25,
)
SETUP = Setup(
    test_power_w=180,
    stem_length_mm=100,
    stem_angle_deg=-6,
    spacer_stack_mm=15,
    crank_length_mm=172.5,
    saddle_model="Fizik Argo",
    notes="New cleats.",
    camera_distance_mm=3150,
)
ANALYSIS = AnalysisRecord(
    created_at=datetime(2026, 12, 14, 9, 35, tzinfo=UTC),
    tracker=TrackerInfo("mediapipe", "heavy", "1.4.0", {"side": "left"}),
    detected_strokes=57,
    usable_strokes=47,
    cadence_rpm=65.8,
    metrics={Metric.KNEE_BDC: Summary(154.5, 2.9), Metric.ANKLE_RANGE: Summary(28.2, 3.3)},
    report_html="<!DOCTYPE html><p>report</p>",
)


def a_test(bike_id: int, setup: Setup = SETUP, clip_file: str | None = "abc.mov") -> FitTest:
    return FitTest(
        bike_id=bike_id,
        created_at=datetime(2026, 12, 14, 9, 30, tzinfo=UTC),
        clip_name="IMG_3069.MOV",
        clip_file=clip_file,
        setup=setup,
        calibration=CALIBRATION,
    )


def test_correcting_a_missing_tests_setup_fails(tmp_path: Path) -> None:
    with (
        Storage(tmp_path / "bikefit.db") as storage,
        pytest.raises(StorageError, match="there's no test 7"),
    ):
        storage.correct_setup(7, SETUP)


def test_a_test_and_its_analysis_survive_reopening_the_database(tmp_path: Path) -> None:
    path = tmp_path / "bikefit.db"
    with Storage(path) as storage:
        bike = storage.add_bike(TERRAVOX)
        test_id = storage.add_test(a_test(bike), ANALYSIS)

    with Storage(path) as storage:
        assert storage.load_tests(bike) == {test_id: a_test(bike)}
        assert storage.latest_analysis(test_id) == ANALYSIS


def test_a_guided_tests_rider_position_round_trips(tmp_path: Path) -> None:
    path = tmp_path / "bikefit.db"
    test = dataclasses.replace(a_test(0), position=RiderPosition(-30.5, -15.0, None))
    with Storage(path) as storage:
        test = dataclasses.replace(test, bike_id=storage.add_bike(TERRAVOX))
        test_id = storage.add_test(test, ANALYSIS)

    with Storage(path) as storage:
        assert storage.load_tests(test.bike_id)[test_id].position == test.position


def test_a_test_without_usable_strokes_or_a_stored_clip_round_trips(tmp_path: Path) -> None:
    with Storage(tmp_path / "bikefit.db") as storage:
        bike = storage.add_bike(TERRAVOX)
        bare = Setup(test_power_w=200)
        nothing = AnalysisRecord(
            ANALYSIS.created_at, ANALYSIS.tracker, 3, 0, None, {}, "<p>none</p>"
        )
        test_id = storage.add_test(a_test(bike, bare, clip_file=None), nothing)

        assert storage.load_tests(bike) == {test_id: a_test(bike, bare, clip_file=None)}
        assert storage.latest_analysis(test_id) == nothing


def test_the_next_test_starts_from_the_same_bikes_last_setup(tmp_path: Path) -> None:  # AC-6
    with Storage(tmp_path / "bikefit.db") as storage:
        terravox = storage.add_bike(TERRAVOX)
        road = storage.add_bike(ROAD)
        assert storage.last_setup(terravox) is None
        storage.add_test(a_test(terravox, Setup(180, stem_length_mm=90)), ANALYSIS)
        storage.add_test(a_test(terravox, Setup(185, stem_length_mm=100)), ANALYSIS)
        storage.add_test(a_test(road, Setup(200, stem_length_mm=120)), ANALYSIS)

        assert storage.last_setup(terravox) == Setup(185, stem_length_mm=100)
        assert storage.last_setup(road) == Setup(200, stem_length_mm=120)
        assert list(storage.load_tests(terravox)) == [1, 2]


def test_a_test_whose_analysis_fails_to_save_leaves_nothing_behind(tmp_path: Path) -> None:
    not_json = TrackerInfo("x", "y", "z", {"side": object()})  # type: ignore[dict-item]  # on purpose
    unsavable = dataclasses.replace(ANALYSIS, tracker=not_json)
    with Storage(tmp_path / "bikefit.db") as storage:
        bike = storage.add_bike(TERRAVOX)

        with pytest.raises(TypeError):
            storage.add_test(a_test(bike), unsavable)

        assert storage.load_tests(bike) == {}


def test_a_failed_test_save_raises_instead_of_passing_silently(tmp_path: Path) -> None:
    path = tmp_path / "bikefit.db"
    with Storage(path) as writable:
        bike = writable.add_bike(TERRAVOX)
    path.chmod(0o444)

    with Storage(path) as read_only, pytest.raises(StorageError, match="can't save the test"):
        read_only.add_test(a_test(bike), ANALYSIS)


def test_a_new_analysis_version_keeps_the_earlier_ones(tmp_path: Path) -> None:  # AC-36
    path = tmp_path / "bikefit.db"
    newer = dataclasses.replace(
        ANALYSIS,
        created_at=datetime(2026, 12, 20, 8, 0, tzinfo=UTC),
        tracker=TrackerInfo("mediapipe", "full", "1.5.0", {"side": "left", "smoothing": "on"}),
        usable_strokes=50,
        report_html="<!DOCTYPE html><p>again</p>",
    )
    with Storage(path) as storage:
        bike = storage.add_bike(TERRAVOX)
        test_id = storage.add_test(a_test(bike), ANALYSIS)
        other = storage.add_test(a_test(bike), ANALYSIS)

        storage.add_analysis(test_id, newer)

    with Storage(path) as storage:
        assert storage.analyses(test_id) == [ANALYSIS, newer]
        assert storage.latest_analysis(test_id) == newer
        assert storage.analyses(other) == [ANALYSIS]


def test_a_failed_analysis_save_raises_instead_of_passing_silently(tmp_path: Path) -> None:
    path = tmp_path / "bikefit.db"
    with Storage(path) as writable:
        test_id = writable.add_test(a_test(writable.add_bike(TERRAVOX)), ANALYSIS)
    path.chmod(0o444)

    with (
        Storage(path) as read_only,
        pytest.raises(StorageError, match=f"can't save the analysis of test {test_id}"),
    ):
        read_only.add_analysis(test_id, ANALYSIS)
