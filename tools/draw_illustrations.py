"""Draw the bundled guide illustrations (FR-42-FR-44): simple original line drawings.

Usage: uv run python tools/draw_illustrations.py

Writes SVG files into src/bikefit/illustrations/. The app only reads them; they're never drawn
at runtime. One generic bike and rider are shared, so every guide looks alike.
"""

import math
from collections.abc import Callable
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "src" / "bikefit" / "illustrations"
INK = "#222"
ACCENT = "#d9480f"
SOFT = "#9aa0a6"

type Point = tuple[float, float]

# A generic bike facing right, in drawing units (about 0.22 per mm).
REAR, FRONT, BB = (70.0, 200.0), (290.0, 200.0), (165.0, 215.0)
WHEEL_R = 75.0
SEAT_TOP = (132.6, 105.7)
SADDLE_TOP = (120.1, 63.5)
SADDLE_NOSE = (140.0, 64.0)
HEAD_TOP = (250.0, 92.0)
HEAD_BOTTOM = (260.2, 123.4)
STEM_START = (248.6, 87.8)  # stem centreline on the steerer, above the spacers
BAR = (270.1, 83.2)
PEDAL = (203.0, 215.0)


def svg(body: str, width: int = 400, height: int = 300) -> str:
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
        f'width="{width * 2}" height="{height * 2}" font-family="Helvetica, Arial, sans-serif">\n'
        f'<rect width="{width}" height="{height}" fill="white"/>\n{body}</svg>\n'
    )


def line(
    a: Point, b: Point, colour: str = INK, width: float = 3, dash: str = "", cap: str = "round"
) -> str:
    dashes = f' stroke-dasharray="{dash}"' if dash else ""
    return (
        f'<line x1="{a[0]:.1f}" y1="{a[1]:.1f}" x2="{b[0]:.1f}" y2="{b[1]:.1f}" '
        f'stroke="{colour}" stroke-width="{width}" stroke-linecap="{cap}"{dashes}/>\n'
    )


def circle(c: Point, r: float, colour: str = INK, width: float = 3, fill: str = "none") -> str:
    return (
        f'<circle cx="{c[0]:.1f}" cy="{c[1]:.1f}" r="{r}" stroke="{colour}" '
        f'stroke-width="{width}" fill="{fill}"/>\n'
    )


def dot(c: Point, r: float = 4, colour: str = INK) -> str:
    return circle(c, r, colour, 0, colour)


def text(at: Point, words: str, size: int = 14, colour: str = INK, anchor: str = "middle") -> str:
    return (
        f'<text x="{at[0]:.1f}" y="{at[1]:.1f}" font-size="{size}" fill="{colour}" '
        f'text-anchor="{anchor}">{words}</text>\n'
    )


def path(d: str, colour: str = INK, width: float = 3, fill: str = "none") -> str:
    return (
        f'<path d="{d}" stroke="{colour}" stroke-width="{width}" fill="{fill}" '
        'stroke-linecap="round" stroke-linejoin="round"/>\n'
    )


def arrow(a: Point, b: Point, label: str = "", offset: Point = (0, -8)) -> str:
    """A two-headed measuring arrow from a to b, in the accent colour."""
    angle = math.atan2(b[1] - a[1], b[0] - a[0])
    heads = ""
    for tip, direction in ((a, angle), (b, angle + math.pi)):
        for turn in (0.45, -0.45):
            end = (tip[0] + 9 * math.cos(direction + turn), tip[1] + 9 * math.sin(direction + turn))
            heads += line(tip, end, ACCENT, 2.5)
    middle = ((a[0] + b[0]) / 2 + offset[0], (a[1] + b[1]) / 2 + offset[1])
    return line(a, b, ACCENT, 2.5) + heads + (text(middle, label, 14, ACCENT) if label else "")


