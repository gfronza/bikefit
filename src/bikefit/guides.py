"""Guides for the measurements the rider takes by hand (FR-42) and their typical ranges (FR-45)."""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path

from bikefit.calibration import Point

ILLUSTRATIONS = Path(__file__).parent / "illustrations"


def click_example(point: Point) -> Path:
    """The drawing that highlights where to click for this calibration point (FR-43)."""
    return ILLUSTRATIONS / f"click_{point.name.lower()}.svg"


@dataclass(frozen=True, slots=True)
class Guide:
    title: str
    illustration: str
    """The bundled SVG's name in ILLUSTRATIONS, without the extension."""
    instructions: str
    unit: str
    low: float
    high: float

    @property
    def picture(self) -> Path:
        return ILLUSTRATIONS / f"{self.illustration}.svg"

    @property
    def typical(self) -> str:
        return f"{self.low:g} to {self._in_unit(self.high)}"

    def warning(self, value: float) -> str | None:
        """Why the value looks mistyped, or None when it's in the typical range."""
        if self.low <= value <= self.high:
            return None
        return f"{self.title} {self._in_unit(value)} is outside the typical {self.typical}"

    def _in_unit(self, value: float) -> str:
        return f"{value:g}°" if self.unit == "°" else f"{value:g} {self.unit}"


# Keyed by the field names the profile, setup snapshot and calibration use.
GUIDES = {
    "height_mm": Guide(
        "Height",
        "height",
        "Stand barefoot with your heels, back and head against a wall. Lay a book flat on your "
        "head, square to the wall, and mark where its underside touches. Measure from the floor "
        "to the mark.",
        "mm",
        1400,
        2100,
    ),
    "inseam_mm": Guide(
        "Inseam",
        "inseam",
        "Stand barefoot against a wall with your feet about 15 cm apart. Pull a book up between "
        "your legs, spine up, as firmly as a saddle would press. Keep it level and mark where "
        "its top meets the wall. Measure from the floor to the mark, and take the average of "
        "three tries.",
        "mm",
        600,
        1000,
    ),
    "hip_width_mm": Guide(
        "Hip width",
        "hip_width",
        "Stand barefoot with your feet together. Press two books flat against the outside of "
        "your hips at their widest point, the bony bumps at the top of your thighs, keeping "
        "the books parallel. Step away and measure the gap between them.",
        "mm",
        250,
        450,
    ),
    "test_power_w": Guide(
        "Power",
        "power",
        "The power the trainer holds in ERG mode during the test. Pick a steady endurance "
        "effort you could keep for an hour, and use the same power for every test so they "
        "compare: a harder effort changes how you sit and pedal.",
        "W",
        50,
        500,
    ),
    "stem_length_mm": Guide(
        "Stem length",
        "stem_length",
        "Most stems have their length printed on them, often on the side or under the "
        "faceplate. If not, measure from the centre of the steerer to the centre of the "
        "handlebar, along the stem.",
        "mm",
        60,
        150,
    ),
    "stem_angle_deg": Guide(
        "Stem angle",
        "stem_angle",
        "The angle printed on the stem, measured from a line square to the steerer, not from "
        "the floor. Fitted the usual way, logo up, the stem angles down from that line, so the "
        "value is negative, for example -6°, even though on the bike it often rises above "
        "level. Flipped, logo down, use the positive value.",
        "°",
        -17,
        35,
    ),
    "spacer_stack_mm": Guide(
        "Spacer stack",
        "spacer_stack",
        "Measure along the steerer from the top of the head tube (the headset cap included) to "
        "the middle of the stem clamp. That's the spacers below the stem plus half the clamp's "
        "height, about 20 mm with no spacers.",
        "mm",
        15,
        80,
    ),
    "crank_length_mm": Guide(
        "Crank length",
        "crank_length",
        "Read the length printed on the inside of the crank arm, near the pedal hole, "
        "for example 172.5. It's measured from the centre of the bottom bracket axle to the "
        "centre of the pedal hole.",
        "mm",
        150,
        180,
    ),
    "wheelbase_mm": Guide(
        "Wheelbase",
        "wheelbase",
        "Take it from your bike's geometry table for your frame size. To measure it, stand the "
        "bike upright with the front wheel straight and measure from the centre of the rear "
        "axle to the centre of the front axle, on both sides, and take the average.",
        "mm",
        950,
        1250,
    ),
    "camera_distance_mm": Guide(
        "Camera distance",
        "camera_distance",
        "Measure along the floor from the iPhone's lens straight across to the bike's centre "
        "line, the line through the middle of both tyres. Keep the camera square to the bike "
        "while you measure.",
        "mm",
        2000,
        5000,
    ),
    "tape_saddle_height_mm": Guide(
        "Saddle height (tape)",
        "tape_check",
        "With a tape measure, measure in a straight line from the centre of the bottom "
        "bracket to the top of the saddle, along the seat tube. This checks the height "
        "the calibration clicks found.",
        "mm",
        550,
        900,
    ),
    "tape_setback_mm": Guide(
        "Setback (tape)",
        "tape_check",
        "Level the bike first: both axle centres at the same height above the floor, so "
        "raise the front wheel if the trainer lifts the rear. Hang a plumb line (a string "
        "with a weight) from the saddle nose and measure level from the line to the centre of "
        "the bottom bracket. This checks the setback the calibration clicks found.",
        "mm",
        0,
        120,
    ),
}


type Ranges = Mapping[str, tuple[float, float]]
"""Typical ranges the rider changed in Settings, as (low, high) by GUIDES key (FR-45)."""


def guide(name: str, changed: Ranges) -> Guide:
    """GUIDES[name], with the rider's typical range if they changed it."""
    if name not in changed:
        return GUIDES[name]
    low, high = changed[name]
    return replace(GUIDES[name], low=low, high=high)


@dataclass(frozen=True, slots=True)
class SetupStep:
    title: str
    illustration: str
    instructions: str

    @property
    def picture(self) -> Path:
        return ILLUSTRATIONS / f"{self.illustration}.svg"


# The camera-setup guide (FR-44), shown before a bike's first test.
CAMERA_SETUP = (
    SetupStep(
        "Distance and height",
        "setup_distance_height",
        "Put the iPhone on a tripod 2 to 5 m from the bike, on the filmed side, in landscape. "
        "Set the lens between the height of the bottom bracket and your hip.",
    ),
    SetupStep(
        "Square to the bike",
        "setup_square",
        "Aim the camera at right angles to the bike. An angled camera shortens the bike and "
        "skews every angle it measures.",
    ),
    SetupStep(
        "Framing",
        "setup_framing",
        "Frame both axles, your whole body and the bar, with a little space around them. "
        "Don't zoom, and keep the tripod still from calibration to the end of the test.",
    ),
    SetupStep(
        "Lighting",
        "setup_lighting",
        "Light the filmed side evenly. A bright window or lamp behind you turns you into a "
        "silhouette. If the picture looks grainy, add a lamp: 60 fps needs more light.",
    ),
    SetupStep(
        "Clothing",
        "setup_clothing",
        "Wear tight kit that stands out from the background, so your shoulders, elbows, hips, "
        "knees and ankles are easy to see. Loose shorts or a baggy jacket hide them.",
    ),
)
