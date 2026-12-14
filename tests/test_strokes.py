import math

import numpy as np
import pytest

from bikefit.strokes import detect_strokes, median_cadence_rpm
from bikefit.tracking import Joint, Landmark, Pose

CENTRE = (500.0, 400.0)
RADIUS = 90.0
# Hip up and behind the crank, as on a bike: BDC (ankle farthest from the hip) lies ~16°
# past straight down. Thigh ~260 px, so the 180 px pedal circle is ~0.7 thigh lengths tall.
HIP = Landmark(x=400.0, y=50.0, visibility=1.0)
KNEE = Landmark(x=480.0, y=300.0, visibility=1.0)


def with_thigh(ankle_x: float, ankle_y: float, hip: Landmark = HIP) -> Pose:
    return {
        Joint.HIP: hip,
        Joint.KNEE: KNEE,
        Joint.ANKLE: Landmark(x=ankle_x, y=ankle_y, visibility=1.0),
    }


def pedalling_track(
    rpm: float,
    revolutions: float,
    *,
    lead_turns: float = 0.02,
    squash: float = 1.0,
    fps: float = 240,
    clockwise: bool = True,
    noise_px: float = 0.0,
    every_nth_missing: int = 0,
) -> tuple[tuple[float, ...], tuple[Pose | None, ...]]:
    """Ankle circling the centre from `lead_turns` before straight down in the image to a
    tenth of a turn past the last one, which covers the last BDC ~0.044 turns later."""
    rng = np.random.default_rng(7)
    period = 60 / rpm
    lead = lead_turns * period
    count = round((revolutions + lead_turns + 0.1) * period * fps)
    # Filming the other side mirrors the hip as well as the pedalling direction.
    hip = HIP if clockwise else Landmark(x=2 * CENTRE[0] - HIP.x, y=HIP.y, visibility=1.0)
    timestamps = tuple(i / fps for i in range(count))
    poses: list[Pose | None] = []
    for i, t in enumerate(timestamps):
        if every_nth_missing and i % every_nth_missing == 0:
            poses.append(None)
            continue
        angle = 2 * math.pi * (t - lead) / period
        direction = 1 if clockwise else -1
        # Image y grows downwards, so BDC is at +y from the centre.
        x = CENTRE[0] + RADIUS * math.sin(direction * angle) + rng.normal(0, noise_px)
        y = CENTRE[1] + squash * RADIUS * math.cos(angle) + rng.normal(0, noise_px)
        poses.append(with_thigh(x, y, hip))
    return timestamps, tuple(poses)


@pytest.mark.parametrize("lead_turns", [0.02, 0.25, 0.5, 0.75])
def test_counts_forty_strokes_at_ninety_rpm(lead_turns: float) -> None:  # AC-16
    strokes = detect_strokes(*pedalling_track(90, 40, lead_turns=lead_turns))

    assert len(strokes) == 40
    assert median_cadence_rpm(strokes) == pytest.approx(90, abs=1)


# An ankle path flattened to an ellipse moves BDC off the line from the hip through its centre.
@pytest.mark.parametrize("squash", [1.0, 0.6])
def test_strokes_run_from_one_bottom_dead_centre_to_the_next(squash: float) -> None:
    timestamps, poses = pedalling_track(60, 3, lead_turns=0.25, squash=squash)
    # BDC is where the ankle is farthest from the hip (SPEC glossary): find it by brute force.
    distance = [
        math.dist((p[Joint.ANKLE].x, p[Joint.ANKLE].y), (HIP.x, HIP.y)) if p else 0.0 for p in poses
    ]
    bdc = [
        timestamps[max(range(i, min(i + 240, len(poses))), key=distance.__getitem__)]
        for i in range(0, len(poses) - 120, 240)
    ]

    strokes = detect_strokes(timestamps, poses)

    starts = [s.start_s for s in strokes]
    assert starts == pytest.approx(bdc[: len(starts)], abs=2 / 240)
    assert len(strokes) == 3


@pytest.mark.parametrize("clockwise", [True, False])
def test_works_for_either_filmed_side(clockwise: bool) -> None:
    strokes = detect_strokes(*pedalling_track(80, 10, clockwise=clockwise))

    assert len(strokes) == 10


def test_ignores_landmark_jitter_and_missing_frames() -> None:
    track = pedalling_track(95, 30, noise_px=6.0, every_nth_missing=3)

    strokes = detect_strokes(*track)

    assert len(strokes) == 30
    assert median_cadence_rpm(strokes) == pytest.approx(95, abs=1)


def test_stray_landmarks_far_off_the_circle_do_not_move_its_centre() -> None:
    timestamps, poses = pedalling_track(90, 20)
    strayed = list(poses)
    # Every 10th frame in the lower front quadrant is thrown 30x farther out along its own
    # ray: one-sided, as real strays are, and without disturbing the angle itself.
    for i in range(0, len(strayed), 10):
        ankle = strayed[i][Joint.ANKLE]  # type: ignore[index]  # every pose is present
        if ankle.x > CENTRE[0] and ankle.y > CENTRE[1]:
            strayed[i] = with_thigh(
                CENTRE[0] + 30 * (ankle.x - CENTRE[0]), CENTRE[1] + 30 * (ankle.y - CENTRE[1])
            )

    assert len(detect_strokes(timestamps, tuple(strayed))) == 20


def test_low_confidence_ankle_samples_are_left_out() -> None:  # FR-19
    timestamps, poses = pedalling_track(90, 20)
    confused = list(poses)
    # Bursts of a third of a turn where the tracker, unsure, puts the ankle on the far side
    # of the circle: kept, they would wind the angle back and lose turns.
    for start in range(200, len(confused) - 60, 400):
        for i in range(start, start + 53):
            ankle = confused[i][Joint.ANKLE]  # type: ignore[index]  # every pose is present
            far_side = Landmark(2 * CENTRE[0] - ankle.x, 2 * CENTRE[1] - ankle.y, 0.2)
            confused[i] = {**with_thigh(0, 0), Joint.ANKLE: far_side}

    assert len(detect_strokes(timestamps, tuple(confused))) == 20


def test_finds_no_strokes_while_the_foot_is_still_but_jittering() -> None:
    rng = np.random.default_rng(1)
    timestamps = tuple(i / 240 for i in range(240 * 30))
    poses = tuple(with_thigh(500 + rng.normal(0, 8), 490 + rng.normal(0, 8)) for _ in timestamps)

    assert detect_strokes(timestamps, poses) == ()


def test_a_turn_slower_than_thirty_rpm_is_not_a_stroke() -> None:
    assert detect_strokes(*pedalling_track(20, 3)) == ()


def test_pedalling_back_across_bottom_dead_centre_does_not_split_a_stroke() -> None:
    timestamps, poses = pedalling_track(60, 3)
    first_pass = [s.start_s for s in detect_strokes(timestamps, poses)]
    # Just past the second BDC, rock the ankle back to straight down for 0.2 s, then carry on.
    second_bdc = round(first_pass[1] * 240) + 2
    rocked = list(poses)
    rocked[second_bdc : second_bdc + 48] = [with_thigh(CENTRE[0], CENTRE[1] + RADIUS)] * 48

    strokes = detect_strokes(timestamps, tuple(rocked))

    # The boundary stays where BDC was first reached, not where it was re-crossed.
    assert [s.start_s for s in strokes] == pytest.approx(first_pass, abs=1 / 240)


def test_median_cadence_needs_strokes() -> None:
    assert median_cadence_rpm(()) is None
