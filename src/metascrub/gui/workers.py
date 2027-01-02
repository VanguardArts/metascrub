"""Background job so the GUI never blocks the event loop."""
from __future__ import annotations

import threading

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import QWidget


class Job(QThread):
    """Runs ``fn(progress, cancel)`` on a thread and emits its return value."""

    progressed = Signal(int, int, object)   # done, total, FileReport
    succeeded = Signal(object)
    failed = Signal(str)

    def __init__(self, fn, parent=None):
        super().__init__(parent)
        self._fn = fn
        self._cancel = threading.Event()

    def run(self):
        try:
            result = self._fn(self.progressed.emit, self._cancel)
        except Exception as exc:
            self.failed.emit(str(exc) or type(exc).__name__)
            return
        self.succeeded.emit(result)

    def cancel(self):
        """Stop after the files already in progress; none is left half-written."""
        self._cancel.set()


class JobPage(QWidget):
    """A page that runs one background job at a time."""

    def __init__(self):
        super().__init__()
        self.job = None

    def busy(self) -> bool:
        return self.job is not None

    def set_busy(self, busy: bool) -> None:
        pass

    def progress(self, done: int, total: int) -> None:
        pass

    def start(self, fn, done, failed) -> None:
        self.job = Job(fn, self)
        outcome = []                            # handled once the job is over, so
        self.job.progressed.connect(lambda n, total, _: self.progress(n, total))
        self.job.succeeded.connect(lambda value: outcome.append((done, value)))
        self.job.failed.connect(lambda text: outcome.append((failed, text)))

        def finished():                         # a handler can start the next one
            self.job.deleteLater()
            self.job = None
            self.set_busy(False)
            for handler, value in outcome:
                handler(value)
        self.job.finished.connect(finished)
        self.set_busy(True)
        self.job.start()

    def shutdown(self) -> None:
        if self.job is not None:
            self.job.cancel()
            self.job.wait()