def bike(colour: str = INK) -> str:
    """The generic bike: wheels, frame, fork, saddle, stem, drop bar and crank."""
    parts = [
        circle(REAR, WHEEL_R, colour, 2.5),
        circle(FRONT, WHEEL_R, colour, 2.5),
        dot(REAR, 3, colour),
        dot(FRONT, 3, colour),
        line(BB, REAR, colour),
        line(SEAT_TOP, REAR, colour),
        line(BB, SEAT_TOP, colour),
        line(SEAT_TOP, HEAD_TOP, colour),
        line(BB, HEAD_BOTTOM, colour),
        line(HEAD_TOP, HEAD_BOTTOM, colour, 5),
        path(
            f"M{HEAD_BOTTOM[0]},{HEAD_BOTTOM[1]} Q{FRONT[0] - 6},{FRONT[1] - 40} "
            f"{FRONT[0]},{FRONT[1]}",
            colour,
        ),
        line(SEAT_TOP, (SADDLE_TOP[0] + 3, SADDLE_TOP[1] + 6), colour, 2.5),
        path(
            f"M{SADDLE_TOP[0] - 16},{SADDLE_TOP[1] - 1} L{SADDLE_NOSE[0]},{SADDLE_NOSE[1]}",
            colour,
            5,
        ),
        line(HEAD_TOP, STEM_START, colour, 5),
        line(STEM_START, BAR, colour, 4),
        path(
            f"M{BAR[0]},{BAR[1]} L{BAR[0] + 10},{BAR[1] - 2} Q{BAR[0] + 20},{BAR[1] + 4} "
            f"{BAR[0] + 14},{BAR[1] + 22} Q{BAR[0] + 9},{BAR[1] + 30} {BAR[0] + 2},{BAR[1] + 28}",
            colour,
        ),
        circle(BB, 18, colour, 2),
        line(BB, PEDAL, colour, 4),
        line((PEDAL[0] - 7, PEDAL[1]), (PEDAL[0] + 7, PEDAL[1]), colour, 4),
        dot(BB, 3, colour),
    ]
    return "".join(parts)


# Bike drawings are scaled into the page by SCALE and moved by OFFSET, leaving room for a caption.
SCALE = 0.78
OFFSET = (48.0, 56.0)
LABEL = 18  # font size inside a scene; it's scaled down with everything else


def scene(body: str, outside: str = "") -> str:
    """A drawing in bike coordinates, fitted into the page above an optional caption."""
    group = f'<g transform="translate({OFFSET[0]},{OFFSET[1]}) scale({SCALE})">\n{body}</g>\n'
    return svg(group + outside)


def knee_of(start: Point, end: Point, first: float, second: float, forward: bool) -> Point:
    """The joint between two limb segments of the given lengths, bent forward or back."""
    dx, dy = end[0] - start[0], end[1] - start[1]
    span = math.hypot(dx, dy)
    along = (first**2 - second**2 + span**2) / (2 * span)
    side = math.sqrt(first**2 - along**2)
    base = (start[0] + along * dx / span, start[1] + along * dy / span)
    sign = 1 if forward else -1
    return (base[0] + sign * side * dy / span, base[1] - sign * side * dx / span)


HIP = (116.0, 56.0)
KNEE = knee_of(HIP, PEDAL, 96, 105, forward=True)
SHOULDER = (HIP[0] + 125 * math.cos(math.radians(35)), HIP[1] - 125 * math.sin(math.radians(35)))
HOOD = (BAR[0] + 12, BAR[1] + 1)
ELBOW = knee_of(SHOULDER, HOOD, 61, 61, forward=False)
HEAD = (SHOULDER[0] + 18, SHOULDER[1] - 22)


def rider_on_bike(colour: str = SOFT) -> str:
    """A riding figure: hip over the saddle, hands on the hoods, foot on the pedal."""
    return "".join(
        [
            line(HIP, KNEE, colour, 9),
            line(KNEE, PEDAL, colour, 7),
            line((PEDAL[0] - 14, PEDAL[1] - 3), (PEDAL[0] + 16, PEDAL[1] + 1), colour, 6),
            line(HIP, SHOULDER, colour, 10),
            line(SHOULDER, ELBOW, colour, 6),
            line(ELBOW, HOOD, colour, 6),
            circle(HEAD, 14, colour, 5),
        ]
    )


def standing_person(x: float, floor: float, height: float, colour: str = INK) -> str:
    """A front-facing figure of the given drawn height, feet on the floor line."""
    head_r = height * 0.065
    top = floor - height
    neck = top + 2 * head_r
    hips = floor - height * 0.48
    return "".join(
        [
            circle((x, top + head_r), head_r, colour, 2.5),
            line((x, neck), (x, hips), colour, 3),
            line((x, neck + 8), (x - 22, hips - 10), colour, 3),
            line((x, neck + 8), (x + 22, hips - 10), colour, 3),
            line((x, hips), (x - 14, floor), colour, 3),
            line((x, hips), (x + 14, floor), colour, 3),
        ]
    )


