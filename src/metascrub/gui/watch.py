"""The Watch page: check, and optionally clean, files as they arrive in a folder."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
                               QStackedWidget, QVBoxLayout)

from ..core import service
from ..core.watch import FolderWatcher
from . import theme
from .clean import button, count
from .details import Browser, label
from .files import Entry, short_folder
from .workers import JobPage

MAX_ENTRIES = 1000


class WatchPage(JobPage):
    def __init__(self):
        super().__init__()
        self.setAcceptDrops(True)
        self.watcher = None
        self.entries = {}                       # oldest first; shown newest first
        self.path_edit = QLineEdit()
        self.path_edit.setPlaceholderText("Choose or drop a folder")
        self.path_edit.setAccessibleName("Folder to watch")
        self.path_edit.textChanged.connect(lambda: self._toggle(self.timer.isActive()))
        self.path_edit.returnPressed.connect(self.start_watching)
        self.pick_btn = button("Browse…", self._pick)
        self.auto_clean = theme.CheckBox("Clean new files automatically")
        self.auto_note = label("Originals are kept as .bak files. Without this, files are only "
                               "checked.", "muted")
        self.auto_note.setContentsMargins(24, 0, 0, 0)
        self.toggle_btn = button("Start watching", self.toggle, "primary")
        card = QFrame()
        card.setObjectName("card")
        grid = QGridLayout(card)
        grid.setContentsMargins(18, 16, 18, 16)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(0, 1)
        grid.addWidget(self.path_edit, 0, 0)
        grid.addWidget(self.pick_btn, 0, 1)
        grid.addWidget(self.toggle_btn, 0, 2)
        grid.setRowMinimumHeight(1, 4)
        grid.addWidget(self.auto_clean, 2, 0, Qt.AlignLeft)
        grid.addWidget(self.auto_note, 3, 0, 1, 3)

        self.dot = QLabel()
        self.status = label()
        line = QHBoxLayout()
        line.setSpacing(8)
        line.addWidget(self.dot)
        line.addWidget(self.status, 1)
        self.waiting_text = label(name="muted")
        self.waiting_text.setAlignment(Qt.AlignCenter)
        self.browser = Browser()
        self.browser.details.remove_btn.hide()
        self.stack = QStackedWidget()
        self.stack.addWidget(self.waiting_text)
        self.stack.addWidget(self.browser)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(14)
        head = QVBoxLayout()
        head.setSpacing(3)
        head.addWidget(label("Watch a folder", "headline"))
        head.addWidget(label("New and changed files are checked as they arrive. Files that are "
                             "already in the folder are left alone.", "muted"))
        lay.addLayout(head)
        lay.addWidget(card)
        lay.addLayout(line)
        lay.addWidget(self.stack, 1)
        self.timer = QTimer(self)
        self.timer.setInterval(2000)
        self.timer.timeout.connect(self._poll)
        self._toggle(False)

    def retheme(self):
        self.browser.details.show_entry(self.browser.details.entry)
        self._toggle(self.timer.isActive())

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls() and not self.timer.isActive():
            event.acceptProposedAction()

    def dropEvent(self, event):
        path = Path(event.mimeData().urls()[0].toLocalFile())
        self.path_edit.setText(str(path if path.is_dir() else path.parent))
        event.acceptProposedAction()

    def _pick(self):
        path = QFileDialog.getExistingDirectory(self, "Choose a folder to watch")
        if path:
            self.path_edit.setText(path)

    def toggle(self):
        self.stop_watching() if self.timer.isActive() else self.start_watching()

    def start_watching(self):
        folder = self.path_edit.text().strip()
        if not folder or self.timer.isActive():
            return
        try:
            self.watcher = FolderWatcher(Path(folder).expanduser())
        except ValueError:
            self._say("That folder does not exist.", "bad")
            return
        self.entries = {}
        self.browser.show_entries([])
        self._toggle(True)

    def stop_watching(self):
        self._toggle(False)

    def _say(self, text, tone):
        self.status.setText(text)
        self.dot.setPixmap(theme.pixmap("dot", 14, tone))

    def _toggle(self, on):
        if on != self.timer.isActive():
            self.timer.start() if on else self.timer.stop()
        self.toggle_btn.setText("Stop watching" if on else "Start watching")
        self.toggle_btn.setEnabled(on or bool(self.path_edit.text().strip()))
        for w in (self.path_edit, self.pick_btn, self.auto_clean):
            w.setEnabled(not on)
        self.stack.setCurrentIndex(bool(self.entries))
        if on:
            done = sum(bool(e.report.sanitized) for e in self.entries.values())
            seen = (f"{count(len(self.entries))} checked" + (f", {done} cleaned" if done else "")
                    if self.entries else "no new files yet")
            self._say(f"Watching {short_folder(self.watcher.path / 'x')}: {seen}", "ok")
            self.waiting_text.setText("Waiting for new files. Keep Metascrub open.")
        else:
            self._say("Not watching", "muted")
            self.waiting_text.setText("Files will appear here as they arrive.")

    def _poll(self):
        if self.busy():
            return
        watcher, clean = self.watcher, self.auto_clean.isChecked()

        def work(progress, cancel):
            out = []
            for path in watcher.poll():
                if cancel.is_set():
                    break
                out.append(service.sanitize(path, dry_run=not clean, backup=True))
                watcher.mark_seen(path)
            return out
        self.start(work, self._show, lambda text: self._say(f"Something went wrong: {text}", "bad"))

    def _show(self, results):
        if not results:
            return
        for rep in results:
            path = Path(rep.path)
            self.entries.pop(path, None)
            self.entries[path] = Entry(path, Path(path.name), rep)
        for path in list(self.entries)[:-MAX_ENTRIES]:
            del self.entries[path]
        self.browser.show_entries(reversed(self.entries.values()), ranked=False)
        self._toggle(self.timer.isActive())

    def shutdown(self):
        self.timer.stop()
        super().shutdown()
        self.browser.thumbs.shutdown()
