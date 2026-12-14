import math

import pytest

from bikefit.bike import Bike, Geometry
from bikefit.errors import BikeError
from bikefit.tracking import Side


@pytest.mark.parametrize(
    ("geometry", "message"),
    [
        ({"stack_mm": 0.0}, "stack must be above 0 mm"),
        ({"wheelbase_mm": -1067.0}, "wheelbase must be above 0 mm"),
        ({"reach_mm": math.nan}, "reach must be a number"),
        ({"seat_tube_angle_deg": 90.0}, "seat tube angle must be between 0 and 90°"),
        ({"head_tube_angle_deg": 0.0}, "head tube angle must be between 0 and 90°"),
        ({"bb_drop_mm": math.inf}, "BB drop must be a number"),
    ],
)
def test_rejects_impossible_geometry(geometry: dict[str, float], message: str) -> None:
    with pytest.raises(BikeError, match=message):
        Geometry(**geometry)


def test_bb_drop_may_be_negative_and_any_field_unknown() -> None:
    geometry = Geometry(bb_drop_mm=-5.0)

    assert geometry.bb_drop_mm == -5.0
    assert geometry.stack_mm is None


@pytest.mark.parametrize(("name", "preset"), [("  ", "gravel"), ("Terravox", "")])
def test_a_bike_needs_a_name_and_a_preset(name: str, preset: str) -> None:
    with pytest.raises(BikeError, match="required"):
        Bike(name, Side.LEFT, preset, Geometry())