def floor_and_wall(floor: float = 270, wall: float = 120) -> str:
    return line((20, floor), (380, floor), SOFT, 2) + line((wall, 20), (wall, floor), SOFT, 2)


def caption(words: str, colour: str = SOFT) -> str:
    return text((200, 290), words, 13, colour)


def extension(a: Point, b: Point) -> str:
    return line(a, b, ACCENT, 1.5, "3 3")


ILLUSTRATIONS: dict[str, str] = {}


def drawing(name: str) -> Callable[[Callable[[], str]], Callable[[], str]]:
    def register(draw: Callable[[], str]) -> Callable[[], str]:
        ILLUSTRATIONS[name] = draw()
        return draw

    return register


@drawing("height")
def _height() -> str:
    x, floor, tall = 200, 270, 230
    return svg(
        floor_and_wall(floor, 160)
        + standing_person(x, floor, tall)
        + line((160, floor - tall), (230, floor - tall), INK, 4)  # a book flat on the head
        + arrow((150, floor), (150, floor - tall), "height", (-28, 0))
        + text((290, 90), "barefoot,", 13)
        + text((290, 108), "back to the wall", 13)
    )


@drawing("inseam")
def _inseam() -> str:
    x, floor, tall = 200, 270, 230
    crotch = floor - tall * 0.48
    return svg(
        floor_and_wall(floor, 150)
        + standing_person(x, floor, tall)
        + path(f"M170,{crotch} L230,{crotch} L230,{crotch + 8} L170,{crotch + 8} Z", INK, 2.5)
        + arrow((140, floor), (140, crotch), "inseam", (-30, 0))
        + text((300, crotch - 20), "book pressed up", 13)
        + text((300, crotch - 2), "like a saddle", 13)
    )


@drawing("hip_width")
def _hip_width() -> str:
    x, floor, tall = 200, 270, 230
    hips = floor - tall * 0.48
    books = "".join(
        path(
            f"M{side - 4},{hips - 26} L{side + 4},{hips - 26} L{side + 4},{hips + 18}"
            f" L{side - 4},{hips + 18} Z",
            INK,
            2.5,
        )
        for side in (x - 26, x + 26)
    )
    return svg(
        line((20, floor), (380, floor), SOFT, 2)
        + standing_person(x, floor, tall)
        + line((x - 18, hips), (x + 18, hips), INK, 3)  # the pelvis, at its widest
        + books
        + arrow((x - 30, hips + 34), (x + 30, hips + 34), "hip width", (-82, 5))
        + text((310, hips - 20), "two books flat against", 13)
        + text((310, hips - 2), "the widest part", 13)
    )


@drawing("power")
def _power() -> str:
    return svg(
        path(
            "M120,60 L280,60 Q295,60 295,75 L295,205 Q295,220 280,220 L120,220 "
            "Q105,220 105,205 L105,75 Q105,60 120,60 Z",
            INK,
            4,
        )
        + text((200, 102), "ERG", 22, ACCENT)
        + text((200, 165), "180 W", 50, INK)
        + text((200, 200), "target power", 14, SOFT)
        + caption("set the trainer to ERG at this power")
    )


# The cockpit close-up, in page coordinates: 1.6 units per mm.
TILT = math.radians(73)  # head tube angle
UP = (-math.cos(TILT), -math.sin(TILT))  # up the steerer
FORWARD = (math.sin(TILT), -math.cos(TILT))  # square to the steerer, ahead
HEAD_TUBE_TOP = (150.0, 180.0)
STEM_AXIS = (HEAD_TUBE_TOP[0] + 40 * UP[0], HEAD_TUBE_TOP[1] + 40 * UP[1])  # 25 mm of spacers
STEM_RISE = 0.0  # a -17 degree stem on a 73 degree head tube sits level
BAR_CENTRE = (STEM_AXIS[0] + 160 * math.cos(STEM_RISE), STEM_AXIS[1] - 160 * math.sin(STEM_RISE))


def along(start: Point, direction: Point, distance: float) -> Point:
    return (start[0] + direction[0] * distance, start[1] + direction[1] * distance)


