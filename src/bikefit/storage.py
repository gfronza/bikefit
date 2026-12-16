import json
import sqlite3
from collections.abc import Mapping
from dataclasses import asdict, astuple, fields
from datetime import datetime
from pathlib import Path
from types import TracebackType
from typing import Any, Self

from bikefit.bike import Bike, Geometry
from bikefit.calibration import calibration_from_json, calibration_to_json
from bikefit.claude import DEFAULT_MODEL, ClaudeCall
from bikefit.errors import StorageError
from bikefit.fit_test import AnalysisRecord, FitTest
from bikefit.guided import Durations
from bikefit.metrics import Metric, Summary
from bikefit.position import position_from_json, position_to_json
from bikefit.profile import Discipline, Profile
from bikefit.recommendations import Recommendations, from_json, to_json
from bikefit.setup_snapshot import Setup
from bikefit.tracking import Side, TrackerInfo

DATA_DIR = Path.home() / "Library" / "Application Support" / "BikeFit"
DEFAULT_PATH = DATA_DIR / "bikefit.db"

# One entry per schema version, each applied in a single transaction with its version bump.
# Never edit a shipped one; append a new one.
MIGRATIONS: tuple[tuple[str, ...], ...] = (
    (
        """
    CREATE TABLE profile (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        height_mm INTEGER NOT NULL,
        inseam_mm INTEGER NOT NULL,
        target_cadence_rpm INTEGER NOT NULL,
        test_power_w INTEGER NOT NULL,
        discipline TEXT NOT NULL,
        flexibility_notes TEXT NOT NULL,
        injury_notes TEXT NOT NULL
    )
    """,
    ),
    (
        """
    CREATE TABLE bike (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL UNIQUE,
        side TEXT NOT NULL,
        preset TEXT NOT NULL,
        stack_mm REAL,
        reach_mm REAL,
        seat_tube_angle_deg REAL,
        head_tube_angle_deg REAL,
        head_tube_length_mm REAL,
        wheelbase_mm REAL,
        bb_drop_mm REAL,
        seat_tube_length_mm REAL,
        fork_offset_mm REAL
    )
    """,
    ),
    (
        """
    CREATE TABLE test (
        id INTEGER PRIMARY KEY,
        bike_id INTEGER NOT NULL REFERENCES bike (id),
        created_at TEXT NOT NULL,
        clip_name TEXT NOT NULL,
        clip_file TEXT,
        test_power_w INTEGER NOT NULL,
        stem_length_mm REAL,
        stem_angle_deg REAL,
        spacer_stack_mm REAL,
        crank_length_mm REAL,
        saddle_model TEXT NOT NULL,
        notes TEXT NOT NULL,
        calibration TEXT NOT NULL
    )
    """,
        """
    CREATE TABLE analysis (
        id INTEGER PRIMARY KEY,
        test_id INTEGER NOT NULL REFERENCES test (id),
        created_at TEXT NOT NULL,
        tracker TEXT NOT NULL,
        detected_strokes INTEGER NOT NULL,
        usable_strokes INTEGER NOT NULL,
        cadence_rpm REAL,
        metrics TEXT NOT NULL,
        report_html TEXT NOT NULL
    )
    """,
    ),
    (
        "CREATE TABLE setting (name TEXT PRIMARY KEY, value TEXT NOT NULL)",
        """
    CREATE TABLE claude_call (
        id INTEGER PRIMARY KEY,
        created_at TEXT NOT NULL,
        purpose TEXT NOT NULL,
        model TEXT NOT NULL,
        input_tokens INTEGER NOT NULL,
        output_tokens INTEGER NOT NULL
    )
    """,
    ),
    (
        "ALTER TABLE analysis ADD COLUMN recommendations TEXT",
        # Reports saved before recommendations get their slot, so regenerating fills them.
        "UPDATE analysis SET report_html = replace(report_html, '<h2>Key positions</h2>',"
        " '<!-- recommendations -->' || char(10) || '<h2>Key positions</h2>')",
    ),
    ("ALTER TABLE profile ADD COLUMN hip_width_mm INTEGER",),
    ("ALTER TABLE test ADD COLUMN camera_distance_mm REAL",),
    ("ALTER TABLE test ADD COLUMN position TEXT",),
)
GEOMETRY_COLUMNS = ", ".join(field.name for field in fields(Geometry))
SETUP_COLUMNS = ", ".join(field.name for field in fields(Setup))


