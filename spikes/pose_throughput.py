"""OQ-2 spike: MediaPipe Pose Landmarker throughput and tracking on a real clip.

Usage: uv run python spikes/pose_throughput.py CLIP MODEL.task [--start S] [--seconds S]
       [--step N] [--gpu]

Runs the model on every Nth decoded frame of a window of the clip and prints per-frame
timings plus how often the filmed-side landmarks were found. Skipped frames are grabbed
but not converted, as an analysis that subsamples would do.
"""

import argparse
import statistics
import time
from pathlib import Path

import cv2
import mediapipe as mp
from mediapipe.tasks.python import BaseOptions
from mediapipe.tasks.python.vision import PoseLandmarker, PoseLandmarkerOptions, RunningMode

# Left side of the body: the clip is filmed from the non-drive side.
SIDE = {
    "shoulder": 11,
    "elbow": 13,
    "wrist": 15,
    "hip": 23,
    "knee": 25,
    "ankle": 27,
    "heel": 29,
    "foot": 31,
}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("clip", type=Path)
    parser.add_argument("model", type=Path)
    parser.add_argument("--step", type=int, default=1)
    parser.add_argument("--start", type=float, default=0.0)
    parser.add_argument("--seconds", type=float, default=45.0)
    parser.add_argument("--gpu", action="store_true")
    args = parser.parse_args()

    delegate = BaseOptions.Delegate.GPU if args.gpu else BaseOptions.Delegate.CPU
    options = PoseLandmarkerOptions(
        base_options=BaseOptions(model_asset_path=str(args.model), delegate=delegate),
        running_mode=RunningMode.VIDEO,
    )
    capture = cv2.VideoCapture(str(args.clip))
    capture.set(cv2.CAP_PROP_POS_MSEC, args.start * 1000)
    end_ms = (args.start + args.seconds) * 1000
    decode_s: list[float] = []
    infer_s: list[float] = []
    found = 0
    visibility: dict[str, list[float]] = {name: [] for name in SIDE}
    wall_start = time.perf_counter()
    with PoseLandmarker.create_from_options(options) as landmarker:
        index = 0
        while True:
            t0 = time.perf_counter()
            if index % args.step:
                if not capture.grab():
                    break
                index += 1
                decode_s.append(time.perf_counter() - t0)
                continue
            ok, frame = capture.read()
            timestamp_ms = capture.get(cv2.CAP_PROP_POS_MSEC)
            if not ok or timestamp_ms > end_ms:
                break
            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            t1 = time.perf_counter()
            decode_s.append(t1 - t0)
            result = landmarker.detect_for_video(
                mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb), round(timestamp_ms)
            )
            infer_s.append(time.perf_counter() - t1)
            if result.pose_landmarks:
                found += 1
                landmarks = result.pose_landmarks[0]
                for name, i in SIDE.items():
                    visibility[name].append(landmarks[i].visibility or 0.0)
            index += 1
    wall = time.perf_counter() - wall_start

    analyzed = len(infer_s)
    infer_ms = sorted(1000 * s for s in infer_s)
    window = f"{args.start}+{args.seconds}s"
    print(f"model={args.model.stem} step={args.step} gpu={args.gpu} window={window}")
    print(f"frames decoded={len(decode_s)} analyzed={analyzed} pose found={found / analyzed:.1%}")
    print(
        f"inference ms: median={statistics.median(infer_ms):.1f}"
        f" p95={infer_ms[int(0.95 * analyzed)]:.1f}"
        f" | decode total={sum(decode_s):.1f}s inference total={sum(infer_s):.1f}s wall={wall:.1f}s"
    )
    print(
        "visibility median: "
        + " ".join(f"{n}={statistics.median(v):.2f}" for n, v in visibility.items() if v)
    )


if __name__ == "__main__":
    main()
