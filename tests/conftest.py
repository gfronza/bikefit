import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")  # no display in tests

from collections.abc import Iterator
from typing import override

import keyring
import pytest
from keyring.backend import KeyringBackend
from PySide6.QtWidgets import QApplication


@pytest.fixture(scope="session")
def qapp() -> Iterator[QApplication]:
    existing = QApplication.instance()
    yield existing if isinstance(existing, QApplication) else QApplication([])


class MemoryKeyring(KeyringBackend):
    """Stands in for the macOS Keychain, so no test reads or writes the real one."""

    priority = 1

    def __init__(self) -> None:
        super().__init__()  # type: ignore[no-untyped-call]  # keyring leaves it unannotated
        self.passwords: dict[tuple[str, str], str] = {}

    @override
    def get_password(self, service: str, username: str) -> str | None:
        return self.passwords.get((service, username))

    @override
    def set_password(self, service: str, username: str, password: str) -> None:
        self.passwords[(service, username)] = password

    @override
    def delete_password(self, service: str, username: str) -> None:
        del self.passwords[(service, username)]


@pytest.fixture(autouse=True)
def keychain(monkeypatch: pytest.MonkeyPatch) -> MemoryKeyring:
    """Every test gets an empty Keychain and no ANTHROPIC_API_KEY from the real environment."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    # Each test installs a fresh one, so the real backend is never even loaded.
    memory = MemoryKeyring()
    keyring.set_keyring(memory)
    return memory
