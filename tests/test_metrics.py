import math
from collections.abc import Mapping, Sequence

import pytest

from bikefit.calibration import Calibration, Point
from bikefit.kops import KopsGeometry
from bikefit.metrics import (
    KeyFrames,
    Metric,
    Summary,
    stroke_metrics,
    summarize,
)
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


# One turn in four frames: BDC, forward, TDC, back.
TURN = (
    rider(thigh_deg=-70, knee_deg=150, ankle_deg=100),  # BDC: leg long, ankle far from hip
    # Toe pointing down, so the TDC frame's toe is farther forward though its ankle isn't.
    rider(thigh_deg=-30, knee_deg=110, ankle_deg=150),
    rider(thigh_deg=-5, knee_deg=70, ankle_deg=85),  # TDC: knee bent, ankle close to hip
    rider(thigh_deg=-40, knee_deg=115, ankle_deg=105),
)
# The stroke 0-0.8 s, with a frame on either side of it so both boundaries have neighbours.
FRAMES = (TURN[3], *TURN, TURN[0], TURN[1])
TIMESTAMPS = (-0.2, 0.0, 0.2, 0.4, 0.6, 0.8, 1.0)
STROKE = Stroke(0.0, 0.8)


def mirrored(pose: Pose) -> Pose:
    return {j: Landmark(IMAGE_WIDTH - p.x, p.y, p.visibility) for j, p in pose.items()}


def measure(
    timestamps: Sequence[float], frames: Sequence[Pose | None], stroke: Stroke = STROKE
) -> tuple[dict[Metric, float], KeyFrames]:
    measured = stroke_metrics(timestamps, frames, stroke)
    assert measured is not None, "stroke dropped"
    return measured


@pytest.fixture(params=["facing left", "facing right"])
def frames(request: pytest.FixtureRequest) -> tuple[Pose, ...]:
    return FRAMES if request.param == "facing left" else tuple(map(mirrored, FRAMES))


def test_computes_every_metric_from_known_joint_positions(
    frames: tuple[Pose, ...],
) -> None:  # AC-17
    metrics, _ = measure(TIMESTAMPS, frames)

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
    assert set(metrics) == set(Metric) - {Metric.KOPS}  # it needs a calibration
    for metric, value in expected.items():
        assert metrics[metric] == pytest.approx(value, abs=0.5), metric


def test_finds_the_key_frames_of_a_stroke(frames: tuple[Pose, ...]) -> None:
    _, key = measure(TIMESTAMPS, frames)

    # 3 o'clock is where the ankle, not the toe, is farthest forward.
    assert key == KeyFrames(bdc=1, tdc=3, three_oclock=2)


# A 100-frame stroke, the turn 25 times over, with 30 frames each side: more than the quarter
# stroke stroke detection searches around each boundary for BDC. Frames 1/128 s apart, so
# every time is exact in binary.
STEP = 1 / 128
LONG_TIMESTAMPS = tuple(i * STEP for i in range(-30, 131))
LONG_FRAMES = tuple(TURN[i % 4] for i in range(-30, 131))
LONG_STROKE = Stroke(0.0, 100 * STEP)


def at(k: int) -> int:
    """Index into LONG_FRAMES of the stroke's k-th frame."""
    return k + 30


BDC = at(0)
MIDDLE = range(at(40), at(60))  # clear of both boundaries' search windows


def unsure(pose: Pose, joint: Joint, visibility: float = 0.3) -> Pose:
    """`joint` thrown somewhere wild, at low confidence."""
    return {**pose, joint: Landmark(x=0.0, y=0.0, visibility=visibility)}


def long_stroke(
    changed: Mapping[int, Pose | None], first: int = 0
) -> tuple[dict[Metric, float], KeyFrames] | None:
    frames = [changed.get(i, pose) for i, pose in enumerate(LONG_FRAMES)]
    return stroke_metrics(LONG_TIMESTAMPS[first:], frames[first:], LONG_STROKE)


def unsure_in_middle(joint: Joint, count: int, visibility: float = 0.3) -> dict[int, Pose | None]:
    return {i: unsure(LONG_FRAMES[i], joint, visibility) for i in MIDDLE[:count]}


# Every joint a metric uses: all but the heel.
MEASURED = [
    Joint.SHOULDER,
    Joint.ELBOW,
    Joint.WRIST,
    Joint.HIP,
    Joint.KNEE,
    Joint.ANKLE,
    Joint.FOOT,
]


@pytest.mark.parametrize("joint", MEASURED)
@pytest.mark.parametrize(("count", "kept"), [(5, True), (10, True), (11, False)])
def test_drops_a_stroke_when_a_joint_is_unsure_in_over_a_tenth_of_it(
    joint: Joint, count: int, kept: bool
) -> None:  # AC-19
    assert (long_stroke(unsure_in_middle(joint, count)) is not None) == kept


@pytest.mark.parametrize(("visibility", "kept"), [(0.5, True), (0.49, False)])
def test_confidence_below_one_half_is_unsure(visibility: float, kept: bool) -> None:
    assert (long_stroke(unsure_in_middle(Joint.KNEE, 11, visibility)) is not None) == kept


