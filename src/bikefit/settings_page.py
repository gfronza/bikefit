from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import cast

from PySide6.QtWidgets import (
    QFormLayout,
    QGridLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QWidget,
)

from bikefit.background import Job
from bikefit.claude import (
    ClaudeCall,
    ClientFactory,
    api_key,
    check_connection,
    client_for,
    save_api_key,
)
from bikefit.clips import clip_usage_bytes, format_size, prune_clips
from bikefit.errors import BikefitError, StorageError
from bikefit.fit_test_page import now
from bikefit.guide_widgets import ask
from bikefit.guided import Durations
from bikefit.guides import GUIDES, guide
from bikefit.storage import Storage


class SettingsPage(QWidget):
    """The Claude connection (FR-40, FR-41), the guided test's durations (FR-13), the space
    stored clips take (NFR-10), deleting old ones (FR-37), and the typical ranges (FR-45)."""

    def __init__(
        self,
        storage: Storage,
        data_dir: Path,
        confirm: Callable[[QWidget, str], bool] = ask,
        clock: Callable[[], datetime] = now,
        make_client: ClientFactory = client_for,
    ) -> None:
        super().__init__()
        self._storage = storage
        self._make_client = make_client
        self._job: Job | None = None
        self._clips_dir = data_dir / "clips"
        self._confirm = confirm
        self._clock = clock
        self.api_key = QLineEdit()
        self.api_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.api_key.setPlaceholderText("sk-ant-…")
        self.save_key_button = QPushButton("Save key")
        self.key_source = QLabel()
        self.model_id = QLineEdit(storage.model_id())
        self.save_model_button = QPushButton("Save model ID")
        self.test_button = QPushButton("Test connection")
        self.claude_status = QLabel()
        self.claude_status.setWordWrap(True)
        self.usage = QLabel()
        self.age_days = QSpinBox()
        self.age_days.setRange(1, 3650)
        self.age_days.setValue(30)
        self.age_days.setSuffix(" days")
        self.prune_button = QPushButton("Delete clips older than")
        durations = storage.durations()
        self.warm_up_s = QSpinBox()
        self.warm_up_s.setRange(0, 1800)
        self.warm_up_s.setSuffix(" s")
        self.warm_up_s.setValue(durations.warm_up_s)
        self.capture_s = QSpinBox()
        self.capture_s.setRange(10, 300)
        self.capture_s.setSuffix(" s")
        self.capture_s.setValue(durations.capture_s)
        self.save_durations_button = QPushButton("Save durations")
        ranges = QGridLayout()
        self.ranges: dict[str, tuple[QSpinBox, QSpinBox]] = {}
        for row, (name, default) in enumerate(GUIDES.items()):
            low, high = QSpinBox(), QSpinBox()
            for box in (low, high):
                box.setRange(-100_000, 100_000)
                box.setSuffix("°" if default.unit == "°" else f" {default.unit}")
            ranges.addWidget(QLabel(default.title), row, 0)
            ranges.addWidget(low, row, 1)
            ranges.addWidget(QLabel("to"), row, 2)
            ranges.addWidget(high, row, 3)
            self.ranges[name] = (low, high)
        self.save_ranges_button = QPushButton("Save typical ranges")
        self.restore_ranges_button = QPushButton("Restore default ranges")
        self._show_ranges()
        self.status = QLabel()
        self.status.setWordWrap(True)

        form = QFormLayout(self)
        form.addRow("Claude API key", self.api_key)
        form.addRow(self.save_key_button, self.key_source)
        form.addRow("Claude model ID", self.model_id)
        form.addRow(self.save_model_button, self.test_button)
        form.addRow(self.claude_status)
        form.addRow("Guided test warm-up", self.warm_up_s)
        form.addRow("Guided test capture", self.capture_s)
        form.addRow(self.save_durations_button)
        form.addRow("Stored clips use", self.usage)
        form.addRow(self.prune_button, self.age_days)
        form.addRow("Typical ranges", ranges)
        form.addRow(self.save_ranges_button, self.restore_ranges_button)
        form.addRow(self.status)

        self.prune_button.clicked.connect(self.prune)
        self.save_key_button.clicked.connect(self.save_key)
        self.save_model_button.clicked.connect(self.save_model)
        self.save_durations_button.clicked.connect(self.save_durations)
        self.save_ranges_button.clicked.connect(self.save_ranges)
        self.restore_ranges_button.clicked.connect(self.restore_ranges)
        self.test_button.clicked.connect(self.test_connection)
        self.refresh()

    def refresh(self) -> None:
        self.usage.setText(format_size(clip_usage_bytes(self._clips_dir)))
        self._show_key_source()

    def save_key(self) -> None:
        try:
            save_api_key(self.api_key.text())
        except BikefitError as err:
            self.claude_status.setText(f"Key not saved: {err}.")
            return
        self.api_key.clear()  # the key lives in the Keychain, not in the window
        self.claude_status.setText("Key saved to the Keychain.")
        self._show_key_source()

    def save_durations(self) -> None:
        try:
            self._storage.set_durations(Durations(self.warm_up_s.value(), self.capture_s.value()))
        except BikefitError as err:
            self.status.setText(f"Durations not saved: {err}.")
            return
        self.status.setText(
            f"Guided tests will warm up for {self.warm_up_s.value()} s"
            f" and record for {self.capture_s.value()} s."
        )

    def save_ranges(self) -> None:
        typed = {
            name: (float(low.value()), float(high.value()))
            for name, (low, high) in self.ranges.items()
        }
        backwards = [
            GUIDES[name].title.lower() for name, (low, high) in typed.items() if low >= high
        ]
        if backwards:
            self.status.setText(
                "Ranges not saved: a range must start below where it ends."
                f" Check {', '.join(backwards)}."
            )
            return
        changed = {
            name: (low, high)
            for name, (low, high) in typed.items()
            if (low, high) != (GUIDES[name].low, GUIDES[name].high)
        }
        try:
            self._storage.set_typical_ranges(changed)
        except StorageError as err:
            self.status.setText(f"Ranges not saved: {err}.")
            return
        self.status.setText("Typical ranges saved; warnings and guides use them from now on.")

    def restore_ranges(self) -> None:
        if not self._confirm(self, "Restore every typical range to its default?"):
            return
        try:
            self._storage.set_typical_ranges({})
        except StorageError as err:
            self.status.setText(f"Ranges not restored: {err}.")
            return
        self._show_ranges()
        self.status.setText("Typical ranges restored to their defaults.")

    def _show_ranges(self) -> None:
        changed = self._storage.typical_ranges()
        for name, (low, high) in self.ranges.items():
            shown = guide(name, changed)
            low.setValue(round(shown.low))
            high.setValue(round(shown.high))

    def save_model(self) -> None:
        try:
            self._storage.set_model_id(self.model_id.text())
        except StorageError as err:
            self.claude_status.setText(f"Model ID not saved: {err}.")
            return
        self.model_id.setText(self._storage.model_id())
        self.claude_status.setText(f"Claude calls will use {self._storage.model_id()}.")

    def test_connection(self) -> None:
        model, clock, make_client = self._storage.model_id(), self._clock, self._make_client
        job = Job()
        job.succeeded.connect(self._connected)
        job.failed.connect(self._not_connected)
        self._job = job  # keep it alive until it reports back
        self.test_button.setEnabled(False)
        self.claude_status.setText(f"Testing {model}…")
        job.start(lambda progress: check_connection(model, clock, make_client))

    def _connected(self, result: object) -> None:
        call = cast(ClaudeCall, result)
        self._job = None
        self.test_button.setEnabled(True)
        try:
            self._storage.add_claude_call(call)
        except StorageError as err:
            self.claude_status.setText(f"Connected, but {err}.")
            return
        self.claude_status.setText(
            f"Connected: {call.model} answered, using {call.input_tokens} input and "
            f"{call.output_tokens} output tokens."
        )

    def _not_connected(self, message: str) -> None:
        self._job = None
        self.test_button.setEnabled(True)
        self.claude_status.setText(f"Connection failed: {message}.")

    def _show_key_source(self) -> None:
        try:
            found = api_key()
        except BikefitError as err:
            self.key_source.setText(f"Can't tell: {err}.")
            return
        self.key_source.setText(
            "No key yet." if found is None else f"Using the key from {found[1]}."
        )

    def prune(self) -> None:
        days = self.age_days.value()
        question = (
            f"Delete the clips of tests made more than {days} days ago? "
            "The tests and their reports are kept."
        )
        if not self._confirm(self, question):
            return
        try:
            count = prune_clips(self._storage, self._clips_dir, timedelta(days=days), self._clock())
        except StorageError as err:
            self.status.setText(f"Couldn't delete every clip: {err}")
        else:
            self.status.setText(f"Deleted {count} {'clip' if count == 1 else 'clips'}.")
        self.refresh()
