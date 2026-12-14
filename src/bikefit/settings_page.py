from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

from PySide6.QtWidgets import QFormLayout, QLabel, QPushButton, QSpinBox, QWidget

from bikefit.clips import clip_usage_bytes, format_size, prune_clips
from bikefit.errors import StorageError
from bikefit.fit_test_page import ask, now
from bikefit.storage import Storage


class SettingsPage(QWidget):
    """The space stored clips take (NFR-10), and deleting old ones (FR-37)."""

    def __init__(
        self,
        storage: Storage,
        data_dir: Path,
        confirm: Callable[[QWidget, str], bool] = ask,
        clock: Callable[[], datetime] = now,
    ) -> None:
        super().__init__()
        self._storage = storage
        self._clips_dir = data_dir / "clips"
        self._confirm = confirm
        self._clock = clock
        self.usage = QLabel()
        self.age_days = QSpinBox()
        self.age_days.setRange(1, 3650)
        self.age_days.setValue(30)
        self.age_days.setSuffix(" days")
        self.prune_button = QPushButton("Delete clips older than")
        self.status = QLabel()
        self.status.setWordWrap(True)

        form = QFormLayout(self)
        form.addRow("Stored clips use", self.usage)
        form.addRow(self.prune_button, self.age_days)
        form.addRow(self.status)

        self.prune_button.clicked.connect(self.prune)
        self.refresh()

    def refresh(self) -> None:
        self.usage.setText(format_size(clip_usage_bytes(self._clips_dir)))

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
