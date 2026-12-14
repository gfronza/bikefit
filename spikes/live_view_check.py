"""AC-12 check: run the live view on the real iPhone feed and print what NFR-1 measures.

Usage: uv run python spikes/live_view_check.py [--seconds S] [--side left|right]

Opens the live view window for S seconds (default 60), then prints the shown frame rate,
the camera-to-overlay latency and how often the rider was found. Nothing is saved.
"""

import argparse
import time

from PySide6.QtWidgets import QApplication

from bikefit.live_view import LiveView
from bikefit.tracking import Side


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=float, default=60.0)
    parser.add_argument("--side", type=Side, choices=list(Side), default=Side.LEFT)
    args = parser.parse_args()
    app = QApplication([])
    view = LiveView(args.side)
    view.show()
    view.start()
    # Measure from the first shown frame: model loading and the camera's rate check come first.
    deadline = time.monotonic() + 30
    while view.meter.count == 0:
        if time.monotonic() > deadline:
            raise SystemExit(f"no frame shown: {view.picture.text()}")
        app.processEvents()
        time.sleep(0.002)
    view.meter = type(view.meter)()
    end = time.monotonic() + min(args.seconds, 600)
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.002)
    print(view.meter.summary())
    view.close()


if __name__ == "__main__":
    main()
