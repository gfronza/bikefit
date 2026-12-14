from datetime import UTC, datetime
from pathlib import Path

import pytest
from test_clips import stored

from bikefit.settings_page import SettingsPage
from bikefit.storage import Storage

pytestmark = pytest.mark.usefixtures("qapp")

NOW = datetime(2026, 12, 14, 9, 30, tzinfo=UTC)


class Asked:
    def __init__(self, answer: bool) -> None:
        self.answer = answer
        self.questions: list[str] = []

    def __call__(self, parent: object, question: str) -> bool:
        self.questions.append(question)
        return self.answer


def test_shows_the_space_clips_take_and_prunes_old_ones(tmp_path: Path) -> None:  # AC-35, AC-43
    clips = tmp_path / "clips"
    with Storage(tmp_path / "bikefit.db") as storage:
        stored(storage, clips, "old.mov", days_ago=40)
        stored(storage, clips, "new.mov", days_ago=2)
        asked = Asked(answer=True)
        page = SettingsPage(storage, tmp_path, confirm=asked, clock=lambda: NOW)
        assert page.usage.text() == "2.00 kB"

        page.prune_button.click()

        assert asked.questions == [
            "Delete the clips of tests made more than 30 days ago?"
            " The tests and their reports are kept."
        ]
        assert page.status.text() == "Deleted 1 clip."
        assert page.usage.text() == "1.00 kB"
        assert [p.name for p in clips.iterdir()] == ["new.mov"]


def test_nothing_is_deleted_unless_confirmed(tmp_path: Path) -> None:
    clips = tmp_path / "clips"
    with Storage(tmp_path / "bikefit.db") as storage:
        stored(storage, clips, "old.mov", days_ago=40)
        page = SettingsPage(storage, tmp_path, confirm=Asked(answer=False), clock=lambda: NOW)
        page.age_days.setValue(7)

        page.prune_button.click()

        assert (clips / "old.mov").exists()
        assert page.status.text() == ""


def test_the_age_is_the_riders_choice(tmp_path: Path) -> None:
    clips = tmp_path / "clips"
    with Storage(tmp_path / "bikefit.db") as storage:
        for days in (3, 10, 40):
            stored(storage, clips, f"{days}.mov", days_ago=days)
        page = SettingsPage(storage, tmp_path, confirm=Asked(answer=True), clock=lambda: NOW)
        page.age_days.setValue(7)

        page.prune_button.click()

        assert page.status.text() == "Deleted 2 clips."
        assert [p.name for p in clips.iterdir()] == ["3.mov"]


def test_a_clip_that_cant_be_deleted_is_reported(tmp_path: Path) -> None:
    clips = tmp_path / "clips"
    with Storage(tmp_path / "bikefit.db") as storage:
        test_id = stored(storage, clips, "old.mov", days_ago=40)
        (clips / "old.mov").unlink()
        (clips / "old.mov").mkdir()
        page = SettingsPage(storage, tmp_path, confirm=Asked(answer=True), clock=lambda: NOW)

        page.prune_button.click()

        assert page.status.text().startswith(
            f"Couldn't delete every clip: can't delete the clip of test {test_id}:"
        )
        assert page.usage.text() == "0 bytes"  # refreshed though the prune failed