def cockpit() -> str:
    """Head tube, spacers, stem clamp, stem and bar, seen from the drive side."""
    bottom = along(HEAD_TUBE_TOP, UP, -75)
    clamp = [
        along(along(STEM_AXIS, UP, d), FORWARD, w) for d, w in ((-20, -16), (20, -16), (20, 16))
    ] + [along(along(STEM_AXIS, UP, -20), FORWARD, 16)]
    stack = [along(HEAD_TUBE_TOP, FORWARD, w) for w in (-13, 13)]
    stack += [along(p, UP, 20) for p in reversed(stack)]
    return (
        line(HEAD_TUBE_TOP, bottom, INK, 30, cap="butt")
        + path("M" + " L".join(f"{x:.1f},{y:.1f}" for x, y in stack) + " Z", INK, 2.5, "#e6e6e6")
        + line(STEM_AXIS, BAR_CENTRE, INK, 20)
        + path("M" + " L".join(f"{x:.1f},{y:.1f}" for x, y in clamp) + " Z", INK, 3, "white")
        + circle(BAR_CENTRE, 18, INK, 4, "white")
        + line(along(STEM_AXIS, UP, 45), along(HEAD_TUBE_TOP, UP, -80), SOFT, 1.5, "5 4")
    )


@drawing("stem_length")
def _stem_length() -> str:
    normal = (-math.sin(STEM_RISE), -math.cos(STEM_RISE))  # square to the stem, upward
    a, b = along(STEM_AXIS, normal, 55), along(BAR_CENTRE, normal, 55)
    return svg(
        cockpit()
        + dot(STEM_AXIS, 4, ACCENT)
        + dot(BAR_CENTRE, 4, ACCENT)
        + extension(STEM_AXIS, along(a, normal, 6))
        + extension(BAR_CENTRE, along(b, normal, 6))
        + arrow(a, b)
        + text(along(((a[0] + b[0]) / 2, (a[1] + b[1]) / 2), normal, 12), "stem length", 14, ACCENT)
        + caption("steerer centre to bar centre, as printed on the stem")
    )


@drawing("stem_angle")
def _stem_angle() -> str:
    radius = 110
    square = along(STEM_AXIS, FORWARD, 210)
    arc_from = along(STEM_AXIS, FORWARD, radius)
    arc_to = (
        STEM_AXIS[0] + radius * math.cos(STEM_RISE),
        STEM_AXIS[1] - radius * math.sin(STEM_RISE),
    )
    return svg(
        cockpit()
        + line(STEM_AXIS, square, ACCENT, 2, "6 4")
        + path(
            f"M{arc_from[0]:.1f},{arc_from[1]:.1f} A{radius},{radius} 0 0 1 "
            f"{arc_to[0]:.1f},{arc_to[1]:.1f}",
            ACCENT,
            2.5,
        )
        + text((square[0], square[1] - 12), "square to the steerer", 12, ACCENT, "end")
        + text((STEM_AXIS[0] + 100, STEM_AXIS[1] - 45), "stem angle", 14, ACCENT, "end")
        + line(
            (STEM_AXIS[0] + 102, STEM_AXIS[1] - 40),
            (STEM_AXIS[0] + 108, STEM_AXIS[1] - 20),
            ACCENT,
            1.5,
        )
        + caption("as printed on the stem; negative points below the square line")
    )


@drawing("spacer_stack")
def _spacer_stack() -> str:
    back = (-FORWARD[0], -FORWARD[1])
    a, b = along(HEAD_TUBE_TOP, back, 45), along(STEM_AXIS, back, 45)
    return svg(
        cockpit()
        + dot(HEAD_TUBE_TOP, 4, ACCENT)
        + dot(STEM_AXIS, 4, ACCENT)
        + extension(HEAD_TUBE_TOP, along(a, back, 6))
        + extension(STEM_AXIS, along(b, back, 6))
        + arrow(a, b)
        + text((a[0] - 14, (a[1] + b[1]) / 2 + 5), "spacers", 14, ACCENT, "end")
        + caption("head tube top to the middle of the stem clamp")
    )


@drawing("crank_length")
def _crank_length() -> str:
    axle, pedal = (110.0, 150.0), (300.0, 150.0)
    return svg(
        circle(axle, 70, SOFT, 2)
        + path(
            f"M{axle[0]},{axle[1] - 18} L{pedal[0]},{pedal[1] - 11} "
            f"L{pedal[0]},{pedal[1] + 11} L{axle[0]},{axle[1] + 18} Z",
            INK,
            3,
        )
        + circle(axle, 9, INK, 3)
        + circle(pedal, 7, INK, 3)
        + text((215, 155), "172.5", 15, ACCENT)
        + arrow((axle[0], axle[1] - 48), (pedal[0], pedal[1] - 48), "crank length", (0, -10))
        + extension(axle, (axle[0], axle[1] - 56))
        + extension(pedal, (pedal[0], pedal[1] - 56))
        + caption("printed on the inside of the crank arm, in mm")
    )


