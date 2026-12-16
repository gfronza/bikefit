from dataclasses import replace

import pytest

from bikefit.calibration import Calibration, Point
from bikefit.kops import KopsGeometry, body_offset_mm, kops_geometry, why_not
from bikefit.profile import Discipline, Profile
from bikefit.setup_snapshot import Setup

FRAME = (1920, 1440)  # centre (960, 720)
SETUP = Setup(test_power_w=180, crank_length_mm=172.5, camera_distance_mm=3000)


def rider(hip_width_mm: int | None) -> Profile:
    return Profile(1700, 800, 90, 180, Discipline.GRAVEL, "", "", hip_width_mm)


def calibration(mirror: bool) -> Calibration:
    """Level, 1 mm per pixel, the BB 300 mm ahead of the image centre."""
    points = {
        Point.REAR_AXLE: (660.0, 1000.0),
        Point.FRONT_AXLE: (1660.0, 1000.0),
        Point.BB: (1260.0, 1050.0),
        Point.SADDLE_TOP: (1200.0, 400.0),
        Point.SADDLE_NOSE: (1220.0, 390.0),
        Point.BAR: (1700.0, 450.0),
    }
    if mirror:  # the other side filmed: the front wheel on the image's left
        points = {point: (FRAME[0] - x, y) for point, (x, y) in points.items()}
    return Calibration(points, wheelbase_mm=1000, frame_s=1.0)


@pytest.mark.parametrize(
    ("profile", "offset_mm"), [(None, 120.0), (rider(None), 120.0), (rider(300), 150.0)]
)
def test_the_body_plane_sits_half_the_hip_width_from_the_bike(
    profile: Profile | None, offset_mm: float
) -> None:  # FR-11, AC-11
    assert body_offset_mm(profile) == offset_mm


@pytest.mark.parametrize(("hip_width_mm", "ratio"), [(None, 0.96), (300, 0.95)])
def test_the_body_scale_shrinks_by_the_body_planes_offset(
    hip_width_mm: int | None, ratio: float
) -> None:  # AC-11
    geometry = kops_geometry(calibration(False), SETUP, rider(hip_width_mm), FRAME)

    assert geometry is not None
    assert geometry.body_mm_per_px == pytest.approx(ratio * geometry.mm_per_px, abs=1e-5)


@pytest.mark.parametrize("mirror", [False, True])
def test_a_knee_20_mm_ahead_of_the_spindle_reads_plus_20(mirror: bool) -> None:  # AC-18
    geometry = kops_geometry(calibration(mirror), SETUP, None, FRAME)
    assert geometry is not None
    # Spindle: BB 300 mm ahead of the centre, plus 172.5 mm of crank = 472.5 mm. A knee 20 mm
    # ahead of it, at 492.5 mm in the body plane, shows 492.5 / 0.96 = 513.02 px from the
    # centre. Scaling the knee-to-BB pixels by 0.96 instead would give +32.0 mm.
    x = 960 + 513.0208
    knee = (FRAME[0] - x, 300.0) if mirror else (x, 300.0)

    assert geometry.offset_mm(knee) == pytest.approx(20.0, abs=0.01)


def test_a_knee_behind_the_spindle_reads_negative() -> None:
    geometry = KopsGeometry(
        bb=(0.0, 0.0),
        forward=(1.0, 0.0),
        centre=(0.0, 0.0),
        mm_per_px=2.0,
        crank_mm=170.0,
        camera_distance_mm=3000.0,
        body_offset_mm=0.0,
    )

    assert geometry.offset_mm((80.0, -400.0)) == pytest.approx(-10.0)  # 160 mm vs 170 mm


@pytest.mark.parametrize(
    ("crank_mm", "distance_mm", "hip_width_mm", "needs"),
    [
        (172.5, 3000.0, None, None),
        (None, 3000.0, None, "crank length in the setup"),
        (172.5, None, None, "camera distance in the setup"),
        (None, None, None, "crank length and camera distance in the setup"),
        # Typed in cm: at or inside the body plane, the knee would be behind the camera.
        (172.5, 120.0, None, "a camera distance above 120 mm; check it's in mm"),
        (172.5, 150.0, 300, "a camera distance above 150 mm; check it's in mm"),
        (172.5, 151.0, 300, None),
    ],
)
def test_kops_needs_crank_length_and_a_camera_distance_beyond_the_body(
    crank_mm: float | None, distance_mm: float | None, hip_width_mm: int | None, needs: str | None
) -> None:  # FR-18 amendment
    setup = replace(SETUP, crank_length_mm=crank_mm, camera_distance_mm=distance_mm)
    profile = rider(hip_width_mm)

    assert why_not(setup, profile) == needs
    assert (kops_geometry(calibration(False), setup, profile, FRAME) is None) == (needs is not None)
