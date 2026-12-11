from pathlib import Path

import pytest

import bikefit.video
from bikefit.errors import ClipError
from bikefit.video import read_clip

FIXTURES = Path(__file__).parent / "fixtures"
HEVC_240 = FIXTURES / "hevc_240fps.mov"


@pytest.mark.parametrize(
    ("name", "fps", "frames"),
    [
        ("hevc_240fps.mov", 240, 480),  # AC-14: iPhone-style 10-bit HEVC slo-mo
        ("h264_30fps.mp4", 30, 15),
        ("h264_29.97fps.mp4", 30000 / 1001, 15),
    ],
)
def test_reads_every_frame_at_native_frame_rate(name: str, fps: float, frames: int) -> None:
    clip = read_clip(FIXTURES / name)

    assert (clip.fps, clip.frame_count, clip.width, clip.height) == (fps, frames, 160, 90)


def test_duration_follows_frame_count_and_rate() -> None:
    assert read_clip(HEVC_240).duration_s == 2.0


def test_rejects_a_file_that_is_not_video(tmp_path: Path) -> None:
    fake = tmp_path / "notes.mov"
    fake.write_text("not a video")

    with pytest.raises(ClipError, match=r"notes\.mov"):
        read_clip(fake)


def test_rejects_a_missing_file(tmp_path: Path) -> None:
    with pytest.raises(ClipError, match="no such file"):
        read_clip(tmp_path / "absent.mov")


def test_rejects_formats_other_than_mov_and_mp4(tmp_path: Path) -> None:
    still = tmp_path / "frame.jpg"
    still.write_bytes(HEVC_240.read_bytes())

    with pytest.raises(ClipError, match="MOV or MP4"):
        read_clip(still)


def test_rejects_a_truncated_clip(tmp_path: Path) -> None:
    data = HEVC_240.read_bytes()
    half = tmp_path / "half.mov"
    half.write_bytes(data[: len(data) // 2])

    with pytest.raises(ClipError, match="truncated or damaged"):
        read_clip(half)


def test_accepts_a_clip_at_the_frame_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bikefit.video, "MAX_FRAMES", 480)

    assert read_clip(HEVC_240).frame_count == 480


def test_rejects_a_clip_past_the_frame_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bikefit.video, "MAX_FRAMES", 479)

    with pytest.raises(ClipError, match="longer than 479 frames"):
        read_clip(HEVC_240)
