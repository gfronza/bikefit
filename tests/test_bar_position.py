import pytest

from bikefit.bar_position import BarPosition, Cockpit, bar_position
from bikefit.errors import BikeError


def test_matches_a_hand_calculation() -> None:  # AC-30
    # Spacers: 20 x (-cos 73°, sin 73°) = (-5.85, 19.13).
    # Stem at 90 - 73 - 6 = 11° above level: 90 x (cos 11°, sin 11°) = (88.35, 17.17).
    bar = bar_position(73, Cockpit(stem_length_mm=90, stem_angle_deg=-6, spacer_stack_mm=20))

    assert bar.forward_mm == pytest.approx(82.5, abs=1)
    assert bar.up_mm == pytest.approx(36.3, abs=1)


def test_a_stem_square_to_a_73_degree_steerer_points_17_degrees_up() -> None:
    level = bar_position(73, Cockpit(100, -17, 0))
    square = bar_position(73, Cockpit(100, 0, 0))
    flipped = bar_position(73, Cockpit(100, 17, 0))

    assert (level.forward_mm, level.up_mm) == pytest.approx((100, 0))
    assert (square.forward_mm, square.up_mm) == pytest.approx((95.63, 29.24), abs=0.01)
    assert flipped.up_mm == pytest.approx(55.92, abs=0.01)  # 100 x sin 34°


def test_spacers_raise_the_bar_and_bring_it_back_along_the_steerer() -> None:
    lower = bar_position(72, Cockpit(100, -6, 0))
    higher = bar_position(72, Cockpit(100, -6, 10))

    assert higher.up_mm - lower.up_mm == pytest.approx(9.51, abs=0.01)  # 10 x sin 72°
    assert higher.forward_mm - lower.forward_mm == pytest.approx(-3.09, abs=0.01)
    assert lower.distance_to(higher) == pytest.approx(10)


def test_distance_is_straight_line() -> None:
    assert BarPosition(0, 0).distance_to(BarPosition(3, -4)) == 5


@pytest.mark.parametrize("angle", [0, 90, -73])
def test_refuses_an_impossible_head_tube_angle(angle: float) -> None:
    with pytest.raises(BikeError, match="head tube angle must be between 0 and 90°"):
        bar_position(angle, Cockpit(90, -6, 20))
