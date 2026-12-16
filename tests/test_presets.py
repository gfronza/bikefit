from pathlib import Path

import pytest

from bikefit.errors import PresetError
from bikefit.metrics import Metric
from bikefit.presets import Classification, Range, install_presets, load_preset

SHIPPED = ["gravel", "road-aggressive", "road-endurance"]


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (143.0, Classification.BELOW),
        (145.0, Classification.WITHIN),
        (150.0, Classification.WITHIN),
        (155.0, Classification.WITHIN),
        (157.0, Classification.ABOVE),
    ],
)
def test_classifies_against_a_range_including_its_ends(
    value: float, expected: Classification
) -> None:  # AC-23
    assert Range(145.0, 155.0).classify(value) == expected


def test_a_fresh_install_has_the_three_presets_with_every_metric(tmp_path: Path) -> None:
    install_presets(tmp_path)  # AC-24

    assert sorted(p.stem for p in tmp_path.glob("*.yaml")) == SHIPPED
    for name in SHIPPED:
        # No source sets a KOPS range yet; the rider adds one (FR-18 amendment).
        assert set(load_preset(tmp_path, name).ranges) == set(Metric) - {Metric.KOPS}


@pytest.mark.parametrize(
    ("name", "metric", "low", "high"),
    [
        ("road-endurance", Metric.KNEE_BDC, 138, 148),
        ("road-aggressive", Metric.TORSO, 30, 45),
        ("gravel", Metric.ELBOW, 135, 165),
        ("gravel", Metric.ANKLE_RANGE, 20, 30),
    ],
)
def test_ships_the_researched_ranges(
    tmp_path: Path, name: str, metric: Metric, low: float, high: float
) -> None:
    assert load_preset(tmp_path, name).ranges[metric] == Range(low, high)


def test_an_edited_range_applies_on_the_next_load(tmp_path: Path) -> None:  # AC-24
    path = tmp_path / "road-endurance.yaml"
    install_presets(tmp_path)
    assert load_preset(tmp_path, "road-endurance").ranges[Metric.KNEE_BDC].classify(150.0) == (
        Classification.ABOVE
    )
    path.write_text(path.read_text().replace("knee_bdc: [138, 148]", "knee_bdc: [145, 155]"))

    edited = load_preset(tmp_path, "road-endurance")

    assert edited.ranges[Metric.KNEE_BDC].classify(150.0) == Classification.WITHIN


def test_reinstalling_never_overwrites_an_edited_preset(tmp_path: Path) -> None:
    path = tmp_path / "gravel.yaml"
    install_presets(tmp_path)
    path.write_text("ranges:\n  knee_bdc: [1, 2]\n")

    install_presets(tmp_path)

    assert path.read_text() == "ranges:\n  knee_bdc: [1, 2]\n"


def test_a_preset_may_leave_metrics_unclassified(tmp_path: Path) -> None:
    (tmp_path / "mine.yaml").write_text("ranges:\n  knee_bdc: [140, 150]\n")

    preset = load_preset(tmp_path, "mine")

    assert preset.ranges == {Metric.KNEE_BDC: Range(140, 150)}
    assert preset.description == ""


def test_a_rider_can_add_a_kops_range_in_mm(tmp_path: Path) -> None:  # FR-18
    install_presets(tmp_path)
    path = tmp_path / "gravel.yaml"
    path.write_text(path.read_text() + "  kops: [-10, 10]\n")

    assert load_preset(tmp_path, "gravel").ranges[Metric.KOPS] == Range(-10, 10)


def test_an_unknown_preset_lists_the_available_ones(tmp_path: Path) -> None:
    with pytest.raises(PresetError, match="no preset named 'race'; available: gravel, road-agg"):
        load_preset(tmp_path, "race")


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("ranges: [", "not valid YAML"),
        ("- 1\n- 2\n", "needs a 'ranges' mapping"),
        ("description: x\n", "needs a 'ranges' mapping"),
        ("description: [1]\nranges: {}\n", "'description' must be text"),
        ("ranges:\n  knees: [1, 2]\n", "unknown metric 'knees'; known: knee_bdc"),
        ("ranges:\n  knee_bdc: [150, 140]\n", "knee_bdc: min 150 is above max 140"),
        ("ranges:\n  knee_bdc: 145\n", r"knee_bdc must be \[min, max\]"),
        ("ranges:\n  knee_bdc: [140]\n", r"knee_bdc must be \[min, max\]"),
        ("ranges:\n  knee_bdc: ['140', 150]\n", r"knee_bdc must be \[min, max\]"),
        ("ranges:\n  knee_bdc: [true, 150]\n", r"knee_bdc must be \[min, max\]"),
        ("ranges:\n  knee_bdc: [.nan, 150]\n", r"knee_bdc must be \[min, max\]"),
        ("ranges:\n  kops: 0\n", r"kops must be \[min, max\] in degrees \(mm for kops\)"),
    ],
)
def test_a_badly_edited_preset_says_what_is_wrong(
    tmp_path: Path, content: str, message: str
) -> None:
    (tmp_path / "mine.yaml").write_text(content)

    with pytest.raises(PresetError, match=message):
        load_preset(tmp_path, "mine")
