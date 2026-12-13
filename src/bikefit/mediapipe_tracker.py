import hashlib
from importlib.resources import files
from types import TracebackType
from typing import Self

import cv2
import mediapipe as mp
from cv2.typing import MatLike
from mediapipe.tasks.python import BaseOptions
from mediapipe.tasks.python.vision import PoseLandmarker, PoseLandmarkerOptions, RunningMode

from bikefit.tracking import Joint, Landmark, Pose, Side, TrackerInfo

# From storage.googleapis.com/mediapipe-models/pose_landmarker/pose_landmarker_heavy/float16/
# (Apache-2.0). Bundled so analysis works offline and re-analysis uses the same weights.
MODEL = files("bikefit") / "models" / "pose_landmarker_heavy.task"
_LEFT = {
    Joint.SHOULDER: 11,
    Joint.ELBOW: 13,
    Joint.WRIST: 15,
    Joint.HIP: 23,
    Joint.KNEE: 25,
    Joint.ANKLE: 27,
    Joint.HEEL: 29,
    Joint.FOOT: 31,
}
# MediaPipe numbers each right-side landmark one above its left twin.
_INDEX = {Side.LEFT: _LEFT, Side.RIGHT: {joint: i + 1 for joint, i in _LEFT.items()}}


class MediaPipeTracker:
    """MediaPipe Pose Landmarker, heavy model on the CPU delegate (OQ-2)."""

    def __init__(self, side: Side) -> None:
        model = MODEL.read_bytes()
        options = PoseLandmarkerOptions(
            base_options=BaseOptions(model_asset_buffer=model, delegate=BaseOptions.Delegate.CPU),
            running_mode=RunningMode.VIDEO,
        )
        digest = hashlib.sha256(model).hexdigest()[:12]
        self._side = side
        self._landmarker = PoseLandmarker.create_from_options(options)
        self._info = TrackerInfo(
            name="mediapipe-pose-landmarker",
            model="pose_landmarker_heavy",
            version=f"mediapipe {mp.__version__}, model sha256 {digest}",
            settings={"side": side.value, "delegate": "cpu", "running_mode": "video"},
        )

    @property
    def info(self) -> TrackerInfo:
        return self._info

    def track(self, frame: MatLike, timestamp_s: float) -> Pose | None:
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        result = self._landmarker.detect_for_video(
            mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb), round(timestamp_s * 1000)
        )
        if not result.pose_landmarks:
            return None
        height, width = frame.shape[:2]
        landmarks = result.pose_landmarks[0]
        return {
            joint: Landmark(
                x=landmarks[i].x * width,
                y=landmarks[i].y * height,
                visibility=landmarks[i].visibility or 0.0,
            )
            for joint, i in _INDEX[self._side].items()
        }

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._landmarker.close()
