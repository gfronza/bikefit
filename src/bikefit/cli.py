import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from bikefit.analysis import analyze
from bikefit.errors import BikefitError
from bikefit.mediapipe_tracker import MediaPipeTracker
from bikefit.report import render_report
from bikefit.tracking import Side
from bikefit.video import read_clip


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="bikefit")
    commands = parser.add_subparsers(dest="command", required=True)
    analyze_cmd = commands.add_parser("analyze", help="analyze a clip and write an HTML report")
    analyze_cmd.add_argument("clip", type=Path, help="MOV or MP4 file")
    analyze_cmd.add_argument(
        "--side", type=Side, choices=list(Side), required=True, help="side of the rider filmed"
    )
    args = parser.parse_args(argv)

    try:
        clip = read_clip(args.clip)
        with MediaPipeTracker(args.side) as tracker:
            analysis = analyze(clip, tracker)
    except BikefitError as err:
        print(f"bikefit: {err}", file=sys.stderr)
        return 1
    report_path = args.clip.with_suffix(".html")
    report_path.write_text(render_report(clip, analysis), encoding="utf-8")
    print(report_path)
    return 0
