"""Main window: tabs for Inspect, Clean (batch), Compare, and Watch."""
from __future__ import annotations

import sys
from pathlib import Path
from typing import List

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFileDialog,
                               QFormLayout, QGroupBox, QHBoxLayout, QLabel,
                               QLineEdit, QListWidget, QMainWindow, QMessageBox,
                               QPlainTextEdit, QProgressBar, QPushButton, QSplitter,
                               QTabWidget, QTreeWidget, QTreeWidgetItem,
                               QVBoxLayout, QWidget)

from ..core import report, service
from ..core.dispatch import ALL_EXTS
from ..core.model import FileReport
from ..core.watch import FolderWatcher
from ..engines.audio import CREDIT_FIELDS, AudioOptions, Credits
from ..licensing import PRO_PRICE_EUR, License
from .update import UpdateController
from .workers import Job

# (on light background, on dark background)
_COLORS = {"critical": ("#b3261e", "#ff8a80"), "warning": ("#8a5300", "#ffc069"),
           "ok": ("#1b6e3c", "#8fd6a8"), "muted": ("#5f6368", "#9aa0a6")}
_ACTIONS = {"strip": "Remove", "set": "Set", "keep": "Keep", "flag": "Needs attention",
            "review": "Review"}
_FILTER = f"Supported files ({' '.join('*' + e for e in sorted(ALL_EXTS))});;All files (*)"


def _color(name: str) -> QColor:
    dark = QApplication.palette().color(QPalette.Base).lightness() < 128
    return QColor(_COLORS[name][dark])


def _tree(headers) -> QTreeWidget:
    tree = QTreeWidget()
    tree.setHeaderLabels(headers)
    for col, width in enumerate((330, 430, 120)):
        tree.setColumnWidth(col, width)
    tree.setAlternatingRowColors(True)
    tree.setUniformRowHeights(True)
    return tree


def _finding_item(f) -> QTreeWidgetItem:
    item = QTreeWidgetItem([f.key, f.value, _ACTIONS.get(f.action, f.action), f.kind])
    item.setToolTip(1, f.value)
    if f.action in ("strip", "flag") and f.severity in ("critical", "warning"):
        item.setForeground(0, _color(f.severity))
    elif f.action == "keep":
        for col in range(4):
            item.setForeground(col, _color("muted"))
    return item


def _report_item(rep: FileReport) -> QTreeWidgetItem:
    state = report.status(rep)
    root = QTreeWidgetItem([rep.path, rep.error or f"{len(rep.findings)} item(s)", state, rep.category])
    root.setToolTip(0, rep.path)
    root.setForeground(2, _color({"clean": "ok", "cleaned": "ok", "error": "critical"}.get(state, "warning")))
    root.addChildren([_finding_item(f) for f in rep.findings])
    return root


class PathList(QWidget):
    """Files and folders to work on: buttons plus drag and drop."""

    changed = Signal()

    def __init__(self):
        super().__init__()
        self.setAcceptDrops(True)
        self.list = QListWidget()
        self.list.setMaximumHeight(90)
        self.list.setToolTip("Drop files or folders here")
        self.hint = QLabel("Drop files or folders here, or add them with the buttons.")
        buttons = QVBoxLayout()
        for text, slot in (("Add files…", self._files), ("Add folder…", self._folder),
                           ("Clear", self.clear)):
            button = QPushButton(text)
            button.clicked.connect(slot)
            buttons.addWidget(button)
        left = QVBoxLayout()
        left.addWidget(self.hint)
        left.addWidget(self.list)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(left, 1)
        lay.addLayout(buttons)

    def paths(self) -> List[str]:
        return [self.list.item(i).text() for i in range(self.list.count())]

    def add(self, paths) -> None:
        have = set(self.paths())
        self.list.addItems([p for p in dict.fromkeys(map(str, paths)) if p and p not in have])
        self.changed.emit()

    def clear(self) -> None:
        self.list.clear()
        self.changed.emit()

    def _files(self):
        self.add(QFileDialog.getOpenFileNames(self, "Select files", "", _FILTER)[0])

    def _folder(self):
        self.add([QFileDialog.getExistingDirectory(self, "Select folder")])

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        self.add(u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile())
        event.acceptProposedAction()


