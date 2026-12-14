"""OQ-4 spike: can OpenCV take the iPhone's Continuity Camera feed at 1080p 60 fps?

Usage: uv run python spikes/continuity_probe.py [--index N] [--seconds S]

Asks OpenCV's AVFoundation backend for 1920x1080 at 60 fps, then reads frames for a while
and prints what was delivered: size, frame intervals, gaps, brightness drift (auto-exposure
hunting) and a sharpness score of the moving parts (motion blur). No frame is kept or shown:
capture frames never leave the machine.
"""

import argparse
import itertools
import statistics
import time

import cv2
import numpy as np

NOMINAL_FPS = 60


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--index", type=int, default=0)
    parser.add_argument("--seconds", type=float, default=30.0)
    args = parser.parse_args()

    capture = cv2.VideoCapture(args.index, cv2.CAP_AVFOUNDATION)
    if not capture.isOpened():
        raise SystemExit("camera not opened: allow camera access for this terminal and rerun")
    capture.set(cv2.CAP_PROP_FRAME_WIDTH, 1920)
    capture.set(cv2.CAP_PROP_FRAME_HEIGHT, 1080)
    asked_fps = capture.set(cv2.CAP_PROP_FPS, NOMINAL_FPS)
    print(f"backend {capture.getBackendName()}, set(FPS) returned {asked_fps}")
    for name in ("FRAME_WIDTH", "FRAME_HEIGHT", "FPS", "AUTO_EXPOSURE", "EXPOSURE"):
        print(f"  {name} = {capture.get(getattr(cv2, f'CAP_PROP_{name}'))}")

    arrivals: list[float] = []
    brightness: list[float] = []
    motion_sharpness: list[float] = []
    sizes: set[tuple[int, int]] = set()
    previous: np.ndarray | None = None
    end = time.perf_counter() + args.seconds
    max_frames = int(args.seconds * NOMINAL_FPS * 2)  # bounded even if timing goes wrong
    while time.perf_counter() < end and len(arrivals) < max_frames:
        ok, frame = capture.read()
        if not ok:
            print("read failed")
            break
        arrivals.append(time.perf_counter())
        sizes.add((frame.shape[1], frame.shape[0]))
        grey = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        brightness.append(float(grey.mean()))
        if previous is not None:
            moving = cv2.absdiff(grey, previous) > 25
            if moving.mean() > 0.002:  # something moved: score the edges where it moved
                edges = np.abs(cv2.Laplacian(grey, cv2.CV_64F))
                motion_sharpness.append(float(edges[moving].mean()))
        previous = grey
    capture.release()
    report(arrivals, brightness, motion_sharpness, sizes)


def report(
    arrivals: list[float],
    brightness: list[float],
    motion_sharpness: list[float],
    sizes: set[tuple[int, int]],
) -> None:
    if len(arrivals) < 3:
        raise SystemExit("too few frames to measure")
    # The first second includes session start-up; measure the steady state after it.
    start = next(i for i, t in enumerate(arrivals) if t - arrivals[0] >= 1.0)
    steady = arrivals[start:]
    intervals_ms = [1000 * (b - a) for a, b in itertools.pairwise(steady)]
    span = steady[-1] - steady[0]
    nominal_ms = 1000 / NOMINAL_FPS
    gaps = [i for i in intervals_ms if i > 1.5 * nominal_ms]
    missing = sum(round(i / nominal_ms) - 1 for i in gaps)
    ordered = sorted(intervals_ms)
    print(f"sizes delivered: {sorted(sizes)}")
    print(f"frames: {len(arrivals)} in {arrivals[-1] - arrivals[0]:.1f} s")
    print(f"steady rate: {(len(steady) - 1) / span:.2f} fps over {span:.1f} s")
    print(
        f"interval ms: median {statistics.median(intervals_ms):.2f}, "
        f"p99 {ordered[int(0.99 * (len(ordered) - 1))]:.2f}, max {ordered[-1]:.2f}"
    )
    print(f"gaps over 1.5 frames: {len(gaps)}, about {missing} frames missing at 60 fps")
    seconds = [brightness[i : i + NOMINAL_FPS] for i in range(0, len(brightness), NOMINAL_FPS)]
    means = [round(statistics.fmean(chunk), 1) for chunk in seconds if chunk]
    print(f"brightness per ~second: {means}")
    if motion_sharpness:
        print(
            f"moving-edge sharpness: median {statistics.median(motion_sharpness):.1f} "
            f"over {len(motion_sharpness)} frames with motion"
        )
    else:
        print("no motion seen: nothing to score for blur")


if __name__ == "__main__":
    main()
