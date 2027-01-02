"""The main page: drop files, see what they reveal, clean them."""
from __future__ import annotations

from pathlib import Path
from typing import Dict, List

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (QButtonGroup, QDialog,
                               QDialogButtonBox, QFileDialog, QFrame, QGridLayout, QGroupBox,
                               QHBoxLayout, QLabel, QLineEdit, QMenu, QMessageBox,
                               QProgressBar, QPushButton, QStackedWidget,
                               QVBoxLayout, QWidget)

from ..core import report, service, settings
from ..core.dispatch import ALL_EXTS
from ..engines.audio import CREDIT_FIELDS, AudioOptions, Credits
from . import theme
from .details import Browser, label
from .files import Entry, short_folder
from .workers import JobPage

_FILTER = f"Supported files ({' '.join('*' + e for e in sorted(ALL_EXTS))});;All files (*)"
BACKUP, REPLACE, FOLDER = range(3)
_MODES = ("Keep originals as .bak files", "Replace originals", "Save clean copies to a folder…")
_LEVELS = (("Remove information only", "The picture itself stays exactly the same. Recommended."),
           ("Save again", "JPEG, PNG and WebP pictures are re-encoded at high quality."),
           ("Save again with small changes", "Slight blur and noise; fine detail is lost."),
           ("Save again with larger changes", "Also crops the edges and shifts colours a little."))


def button(text, slot, kind="", icon="") -> QPushButton:
    out = QPushButton(text)
    out.clicked.connect(lambda: slot())
    if kind:
        out.setProperty("kind", kind)
    if icon:
        out.setProperty("icon_name", icon)
        out.setIcon(theme.icon(icon, "on_accent" if kind == "primary" else "text"))
        out.setIconSize(QSize(18, 18))
    return out


def count(n: int, noun: str = "file") -> str:
    return f"{n} {noun}{'' if n == 1 else 's'}"