class JobTab(QWidget):
    """Shared behaviour: one background job at a time, progress and cancel."""

    def __init__(self, license_: License):
        super().__init__()
        self.license = license_
        self.job = None
        self.progress = QProgressBar()
        self.progress.setVisible(False)
        self.status = QLabel("")
        self.status.setWordWrap(True)

    def busy(self) -> bool:
        return self.job is not None

    def set_busy(self, busy: bool) -> None:
        self.progress.setVisible(busy)

    def start(self, fn, done) -> None:
        if self.busy():
            return
        self.progress.setRange(0, 0)
        self.status.setText("Working…")
        self.job = Job(fn, self)
        self.job.progressed.connect(self._progress)
        self.job.succeeded.connect(done)
        self.job.failed.connect(lambda msg: self.status.setText(f"Failed: {msg}"))
        self.job.finished.connect(self._finished)
        self.set_busy(True)
        self.job.start()

    def _progress(self, done, total, _rep):
        self.progress.setRange(0, total)
        self.progress.setValue(done)

    def _finished(self):
        self.job.deleteLater()
        self.job = None
        self.set_busy(False)

    def shutdown(self) -> None:
        if self.job is not None:
            self.job.cancel()
            self.job.wait()


class ResultsTab(JobTab):
    """A job tab that lists file reports and can export them."""

    def __init__(self, license_):
        super().__init__(license_)
        self.results: List[FileReport] = []
        self.paths = PathList()
        self.paths.changed.connect(self._refresh)
        self.tree = _tree(["File / item", "Value", "Action", "Type"])
        self.run_btn = QPushButton()
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.clicked.connect(lambda: self.job and self.job.cancel())
        self.export_btn = QPushButton("Export report…")
        self.export_btn.clicked.connect(self._export)

    def _refresh(self):
        self.set_busy(self.busy())

    def set_busy(self, busy):
        super().set_busy(busy)
        self.run_btn.setEnabled(not busy and bool(self.paths.paths()))
        self.cancel_btn.setEnabled(busy)
        self.export_btn.setEnabled(not busy and bool(self.results))

    def show_results(self, payload):
        self.results, unsupported = payload
        self.tree.clear()
        items = [_report_item(r) for r in self.results]
        self.tree.addTopLevelItems(items)
        for item, rep in zip(items, self.results):
            item.setExpanded(len(items) <= 50 and bool(rep.unclean() or rep.error))
        tally = {}
        for r in self.results:
            tally[report.status(r)] = tally.get(report.status(r), 0) + 1
        text = f"{len(self.results)} file(s): " + ", ".join(f"{n} {s}" for s, n in sorted(tally.items()))
        located = sum(any(f.kind == "location" and f.action == "strip" for f in r.findings)
                      for r in self.results)
        if located:
            text += f". Location data found in {located}"
        if unsupported:
            kinds = ", ".join(sorted({p.suffix.lower() or "(none)" for p in unsupported}))
            text += f". Not checked: {len(unsupported)} unsupported file(s) ({kinds})"
        self.status.setText(text if self.results or unsupported else "No files found.")

    def _export(self):
        path, _ = QFileDialog.getSaveFileName(self, "Export report", "metascrub-report.html",
                                              "HTML (*.html);;CSV (*.csv);;JSON (*.json)")
        if not path:
            return
        try:
            report.write(self.results, path)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Export failed", str(exc))
        else:
            self.status.setText(f"Report saved to {path}")


