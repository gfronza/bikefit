import sqlite3
from dataclasses import astuple, fields
from pathlib import Path
from types import TracebackType
from typing import Self

from bikefit.bike import Bike, Geometry
from bikefit.errors import StorageError
from bikefit.profile import Discipline, Profile
from bikefit.tracking import Side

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
)
GEOMETRY_COLUMNS = ", ".join(field.name for field in fields(Geometry))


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
                " flexibility_notes, injury_notes FROM profile"
            ).fetchone()
        if row is None:
            return None
        height, inseam, cadence, power, discipline, flexibility, injury = row
        return Profile(height, inseam, cadence, power, Discipline(discipline), flexibility, injury)

    def save_profile(self, profile: Profile) -> None:
        try:
            self._write_profile(profile)
        except sqlite3.Error as err:
            raise StorageError(f"can't save the profile: {err}") from err

    def _write_profile(self, profile: Profile) -> None:
        with self._db:
            self._db.execute(
                "INSERT OR REPLACE INTO profile VALUES (1, ?, ?, ?, ?, ?, ?, ?)",
                (
                    profile.height_mm,
                    profile.inseam_mm,
                    profile.target_cadence_rpm,
                    profile.test_power_w,
                    profile.discipline.value,
                    profile.flexibility_notes,
                    profile.injury_notes,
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
