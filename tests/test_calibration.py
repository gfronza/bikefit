import json
import math
from pathlib import Path

import pytest

from bikefit.calibration import (
    BarPoint,
    Calibration,
    Pixel,
    Point,
    calibration_path,
    calibration_to_json,
    load_calibration,
    save_calibration,
)
from bikefit.errors import CalibrationError

BIKE: dict[Point, Pixel] = {
    Point.REAR_AXLE: (300.0, 800.0),
    Point.FRONT_AXLE: (1300.0, 800.0),
    Point.BB: (720.0, 780.0),
    Point.SADDLE_TOP: (600.0, 300.0),
    Point.SADDLE_NOSE: (680.0, 295.0),
    Point.BAR: (1150.0, 330.0),
}


def tilted(degrees: float, *, front_left: bool = False) -> dict[Point, Pixel]:
    """BIKE with the front axle raised by `degrees` about the rear axle."""
    rear_x, rear_y = BIKE[Point.REAR_AXLE]
    direction = -1 if front_left else 1
    angle = math.radians(degrees)
    front = (rear_x + direction * 1000 * math.cos(angle), rear_y - 1000 * math.sin(angle))
    return {**BIKE, Point.FRONT_AXLE: front}


def test_scale_is_wheelbase_over_axle_distance() -> None:  # AC-7
    calibration = Calibration(points=BIKE, wheelbase_mm=1000.0, frame_s=0.0)

    assert calibration.mm_per_px == pytest.approx(1.0, rel=0.001)


def test_scale_uses_the_straight_line_between_tilted_axles() -> None:
    calibration = Calibration(points=tilted(5.0), wheelbase_mm=1010.0, frame_s=0.0)

    assert calibration.mm_per_px == pytest.approx(1.010, rel=0.001)


@pytest.mark.parametrize("front_left", [False, True])
def test_warns_when_the_axle_line_is_more_than_a_degree_off_level(front_left: bool) -> None:
    two = Calibration(points=tilted(2.0, front_left=front_left), wheelbase_mm=1000.0, frame_s=0)
    half = Calibration(points=tilted(0.5, front_left=front_left), wheelbase_mm=1000.0, frame_s=0)

    assert two.tilt_deg == pytest.approx(2.0)  # AC-8
    assert two.level_warning is not None
    assert "2.0° off level (front axle higher)" in two.level_warning
    assert "already corrected to the axle line" in two.level_warning
    assert "riser block" in two.level_warning
    assert half.level_warning is None


def test_a_lower_front_axle_says_the_rear_is_higher() -> None:
    calibration = Calibration(points=tilted(-1.5), wheelbase_mm=1000.0, frame_s=0)

    assert calibration.level_warning is not None
    assert "1.5° off level (rear axle higher)" in calibration.level_warning


@pytest.mark.parametrize(
    ("points", "wheelbase_mm", "message"),
    [
        ({k: v for k, v in BIKE.items() if k is not Point.BAR}, 1000.0, "missing points: hood tip"),
        (BIKE, 0.0, "wheelbase must be positive"),
        (BIKE, math.nan, "wheelbase must be positive"),
        (BIKE, math.inf, "wheelbase must be positive"),
        ({**BIKE, Point.FRONT_AXLE: BIKE[Point.REAR_AXLE]}, 1000.0, "same pixel"),
        ({**BIKE, Point.BB: (math.inf, 0.0)}, 1000.0, "finite"),
    ],
)
def test_rejects_unusable_calibrations(
    points: dict[Point, Pixel], wheelbase_mm: float, message: str
) -> None:
    with pytest.raises(CalibrationError, match=message):
        Calibration(points=points, wheelbase_mm=wheelbase_mm, frame_s=0.0)