class InspectTab(ResultsTab):
    def __init__(self, license_):
        super().__init__(license_)
        self.run_btn.setText("Inspect")
        self.run_btn.clicked.connect(self.scan)
        bar = QHBoxLayout()
        bar.addWidget(self.status, 1)
        for b in (self.export_btn, self.cancel_btn, self.run_btn):
            bar.addWidget(b)
        lay = QVBoxLayout(self)
        lay.addWidget(self.paths)
        lay.addLayout(bar)
        lay.addWidget(self.progress)
        lay.addWidget(self.tree, 1)
        self.set_busy(False)

    def scan(self):
        paths = self.paths.paths()

        def work(progress, cancel):
            found = service.collect(paths)
            results = service._run([p for p, _ in found.files], service.inspect, None, progress, cancel)
            return results + found.errors, found.unsupported
        self.start(work, self.show_results)


class CleanTab(ResultsTab):
    BACKUP, REPLACE, FOLDER = range(3)

    def __init__(self, license_):
        super().__init__(license_)
        self.level = QComboBox()
        self.level.addItems(["0: lossless metadata strip", "1: clean re-encode",
                             "2: resample + noise", "3: micro-crop + jitter"])
        self.mode = QComboBox()
        self.mode.addItems(["Replace originals, keep .bak copies", "Replace originals",
                            "Save cleaned copies to a folder"])
        self.mode.currentIndexChanged.connect(self._mode_changed)
        self.out_edit = QLineEdit()
        self.out_edit.setPlaceholderText("Output folder")
        self.out_btn = QPushButton("Browse…")
        self.out_btn.clicked.connect(self._pick_output)
        out = QHBoxLayout()
        out.addWidget(self.mode)
        out.addWidget(self.out_edit, 1)
        out.addWidget(self.out_btn)
        self.dry_btn = QCheckBox("Preview only (no files are written)")
        self.dry_btn.setChecked(True)
        self.dry_btn.toggled.connect(lambda on: self.run_btn.setText("Preview" if on else "Clean"))
        form = QFormLayout()
        form.addRow("Image level:", self.level)
        form.addRow("Output:", out)
        form.addRow("", self.dry_btn)

        self.credits_box = QGroupBox("Audio: set credits and options")
        self.credits_box.setCheckable(True)
        self.credits_box.setChecked(False)
        self.credit_edits = {name: QLineEdit() for name in CREDIT_FIELDS}
        self.keep_art = QCheckBox("Keep cover art")
        columns = QHBoxLayout()
        for part in (CREDIT_FIELDS[:3], CREDIT_FIELDS[3:6], CREDIT_FIELDS[6:]):
            column = QFormLayout()
            for name in part:
                column.addRow(name.replace("_", " ").capitalize() + ":", self.credit_edits[name])
            columns.addLayout(column)
        box = QVBoxLayout(self.credits_box)
        box.addLayout(columns)
        box.addWidget(self.keep_art)

        self.run_btn.setText("Preview")
        self.run_btn.clicked.connect(self.clean)
        bar = QHBoxLayout()
        bar.addWidget(self.status, 1)
        for b in (self.export_btn, self.cancel_btn, self.run_btn):
            bar.addWidget(b)
        lay = QVBoxLayout(self)
        lay.addWidget(self.paths)
        lay.addLayout(form)
        lay.addWidget(self.credits_box)
        lay.addLayout(bar)
        lay.addWidget(self.progress)
        lay.addWidget(self.tree, 1)
        self._mode_changed()
        self.set_busy(False)

    def _mode_changed(self):
        folder = self.mode.currentIndex() == self.FOLDER
        self.out_edit.setVisible(folder)
        self.out_btn.setVisible(folder)

    def _pick_output(self):
        path = QFileDialog.getExistingDirectory(self, "Output folder")
        if path:
            self.out_edit.setText(path)

    def audio_options(self) -> AudioOptions:
        if not self.credits_box.isChecked():
            return AudioOptions()
        return AudioOptions(
            credits=Credits(**{n: e.text().strip() or None for n, e in self.credit_edits.items()}),
            remove_cover_art=not self.keep_art.isChecked())

    def clean(self):
        paths, level, mode = self.paths.paths(), self.level.currentIndex(), self.mode.currentIndex()
        dry = self.dry_btn.isChecked()
        output = self.out_edit.text().strip() if mode == self.FOLDER else None
        if level in (2, 3) and not self.license.is_pro():
            QMessageBox.information(self, "Pro feature",
                                    "Transform ladder levels 2–3 are Pro features "
                                    f"(€{PRO_PRICE_EUR}). Free tier supports 0–1.")
            return
        if mode == self.FOLDER and not output:
            self.status.setText("Choose an output folder first.")
            return
        if mode == self.REPLACE and not dry and QMessageBox.question(
                self, "Replace originals?",
                "The original files will be replaced without a backup. "
                "Removed metadata cannot be recovered. Continue?") != QMessageBox.Yes:
            return
        opts = self.audio_options()

        def work(progress, cancel):
            found = service.collect(paths, skip_dir=output)
            results = service.sanitize_collected(
                found, level, dry, None, progress, output, cancel,
                audio_opts=opts, backup=mode == self.BACKUP)
            return results, found.unsupported
        self.start(work, self.show_results)