class OptionsDialog(QDialog):
    def __init__(self, parent, level: int, audio: AudioOptions, has_audio: bool):
        super().__init__(parent)
        self.setWindowTitle("Cleaning options")
        self.setMinimumWidth(560)
        lay = QVBoxLayout(self)
        lay.setSpacing(12)
        pictures = QGroupBox("Pictures")
        col = QVBoxLayout(pictures)
        self.levels = QButtonGroup(self)
        for i, (name, text) in enumerate(_LEVELS):
            radio = theme.RadioButton(name)
            radio.setChecked(i == level)
            radio.setAccessibleDescription(text)
            self.levels.addButton(radio, i)
            col.addWidget(radio)
            note = label(text, "muted")
            note.setContentsMargins(24, 0, 0, 6)
            col.addWidget(note)
        lay.addWidget(pictures)

        self.sound = QGroupBox("Audio")
        form = QGridLayout(self.sound)          # two columns, to fit small screens
        form.setHorizontalSpacing(12)
        form.addWidget(label("Fill in a field to write it into every audio file. "
                             "Empty fields leave the existing credit alone.", "muted"), 0, 0, 1, 4)
        self.edits = {}
        for i, name in enumerate(CREDIT_FIELDS):
            edit = self.edits[name] = QLineEdit(getattr(audio.credits, name) or "")
            title = QLabel(name.replace("_", " ").capitalize())
            title.setBuddy(edit)
            edit.setAccessibleName(title.text())
            form.addWidget(title, 1 + i // 2, i % 2 * 2)
            form.addWidget(edit, 1 + i // 2, i % 2 * 2 + 1)
        self.keep_art = theme.CheckBox("Keep cover art")
        self.keep_art.setChecked(not audio.remove_cover_art)
        form.addWidget(self.keep_art, 1 + len(CREDIT_FIELDS) // 2, 2, 1, 2)
        self.sound.setVisible(has_audio)
        lay.addWidget(self.sound)
        box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        lay.addWidget(box)

    def level(self) -> int:
        return self.levels.checkedId()

    def audio(self) -> AudioOptions:
        return AudioOptions(
            credits=Credits(**{n: e.text().strip() or None for n, e in self.edits.items()}),
            remove_cover_art=not self.keep_art.isChecked())


class CleanPage(JobPage):
    changed = Signal()

    def __init__(self):
        super().__init__()
        self.setAcceptDrops(True)
        self.entries: Dict[Path, Entry] = {}
        self.waiting: List[str] = []            # dropped while a job was running
        self.level, self.audio = 0, AudioOptions()
        self._load_mode()
        self.outcome = None                     # summary of the last cleaning run
        self.stack = QStackedWidget()
        self.stack.addWidget(self._empty_page())
        self.stack.addWidget(self._results_page())
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.stack)
        self.refresh()
        self.setFocusPolicy(Qt.StrongFocus)

    # --- layout -----------------------------------------------------------

    def _empty_page(self):
        self.drop = QFrame()
        self.drop.setObjectName("drop")
        col = QVBoxLayout(self.drop)
        col.setSpacing(0)
        self.logo = QLabel()
        self.logo.setAlignment(Qt.AlignCenter)
        title = label("Drop files or folders here", "title")
        self.hello = label("See what your photos, videos, music and documents give away about "
                           "you, then remove it.", "muted")
        for w in (title, self.hello):
            w.setAlignment(Qt.AlignCenter)
        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        buttons.addStretch(1)
        buttons.addWidget(button("Choose files", self.pick_files, "primary"))
        buttons.addWidget(button("Choose a folder", self.pick_folder))
        buttons.addStretch(1)
        self.empty_progress = QProgressBar()
        self.empty_progress.setFixedWidth(280)
        self.empty_progress.setTextVisible(False)
        keep = self.empty_progress.sizePolicy()
        keep.setRetainSizeWhenHidden(True)
        self.empty_progress.setSizePolicy(keep)
        col.addStretch(3)
        for w, gap in ((self.logo, 20), (title, 8), (self.hello, 24)):
            col.addWidget(w)
            col.addSpacing(gap)
        col.addLayout(buttons)
        col.addSpacing(22)
        col.addWidget(self.empty_progress, 0, Qt.AlignHCenter)
        col.addStretch(4)
        note = label("Everything stays on this computer. Nothing is changed until you press Clean.",
                     "muted")
        note.setAlignment(Qt.AlignCenter)
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(28, 28, 28, 20)
        lay.setSpacing(16)
        lay.addWidget(self.drop, 1)
        lay.addWidget(note)
        return page

    def _results_page(self):
        self.headline = label(name="headline")
        self.subline = label(name="muted")
        words = QVBoxLayout()
        words.setSpacing(3)
        words.addWidget(self.headline)
        words.addWidget(self.subline)
        self.add_btn = button("Add", lambda: None, icon="plus")
        add = QMenu(self.add_btn)
        add.addAction("Files…", self.pick_files)
        add.addAction("Folder…", self.pick_folder)
        self.add_btn.setMenu(add)
        self.export_btn = button("Export report…", self.export)
        self.clear_btn = button("Start over", self.clear)
        top = QHBoxLayout()
        top.setSpacing(8)
        top.addLayout(words, 1)
        for w in (self.add_btn, self.export_btn, self.clear_btn):
            top.addWidget(w)

        self.browser = Browser()
        self.model, self.view = self.browser.model, self.browser.view
        self.details = self.browser.details
        self.details.remove_requested.connect(self.remove_selected)
        main = QVBoxLayout()
        main.setContentsMargins(20, 18, 20, 14)
        main.setSpacing(14)
        main.addLayout(top)
        main.addWidget(self.browser, 1)

        self.mode_btn = button("", lambda: None)
        self.mode_btn.setLayoutDirection(Qt.RightToLeft)      # chevron after the text
        menu = QMenu(self.mode_btn)
        self.mode_actions = []
        for i, text in enumerate(_MODES):
            action = menu.addAction(text, lambda m=i: self.set_mode(m))
            action.setCheckable(True)
            self.mode_actions.append(action)
        self.mode_btn.setMenu(menu)
        self.options_btn = button("Options…", self.options, icon="options")
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.busy_text = label(name="muted", wrap=False)
        self.cancel_btn = button("Cancel", self.cancel)
        self.clean_btn = button("Clean", self.clean, "primary")
        self.footer = QFrame()
        self.footer.setObjectName("footer")
        foot = QHBoxLayout(self.footer)
        foot.setContentsMargins(20, 12, 20, 12)
        foot.setSpacing(8)
        foot.addWidget(self.mode_btn)
        foot.addWidget(self.options_btn)
        foot.addWidget(self.busy_text)
        foot.addWidget(self.bar, 1)
        foot.addStretch(0)
        foot.addWidget(self.cancel_btn)
        foot.addWidget(self.clean_btn)

        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addLayout(main, 1)
        lay.addWidget(self.footer)
        return page

    def retheme(self) -> None:
        """Redraw what the style sheet cannot reach."""
        self.logo.setPixmap(theme.logo(84))
        for b in (self.add_btn, self.options_btn):
            b.setIcon(theme.icon(b.property("icon_name")))
        self.mode_btn.setIcon(theme.icon("chevron", "muted"))
        self.details.show_entry(self.details.entry)

    # --- choosing files ---------------------------------------------------

    def pick_files(self):
        self.add(QFileDialog.getOpenFileNames(self, "Choose files", "", _FILTER)[0])

    def pick_folder(self):
        self.add([QFileDialog.getExistingDirectory(self, "Choose a folder")])

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            self._highlight(True)

    def dragLeaveEvent(self, event):
        self._highlight(False)

    def dropEvent(self, event):
        self._highlight(False)
        self.add(u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile())
        event.acceptProposedAction()

    def _highlight(self, on):
        self.drop.setProperty("active", on)
        self.drop.style().unpolish(self.drop)
        self.drop.style().polish(self.drop)

    def add(self, paths) -> None:
        paths = [str(p) for p in paths if str(p)]
        if not paths:
            return
        if self.busy():
            self.waiting += paths
            return
        known = set(self.entries)

        def work(progress, cancel):
            found = service.collect(paths)
            new = [(p, rel) for p, rel in found.files if p.resolve() not in known]
            reports = {r.path: r for r in service._run([p for p, _ in new], service.inspect,
                                                       None, progress, cancel)}
            out = [Entry(p, rel, reports[str(p)]) for p, rel in new if str(p) in reports]
            out += [Entry(p, Path(p.name)) for p in found.unsupported if p.resolve() not in known]
            out += [Entry(Path(r.path), Path(Path(r.path).name), r) for r in found.errors]
            return [(e.path.resolve(), e) for e in out]
        self.start(work, self._added, self._failed)

    def _added(self, entries):
        self.outcome = None
        self.entries.update(entries)
        self.refresh()
        if not self.entries:
            self.hello.setText("No files were found there.")
        self._next()

    def _failed(self, text):
        QMessageBox.warning(self, "Something went wrong", text)
        self.refresh()
        self._next()

    def _next(self):
        waiting, self.waiting = self.waiting, []
        self.add(waiting)

    def remove_selected(self):
        if self.busy():
            return
        rows = self.browser.selected()
        self.entries = {k: e for k, e in self.entries.items() if e.path not in rows}
        self.outcome = None
        self.refresh()

    def clear(self):
        if not self.busy():
            self.entries, self.outcome = {}, None
            self.refresh()

    # --- state ------------------------------------------------------------

    def targets(self) -> List[Entry]:
        """The files the Clean button will process."""
        credits = bool(self.audio.credits.values())
        out = []
        for e in self.model.entries:
            if e.report is None or e.report.sanitized or (e.report.error and not e.removable()):
                continue
            if (self.mode == FOLDER or e.removable() or (self.level and e.category == "image")
                    or (credits and e.category == "audio")):
                out.append(e)
        return out

    def refresh(self) -> None:
        self.browser.show_entries(self.entries.values())
        self.stack.setCurrentIndex(bool(self.entries))
        self._summary()
        self.set_busy(self.busy())
        self.changed.emit()

    def _summary(self):
        entries = self.model.entries
        skipped = sum(e.report is None for e in entries)
        failed = sum(e.state() == "error" for e in entries)
        checked = len(entries) - skipped
        dirty = sum(e.removable() for e in entries)
        notes = []
        if self.outcome:
            head, notes = self.outcome[0], list(self.outcome[1])
        elif dirty:
            head = (f"{dirty} of {count(checked)} contain{'s' * (dirty == 1)} hidden information")
            located = sum(e.located() and e.removable() for e in entries)
            if located:
                notes.append(f"{located} show{'s' * (located == 1)} a location")
        elif checked > failed:
            head = "Nothing to remove"
            notes.append(f"{count(checked - failed)} checked")
        else:
            head = "No files could be checked"
        if failed:
            notes.append(f"{failed} had a problem")
        if skipped:
            notes.append(f"{skipped} not checked (unsupported type)")
        self.headline.setText(head)
        self.subline.setText("  ·  ".join(notes))
        self.subline.setVisible(bool(notes))

    def set_busy(self, busy):
        for w in (self.mode_btn, self.options_btn, self.clean_btn):
            w.setVisible(not busy)
        for w in (self.add_btn, self.clear_btn, self.export_btn):
            w.setEnabled(not busy)
        for w in (self.bar, self.cancel_btn, self.busy_text):
            w.setVisible(busy)
        self.empty_progress.setVisible(busy)
        if busy:
            self.busy_text.setText("Looking for files…")
            for bar in (self.bar, self.empty_progress):
                bar.setRange(0, 0)
            return
        for i, action in enumerate(self.mode_actions):
            action.setChecked(i == self.mode)
        self.mode_btn.setText(f"Save copies to {Path(self.folder).name or self.folder}"
                              if self.mode == FOLDER else _MODES[self.mode])
        self.mode_btn.setToolTip(self.folder if self.mode == FOLDER else "")
        n = len(self.targets())
        self.clean_btn.setEnabled(n > 0)
        self.clean_btn.setText(f"Clean {count(n)}" if n else "Nothing to clean")

    def progress(self, done, total):
        self.busy_text.setText(f"{done} of {count(total)}")
        for bar in (self.bar, self.empty_progress):
            bar.setRange(0, total)
            bar.setValue(done)

    def cancel(self):
        if self.job is not None:
            self.waiting = []
            self.job.cancel()

    # --- cleaning ---------------------------------------------------------

    def _load_mode(self):
        """Where results go is remembered; lossy picture levels never are."""
        saved = settings.load()
        self.folder = str(saved.get("output_folder") or "")
        self.mode = saved.get("output") if saved.get("output") in (BACKUP, REPLACE) else BACKUP
        if saved.get("output") == FOLDER and Path(self.folder).is_dir():
            self.mode = FOLDER

    def set_mode(self, mode):
        if mode == FOLDER:
            folder = QFileDialog.getExistingDirectory(self, "Save clean copies to")
            if folder:
                self.mode, self.folder = mode, folder
        else:
            self.mode = mode
        try:
            settings.save(output=self.mode, output_folder=self.folder)
        except OSError:
            pass                                # only costs picking it again next time
        self.set_busy(self.busy())

    def options(self):
        dialog = OptionsDialog(self, self.level, self.audio,
                               any(e.category == "audio" for e in self.entries.values()))
        if dialog.exec() == QDialog.Accepted:
            self.set_options(dialog.level(), dialog.audio())

    def set_options(self, level, audio):
        self.level, self.audio = level, audio
        self.set_busy(self.busy())

    def clean(self):
        targets, mode = self.targets(), self.mode
        if self.busy() or not targets:
            return
        if mode == REPLACE and QMessageBox.question(
                self, "Replace originals?",
                f"{count(len(targets))} will be replaced without a backup. "
                "Removed information cannot be recovered. Continue?") != QMessageBox.Yes:
            return
        found = service.Collected()
        found.files = [(e.path, e.rel) for e in targets]
        folder = self.folder if mode == FOLDER else None
        level, audio = self.level, self.audio

        def work(progress, cancel):
            return service.sanitize_collected(found, level, False, None, progress, folder, cancel,
                                              audio_opts=audio, backup=mode == BACKUP)
        self.start(work, self._cleaned, self._failed)

    def _cleaned(self, results):
        by_path = {r.path: r for r in results}
        for e in self.entries.values():
            new = by_path.get(str(e.path))
            if new is not None:
                if new.error and not new.findings:      # failed early: still show what is in it
                    new.findings = e.report.findings
                e.report = new
        done = [r for r in results if r.sanitized]
        notes = ["Checked again: nothing removable is left"] if done else []
        if any(r.backup for r in done):
            notes.append("The .bak files still contain the information")
        elif done and self.mode == FOLDER:
            notes.append(f"Saved in {short_folder(Path(self.folder) / 'x')}")
        self.outcome = f"{count(len(done))} cleaned", notes
        self.refresh()
        self._next()

    def export(self):
        path, _ = QFileDialog.getSaveFileName(self, "Export report", "metascrub-report.html",
                                              "HTML (*.html);;CSV (*.csv);;JSON (*.json)")
        if not path:
            return
        try:
            report.write([e.report for e in self.model.entries if e.report], path)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Export failed", str(exc))

    def shutdown(self):
        super().shutdown()
        self.browser.thumbs.shutdown()
