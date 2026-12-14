"""FR-37, NFR-10: stored clips, the disk space they take, and deleting them while keeping
the tests and their reports."""

from datetime import datetime, timedelta
from pathlib import Path

from bikefit.errors import StorageError
from bikefit.storage import Storage


def clip_usage_bytes(clips_dir: Path) -> int:
    """Everything in the clips folder, leftovers included: that's the space they take."""
    if not clips_dir.is_dir():
        return 0
    return sum(path.stat().st_size for path in clips_dir.iterdir() if path.is_file())


def format_size(size_bytes: int) -> str:
    """Three significant figures in decimal units, as Finder shows them."""
    value, unit = float(size_bytes), "bytes"
    for bigger in ("kB", "MB", "GB", "TB"):
        if value < 1000:
            break
        value, unit = value / 1000, bigger
    if unit == "bytes":
        return f"{size_bytes} bytes"
    return f"{value:.{2 if value < 10 else 1 if value < 100 else 0}f} {unit}"


def delete_clip(storage: Storage, clips_dir: Path, test_id: int) -> None:
    # The record goes first: a file that can't be deleted then wastes space, but no test
    # ever points at a clip that is gone.
    if (clip_file := storage.forget_clip(test_id)) is None:
        return
    try:
        (clips_dir / clip_file).unlink(missing_ok=True)
    except OSError as err:
        raise StorageError(f"can't delete the clip of test {test_id}: {err}") from err


def prune_clips(storage: Storage, clips_dir: Path, older_than: timedelta, now: datetime) -> int:
    """Delete the clips of tests made more than `older_than` ago; return how many."""
    cutoff = now - older_than
    old = [test_id for test_id, made in storage.tests_with_clips().items() if made < cutoff]
    for test_id in old:
        delete_clip(storage, clips_dir, test_id)
    return len(old)