class CompareTab(JobTab):
    """Side-by-side before/after for a single file, from a real clean of a copy."""

    def __init__(self, license_):
        super().__init__(license_)
        self.setAcceptDrops(True)
        self.path_edit = QLineEdit()
        self.path_edit.setPlaceholderText("Choose or drop a single file")
        self.path_edit.returnPressed.connect(self.compare)
        pick = QPushButton("Browse…")
        pick.clicked.connect(self._pick)
        self.run_btn = QPushButton("Compare")
        self.run_btn.clicked.connect(self.compare)
        bar = QHBoxLayout()
        bar.addWidget(self.path_edit, 1)
        bar.addWidget(pick)
        bar.addWidget(self.run_btn)

        split = QSplitter(Qt.Horizontal)
        self.before, self.after = (_tree(["Item", "Value", "Action", "Type"]) for _ in range(2))
        for title, tree in (("Before", self.before), ("After cleaning", self.after)):
            tree.setColumnWidth(0, 190)
            tree.setColumnWidth(1, 220)
            side = QWidget()
            col = QVBoxLayout(side)
            col.setContentsMargins(0, 0, 0, 0)
            col.addWidget(QLabel(title))
            col.addWidget(tree)
            split.addWidget(side)
        lay = QVBoxLayout(self)
        lay.addLayout(bar)
        lay.addWidget(self.status)
        lay.addWidget(self.progress)
        lay.addWidget(split, 1)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        self.path_edit.setText(event.mimeData().urls()[0].toLocalFile())
        self.compare()

    def _pick(self):
        path, _ = QFileDialog.getOpenFileName(self, "Select file", "", _FILTER)
        if path:
            self.path_edit.setText(path)

    def set_busy(self, busy):
        super().set_busy(busy)
        self.run_btn.setEnabled(not busy)

    def compare(self):
        path = self.path_edit.text().strip()
        if path:
            self.start(lambda progress, cancel: service.compare_file(path), self._show)

    def _show(self, result):
        for tree, rep in ((self.before, result.before), (self.after, result.after)):
            tree.clear()
            tree.addTopLevelItems([_finding_item(f) for f in rep.findings])
        error = result.before.error or result.after.error
        self.status.setText(f"Could not clean this file: {error}" if error else
                            f"{len(result.removed())} item(s) removed, {len(result.remaining())} kept. "
                            "The file on disk was not changed.")


