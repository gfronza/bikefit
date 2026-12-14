import threading
from collections.abc import Callable

from PySide6.QtCore import QObject, Signal

from bikefit.errors import BikefitError
from bikefit.fit_test import Progress


class Job(QObject):
    """Runs slow work off the UI thread; its signals are delivered on the UI thread."""

    progressed = Signal(int, int)
    succeeded = Signal(object)
    failed = Signal(str)

    def start(self, work: Callable[[Progress], object]) -> None:
        threading.Thread(target=self._run, args=(work,), daemon=True).start()

    def _run(self, work: Callable[[Progress], object]) -> None:
        try:
            result = work(self.progressed.emit)
        except BikefitError as err:
            self.failed.emit(str(err))
            return
        except Exception as err:
            self.failed.emit(f"unexpected {type(err).__name__}: {err}")
            raise  # the thread's excepthook prints the traceback
        self.succeeded.emit(result)
