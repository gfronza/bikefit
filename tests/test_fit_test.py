import dataclasses
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from test_analysis import FIXTURES, INFO, CirclingAnkleTracker

from bikefit.calibration import Calibration, Point
from bikefit.errors import SetupError, StorageError
from bikefit.fit_test import Setup, analyze_for_test, store_clip
from bikefit.metrics import Metric
from bikefit.presets import install_presets
from bikefit.tracking import Side
from bikefit.video import read_clip

NOW = datetime(2026, 12, 14, 9, 30, tzinfo=UTC)
CALIBRATION = Calibration(
    points={point: (10.0 * i, 50.0) for i, point in enumerate(Point)},
    wheelbase_mm=1067,
    frame_s=1.0,
)


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"test_power_w": 0}, "test power is required"),
        ({"stem_length_mm": 0.0}, "stem length must be above 0 mm"),
        ({"crank_length_mm": float("nan")}, "crank length must be above 0 mm"),
        ({"spacer_stack_mm": -5.0}, "spacer stack can't be negative"),
        ({"stem_angle_deg": 90.0}, "stem angle must be between -90 and 90°"),
    ],
)
def test_rejects_an_impossible_setup(changes: dict[str, Any], message: str) -> None:
    with pytest.raises(SetupError, match=message):
        dataclasses.replace(Setup(test_power_w=180), **changes)


def test_a_setup_allows_a_downward_stem_no_spacers_and_unknown_fields() -> None:
    setup = Setup(test_power_w=180, stem_angle_deg=-6.0, spacer_stack_mm=0.0)

    assert setup.stem_length_mm is None


def test_analyzes_a_clip_against_the_bikes_preset(tmp_path: Path) -> None:
    install_presets(tmp_path)
    clip = read_clip(FIXTURES / "hevc_240fps_dropped.mov")
    seen: list[tuple[int, int]] = []

    record = analyze_for_test(
        clip,
        Side.LEFT,
        "gravel",
        CALIBRATION,
        tmp_path,
        track_with=lambda side: nullcontext(CirclingAnkleTracker()),
        now=lambda: NOW,
        progress=lambda done, total: seen.append((done, total)),
    )

    assert record.created_at == NOW
    assert record.tracker == INFO
    assert (record.detected_strokes, record.usable_strokes) == (3, 3)
    assert record.cadence_rpm == pytest.approx(120, abs=1)
    assert set(record.metrics) == set(Metric)
    assert "<dt>Targets</dt><dd>gravel: " in record.report_html
    assert "1067 mm wheelbase" in record.report_html
    assert seen == [(n, clip.frame_count) for n in range(1, clip.frame_count + 1)]


def test_a_clip_without_usable_strokes_has_no_metrics(tmp_path: Path) -> None:
    install_presets(tmp_path)

    class Nobody:
        info = INFO

        def track(self, frame: object, timestamp_s: float) -> None:
            return None

    record = analyze_for_test(
        read_clip(FIXTURES / "h264_30fps.mp4"),
        Side.RIGHT,
        "gravel",
        CALIBRATION,
        tmp_path,
        track_with=lambda side: nullcontext(Nobody()),
        now=lambda: NOW,
    )

    assert (record.usable_strokes, record.cadence_rpm, record.metrics) == (0, None, {})


def test_stores_a_copy_of_the_clip_under_a_new_name(tmp_path: Path) -> None:
    source = tmp_path / "IMG_3069.MOV"
    source.write_bytes(b"clip bytes")

    first = store_clip(source, tmp_path / "clips")
    second = store_clip(source, tmp_path / "clips")

    assert first != second
    assert first.endswith(".mov")
    assert (tmp_path / "clips" / first).read_bytes() == b"clip bytes"
    assert sorted(p.name for p in (tmp_path / "clips").iterdir()) == sorted([first, second])
    assert source.read_bytes() == b"clip bytes"


def test_a_clip_that_cant_be_copied_leaves_nothing_behind(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "IMG_3069.MOV"
    source.write_bytes(b"clip bytes")

    def disk_full(src: Path, dst: Path) -> None:
        Path(dst).write_bytes(b"clip")
        raise OSError(28, "No space left on device")

    monkeypatch.setattr("bikefit.fit_test.shutil.copyfile", disk_full)

    with pytest.raises(StorageError, match=r"can't store the clip: .*No space left on device"):
        store_clip(source, tmp_path / "clips")
    assert list((tmp_path / "clips").iterdir()) == []
