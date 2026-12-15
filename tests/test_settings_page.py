import time
from datetime import UTC, datetime
from pathlib import Path

import pytest
from conftest import MemoryKeyring
from PySide6.QtWidgets import QApplication
from test_claude import KEY, FakeApi, error, sent_key
from test_clips import stored

from bikefit.claude import KEYCHAIN_ACCOUNT, KEYCHAIN_SERVICE, ClaudeCall, save_api_key
from bikefit.errors import FormError
from bikefit.guided import Durations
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


def test_a_changed_typical_range_is_saved_and_shown_after_a_restart(
    tmp_path: Path,
) -> None:  # FR-45, AC-48
    with Storage(tmp_path / "bikefit.db") as storage:
        page = SettingsPage(storage, tmp_path)
        low, high = page.ranges["stem_length_mm"]
        assert (low.value(), high.value(), high.suffix()) == (60, 150, " mm")
        high.setValue(320)

        page.save_ranges_button.click()

        assert page.status.text() == (
            "Typical ranges saved; warnings and guides use them from now on."
        )
    with Storage(tmp_path / "bikefit.db") as storage:
        assert storage.typical_ranges() == {"stem_length_mm": (60.0, 320.0)}
        page = SettingsPage(storage, tmp_path)
        assert [box.value() for box in page.ranges["stem_length_mm"]] == [60, 320]
        assert [box.value() for box in page.ranges["stem_angle_deg"]] == [-17, 35]
        assert page.ranges["stem_angle_deg"][0].suffix() == "°"


def test_a_range_that_ends_below_its_start_is_not_saved(tmp_path: Path) -> None:
    with Storage(tmp_path / "bikefit.db") as storage:
        page = SettingsPage(storage, tmp_path)
        page.ranges["crank_length_mm"][0].setValue(180)
        page.ranges["crank_length_mm"][1].setValue(175)
        page.ranges["wheelbase_mm"][0].setValue(1000)
        page.ranges["wheelbase_mm"][1].setValue(1000)  # equal ends leave no typical value
        page.ranges["stem_length_mm"][1].setValue(320)

        page.save_ranges_button.click()

        assert page.status.text() == (
            "Ranges not saved: a range must start below where it ends."
            " Check crank length, wheelbase."
        )
        assert storage.typical_ranges() == {}


def test_restoring_the_default_ranges_asks_first(tmp_path: Path) -> None:  # FR-45
    with Storage(tmp_path / "bikefit.db") as storage:
        storage.set_typical_ranges({"stem_length_mm": (60, 320)})
        asked = Asked(answer=False)
        page = SettingsPage(storage, tmp_path, confirm=asked)

        page.restore_ranges_button.click()

        assert asked.questions == ["Restore every typical range to its default?"]
        assert storage.typical_ranges() == {"stem_length_mm": (60, 320)}
        assert page.ranges["stem_length_mm"][1].value() == 320
        asked.answer = True

        page.restore_ranges_button.click()

        assert storage.typical_ranges() == {}
        assert page.ranges["stem_length_mm"][1].value() == 150
        assert page.status.text() == "Typical ranges restored to their defaults."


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


def wait_for_test(page: SettingsPage) -> None:
    deadline = time.monotonic() + 10
    while not page.test_button.isEnabled():
        assert time.monotonic() < deadline, "the connection test never ended"
        time.sleep(0.005)  # releases the GIL to the worker
        QApplication.processEvents()


def test_a_key_saved_in_settings_is_kept_only_in_the_keychain(
    tmp_path: Path, keychain: MemoryKeyring
) -> None:  # AC-37
    with Storage(tmp_path / "bikefit.db") as storage:
        api = FakeApi()
        page = SettingsPage(storage, tmp_path, clock=lambda: NOW, make_client=api.client)
        assert page.key_source.text() == "No key yet."
        page.api_key.setText(KEY)

        page.save_key_button.click()
        page.test_button.click()
        wait_for_test(page)

        assert keychain.passwords == {(KEYCHAIN_SERVICE, KEYCHAIN_ACCOUNT): KEY}
        assert page.api_key.text() == ""
        assert page.key_source.text() == "Using the key from Keychain."
        assert sent_key(api.requests[0]) == KEY
    leaked = [p for p in tmp_path.rglob("*") if p.is_file() and KEY.encode() in p.read_bytes()]
    assert leaked == []