def test_saves_and_loads_next_to_the_clip(tmp_path: Path) -> None:
    path = calibration_path(tmp_path / "ride.MOV")
    calibration = Calibration(points=tilted(2.0), wheelbase_mm=1012.5, frame_s=1.25)

    save_calibration(calibration, path)

    assert path.name == "ride.calibration.json"
    assert load_calibration(path) == calibration


@pytest.mark.parametrize(
    "content",
    [
        "not json",
        "[]",
        json.dumps({"wheelbase_mm": 1000, "frame_s": 0}),
        json.dumps({"wheelbase_mm": "x", "frame_s": 0, "points": {}}),
        json.dumps({"wheelbase_mm": 1000, "frame_s": 0, "points": {"elbow": [1, 2]}}),
        json.dumps({"wheelbase_mm": 1000, "frame_s": 0, "points": {"bb": [1]}}),
    ],
)
def test_loading_a_damaged_file_says_which(tmp_path: Path, content: str) -> None:
    path = tmp_path / "ride.calibration.json"
    path.write_text(content, encoding="utf-8")

    with pytest.raises(CalibrationError, match=r"ride\.calibration\.json"):
        load_calibration(path)


def test_loading_a_saved_file_with_points_missing_names_them(tmp_path: Path) -> None:
    path = tmp_path / "ride.calibration.json"
    points = {"rear_axle": [0, 0], "front_axle": [10, 0]}
    path.write_text(json.dumps({"wheelbase_mm": 1000, "frame_s": 0, "points": points}))

    with pytest.raises(CalibrationError, match="missing points: BB centre"):
        load_calibration(path)


# Level, facing right, 1067 mm over 1000 px: saddle top 40 px behind and 700 px above the BB,
# nose 20 px behind the BB, bar 500 px ahead of the nose and 85 px below it.
BIKE_POINTS = {
    Point.REAR_AXLE: (100.0, 1500.0),
    Point.FRONT_AXLE: (1100.0, 1500.0),
    Point.BB: (520.0, 1520.0),
    Point.SADDLE_TOP: (480.0, 820.0),
    Point.SADDLE_NOSE: (500.0, 815.0),
    Point.BAR: (1000.0, 900.0),
}


def rotated(points: dict[Point, Pixel], degrees: float) -> dict[Point, Pixel]:
    """The scene turned anticlockwise on screen about (600, 1200)."""
    angle = math.radians(degrees)
    cx, cy = 600.0, 1200.0
    return {
        point: (
            cx + (x - cx) * math.cos(angle) + (y - cy) * math.sin(angle),
            cy - (x - cx) * math.sin(angle) + (y - cy) * math.cos(angle),
        )
        for point, (x, y) in points.items()
    }


def mirrored(points: dict[Point, Pixel]) -> dict[Point, Pixel]:
    return {point: (2000.0 - x, y) for point, (x, y) in points.items()}


@pytest.mark.parametrize("facing", ["right", "left"])
def test_measures_the_bike_from_the_clicks(facing: str) -> None:  # AC-9
    points = BIKE_POINTS if facing == "right" else mirrored(BIKE_POINTS)

    measured = Calibration(points, wheelbase_mm=1067, frame_s=1.0).measurements

    scale = 1.067
    assert measured.saddle_height_mm == pytest.approx(math.hypot(40, 700) * scale, abs=0.5)
    assert measured.setback_mm == pytest.approx(20 * scale, abs=0.5)
    assert measured.reach_mm == pytest.approx(500 * scale, abs=0.5)
    assert measured.drop_mm == pytest.approx(85 * scale, abs=0.5)


def test_a_saddle_ahead_of_the_bb_and_a_bar_above_it_read_negative() -> None:
    points = {**BIKE_POINTS, Point.SADDLE_NOSE: (540.0, 815.0), Point.BAR: (1000.0, 780.0)}

    measured = Calibration(points, wheelbase_mm=1000, frame_s=1.0).measurements

    assert measured.setback_mm == pytest.approx(-20)
    assert measured.drop_mm == pytest.approx(-35)


