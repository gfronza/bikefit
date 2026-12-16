import pytest

from bikefit.calibration import Calibration, Point
from bikefit.position import (
    PositionWindow,
    RiderPosition,
    cues,
    position_from_json,
    position_of,
    position_to_json,
)
from bikefit.tracking import Joint, Landmark, Pose

# Level, facing right, 1 mm per pixel: saddle nose at (500, 815), hood tip at (1000, 900).
CALIBRATION = Calibration(
    {
        Point.REAR_AXLE: (100.0, 1500.0),
        Point.FRONT_AXLE: (1100.0, 1500.0),
        Point.BB: (520.0, 1520.0),
        Point.SADDLE_TOP: (520.0, 820.0),
        Point.SADDLE_NOSE: (500.0, 815.0),
        Point.BAR: (1000.0, 900.0),
    },
    wheelbase_mm=1000,
    frame_s=0.0,
)


def rider(hip: tuple[float, float], wrist: tuple[float, float], visible: float = 0.9) -> Pose:
    pose = dict.fromkeys(Joint, Landmark(0.0, 0.0, 0.1))
    pose[Joint.HIP] = Landmark(*hip, visible)
    pose[Joint.WRIST] = Landmark(*wrist, visible)
    return pose


def test_the_position_is_the_median_hip_and_wrist_against_the_saddle_and_hood() -> None:
    poses = [
        rider((470.0, 760.0), (980.0, 880.0)),  # hip 30 mm behind the nose
        rider((475.0, 760.0), (985.0, 870.0)),
        rider((400.0, 760.0), (900.0, 700.0), visible=0.2),  # unsure: left out
        rider((460.0, 760.0), (990.0, 890.0)),
    ]

    position = position_of(poses, CALIBRATION)

    # Wrist 15 mm behind the hood tip and 20 mm above it, by the median.
    assert position == RiderPosition(-30.0, -15.0, 20.0)


def test_without_a_tracked_hip_or_wrist_there_is_no_position() -> None:
    assert position_of([rider((470.0, 760.0), (980.0, 880.0), visible=0.2)], CALIBRATION) is None
    assert position_of([], CALIBRATION) is None


def test_a_hip_alone_gives_the_seat_only() -> None:
    pose = {**rider((470.0, 760.0), (980.0, 880.0)), Joint.WRIST: Landmark(980.0, 880.0, 0.2)}

    assert position_of([pose], CALIBRATION) == RiderPosition(-30.0, None, None)


def test_sitting_further_back_than_last_time_cues_forward() -> None:  # AC-13 amendment
    before = RiderPosition(-30.0, -15.0, 20.0)

    lines = cues(RiderPosition(-45.0, -5.0, 5.0), before)

    assert lines == [
        "Sit about 15 mm further forward on the saddle.",
        "Hands: as in your last guided test.",
    ]


@pytest.mark.parametrize(
    ("now", "expected"),
    [
        (
            RiderPosition(-40.0, -15.0, 20.0),
            "Seat: as in your last guided test.",
        ),  # 10 mm is within
        (RiderPosition(-19.0, -15.0, 20.0), "Sit about 10 mm further back on the saddle."),  # 11
        (RiderPosition(-30.0, -55.0, 50.0), "Move your hands about 40 mm forward and 30 mm down."),
        (RiderPosition(-30.0, 15.0, 20.0), "Move your hands about 30 mm back."),
        (RiderPosition(-30.0, -15.0, -6.0), "Move your hands about 25 mm up."),
    ],
)
def test_cues_name_the_way_and_amount_beyond_the_tolerance(
    now: RiderPosition, expected: str
) -> None:
    assert expected in cues(now, RiderPosition(-30.0, -15.0, 20.0))


def test_what_the_warm_up_lacks_is_not_tracked_yet() -> None:  # FR-13 amendment
    before = RiderPosition(-30.0, -15.0, 20.0)

    assert cues(RiderPosition(None, None, None), before) == [
        "Seat: not tracked yet.",
        "Hands: not tracked yet.",
    ]
    assert cues(RiderPosition(-30.0, None, None), before) == [
        "Seat: as in your last guided test.",
        "Hands: not tracked yet.",
    ]


def test_only_what_the_last_guided_test_has_is_cued() -> None:
    assert cues(RiderPosition(-30.0, -15.0, 20.0), RiderPosition(None, -15.0, 20.0)) == [
        "Hands: as in your last guided test."
    ]


@pytest.mark.parametrize(
    ("now", "expected"),
    [
        # 15 back and 20 down: 25 mm off, which is within.
        (RiderPosition(-30.0, -30.0, 0.0), "Hands: as in your last guided test."),
        # 24 back and 24 down: about 34 mm off, though neither is over 25 mm alone.
        (RiderPosition(-30.0, -39.0, -4.0), "Move your hands about 25 mm forward and 25 mm up."),
        # Only the part that rounds to a move is named.
        (RiderPosition(-30.0, -45.0, 21.0), "Move your hands about 30 mm forward."),
    ],
)
def test_the_hands_are_off_by_the_wrists_distance(now: RiderPosition, expected: str) -> None:
    assert cues(now, RiderPosition(-30.0, -15.0, 20.0))[1] == expected


def test_a_position_round_trips_through_json() -> None:
    position = RiderPosition(-30.5, None, 20.25)

    assert position_from_json(position_to_json(position)) == position


def test_poses_age_out_while_the_rider_isnt_found() -> None:
    window = PositionWindow()
    window.add(rider((470.0, 760.0), (980.0, 880.0)), 10.0)
    window.add(None, 13.0)  # exactly 3 s later: still in the window
    assert window.position(CALIBRATION) is not None

    window.add(None, 13.1)

    assert window.position(CALIBRATION) is None


def test_a_warm_up_reads_only_the_last_3_seconds() -> None:
    window = PositionWindow()
    for at_s in (10.0, 10.5, 11.0):  # 100 mm behind the nose, over 3 s before the last
        window.add(rider((400.0, 760.0), (980.0, 880.0)), at_s)
    window.add(rider((470.0, 760.0), (980.0, 880.0)), 14.5)

    position = window.position(CALIBRATION)

    assert position is not None and position.seat_mm == -30.0
