import math

import cv2
import numpy as np
import pytest
from cv2.typing import MatLike

from bikefit.mediapipe_tracker import MediaPipeTracker
from bikefit.tracking import Joint, Side

# The figure faces the camera, so the person's left arm is on the image's right.
LEFT_WRIST_DRAWN = (470, 40)
RIGHT_WRIST_DRAWN = (220, 270)


def figure_raising_left_arm() -> MatLike:
    image = np.full((480, 640, 3), 230, np.uint8)
    skin, shirt, trousers = (120, 160, 210), (60, 40, 160), (90, 60, 30)
    cv2.ellipse(image, (320, 70), (28, 36), 0, 0, 360, skin, -1)
    cv2.circle(image, (310, 62), 4, (30, 30, 30), -1)
    cv2.circle(image, (330, 62), 4, (30, 30, 30), -1)
    cv2.ellipse(image, (320, 115), (10, 12), 0, 0, 360, skin, -1)
    cv2.rectangle(image, (265, 120), (375, 260), shirt, -1)
    cv2.line(image, (265, 130), (230, 200), shirt, 24)
    cv2.line(image, (230, 200), RIGHT_WRIST_DRAWN, skin, 20)
    cv2.line(image, (375, 130), (430, 90), shirt, 24)
    cv2.line(image, (430, 90), LEFT_WRIST_DRAWN, skin, 20)
    cv2.rectangle(image, (265, 255), (375, 290), trousers, -1)
    for sign in (-1, 1):
        cv2.line(image, (320 + 30 * sign, 285), (320 + 35 * sign, 370), trousers, 34)
        cv2.line(image, (320 + 35 * sign, 370), (320 + 38 * sign, 450), trousers, 30)
    return image


def test_finds_no_rider_in_an_empty_frame() -> None:
    with MediaPipeTracker(Side.LEFT) as tracker:
        assert tracker.track(np.full((90, 160, 3), 128, np.uint8), 0.0) is None


@pytest.mark.parametrize(
    ("side", "drawn"), [(Side.LEFT, LEFT_WRIST_DRAWN), (Side.RIGHT, RIGHT_WRIST_DRAWN)]
)
def test_returns_the_chosen_sides_joints_in_pixels(side: Side, drawn: tuple[int, int]) -> None:
    with MediaPipeTracker(side) as tracker:
        pose = tracker.track(figure_raising_left_arm(), 0.0)

    assert pose is not None
    wrist = pose[Joint.WRIST]
    assert math.dist((wrist.x, wrist.y), drawn) < 25


def test_records_bundled_model_and_settings() -> None:
    with MediaPipeTracker(Side.RIGHT) as tracker:
        info = tracker.info

    assert info.model == "pose_landmarker_heavy"
    assert "model sha256 64437af838a6" in info.version
    assert info.settings["side"] == "right"
