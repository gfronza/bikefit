import math

import pytest

from bikefit.metrics import KeyFrames, Metric, Summary, stroke_metrics, summarize
from bikefit.strokes import Stroke
from bikefit.tracking import Joint, Landmark, Pose

# Built facing image left (-x), as when the left side is filmed; y grows downwards.
FORWARD = -1.0
IMAGE_WIDTH = 1000.0
HIP = (500.0, 300.0)


def towards(
    origin: tuple[float, float], length: float, degrees_from_forward_up: float
) -> tuple[float, float]:
    """Point `length` away from `origin`, at an angle measured from forward, counter-clockwise
    as seen with forward on the right (so 90 is straight up)."""
    angle = math.radians(degrees_from_forward_up)
    return origin[0] + FORWARD * length * math.cos(angle), origin[1] - length * math.sin(angle)


def rider(thigh_deg: float, knee_deg: float, ankle_deg: float) -> Pose:
    """Pose with torso at 40° to horizontal, shoulder 90°, elbow 160°, built from angles.

    thigh_deg: thigh direction from the hip (from forward, 90 = up); knee_deg / ankle_deg:
    interior knee and ankle angles. Shin and foot bend so the knee and ankle open forward.
    """
    shoulder = towards(HIP, 300, 40)
    elbow = towards(shoulder, 150, 40 + 180 - 90)  # shoulder angle 90° to the torso
    wrist = towards(elbow, 150, 40 + 180 - 90 - 180 + 160)  # elbow angle 160°
    knee = towards(HIP, 250, thigh_deg)
    ankle = towards(knee, 250, thigh_deg + 180 + knee_deg)
    shin_deg = thigh_deg + 180 + knee_deg
    foot = towards(ankle, 80, shin_deg + 180 - ankle_deg)
    points = {
        Joint.SHOULDER: shoulder,
        Joint.ELBOW: elbow,
        Joint.WRIST: wrist,
        Joint.HIP: HIP,
        Joint.KNEE: knee,
        Joint.ANKLE: ankle,
        Joint.HEEL: ankle,
        Joint.FOOT: foot,
    }
    return {joint: Landmark(x=x, y=y, visibility=1.0) for joint, (x, y) in points.items()}


# One stroke of five frames: BDC, forward, TDC, back, then the next BDC (outside the stroke).
FRAMES = (
    rider(thigh_deg=-70, knee_deg=150, ankle_deg=100),  # BDC: leg long, ankle far from hip
    # Toe pointing down, so the TDC frame's toe is farther forward though its ankle isn't.
    rider(thigh_deg=-30, knee_deg=110, ankle_deg=150),
    rider(thigh_deg=-5, knee_deg=70, ankle_deg=85),  # TDC: knee bent, ankle close to hip
    rider(thigh_deg=-40, knee_deg=115, ankle_deg=105),
    rider(thigh_deg=-70, knee_deg=150, ankle_deg=100),
)
TIMESTAMPS = (0.0, 0.2, 0.4, 0.6, 0.8)
STROKE = Stroke(0.0, 0.8)


def mirrored(pose: Pose) -> Pose:
    return {j: Landmark(IMAGE_WIDTH - p.x, p.y, p.visibility) for j, p in pose.items()}


@pytest.fixture(params=["facing left", "facing right"])
def frames(request: pytest.FixtureRequest) -> tuple[Pose, ...]:
    return FRAMES if request.param == "facing left" else tuple(map(mirrored, FRAMES))


def test_computes_every_metric_from_known_joint_positions(
    frames: tuple[Pose, ...],
) -> None:  # AC-17
    metrics, _ = stroke_metrics(TIMESTAMPS, frames, STROKE)

    expected = {
        Metric.KNEE_BDC: 150.0,
        Metric.KNEE_TDC: 70.0,
        # Hip angle shoulder-hip-knee: torso at 40°, thigh at -5° from forward at TDC.
        Metric.HIP_TDC: 45.0,
        Metric.TORSO: 40.0,
        Metric.SHOULDER: 90.0,
        Metric.ELBOW: 160.0,
        Metric.ANKLE_BDC: 100.0,
        Metric.ANKLE_RANGE: 65.0,
    }
    assert set(metrics) == set(Metric)
    for metric, value in expected.items():
        assert metrics[metric] == pytest.approx(value, abs=0.5), metric


def test_finds_the_key_frames_of_a_stroke(frames: tuple[Pose, ...]) -> None:
    _, key = stroke_metrics(TIMESTAMPS, frames, STROKE)

    # 3 o'clock is where the ankle, not the toe, is farthest forward.
    assert key == KeyFrames(bdc=0, tdc=2, three_oclock=1)


def test_summarizes_each_metric_as_median_and_interquartile_range() -> None:
    per_stroke = [dict.fromkeys(Metric, float(v)) for v in (1, 2, 3, 4, 5)]

    summary = summarize(per_stroke)

    assert summary[Metric.KNEE_BDC] == Summary(median=3.0, iqr=2.0)