def test_the_heel_is_not_measured_so_never_drops_a_stroke() -> None:
    assert long_stroke(unsure_in_middle(Joint.HEEL, 20)) is not None


def test_frames_without_the_rider_count_against_every_joint() -> None:
    assert long_stroke(dict.fromkeys(MIDDLE[:11])) is None


@pytest.mark.parametrize(
    ("k", "kept"),
    [
        (-25, False),
        (-1, False),
        (0, False),
        (3, False),  # boundaries can land several frames past a gap hiding the real BDC
        (25, False),
        (26, True),
        (74, True),
        (75, False),
        (100, False),
        (125, False),
    ],
)
def test_drops_a_stroke_when_a_boundary_search_window_has_an_unsure_frame(
    k: int, kept: bool
) -> None:
    # Each boundary's window is a quarter stroke (25 frames) either side of it.
    assert (long_stroke({at(k): unsure(LONG_FRAMES[at(k)], Joint.KNEE)}) is not None) == kept


def test_drops_a_stroke_whose_search_window_starts_before_the_clip() -> None:
    assert long_stroke({}, first=at(-24)) is None
    assert long_stroke({}, first=at(-25)) is not None


def test_drops_a_stroke_when_the_foot_is_unsure_at_bdc() -> None:
    assert long_stroke({BDC: unsure(LONG_FRAMES[BDC], Joint.FOOT)}) is None


@pytest.mark.parametrize(
    ("frame", "joint"),
    [
        (BDC, Joint.WRIST),  # an unsure wrist at BDC leaves BDC alone
        (at(42), Joint.KNEE),  # a later TDC frame
        (at(41), Joint.ANKLE),  # would be farthest forward, so 3 o'clock
        (at(41), Joint.SHOULDER),
        (at(41), Joint.HIP),
        (at(41), Joint.ELBOW),
        (at(41), Joint.FOOT),
    ],
)
def test_unsure_samples_in_a_kept_stroke_do_not_count(frame: int, joint: Joint) -> None:
    clean = long_stroke({})
    assert clean is not None

    measured = long_stroke({frame: unsure(LONG_FRAMES[frame], joint)})

    assert measured is not None
    # The 31 ms turn doesn't survive 40 ms ankle smoothing; ankle range has its own tests.
    del measured[0][Metric.ANKLE_RANGE], clean[0][Metric.ANKLE_RANGE]
    assert measured[0] == pytest.approx(clean[0])
    assert measured[1] == clean[1]


def test_an_unsure_ankle_beside_the_hip_is_not_tdc() -> None:
    clean = long_stroke({})
    assert clean is not None
    frame = LONG_FRAMES[at(41)]
    beside_hip = Landmark(x=HIP[0], y=HIP[1] + 10, visibility=0.3)

    measured = long_stroke({at(41): {**frame, Joint.ANKLE: beside_hip}})

    assert measured is not None
    assert measured[1] == clean[1]


# The ankle swinging 100-120° once over the long stroke, everything else still: as slow as a
# real pedal stroke, unlike the four-frame turn.
SWING = tuple(
    rider(thigh_deg=-70, knee_deg=150, ankle_deg=110 + 10 * math.sin(2 * math.pi * k / 100))
    for k in range(-30, 131)
)


def swing_ankle_range(changed: Mapping[int, Pose]) -> float:
    frames = [changed.get(i, pose) for i, pose in enumerate(SWING)]
    measured = stroke_metrics(LONG_TIMESTAMPS, frames, LONG_STROKE)
    assert measured is not None, "stroke dropped"
    return measured[0][Metric.ANKLE_RANGE]


def test_ankle_range_follows_a_real_swing() -> None:
    assert swing_ankle_range({}) == pytest.approx(20.0, abs=0.1)


def test_ankle_range_ignores_a_jump_shorter_than_the_smoothing() -> None:
    jump = rider(thigh_deg=-70, knee_deg=150, ankle_deg=150)
    lasting_16_ms = {at(50): jump, at(51): jump}

    assert swing_ankle_range(lasting_16_ms) == pytest.approx(20.0, abs=0.1)


def test_ankle_range_keeps_a_dip_lasting_longer_than_the_smoothing() -> None:
    dip = rider(thigh_deg=-70, knee_deg=150, ankle_deg=90)
    lasting_60_ms = {at(k): dip for k in range(50, 58)}

    assert swing_ankle_range(lasting_60_ms) == pytest.approx(30.0, abs=0.1)


@pytest.mark.parametrize("joint", [Joint.KNEE, Joint.ANKLE, Joint.FOOT])
def test_ankle_range_leaves_out_unsure_samples(joint: Joint) -> None:
    # Three in a row: enough to outvote the smoothing if they were counted.
    wild = {at(k): unsure(SWING[at(k)], joint) for k in range(50, 53)}

    assert swing_ankle_range(wild) == pytest.approx(20.0, abs=0.1)