class WatchTab(JobTab):
    """Folder monitoring: scan, and optionally clean, new and changed files."""

    def __init__(self, license_):
        super().__init__(license_)
        self.watcher = None
        self.path_edit = QLineEdit()
        self.path_edit.setPlaceholderText("Folder to watch")
        pick = QPushButton("Browse…")
        pick.clicked.connect(self._pick)
        self.auto_clean = QCheckBox("Clean automatically (keeps .bak copies)")
        self.start_btn = QPushButton("Start watching")
        self.start_btn.clicked.connect(self.start_watching)
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self.stop_watching)
        bar = QHBoxLayout()
        bar.addWidget(self.path_edit, 1)
        for w in (pick, self.auto_clean, self.start_btn, self.stop_btn):
            bar.addWidget(w)
        self.log = QPlainTextEdit()          # plain: file names must not render as HTML
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(5000)
        lay = QVBoxLayout(self)
        lay.addLayout(bar)
        lay.addWidget(self.log, 1)
        self.timer = QTimer(self)
        self.timer.setInterval(2000)
        self.timer.timeout.connect(self._poll)

    def _pick(self):
        path = QFileDialog.getExistingDirectory(self, "Select folder")
        if path:
            self.path_edit.setText(path)

    def start_watching(self):
        if not self.license.is_pro():
            QMessageBox.information(self, "Pro feature",
                                    f"Folder monitoring is a Pro feature (€{PRO_PRICE_EUR}).")
            return
        try:
            self.watcher = FolderWatcher(self.path_edit.text().strip() or "?")
        except ValueError as exc:
            self.log.appendPlainText(str(exc))
            return
        self.log.appendPlainText(f"Watching {self.watcher.path}…")
        self._toggle(True)

    def stop_watching(self):
        self._toggle(False)
        self.log.appendPlainText("Stopped watching.")

    def _toggle(self, on):
        self.timer.start() if on else self.timer.stop()
        self.stop_btn.setEnabled(on)
        for w in (self.start_btn, self.path_edit, self.auto_clean):
            w.setEnabled(not on)

    def _poll(self):
        watcher, clean = self.watcher, self.auto_clean.isChecked()

        def work(progress, cancel):
            out = []
            for path in watcher.poll():
                if cancel.is_set():
                    break
                out.append(service.sanitize(path, dry_run=not clean, backup=True))
                watcher.mark_seen(path)
            return out
        self.start(work, self._show)

    def _show(self, results):
        for rep in results:
            self.log.appendPlainText(f"{rep.path}: {rep.error or report.status(rep)}")
            for f in rep.unclean()[:8]:
                self.log.appendPlainText(f"    {f.key}: {f.value}")


class MainWindow(QMainWindow):
    def __init__(self, license_: License = None):
        super().__init__()
        self.license = license_ or License()
        self.setWindowTitle("Metascrub")
        self.resize(1100, 720)
        self.tabs = QTabWidget()
        self.setCentralWidget(self.tabs)
        self.inspect_tab = InspectTab(self.license)
        self.clean_tab = CleanTab(self.license)
        self.compare_tab = CompareTab(self.license)
        self.watch_tab = WatchTab(self.license)
        for tab, name in ((self.inspect_tab, "Inspect"), (self.clean_tab, "Clean (batch)"),
                          (self.compare_tab, "Compare"), (self.watch_tab, "Watch")):
            self.tabs.addTab(tab, name)
        pro = self.license.is_pro()
        self.statusBar().showMessage("Tier: Pro" if pro else
                                     "Tier: Free  |  Upgrade to Pro at vanguardarts.vip")
        self.updates = UpdateController(self)

    def working(self) -> bool:
        return self.watch_tab.timer.isActive() or any(
            self.tabs.widget(i).busy() for i in range(self.tabs.count()))

    def closeEvent(self, event):
        self.watch_tab.timer.stop()
        self.updates.shutdown()
        for i in range(self.tabs.count()):
            self.tabs.widget(i).shutdown()
        super().closeEvent(event)


def main():
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    win = MainWindow()
    win.inspect_tab.paths.add(p for p in sys.argv[1:] if Path(p).exists())
    win.show()
    win.updates.start()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