def test_the_environment_key_is_shown_as_the_one_in_use(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    with Storage(tmp_path / "bikefit.db") as storage:
        page = SettingsPage(storage, tmp_path)

        assert page.key_source.text() == "Using the key from ANTHROPIC_API_KEY."


def test_a_connection_test_records_the_model_and_tokens(tmp_path: Path) -> None:  # AC-34, AC-38
    save_api_key(KEY)
    with Storage(tmp_path / "bikefit.db") as storage:
        api = FakeApi()
        page = SettingsPage(storage, tmp_path, clock=lambda: NOW, make_client=api.client)
        assert page.model_id.text() == "claude-opus-5-5"

        page.test_button.click()
        assert not page.test_button.isEnabled()
        wait_for_test(page)
        page.model_id.setText("claude-sonnet-5-5")
        page.save_model_button.click()
        page.test_button.click()
        wait_for_test(page)

        assert page.claude_status.text() == (
            "Connected: claude-sonnet-5-5 answered, using 17 input and 5 output tokens."
        )
        assert storage.claude_calls() == [
            ClaudeCall(NOW, "connection test", "claude-opus-5-5", 17, 5),
            ClaudeCall(NOW, "connection test", "claude-sonnet-5-5", 17, 5),
        ]


def test_a_failed_connection_test_says_why_and_records_nothing(tmp_path: Path) -> None:
    save_api_key(KEY)
    with Storage(tmp_path / "bikefit.db") as storage:
        api = FakeApi(error(401, "authentication_error"))
        page = SettingsPage(storage, tmp_path, make_client=api.client)

        page.test_button.click()
        wait_for_test(page)

        assert page.claude_status.text() == "Connection failed: the API key was refused."
        assert storage.claude_calls() == []


def test_blank_keys_and_model_ids_are_refused(tmp_path: Path, keychain: MemoryKeyring) -> None:
    with Storage(tmp_path / "bikefit.db") as storage:
        page = SettingsPage(storage, tmp_path)

        page.save_key_button.click()
        assert page.claude_status.text() == "Key not saved: type an API key."
        page.model_id.setText(" ")
        page.save_model_button.click()

        assert page.claude_status.text() == "Model ID not saved: type a model ID."
        assert keychain.passwords == {}
        assert storage.model_id() == "claude-opus-5-5"


def test_the_guided_test_durations_default_and_survive_a_restart(tmp_path: Path) -> None:  # FR-13
    path = tmp_path / "bikefit.db"
    with Storage(path) as storage:
        page = SettingsPage(storage, tmp_path)
        assert (page.warm_up_s.value(), page.capture_s.value()) == (120, 45)

        page.warm_up_s.setValue(60)
        page.capture_s.setValue(30)
        page.save_durations_button.click()

        assert page.status.text() == "Guided tests will warm up for 60 s and record for 30 s."
    with Storage(path) as storage:
        assert storage.durations() == Durations(warm_up_s=60, capture_s=30)
        reopened = SettingsPage(storage, tmp_path)
        assert (reopened.warm_up_s.value(), reopened.capture_s.value()) == (60, 30)


@pytest.mark.parametrize(
    ("warm_up_s", "capture_s", "error"),
    [(-1, 45, "the warm-up must be 0 to 1800 s"), (120, 5, "the capture must be 10 to 300 s")],
)
def test_durations_outside_their_limits_are_refused(
    warm_up_s: int, capture_s: int, error: str
) -> None:
    with pytest.raises(FormError, match=error):
        Durations(warm_up_s, capture_s)