class Storage:
    """The local SQLite database (FR-36)."""

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        # autocommit=False: DDL and PRAGMA user_version join the transaction, so a migration
        # and its version bump commit together or not at all.
        self._db = sqlite3.connect(path, autocommit=False)
        self._migrate()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        self._db.close()

    def load_profile(self) -> Profile | None:
        with self._db:  # ends the read transaction, so its lock doesn't outlive the read
            row = self._db.execute(
                "SELECT height_mm, inseam_mm, target_cadence_rpm, test_power_w, discipline,"
                " flexibility_notes, injury_notes, hip_width_mm FROM profile"
            ).fetchone()
        if row is None:
            return None
        height, inseam, cadence, power, discipline, flexibility, injury, hip_width = row
        return Profile(
            height, inseam, cadence, power, Discipline(discipline), flexibility, injury, hip_width
        )

    def save_profile(self, profile: Profile) -> None:
        try:
            self._write_profile(profile)
        except sqlite3.Error as err:
            raise StorageError(f"can't save the profile: {err}") from err

    def _write_profile(self, profile: Profile) -> None:
        with self._db:
            self._db.execute(
                "INSERT OR REPLACE INTO profile VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    profile.height_mm,
                    profile.inseam_mm,
                    profile.target_cadence_rpm,
                    profile.test_power_w,
                    profile.discipline.value,
                    profile.flexibility_notes,
                    profile.injury_notes,
                    profile.hip_width_mm,
                ),
            )

    def load_bikes(self) -> dict[int, Bike]:
        """Every bike by its id, in the order they were added."""
        with self._db:
            rows = self._db.execute(
                f"SELECT id, name, side, preset, {GEOMETRY_COLUMNS} FROM bike ORDER BY id"
            ).fetchall()
        return {
            bike_id: Bike(name, Side(side), preset, Geometry(*geometry))
            for bike_id, name, side, preset, *geometry in rows
        }

    def add_bike(self, bike: Bike) -> int:
        """Store a new bike and return its id."""
        placeholders = ", ".join("?" * (3 + len(fields(Geometry))))
        cursor = self._write_bike(
            f"INSERT INTO bike (name, side, preset, {GEOMETRY_COLUMNS}) VALUES ({placeholders})",
            bike,
        )
        assert cursor.lastrowid is not None
        return cursor.lastrowid

    def update_bike(self, bike_id: int, bike: Bike) -> None:
        assignments = ", ".join(f"{column} = ?" for column in ("name", "side", "preset"))
        geometry = ", ".join(f"{field.name} = ?" for field in fields(Geometry))
        self._write_bike(f"UPDATE bike SET {assignments}, {geometry} WHERE id = ?", bike, bike_id)

    def _write_bike(self, sql: str, bike: Bike, *extra: int) -> sqlite3.Cursor:
        values = (bike.name, bike.side.value, bike.preset, *astuple(bike.geometry), *extra)
        try:
            with self._db:
                return self._db.execute(sql, values)
        except sqlite3.IntegrityError as err:
            raise StorageError(f"a bike named {bike.name!r} already exists") from err
        except sqlite3.Error as err:
            raise StorageError(f"can't save {bike.name}: {err}") from err

    def add_test(self, test: FitTest, analysis: AnalysisRecord) -> int:
        """Store a test with its first analysis, both or neither, and return the test's id."""
        try:
            with self._db:
                cursor = self._db.execute(
                    f"INSERT INTO test (bike_id, created_at, clip_name, clip_file, {SETUP_COLUMNS},"
                    f" calibration, position) VALUES ({', '.join('?' * (6 + len(fields(Setup))))})",
                    (
                        test.bike_id,
                        test.created_at.isoformat(),
                        test.clip_name,
                        test.clip_file,
                        *astuple(test.setup),
                        calibration_to_json(test.calibration),
                        None if test.position is None else position_to_json(test.position),
                    ),
                )
                assert cursor.lastrowid is not None
                self._insert_analysis(cursor.lastrowid, analysis)
        except sqlite3.Error as err:
            raise StorageError(f"can't save the test: {err}") from err
        return cursor.lastrowid

    def add_analysis(self, test_id: int, analysis: AnalysisRecord) -> None:
        """Store a new analysis version of a test, keeping the earlier ones (FR-38)."""
        try:
            with self._db:
                self._insert_analysis(test_id, analysis)
        except sqlite3.Error as err:
            raise StorageError(f"can't save the analysis of test {test_id}: {err}") from err

    def _insert_analysis(self, test_id: int, analysis: AnalysisRecord) -> None:
        self._db.execute(
            "INSERT INTO analysis (test_id, created_at, tracker, detected_strokes,"
            " usable_strokes, cadence_rpm, metrics, report_html, recommendations)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                test_id,
                analysis.created_at.isoformat(),
                json.dumps(asdict(analysis.tracker)),
                analysis.detected_strokes,
                analysis.usable_strokes,
                analysis.cadence_rpm,
                json.dumps(
                    {m.name.lower(): [s.median, s.iqr] for m, s in analysis.metrics.items()}
                ),
                analysis.report_html,
                None if analysis.recommendations is None else to_json(analysis.recommendations),
            ),
        )

    def set_recommendations(self, test_id: int, recommendations: Recommendations) -> None:
        """FR-34: fill in the recommendations of a test's latest analysis, made later."""
        try:
            with self._db:
                updated = self._db.execute(
                    "UPDATE analysis SET recommendations = ? WHERE id ="
                    " (SELECT max(id) FROM analysis WHERE test_id = ?)",
                    (to_json(recommendations), test_id),
                ).rowcount
        except sqlite3.Error as err:
            raise StorageError(f"can't save the recommendations: {err}") from err
        if updated != 1:
            raise StorageError(f"test {test_id} has no analysis")

    def load_tests(self, bike_id: int) -> dict[int, FitTest]:
        """A bike's tests by id, oldest first."""
        with self._db:
            rows = self._db.execute(
                f"SELECT id, created_at, clip_name, clip_file, {SETUP_COLUMNS}, calibration,"
                " position FROM test WHERE bike_id = ? ORDER BY id",
                (bike_id,),
            ).fetchall()
        tests = {}
        for test_id, created_at, clip_name, clip_file, *setup, calibration, position in rows:
            tests[test_id] = FitTest(
                bike_id=bike_id,
                created_at=datetime.fromisoformat(created_at),
                clip_name=clip_name,
                clip_file=clip_file,
                setup=Setup(*setup),
                calibration=calibration_from_json(calibration, f"test {test_id}'s calibration"),
                position=None if position is None else position_from_json(position),
            )
        return tests

    def tests_with_clips(self) -> dict[int, datetime]:
        """When each test that still has a stored clip was made, by test id."""
        with self._db:
            rows = self._db.execute(
                "SELECT id, created_at FROM test WHERE clip_file IS NOT NULL ORDER BY id"
            ).fetchall()
        return {test_id: datetime.fromisoformat(created_at) for test_id, created_at in rows}

    def forget_clip(self, test_id: int) -> str | None:
        """Unlink a test from its stored clip and return the clip's file name, if it had one."""
        try:
            with self._db:
                row = self._db.execute(
                    "SELECT clip_file FROM test WHERE id = ?", (test_id,)
                ).fetchone()
                if row is None:
                    raise StorageError(f"there is no test {test_id}")
                self._db.execute("UPDATE test SET clip_file = NULL WHERE id = ?", (test_id,))
        except sqlite3.Error as err:
            raise StorageError(f"can't update test {test_id}: {err}") from err
        clip_file: str | None = row[0]
        return clip_file

    def correct_setup(self, test_id: int, setup: Setup) -> None:
        """FR-5 amendment: replace a saved test's manual fields; its analyses stay as made."""
        assignments = ", ".join(f"{field.name} = ?" for field in fields(Setup))
        try:
            with self._db:
                cursor = self._db.execute(
                    f"UPDATE test SET {assignments} WHERE id = ?", (*astuple(setup), test_id)
                )
        except sqlite3.Error as err:
            raise StorageError(f"can't correct the setup of test {test_id}: {err}") from err
        if cursor.rowcount != 1:
            raise StorageError(f"there's no test {test_id}")

    def last_setup(self, bike_id: int) -> Setup | None:
        """The setup of the bike's most recent test, to prefill the next one (FR-6)."""
        with self._db:
            row = self._db.execute(
                f"SELECT {SETUP_COLUMNS} FROM test WHERE bike_id = ? ORDER BY id DESC LIMIT 1",
                (bike_id,),
            ).fetchone()
        return None if row is None else Setup(*row)

    def latest_analysis(self, test_id: int) -> AnalysisRecord:
        if not (versions := self.analyses(test_id)):
            raise StorageError(f"test {test_id} has no analysis")
        return versions[-1]

    def analyses(self, test_id: int) -> list[AnalysisRecord]:
        """Every analysis version of a test, oldest first."""
        with self._db:
            rows = self._db.execute(
                "SELECT created_at, tracker, detected_strokes, usable_strokes, cadence_rpm,"
                " metrics, report_html, recommendations FROM analysis WHERE test_id = ?"
                " ORDER BY id",
                (test_id,),
            ).fetchall()
        return [_analysis(row) for row in rows]

    def model_id(self) -> str:
        """FR-41: the model every Claude call uses."""
        with self._db:
            row = self._db.execute("SELECT value FROM setting WHERE name = 'model_id'").fetchone()
        return DEFAULT_MODEL if row is None else str(row[0])

    def set_model_id(self, model: str) -> None:
        if not (model := model.strip()):
            raise StorageError("type a model ID")
        try:
            with self._db:
                self._db.execute(
                    "INSERT INTO setting (name, value) VALUES ('model_id', ?)"
                    " ON CONFLICT (name) DO UPDATE SET value = excluded.value",
                    (model,),
                )
        except sqlite3.Error as err:
            raise StorageError(f"can't save the model ID: {err}") from err

    def durations(self) -> Durations:
        """FR-13: the guided test's warm-up and capture lengths."""
        with self._db:
            rows = dict(
                self._db.execute(
                    "SELECT name, value FROM setting WHERE name IN ('warm_up_s', 'capture_s')"
                ).fetchall()
            )
        default = Durations()
        return Durations(
            warm_up_s=int(rows.get("warm_up_s", default.warm_up_s)),
            capture_s=int(rows.get("capture_s", default.capture_s)),
        )

    def set_durations(self, durations: Durations) -> None:
        try:
            with self._db:
                self._db.executemany(
                    "INSERT INTO setting (name, value) VALUES (?, ?)"
                    " ON CONFLICT (name) DO UPDATE SET value = excluded.value",
                    [("warm_up_s", durations.warm_up_s), ("capture_s", durations.capture_s)],
                )
        except sqlite3.Error as err:
            raise StorageError(f"can't save the durations: {err}") from err

    def typical_ranges(self) -> dict[str, tuple[float, float]]:
        """FR-45: the typical ranges the rider changed, as (low, high) by guide name."""
        with self._db:
            row = self._db.execute(
                "SELECT value FROM setting WHERE name = 'typical_ranges'"
            ).fetchone()
        if row is None:
            return {}
        return {name: (low, high) for name, (low, high) in json.loads(row[0]).items()}

    def set_typical_ranges(self, changed: Mapping[str, tuple[float, float]]) -> None:
        """Replace every changed range; an empty mapping restores all the defaults."""
        try:
            with self._db:
                self._db.execute(
                    "INSERT INTO setting (name, value) VALUES ('typical_ranges', ?)"
                    " ON CONFLICT (name) DO UPDATE SET value = excluded.value",
                    (json.dumps(changed),),
                )
        except sqlite3.Error as err:
            raise StorageError(f"can't save the typical ranges: {err}") from err

    def add_claude_call(self, call: ClaudeCall) -> None:
        try:
            with self._db:
                self._db.execute(
                    "INSERT INTO claude_call"
                    " (created_at, purpose, model, input_tokens, output_tokens)"
                    " VALUES (?, ?, ?, ?, ?)",
                    (
                        call.created_at.isoformat(),
                        call.purpose,
                        call.model,
                        call.input_tokens,
                        call.output_tokens,
                    ),
                )
        except sqlite3.Error as err:
            raise StorageError(f"can't record the Claude call: {err}") from err

    def claude_calls(self) -> list[ClaudeCall]:
        """Every Claude call made, oldest first (FR-35)."""
        with self._db:
            rows = self._db.execute(
                "SELECT created_at, purpose, model, input_tokens, output_tokens"
                " FROM claude_call ORDER BY id"
            ).fetchall()
        return [
            ClaudeCall(datetime.fromisoformat(created_at), purpose, model, inputs, outputs)
            for created_at, purpose, model, inputs, outputs in rows
        ]

    def _migrate(self) -> None:
        (version,) = self._db.execute("PRAGMA user_version").fetchone()
        if version > len(MIGRATIONS):
            raise StorageError(
                f"the database is at schema version {version}, newer than this BikeFit "
                f"({len(MIGRATIONS)}); update BikeFit to open it"
            )
        for number, statements in enumerate(MIGRATIONS[version:], start=version + 1):
            with self._db:
                for statement in statements:
                    self._db.execute(statement)
                self._db.execute(f"PRAGMA user_version = {number}")


def _analysis(row: tuple[Any, ...]) -> AnalysisRecord:
    created_at, tracker, detected, usable, cadence, metrics, report_html, recommendations = row
    return AnalysisRecord(
        created_at=datetime.fromisoformat(created_at),
        tracker=TrackerInfo(**json.loads(tracker)),
        detected_strokes=detected,
        usable_strokes=usable,
        cadence_rpm=cadence,
        metrics={
            Metric[name.upper()]: Summary(median, iqr)
            for name, (median, iqr) in json.loads(metrics).items()
        },
        report_html=report_html,
        recommendations=None if recommendations is None else from_json(recommendations),
    )