@drawing("wheelbase")
def _wheelbase() -> str:
    below = WHEEL_R + REAR[1] + 4
    return scene(
        bike()
        + extension(REAR, (REAR[0], below + 5))
        + extension(FRONT, (FRONT[0], below + 5))
        + arrow((REAR[0], below), (FRONT[0], below))
        + text(((REAR[0] + FRONT[0]) / 2, below + 20), "axle centre to axle centre", LABEL, ACCENT)
        + dot(REAR, 6, ACCENT)
        + dot(FRONT, 6, ACCENT)
    )


@drawing("camera_distance")
def _camera_distance() -> str:
    # Seen from above: the bike is a line, the camera sits square to it.
    camera = (200.0, 215.0)
    return svg(
        line((90, 70), (310, 70), INK, 6)
        + text((200, 52), "bike, seen from above", 13, SOFT)
        + path(
            f"M{camera[0] - 18},{camera[1]} L{camera[0] + 18},{camera[1]} "
            f"L{camera[0] + 18},{camera[1] + 22} L{camera[0] - 18},{camera[1] + 22} Z",
            INK,
            3,
        )
        + line((camera[0] - 18, camera[1]), (110, 70), SOFT, 1.5, "4 4")
        + line((camera[0] + 18, camera[1]), (290, 70), SOFT, 1.5, "4 4")
        + arrow((camera[0], camera[1] - 4), (camera[0], 74), "D", (14, 0))
        + text((camera[0] + 26, camera[1] + 16), "lens", 13, SOFT, "start")
        + caption("floor distance from the lens to the bike's centre line")
    )


@drawing("tape_check")
def _tape_check() -> str:
    below = BB[1] + 40
    plumb_foot = (SADDLE_NOSE[0], below)
    return scene(
        bike(SOFT)
        + arrow(BB, SADDLE_TOP)
        + text((SADDLE_TOP[0] - 24, SADDLE_TOP[1] + 30), "saddle height", LABEL, ACCENT, "end")
        + line(SADDLE_NOSE, plumb_foot, ACCENT, 1.5, "4 3")
        + extension(BB, (BB[0], below + 8))
        + arrow((SADDLE_NOSE[0], below), (BB[0], below))
        + text(((SADDLE_NOSE[0] + BB[0]) / 2, below + 26), "setback", LABEL, ACCENT)
        + dot(BB, 5, ACCENT)
        + dot(SADDLE_TOP, 5, ACCENT)
        + dot(SADDLE_NOSE, 5, ACCENT),
        caption("BB centre to saddle top; plumb line from the saddle nose"),
    )


# The brake hood on the bar's forward bend, rising to a tip ahead of the hand (FR-7).
HOOD_TIP = (BAR[0] + 21, BAR[1] - 7)


def hood(colour: str) -> str:
    """The brake hood and lever, drawn only where the hood tip is the point to click."""
    return path(
        f"M{BAR[0] + 6},{BAR[1] - 2} L{HOOD_TIP[0]},{HOOD_TIP[1]} "
        f"L{HOOD_TIP[0] - 2},{HOOD_TIP[1] + 6} L{BAR[0] + 17},{BAR[1] + 8}",
        colour,
        3,
    ) + line((BAR[0] + 17, BAR[1] + 8), (BAR[0] + 19, BAR[1] + 30), colour, 2)


# The six calibration clicks (FR-43), named after bikefit.calibration.Point.
CALIBRATION_POINTS = {
    "rear_axle": REAR,
    "front_axle": FRONT,
    "bb": BB,
    "saddle_top": SADDLE_TOP,
    "saddle_nose": SADDLE_NOSE,
    "bar": HOOD_TIP,
}

for _name, _point in CALIBRATION_POINTS.items():
    # The hood is small: a wider ring leaves it in view around the dot.
    _ring = 24 if _name == "bar" else 16
    _edge = _ring * 0.75
    ILLUSTRATIONS[f"click_{_name}"] = scene(
        bike(SOFT)
        + (hood(INK) if _name == "bar" else "")
        + circle(_point, _ring, ACCENT, 3.5)
        + dot(_point, 5, ACCENT)
        + line(
            (_point[0] + _edge, _point[1] - _edge),
            (_point[0] + _edge + 18, _point[1] - _edge - 18),
            ACCENT,
            3,
        )
    )


