"""The KOPS offset (FR-11, FR-18): the knee against the pedal spindle at 3 o'clock, in mm."""

from dataclasses import dataclass

from bikefit.calibration import Calibration, Pixel, Point
from bikefit.profile import Profile
from bikefit.setup_snapshot import Setup

DEFAULT_BODY_OFFSET_MM = 120.0


@dataclass(frozen=True, slots=True)
class KopsGeometry:
    """Places the knee and the pedal spindle along road horizontal.

    The knee is in the body plane, `body_offset_mm` nearer the camera than the bike's centre
    plane, so it is scaled by (D - L) / D. Each point is scaled by its own offset from the
    image centre, where the camera's axis is: scaling the knee-to-BB difference by one factor
    would be off by the BB's distance from the centre times L / D.
    """

    bb: Pixel
    forward: Pixel
    """Unit vector along road horizontal, towards the front wheel."""
    centre: Pixel
    mm_per_px: float
    """In the bike's centre plane."""
    crank_mm: float
    camera_distance_mm: float
    body_offset_mm: float

    def __post_init__(self) -> None:
        assert self.camera_distance_mm > self.body_offset_mm, "the body plane is behind the camera"

    @property
    def body_mm_per_px(self) -> float:
        distance = self.camera_distance_mm
        return self.mm_per_px * (distance - self.body_offset_mm) / distance

    def offset_mm(self, knee: Pixel) -> float:
        """Positive when the knee is ahead of the pedal spindle."""
        spindle = self._along(self.bb) * self.mm_per_px + self.crank_mm
        return self._along(knee) * self.body_mm_per_px - spindle

    def _along(self, point: Pixel) -> float:
        dx, dy = point[0] - self.centre[0], point[1] - self.centre[1]
        return dx * self.forward[0] + dy * self.forward[1]


def body_offset_mm(profile: Profile | None) -> float:
    """FR-11: half the rider's hip width, or the default when it isn't measured."""
    if profile is None or profile.hip_width_mm is None:
        return DEFAULT_BODY_OFFSET_MM
    return profile.hip_width_mm / 2


def why_not(setup: Setup, profile: Profile | None) -> str | None:
    """What the KOPS offset needs that this test lacks, completing "The KOPS offset needs";
    None when it can be measured."""
    needed = (
        ("crank length", setup.crank_length_mm),
        ("camera distance", setup.camera_distance_mm),
    )
    if missing := [label for label, value in needed if value is None]:
        return f"{' and '.join(missing)} in the setup"
    offset = body_offset_mm(profile)
    if setup.camera_distance_mm is not None and setup.camera_distance_mm <= offset:
        # Typed in cm, most likely: the knee would land behind the camera.
        return f"a camera distance above {offset:g} mm; check it's in mm"
    return None


def kops_geometry(
    calibration: Calibration,
    setup: Setup,
    profile: Profile | None,
    frame_size: tuple[int, int],
) -> KopsGeometry | None:
    """None when the KOPS offset can't be measured (`why_not`)."""
    if why_not(setup, profile) is not None:
        return None
    assert setup.crank_length_mm is not None and setup.camera_distance_mm is not None
    width, height = frame_size
    return KopsGeometry(
        bb=calibration.points[Point.BB],
        forward=calibration.forward,
        centre=(width / 2, height / 2),
        mm_per_px=calibration.mm_per_px,
        crank_mm=setup.crank_length_mm,
        camera_distance_mm=setup.camera_distance_mm,
        body_offset_mm=body_offset_mm(profile),
    )