# Facing image left, 1 mm per pixel, no perspective: the BB 216.5 mm behind the 3 o'clock
# knee (250 mm of thigh at 30° below forward, from the hip above the BB).
KOPS = KopsGeometry(
    bb=(HIP[0], 600.0),
    forward=(FORWARD, 0.0),
    centre=(0.0, 0.0),
    mm_per_px=1.0,
    crank_mm=172.5,
    camera_distance_mm=3000.0,
    body_offset_mm=0.0,
)


def shifted_forward(pose: Pose, px: float) -> Pose:
    return {j: Landmark(p.x + FORWARD * px, p.y, p.visibility) for j, p in pose.items()}


# Mid-stroke, a 3 o'clock frame 1 px ahead of every other, so it is this stroke's 3 o'clock.
THREE_OCLOCK = at(50)
AHEAD = shifted_forward(TURN[1], 1.0)


def test_kops_is_the_knee_against_the_spindle_at_3_oclock() -> None:  # FR-18
    frames = [AHEAD if i == THREE_OCLOCK else pose for i, pose in enumerate(LONG_FRAMES)]

    measured = stroke_metrics(LONG_TIMESTAMPS, frames, LONG_STROKE, kops=KOPS)

    assert measured is not None
    metrics, key = measured
    assert key.three_oclock == THREE_OCLOCK
    # The knee is 216.5 + 1 mm ahead of the BB, the spindle 172.5 mm.
    assert metrics[Metric.KOPS] == pytest.approx(45.0, abs=0.01)


def test_a_stroke_whose_knee_is_unsure_at_3_oclock_keeps_its_angles_but_not_kops() -> None:
    frames = [
        unsure(AHEAD, Joint.KNEE) if i == THREE_OCLOCK else pose
        for i, pose in enumerate(LONG_FRAMES)
    ]

    measured = stroke_metrics(LONG_TIMESTAMPS, frames, LONG_STROKE, kops=KOPS)

    assert measured is not None
    assert set(measured[0]) == set(Metric) - {Metric.KOPS}


def test_summarizes_a_metric_over_the_strokes_that_have_it() -> None:
    per_stroke = [
        {Metric.KNEE_BDC: 140.0, Metric.KOPS: 10.0},
        {Metric.KNEE_BDC: 142.0},
        {Metric.KNEE_BDC: 144.0, Metric.KOPS: 20.0},
    ]

    summary = summarize(per_stroke)

    assert summary[Metric.KNEE_BDC] == Summary(median=142.0, iqr=2.0)
    assert summary[Metric.KOPS] == Summary(median=15.0, iqr=5.0)
    assert Metric.TORSO not in summary


def test_summarizes_each_metric_as_median_and_interquartile_range() -> None:
    per_stroke = [dict.fromkeys(Metric, float(v)) for v in (1, 2, 3, 4, 5)]

    summary = summarize(per_stroke)

    assert summary[Metric.KNEE_BDC] == Summary(median=3.0, iqr=2.0)


def turned(pose: Pose, degrees: float) -> Pose:
    """The pose turned anticlockwise on screen about the hip."""
    angle = math.radians(degrees)
    cx, cy = HIP
    return {
        joint: Landmark(
            cx + (p.x - cx) * math.cos(angle) + (p.y - cy) * math.sin(angle),
            cy - (p.x - cx) * math.sin(angle) + (p.y - cy) * math.cos(angle),
            p.visibility,
        )
        for joint, p in pose.items()
    }


@pytest.mark.parametrize("degrees", [2.0, -2.0])
def test_torso_follows_the_axle_line_not_the_image(
    frames: tuple[Pose, ...], degrees: float
) -> None:  # AC-8.a
    level, _ = measure(TIMESTAMPS, frames)
    # The axle line through the hip, turned with the scene; the front wheel is where the
    # rider faces.
    forward = 1.0 if frames[0][Joint.WRIST].x > HIP[0] else -1.0
    rear, front = (HIP[0] - 400 * forward, HIP[1]), (HIP[0] + 400 * forward, HIP[1])
    axles = turned(
        {
            Joint.HEEL: Landmark(*rear, 1.0),
            Joint.FOOT: Landmark(*front, 1.0),
        },
        degrees,
    )
    points = dict.fromkeys(Point, (0.0, 0.0)) | {
        Point.REAR_AXLE: (axles[Joint.HEEL].x, axles[Joint.HEEL].y),
        Point.FRONT_AXLE: (axles[Joint.FOOT].x, axles[Joint.FOOT].y),
    }
    tilt = Calibration(points, wheelbase_mm=1000, frame_s=0.0).tilt_deg

    tilted = stroke_metrics(TIMESTAMPS, [turned(pose, degrees) for pose in frames], STROKE, tilt)

    assert abs(tilt) == pytest.approx(2.0)
    assert tilted is not None
    assert tilted[0][Metric.TORSO] == pytest.approx(level[Metric.TORSO], abs=0.5)
    assert tilted[0][Metric.TORSO] != pytest.approx(level[Metric.TORSO] + tilt, abs=0.5)
