import argparse
import math
import sys
from collections.abc import Sequence
from pathlib import Path

from bikefit.analysis import analyze
from bikefit.calibration import (
    Calibration,
    calibration_path,
    load_calibration,
    save_calibration,
)
from bikefit.calibration_view import click_points
from bikefit.errors import BikefitError
from bikefit.mediapipe_tracker import MediaPipeTracker
from bikefit.presets import load_preset
from bikefit.report import render_report
from bikefit.storage import DATA_DIR
from bikefit.tracking import Side
from bikefit.video import frame_at, read_clip


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="bikefit")
    commands = parser.add_subparsers(dest="command", required=True)
    analyze_cmd = commands.add_parser("analyze", help="analyze a clip and write an HTML report")
    analyze_cmd.add_argument("clip", type=Path, help="MOV or MP4 file")
    analyze_cmd.add_argument(
        "--side", type=Side, choices=list(Side), required=True, help="side of the rider filmed"
    )
    analyze_cmd.add_argument(
        "--preset",
        metavar="NAME",
        help="classify metrics against this target preset, e.g. road-endurance",
    )
    calibrate_cmd = commands.add_parser(
        "calibrate", help="click the six calibration points on a still frame of a clip"
    )
    calibrate_cmd.add_argument("clip", type=Path, help="MOV or MP4 file")
    calibrate_cmd.add_argument(
        "--wheelbase", type=float, required=True, metavar="MM", help="the bike's wheelbase in mm"
    )
    calibrate_cmd.add_argument(
        "--at",
        type=float,
        default=0.0,
        metavar="SECONDS",
        help="time of the still frame; pick one where the bike is in full view (default 0)",
    )
    args = parser.parse_args(argv)

    try:
        if args.command == "calibrate":
            return _calibrate(args.clip, args.wheelbase, args.at)
        return _analyze(args.clip, args.side, args.preset)
    except BikefitError as err:
        print(f"bikefit: {err}", file=sys.stderr)
        return 1


def _analyze(clip_path: Path, side: Side, preset_name: str | None) -> int:
    clip = read_clip(clip_path)
    saved = calibration_path(clip_path)
    calibration = load_calibration(saved) if saved.exists() else None
    preset = None if preset_name is None else load_preset(DATA_DIR / "presets", preset_name)
    with MediaPipeTracker(side) as tracker:
        analysis = analyze(
            clip, tracker, road_tilt_deg=0.0 if calibration is None else calibration.tilt_deg
        )
    report_path = clip_path.with_suffix(".html")
    report_path.write_text(render_report(clip, analysis, calibration, preset), encoding="utf-8")
    print(report_path)
    return 0


def _calibrate(clip_path: Path, wheelbase_mm: float, at_s: float) -> int:
    if not (math.isfinite(wheelbase_mm) and wheelbase_mm > 0):
        print(f"bikefit: wheelbase must be positive, got {wheelbase_mm:g} mm", file=sys.stderr)
        return 1
    clip = read_clip(clip_path)
    frame_s, frame = frame_at(clip, at_s)
    points = click_points(frame)
    if points is None:
        print("bikefit: calibration window closed before saving; nothing saved", file=sys.stderr)
        return 1
    calibration = Calibration(points=points, wheelbase_mm=wheelbase_mm, frame_s=frame_s)
    path = calibration_path(clip_path)
    save_calibration(calibration, path)
    print(path)
    if calibration.level_warning is not None:
        print(calibration.level_warning)
    return 0