@drawing("setup_distance_height")
def _setup_distance_height() -> str:
    camera = (380.0, (HIP[1] + BB[1]) / 2)
    floor = REAR[1] + WHEEL_R
    return scene(
        bike()
        + rider_on_bike()
        + line((camera[0], camera[1] + 12), (camera[0] - 20, floor), INK, 3)
        + line((camera[0], camera[1] + 12), (camera[0] + 20, floor), INK, 3)
        + path(
            f"M{camera[0] - 14},{camera[1] - 12} L{camera[0] + 14},{camera[1] - 12} "
            f"L{camera[0] + 14},{camera[1] + 12} L{camera[0] - 14},{camera[1] + 12} Z",
            INK,
            3,
            "white",
        )
        + line(HIP, (camera[0] + 22, HIP[1]), ACCENT, 1.5, "5 4")
        + line(BB, (camera[0] + 22, BB[1]), ACCENT, 1.5, "5 4")
        + text((camera[0] + 26, HIP[1] + 6), "hip", LABEL, ACCENT, "start")
        + text((camera[0] + 26, BB[1] + 6), "BB", LABEL, ACCENT, "start"),
        caption("lens between BB and hip height, 2-5 m from the bike", ACCENT),
    )


def camera_from_above(centre: Point, angle_deg: float, colour: str) -> str:
    box = (
        f"M{centre[0] - 16},{centre[1]} L{centre[0] + 16},{centre[1]} "
        f"L{centre[0] + 16},{centre[1] + 20} L{centre[0] - 16},{centre[1] + 20} Z"
    )
    aim = (centre[0], centre[1] - 150)
    return (
        f'<g transform="rotate({angle_deg} {centre[0]} {centre[1] + 10})">\n'
        + path(box, INK, 3)
        + line(centre, aim, colour, 2.5, "6 4")
        + "</g>\n"
    )


@drawing("setup_square")
def _setup_square() -> str:
    body = ""
    for x, angle, label, colour in ((110.0, 0, "square", ACCENT), (300.0, -25, "angled", SOFT)):
        body += line((x - 80, 80), (x + 80, 80), INK, 6)
        body += camera_from_above((x, 230.0), angle, colour)
        body += text((x, 272), label, 15, colour)
    return svg(
        body
        + text((110, 60), "\u2713", 22, ACCENT)
        + text((300, 60), "\u2717", 22, SOFT)
        + caption("seen from above: aim at right angles to the bike")
    )


@drawing("setup_framing")
def _setup_framing() -> str:
    return scene(
        bike()
        + rider_on_bike()
        + path("M-20,-66 L385,-66 L385,285 L-20,285 Z", ACCENT, 4)
        + dot(REAR, 7, ACCENT)
        + dot(FRONT, 7, ACCENT),
        caption("both axles, the whole rider and the bar in view", ACCENT),
    )


@drawing("setup_lighting")
def _setup_lighting() -> str:
    lamp = (360.0, -30.0)
    rays = "".join(
        line(
            along(lamp, (-math.cos(a), math.sin(a)), 26),
            along(lamp, (-math.cos(a), math.sin(a)), 70),
            ACCENT,
            2.5,
        )
        for a in (0.3, 0.6, 0.9, 1.2)
    )
    return scene(
        bike(SOFT) + rider_on_bike(INK) + circle(lamp, 18, ACCENT, 3.5) + rays,
        caption("even light on the filmed side; no bright window behind the rider"),
    )


@drawing("setup_clothing")
def _setup_clothing() -> str:
    joints = "".join(circle(j, 12, ACCENT, 3.5) for j in (SHOULDER, ELBOW, HIP, KNEE, PEDAL))
    return scene(
        bike(SOFT) + rider_on_bike(INK) + joints,
        caption("tight kit that stands out from the background; joints visible"),
    )


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for old in OUT.glob("*.svg"):
        old.unlink()
    for name, content in ILLUSTRATIONS.items():
        (OUT / f"{name}.svg").write_text(content, encoding="utf-8")
    print(f"wrote {len(ILLUSTRATIONS)} illustrations to {OUT}")


if __name__ == "__main__":
    main()
