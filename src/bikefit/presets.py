import math
import shutil
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from importlib.resources import as_file, files
from pathlib import Path

import yaml

from bikefit.errors import PresetError
from bikefit.metrics import Metric

BUNDLED = files("bikefit") / "presets"


class Classification(StrEnum):
    BELOW = "below"
    WITHIN = "within"
    ABOVE = "above"


@dataclass(frozen=True, slots=True)
class Range:
    low: float
    high: float

    def classify(self, value: float) -> Classification:
        """FR-23; both ends of the range count as within."""
        if value < self.low:
            return Classification.BELOW
        if value > self.high:
            return Classification.ABOVE
        return Classification.WITHIN


@dataclass(frozen=True, slots=True)
class Preset:
    name: str
    description: str
    ranges: Mapping[Metric, Range]
    """Metrics without a range aren't classified."""


def install_presets(directory: Path) -> None:
    """Copy the bundled presets into `directory`, never over one already there (FR-24.a)."""
    directory.mkdir(parents=True, exist_ok=True)
    for bundled in BUNDLED.iterdir():
        target = directory / bundled.name
        if bundled.name.endswith(".yaml") and not target.exists():
            with as_file(bundled) as source:
                shutil.copyfile(source, target)


def load_preset(directory: Path, name: str) -> Preset:
    """Read a preset from its YAML file each time, so edits apply to the next report."""
    install_presets(directory)
    path = directory / f"{name}.yaml"
    if not path.is_file():
        available = ", ".join(sorted(p.stem for p in directory.glob("*.yaml")))
        raise PresetError(f"no preset named {name!r}; available: {available}")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as err:
        raise PresetError(f"{path.name} is not valid YAML: {err}") from err
    return _parse(name, data, path)


def _parse(name: str, data: object, path: Path) -> Preset:
    if not isinstance(data, dict) or not isinstance(data.get("ranges"), dict):
        raise PresetError(f"{path.name} needs a 'ranges' mapping")
    description = data.get("description", "")
    if not isinstance(description, str):
        raise PresetError(f"{path.name}: 'description' must be text")
    ranges = {}
    for key, value in data["ranges"].items():
        metric = Metric.__members__.get(str(key).upper())
        if metric is None:
            known = ", ".join(m.name.lower() for m in Metric)
            raise PresetError(f"{path.name}: unknown metric {key!r}; known: {known}")
        ranges[metric] = _range(value, f"{path.name}: {key}")
    return Preset(name=name, description=description, ranges=ranges)


def _range(value: object, where: str) -> Range:
    if not (
        isinstance(value, list)
        and len(value) == 2
        and all(isinstance(v, int | float) and not isinstance(v, bool) for v in value)
        and all(math.isfinite(v) for v in value)
    ):
        raise PresetError(f"{where} must be [min, max] in degrees (mm for kops), got {value!r}")
    low, high = value
    if low > high:
        raise PresetError(f"{where}: min {low} is above max {high}")
    return Range(float(low), float(high))
