import math
import shutil
import uuid
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from bikefit.analysis import analyze
from bikefit.bike import Bike
from bikefit.calibration import Calibration
from bikefit.errors import SetupError, StorageError
from bikefit.metrics import Metric, Summary, summarize
from bikefit.presets import load_preset
from bikefit.profile import Profile
from bikefit.report import render_report
from bikefit.strokes import median_cadence_rpm
from bikefit.tracking import Side, Tracker, TrackerInfo
from bikefit.video import Clip

type TrackerFactory = Callable[[Side], AbstractContextManager[Tracker]]
type Progress = Callable[[int, int], None]


@dataclass(frozen=True, slots=True)
class Setup:
    """The manual fields of a test's setup snapshot (FR-5); None means not recorded.

    The measured fields (saddle height, setback, reach, drop) come from calibration clicks.
    """

    test_power_w: int
    """The ERG target the trainer held during capture."""
    stem_length_mm: float | None = None
    stem_angle_deg: float | None = None
    """Negative for a stem angled down."""
    spacer_stack_mm: float | None = None
    crank_length_mm: float | None = None
    saddle_model: str = ""
    notes: str = ""

    def __post_init__(self) -> None:
        if self.test_power_w <= 0:
            raise SetupError("test power is required")
        for label, value in (
            ("stem length", self.stem_length_mm),
            ("crank length", self.crank_length_mm),
        ):
            if value is not None and not (math.isfinite(value) and value > 0):
                raise SetupError(f"{label} must be above 0 mm")
        if self.spacer_stack_mm is not None and not (
            math.isfinite(self.spacer_stack_mm) and self.spacer_stack_mm >= 0
        ):
            raise SetupError("spacer stack can't be negative")
        if self.stem_angle_deg is not None and not (
            math.isfinite(self.stem_angle_deg) and -90 < self.stem_angle_deg < 90
        ):
            raise SetupError("stem angle must be between -90 and 90°")


@dataclass(frozen=True, slots=True)
class AnalysisRecord:
    """One analysis of a test's clip, with what produced it (FR-39)."""

    created_at: datetime
    tracker: TrackerInfo
    detected_strokes: int
    usable_strokes: int
    cadence_rpm: float | None
    """Median over usable strokes; None without any."""
    metrics: Mapping[Metric, Summary]
    """Empty without usable strokes."""
    report_html: str


@dataclass(frozen=True, slots=True)
class FitTest:
    bike_id: int
    created_at: datetime
    clip_name: str
    """The imported file's name, for the rider to recognise."""
    clip_file: str | None
    """The stored copy, inside the clips folder; None once deleted (FR-37)."""
    setup: Setup
    calibration: Calibration


def analyze_for_test(
    clip: Clip,
    bike: Bike,
    setup: Setup,
    calibration: Calibration,
    profile: Profile | None,
    presets_dir: Path,
    track_with: TrackerFactory,
    now: Callable[[], datetime],
    progress: Progress | None = None,
) -> AnalysisRecord:
    """Analyze a clip and render its report against the bike's preset and the rider's
    profile as they are now."""
    preset = load_preset(presets_dir, bike.preset)
    with track_with(bike.side) as tracker:
        analysis = analyze(clip, tracker, progress)
    per_stroke = [measured.metrics for measured in analysis.usable]
    cadence = median_cadence_rpm([measured.stroke for measured in analysis.usable])
    flags = () if profile is None else profile_flags(cadence, setup.test_power_w, profile)
    return AnalysisRecord(
        created_at=now(),
        tracker=analysis.tracker,
        detected_strokes=len(analysis.strokes),
        usable_strokes=len(analysis.usable),
        cadence_rpm=cadence,
        metrics=summarize(per_stroke) if per_stroke else {},
        report_html=render_report(clip, analysis, calibration, preset, flags),
    )


def profile_flags(cadence_rpm: float | None, test_power_w: int, profile: Profile) -> list[str]:
    """FR-22: a test ridden off the rider's usual cadence or power isn't comparable."""
    flags = []
    # Compare the cadence as the report shows it, so a flag never contradicts the number.
    if cadence_rpm is not None and abs(round(cadence_rpm) - profile.target_cadence_rpm) > 5:
        flags.append(
            f"Cadence {round(cadence_rpm)} rpm is more than 5 rpm off your "
            f"{profile.target_cadence_rpm} rpm target; joint angles change with cadence."
        )
    if abs(test_power_w - profile.test_power_w) > 5:
        flags.append(
            f"Test power {test_power_w} W is more than 5 W off your standard "
            f"{profile.test_power_w} W; joint angles change with effort."
        )
    return flags


def store_clip(source: Path, clips_dir: Path) -> str:
    """Copy a clip into the clips folder under a new name and return that name (FR-37).

    The copy is written under a temporary name first, so an interrupted copy never looks
    like a stored clip.
    """
    clips_dir.mkdir(parents=True, exist_ok=True)
    name = f"{uuid.uuid4().hex}{source.suffix.lower()}"
    partial = clips_dir / f"{name}.partial"
    try:
        shutil.copyfile(source, partial)
        partial.rename(clips_dir / name)
    except OSError as err:
        # A clip can be gigabytes: don't leave half of one behind on a full disk.
        partial.unlink(missing_ok=True)
        raise StorageError(f"can't store the clip: {err}") from err
    return name
