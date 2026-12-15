"""Background job so the GUI never blocks the event loop."""
from __future__ import annotations

import threading

from PySide6.QtCore import QThread, Signal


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
