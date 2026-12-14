import dataclasses
from datetime import timedelta
from pathlib import Path

import pytest
from test_storage import ANALYSIS, TERRAVOX, a_test

from bikefit.clips import clip_usage_bytes, delete_clip, format_size, prune_clips
from bikefit.errors import StorageError
from bikefit.storage import Storage


def stored(storage: Storage, clips: Path, name: str, days_ago: float = 0) -> int:
    """A test made `days_ago` before 2026-12-14 09:30 UTC, with a 1000-byte clip `name`."""
    bike = next(iter(storage.load_bikes()), None) or storage.add_bike(TERRAVOX)
    clips.mkdir(parents=True, exist_ok=True)
    (clips / name).write_bytes(b"x" * 1000)
    test = a_test(bike, clip_file=name)
    test = dataclasses.replace(test, created_at=test.created_at - timedelta(days=days_ago))
    return storage.add_test(test, ANALYSIS)


NOW = a_test(0).created_at


def test_deleting_a_clip_keeps_the_test_and_its_report(tmp_path: Path) -> None:  # AC-35
    path, clips = tmp_path / "bikefit.db", tmp_path / "clips"
    with Storage(path) as storage:
        deleted = stored(storage, clips, "a.mov")
        kept = stored(storage, clips, "b.mov")

        delete_clip(storage, clips, deleted)

    assert not (clips / "a.mov").exists()
    assert (clips / "b.mov").exists()
    with Storage(path) as storage:
        tests = storage.load_tests(next(iter(storage.load_bikes())))
        assert tests[deleted].clip_file is None
        assert tests[deleted].clip_name == "IMG_3069.MOV"
        assert tests[kept].clip_file == "b.mov"
        assert storage.latest_analysis(deleted) == ANALYSIS
        assert storage.tests_with_clips() == {kept: NOW}


def test_pruning_removes_only_clips_older_than_the_chosen_age(tmp_path: Path) -> None:  # AC-35
    clips = tmp_path / "clips"
    with Storage(tmp_path / "bikefit.db") as storage:
        old = stored(storage, clips, "old.mov", days_ago=31)
        stored(storage, clips, "edge.mov", days_ago=30)
        stored(storage, clips, "new.mov", days_ago=1)

        assert prune_clips(storage, clips, timedelta(days=30), NOW) == 1

        assert sorted(p.name for p in clips.iterdir()) == ["edge.mov", "new.mov"]
        assert old not in storage.tests_with_clips()
        assert len(storage.tests_with_clips()) == 2
        assert prune_clips(storage, clips, timedelta(days=30), NOW) == 0


def test_a_clip_already_gone_from_disk_is_still_forgotten(tmp_path: Path) -> None:
    clips = tmp_path / "clips"
    with Storage(tmp_path / "bikefit.db") as storage:
        test_id = stored(storage, clips, "a.mov")
        (clips / "a.mov").unlink()

        delete_clip(storage, clips, test_id)
        delete_clip(storage, clips, test_id)  # nothing left to delete

        assert storage.tests_with_clips() == {}


def test_a_clip_that_cant_be_deleted_says_so_and_the_test_no_longer_points_at_it(
    tmp_path: Path,
) -> None:
    clips = tmp_path / "clips"
    with Storage(tmp_path / "bikefit.db") as storage:
        test_id = stored(storage, clips, "a.mov")
        (clips / "a.mov").unlink()
        (clips / "a.mov").mkdir()  # unlink() refuses a folder

        with pytest.raises(StorageError, match=f"can't delete the clip of test {test_id}"):
            delete_clip(storage, clips, test_id)

        assert storage.tests_with_clips() == {}


def test_deleting_the_clip_of_a_missing_test_is_refused(tmp_path: Path) -> None:
    with (
        Storage(tmp_path / "bikefit.db") as storage,
        pytest.raises(StorageError, match="there is no test 7"),
    ):
        delete_clip(storage, tmp_path / "clips", 7)


def test_usage_is_the_size_of_everything_in_the_clips_folder(tmp_path: Path) -> None:  # AC-43
    clips = tmp_path / "clips"
    assert clip_usage_bytes(clips) == 0
    clips.mkdir()
    (clips / "a.mov").write_bytes(b"x" * 1234)
    (clips / "b.mov.partial").write_bytes(b"x" * 100)  # a leftover still takes space

    assert clip_usage_bytes(clips) == 1334


@pytest.mark.parametrize(
    ("size", "shown"),
    [
        (0, "0 bytes"),
        (999, "999 bytes"),
        (1000, "1.00 kB"),
        (12_345_678, "12.3 MB"),
        (787_300_000, "787 MB"),
        (1_234_567_890, "1.23 GB"),
    ],
)
def test_sizes_show_three_significant_figures(size: int, shown: str) -> None:  # AC-43: 1%
    assert format_size(size) == shown