@pytest.mark.parametrize("facing", ["right", "left"])
@pytest.mark.parametrize("degrees", [2.0, -2.0])
def test_measurements_follow_the_axle_line_not_the_image(facing: str, degrees: float) -> None:
    points = BIKE_POINTS if facing == "right" else mirrored(BIKE_POINTS)
    level = Calibration(points, wheelbase_mm=1067, frame_s=1.0)

    tilted = Calibration(rotated(points, degrees), wheelbase_mm=1067, frame_s=1.0)  # AC-8.a

    assert abs(tilted.tilt_deg) == pytest.approx(2.0)
    for name in ("saddle_height_mm", "setback_mm", "reach_mm", "drop_mm"):
        assert getattr(tilted.measurements, name) == pytest.approx(
            getattr(level.measurements, name), abs=0.5
        ), name


@pytest.mark.parametrize("bar_point", list(BarPoint))
def test_a_calibration_keeps_where_the_bar_was_clicked(
    tmp_path: Path, bar_point: BarPoint
) -> None:  # FR-7 amendment
    path = tmp_path / "ride.calibration.json"
    calibration = Calibration(BIKE, wheelbase_mm=1000.0, frame_s=0.0, bar_point=bar_point)

    save_calibration(calibration, path)

    assert load_calibration(path).measurements.bar_point is bar_point


def test_a_calibration_from_before_the_hood_tip_was_clicked_at_the_top_of_the_hood(
    tmp_path: Path,
) -> None:  # FR-7 amendment
    path = tmp_path / "ride.calibration.json"
    saved = json.loads(calibration_to_json(Calibration(BIKE, wheelbase_mm=1000.0, frame_s=0.0)))
    del saved["bar_point"]
    path.write_text(json.dumps(saved), encoding="utf-8")

    assert load_calibration(path).bar_point is BarPoint.HOOD_TOP
    assert Calibration(BIKE, wheelbase_mm=1000.0, frame_s=0.0).bar_point is BarPoint.HOOD_TIP


def test_an_unknown_bar_point_is_a_damaged_calibration(tmp_path: Path) -> None:
    path = tmp_path / "ride.calibration.json"
    saved = json.loads(calibration_to_json(Calibration(BIKE, wheelbase_mm=1000.0, frame_s=0.0)))
    path.write_text(json.dumps(saved | {"bar_point": "stem"}), encoding="utf-8")

    with pytest.raises(CalibrationError, match="not a usable calibration"):
        load_calibration(path)


def test_a_calibration_keeps_the_size_of_the_frame_it_was_clicked_on(tmp_path: Path) -> None:
    path = tmp_path / "ride.calibration.json"
    calibration = Calibration(BIKE, wheelbase_mm=1000.0, frame_s=0.0, frame_size=(1920, 1440))

    save_calibration(calibration, path)

    assert load_calibration(path).frame_size == (1920, 1440)
    # Older calibrations don't record it.
    legacy = json.loads(calibration_to_json(Calibration(BIKE, wheelbase_mm=1000.0, frame_s=0.0)))
    assert "frame_size" not in legacy


@pytest.mark.parametrize("degrees", [0.0, 2.0, -3.0])
def test_an_offset_is_along_road_horizontal_and_vertical(degrees: float) -> None:
    calibration = Calibration(tilted(degrees), wheelbase_mm=1000.0, frame_s=0.0)
    (fx, fy), (ux, uy) = calibration.forward, calibration.up
    nose_x, nose_y = BIKE[Point.SADDLE_NOSE]
    # 30 mm ahead of and 20 mm above the saddle nose, at 1 mm per pixel.
    pixel = (nose_x + 30 * fx + 20 * ux, nose_y + 30 * fy + 20 * uy)

    assert calibration.offset_mm(pixel, Point.SADDLE_NOSE) == pytest.approx((30.0, 20.0))
    assert uy < 0  # up the image
