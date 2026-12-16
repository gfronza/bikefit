import json
import math
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from bikefit.errors import CalibrationError

LEVEL_TOLERANCE_DEG = 1.0  # FR-9


class Point(StrEnum):
    """The six calibration clicks (FR-7), in the order they're asked for."""

    REAR_AXLE = "rear axle"
    FRONT_AXLE = "front axle"
    BB = "BB centre"
    SADDLE_TOP = "saddle top"
    SADDLE_NOSE = "saddle nose"
    # Named BAR in stored calibrations, which `BarPoint` says where it was clicked.
    BAR = "hood tip"


class BarPoint(StrEnum):
    """Where the bar click was made (FR-7 amendment); reach and drop depend on it."""

    HOOD_TIP = "hood tip"
    HOOD_TOP = "top of the hood"
    """Before 2026-12-16: under the palm, so hard to click on the same spot twice."""


type Pixel = tuple[float, float]


@dataclass(frozen=True, slots=True)
class BikeMeasurements:
    """FR-10, in mm against road horizontal (the axle line), as the glossary defines them."""

    saddle_height_mm: float
    """Straight line from BB centre to the saddle top (OQ-6)."""
    setback_mm: float
    """Positive when the saddle nose is behind the BB."""
    reach_mm: float
    """Saddle nose to the bar click, along road horizontal."""
    drop_mm: float
    """Positive when the bar is below the saddle nose."""
    bar_point: BarPoint = BarPoint.HOOD_TIP
    """What reach and drop are measured to."""


@dataclass(frozen=True, slots=True)
class Calibration:
    points: Mapping[Point, Pixel]
    """Clicked positions in pixels of the decoded frame."""
    wheelbase_mm: float
    frame_s: float
    """Capture time of the still frame the points were clicked on."""
    bar_point: BarPoint = BarPoint.HOOD_TIP
    frame_size: tuple[int, int] | None = None
    """Width and height of the frame the points were clicked on; None before 2026-12-16."""

    def __post_init__(self) -> None:
        if set(self.points) != set(Point):
            missing = ", ".join(p.value for p in Point if p not in self.points)
            raise CalibrationError(f"calibration is missing points: {missing}")
        if not all(math.isfinite(v) for xy in self.points.values() for v in xy):
            raise CalibrationError("calibration points must be finite pixel positions")
        if not (math.isfinite(self.wheelbase_mm) and self.wheelbase_mm > 0):
            raise CalibrationError(f"wheelbase must be positive, got {self.wheelbase_mm} mm")
        if self.axle_distance_px == 0:
            raise CalibrationError("the two axle points are the same pixel")

    @property
    def axle_distance_px(self) -> float:
        return math.dist(self.points[Point.REAR_AXLE], self.points[Point.FRONT_AXLE])

    @property
    def mm_per_px(self) -> float:
        """FR-8: scale of the bike plane."""
        return self.wheelbase_mm / self.axle_distance_px

    @property
    def tilt_deg(self) -> float:
        """Road horizontal (the axle line) against image horizontal; positive when the front
        axle sits higher in the image, whichever way the bike faces."""
        (rear_x, rear_y), (front_x, front_y) = (
            self.points[Point.REAR_AXLE],
            self.points[Point.FRONT_AXLE],
        )
        return math.degrees(math.atan2(rear_y - front_y, abs(front_x - rear_x)))

    @property
    def forward(self) -> Pixel:
        """Unit vector along road horizontal, towards the front wheel, in image pixels."""
        rear, front = self.points[Point.REAR_AXLE], self.points[Point.FRONT_AXLE]
        return (
            (front[0] - rear[0]) / self.axle_distance_px,
            (front[1] - rear[1]) / self.axle_distance_px,
        )

    @property
    def up(self) -> Pixel:
        """Unit vector along road vertical, pointing up the image (image y grows downwards)."""
        forward = self.forward
        up = (forward[1], -forward[0])
        return (-up[0], -up[1]) if up[1] > 0 else up

    def offset_mm(self, pixel: Pixel, origin: Point) -> tuple[float, float]:
        """How far `pixel` is ahead of and above a clicked point, in mm at the bike plane."""
        dx, dy = pixel[0] - self.points[origin][0], pixel[1] - self.points[origin][1]
        (fx, fy), (ux, uy) = self.forward, self.up
        return (dx * fx + dy * fy) * self.mm_per_px, (dx * ux + dy * uy) * self.mm_per_px

    @property
    def measurements(self) -> BikeMeasurements:
        forward, up = self.forward, self.up

        def along(axis: Pixel, start: Point, end: Point) -> float:
            (x0, y0), (x1, y1) = self.points[start], self.points[end]
            return ((x1 - x0) * axis[0] + (y1 - y0) * axis[1]) * self.mm_per_px

        return BikeMeasurements(
            saddle_height_mm=math.dist(self.points[Point.BB], self.points[Point.SADDLE_TOP])
            * self.mm_per_px,
            setback_mm=-along(forward, Point.BB, Point.SADDLE_NOSE),
            reach_mm=along(forward, Point.SADDLE_NOSE, Point.BAR),
            drop_mm=-along(up, Point.SADDLE_NOSE, Point.BAR),
            bar_point=self.bar_point,
        )

    @property
    def level_warning(self) -> str | None:
        """FR-9 warning, or None when the axle line is within tolerance of level."""
        if abs(self.tilt_deg) <= LEVEL_TOLERANCE_DEG:
            return None
        higher = "front" if self.tilt_deg > 0 else "rear"
        return (
            f"The axle line is {abs(self.tilt_deg):.1f}° off level ({higher} axle higher). "
            "Measurements are already corrected to the axle line, but levelling the bike "
            "(e.g. with a front riser block) is still recommended."
        )


def calibration_path(clip_path: Path) -> Path:
    return clip_path.with_suffix(".calibration.json")


def calibration_to_json(calibration: Calibration) -> str:
    data = {
        "wheelbase_mm": calibration.wheelbase_mm,
        "frame_s": calibration.frame_s,
        "points": {point.name.lower(): list(xy) for point, xy in calibration.points.items()},
        "bar_point": calibration.bar_point.name.lower(),
    }
    if calibration.frame_size is not None:
        data["frame_size"] = list(calibration.frame_size)
    return json.dumps(data, indent=2) + "\n"


def calibration_from_json(text: str, source: str) -> Calibration:
    """Parse `calibration_to_json` output; `source` names where it came from in errors."""
    try:
        data = json.loads(text)
        points = {
            Point[name.upper()]: (float(xy[0]), float(xy[1])) for name, xy in data["points"].items()
        }
        return Calibration(
            points=points,
            wheelbase_mm=float(data["wheelbase_mm"]),
            frame_s=float(data["frame_s"]),
            # Calibrations from before the hood tip don't say where the bar was clicked.
            bar_point=BarPoint[data.get("bar_point", "hood_top").upper()],
            frame_size=None
            if (size := data.get("frame_size")) is None
            else (int(size[0]), int(size[1])),
        )
    except (ValueError, KeyError, TypeError, IndexError, AttributeError) as err:
        raise CalibrationError(f"{source} is not a usable calibration: {err}") from err


def save_calibration(calibration: Calibration, path: Path) -> None:
    path.write_text(calibration_to_json(calibration), encoding="utf-8")


def load_calibration(path: Path) -> Calibration:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, ValueError) as err:
        raise CalibrationError(f"{path.name} is not a usable calibration: {err}") from err
    return calibration_from_json(text, path.name)
