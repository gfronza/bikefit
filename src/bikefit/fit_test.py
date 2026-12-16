import shutil
import uuid
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path

from bikefit.analysis import analyze
from bikefit.bar_position import Cockpit
from bikefit.bike import Bike
from bikefit.calibration import Calibration
from bikefit.claude import ClientFactory, Outcome, client_for
from bikefit.comparison import FitTestSummary
from bikefit.errors import StorageError
from bikefit.kops import kops_geometry
from bikefit.metrics import Metric, Summary, summarize
from bikefit.position import RiderPosition
from bikefit.presets import load_preset
from bikefit.profile import Profile
from bikefit.recommendations import Recommendations, fit_facts, recommend
from bikefit.report import render_report
from bikefit.setup_snapshot import Setup
from bikefit.strokes import median_cadence_rpm
from bikefit.tracking import Side, Tracker, TrackerInfo
from bikefit.video import Clip

type TrackerFactory = Callable[[Side], AbstractContextManager[Tracker]]
type Progress = Callable[[int, int], None]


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
    """Without Claude's recommendations, which `complete_report` adds when it's shown."""
    recommendations: Recommendations | None = None
    """None until Claude has answered for this analysis (FR-34)."""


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
    position: RiderPosition | None = None
    """Where the rider sat and held the bar, from a guided capture (FR-13 amendment)."""


def analyze_for_test(
    clip: Clip,
    bike: Bike,
    setup: Setup,
    calibration: Calibration,
    profile: Profile | None,
    previous: FitTestSummary | None,
    presets_dir: Path,
    track_with: TrackerFactory,
    now: Callable[[], datetime],
    progress: Progress | None = None,
    clip_name: str | None = None,
    same_setup: Sequence[FitTestSummary] = (),
) -> AnalysisRecord:
    """Analyze a clip and render its report against the bike's preset and the rider's
    profile as they are now, compared with the bike's previous test if there is one and
    combined with `same_setup`, the latest tests at this setup.

    A stored clip has a generated file name; `clip_name` is the one the rider knows it by.
    """
    preset = load_preset(presets_dir, bike.preset)
    kops = kops_geometry(calibration, setup, profile, (clip.width, clip.height))
    with track_with(bike.side) as tracker:
        analysis = analyze(clip, tracker, progress, calibration.tilt_deg, kops)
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
        report_html=render_report(
            clip,
            analysis,
            calibration,
            preset,
            flags,
            setup=setup,
            previous=previous,
            same_setup=same_setup,
            clip_name=clip_name,
            profile=profile,
        ),
    )


def recommend_for(
    record: AnalysisRecord,
    bike: Bike,
    setup: Setup,
    calibration: Calibration,
    profile: Profile | None,
    presets_dir: Path,
    model: str,
    now: Callable[[], datetime],
    make_client: ClientFactory = client_for,
    same_setup: Sequence[FitTestSummary] = (),
) -> Outcome[Recommendations]:
    """FR-29: Claude's recommendations for an analysis, or why there are none, from its
    medians combined with `same_setup`, the latest tests at this setup."""
    if not record.metrics:
        return Outcome(None, "no usable strokes to base them on", ())
    facts = fit_facts(
        record.metrics,
        load_preset(presets_dir, bike.preset),
        setup,
        calibration.measurements,
        bike.geometry,
        profile,
        record.cadence_rpm,
        record.usable_strokes,
        same_setup,
    )
    outcome = recommend(facts, model, now, make_client)
    if outcome.value is None or (bar := outcome.value.bar) is None:
        return outcome
    # Keep what the solver needs, so the report can place the bar without the bike or test.
    placed = replace(
        bar, head_tube_angle_deg=bike.geometry.head_tube_angle_deg, current=cockpit(setup)
    )
    return replace(outcome, value=replace(outcome.value, bar=placed))


def cockpit(setup: Setup) -> Cockpit | None:
    """The test's stem and spacers, or None when any wasn't recorded."""
    if (
        setup.stem_length_mm is None
        or setup.stem_angle_deg is None
        or setup.spacer_stack_mm is None
    ):
        return None
    return Cockpit(setup.stem_length_mm, setup.stem_angle_deg, setup.spacer_stack_mm)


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
