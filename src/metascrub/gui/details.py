"""Right-hand panel: what one file gives away, in plain words."""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QPainter
from PySide6.QtWidgets import (QAbstractItemView, QFrame, QGridLayout, QHBoxLayout, QLabel, QListView,
                               QPushButton, QScrollArea, QSplitter, QVBoxLayout, QWidget)

from ..core import labels
from . import theme
from .files import Entry, FileDelegate, FileModel, Thumbnails, paint_thumb, short_folder

MAX_ROWS = 200          # a file can hold thousands of tags; the exported report has them all


def label(text="", name="", wrap=True, select=False) -> QLabel:
    """A label that never treats file names or metadata as HTML."""
    out = QLabel(text)
    out.setTextFormat(Qt.PlainText)
    out.setWordWrap(wrap)
    if name:
        out.setObjectName(name)
    if select:
        out.setTextInteractionFlags(Qt.TextSelectableByMouse)
    return out


def size_text(n: int) -> str:
    for unit in ("bytes", "KB", "MB"):
        if n < 1000:
            return f"{n:.0f} {unit}" if unit == "bytes" or n >= 10 else f"{n:.1f} {unit}"
        n /= 1000
    return f"{n:.1f} GB"


class _Thumb(QWidget):
    def __init__(self, thumbs: Thumbnails):
        super().__init__()
        self.thumbs, self.entry = thumbs, None
        self.setFixedSize(88, 88)

    def paintEvent(self, _):
        if self.entry is not None:
            paint_thumb(QPainter(self), QRectF(self.rect()), self.entry, self.thumbs.get(self.entry))


class Details(QWidget):
    remove_requested = Signal()

    def __init__(self, thumbs: Thumbnails):
        super().__init__()
        self.entry = None
        self.thumb = _Thumb(thumbs)
        self.name = label(name="fileName", select=True)
        self.place = label(name="muted", select=True)
        self.verdict = label()
        text = QVBoxLayout()
        text.setSpacing(3)
        for w in (self.name, self.place, self.verdict):
            text.addWidget(w)
        text.addStretch(1)
        head = QHBoxLayout()
        head.setSpacing(16)
        head.addWidget(self.thumb, 0, Qt.AlignTop)
        head.addLayout(text, 1)

        self.body = QVBoxLayout()
        self.body.setSpacing(10)
        self.body.setContentsMargins(0, 0, 8, 0)
        holder = QWidget()
        holder.setObjectName("scrollBody")
        holder.setLayout(self.body)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setWidget(holder)
        self.scroll.viewport().setAutoFillBackground(False)

        self.technical = theme.CheckBox("Show technical names")
        self.technical.toggled.connect(lambda: self.show_entry(self.entry))
        reveal = QPushButton("Open folder")
        reveal.setProperty("kind", "quiet")
        reveal.clicked.connect(self._reveal)
        self.remove_btn = QPushButton("Remove from list")
        self.remove_btn.setProperty("kind", "quiet")
        self.remove_btn.clicked.connect(self.remove_requested)
        foot = QHBoxLayout()
        foot.addWidget(self.technical)
        foot.addStretch(1)
        foot.addWidget(reveal)
        foot.addWidget(self.remove_btn)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 4, 0, 0)
        lay.setSpacing(14)
        lay.addLayout(head)
        lay.addWidget(self.scroll, 1)
        lay.addLayout(foot)

    def _reveal(self):
        if self.entry is not None:
            rep = self.entry.report
            path = (rep.output if rep else None) or self.entry.path
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(type(self.entry.path)(path).parent)))

    def show_entry(self, entry: Entry) -> None:
        while self.body.count():
            item = self.body.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()
        self.entry = self.thumb.entry = entry
        self.thumb.update()
        self.setVisible(entry is not None)
        if entry is None:
            return
        rep = entry.report
        self.name.setText(entry.path.name)
        place = short_folder(entry.path)
        self.place.setText(f"{place}  ·  {size_text(rep.bytes_in)}" if rep and rep.bytes_in else place)
        gone = [f for f in rep.findings if f.action == "strip"] if rep else []
        kept = [f for f in rep.findings if f.action == "keep"] if rep else []
        look = [f for f in rep.findings if f.action in ("flag", "review")] if rep else []
        added = [f for f in rep.findings if f.action == "set"] if rep else []
        text, tone = self._verdict(entry, len(gone))
        self.verdict.setText(text)
        self.verdict.setStyleSheet(f"color: {theme.color(tone).name()}; font-weight: 600;")

        room = MAX_ROWS
        for group, rows in labels.grouped(gone).items():
            if room <= 0:
                break
            self._card(group, labels.GROUPS[group], rows[:room], done=rep.sanitized)
            room -= len(rows)
        if room < 0:
            self.body.addWidget(label(f"{-room} more items are not shown here. "
                                      "Export a report to see everything.", "muted"))
        for icon, title, found in (("alert", "Check these yourself (Metascrub leaves them in)", look),
                                   ("plus", "Added by you", added),
                                   ("keep", "Kept, because the file needs it", kept)):
            if found:
                self._card(icon, title, [(labels.describe(f)[1], f) for f in found[:MAX_ROWS]])
        self.body.addStretch(1)
        self.scroll.verticalScrollBar().setValue(0)

    @staticmethod
    def _verdict(entry, removable):
        rep = entry.report
        if rep is None:
            kind = entry.path.suffix.lower()
            return (f"Metascrub cannot check {kind} files. This one may still contain hidden "
                    "information." if kind else "Metascrub cannot check this type of file."), "warn"
        if rep.error:
            return f"Could not be processed: {rep.error}. The original was not changed.", "bad"
        if rep.sanitized:
            n = f"{removable} item{'s' * (removable != 1)} removed" if removable else "Saved"
            return f"{n}. Checked again after cleaning.", "ok"
        if removable:
            return (f"{removable} item{'s' * (removable != 1)} will be removed"
                    + (", including a location." if entry.located() else "."),
                    "bad" if entry.located() else "warn")
        if rep.unclean():
            return "Contains something that cannot be removed automatically.", "warn"
        return "No removable hidden information found.", "ok"

    def _card(self, icon, title, rows, done=False):
        card = QFrame()
        card.setObjectName("card")
        grid = QGridLayout(card)
        grid.setContentsMargins(14, 12, 14, 12)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(7)
        grid.setColumnStretch(2, 1)
        grid.setColumnMinimumWidth(1, 150)
        mark = QLabel()
        tint = "ok" if done else {"location": "bad", "alert": "warn"}.get(icon, "muted")
        mark.setPixmap(theme.pixmap("check" if done else icon, 18, tint))
        grid.addWidget(mark, 0, 0)
        grid.addWidget(label(title, "groupTitle"), 0, 1, 1, 2)
        for row, (text, finding) in enumerate(rows, 1):
            left = QVBoxLayout()
            left.setSpacing(0)
            left.addWidget(label(text, "rowLabel"))
            if self.technical.isChecked():
                left.addWidget(label(finding.key, "technical"))
            left.addStretch(1)
            grid.addLayout(left, row, 1)
            value = label(finding.value, select=True)
            value.setAlignment(Qt.AlignLeft | Qt.AlignTop)
            value.setMinimumWidth(60)
            grid.addWidget(value, row, 2)
        self.body.addWidget(card)


class Browser(QSplitter):
    """The file list with the details of the selected file next to it."""

    def __init__(self):
        super().__init__(Qt.Horizontal)
        self.thumbs = Thumbnails(self)
        self.model = FileModel(self)
        self.view = QListView()
        self.view.setModel(self.model)
        self.view.setItemDelegate(FileDelegate(self.thumbs, self.view))
        self.view.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.view.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.view.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.view.setMouseTracking(True)
        self.view.setUniformItemSizes(True)
        self.view.setAccessibleName("Files")
        self.view.setMinimumWidth(300)
        self.details = Details(self.thumbs)
        self.details.setMinimumWidth(340)
        self.view.selectionModel().currentChanged.connect(
            lambda now, _: self.details.show_entry(now.data(Qt.UserRole)))
        self.thumbs.ready.connect(self.view.viewport().update)
        self.thumbs.ready.connect(self.details.thumb.update)
        self.setHandleWidth(12)
        self.setChildrenCollapsible(False)
        self.addWidget(self.view)
        self.addWidget(self.details)
        self.setSizes([470, 560])

    def show_entries(self, entries, ranked=True) -> None:
        """Replace the list, keeping the selected file selected."""
        current = self.view.currentIndex().data(Qt.UserRole)
        self.model.set_entries(entries, ranked)
        paths = [e.path for e in self.model.entries]
        if paths:
            row = paths.index(current.path) if current and current.path in paths else 0
            self.view.setCurrentIndex(self.model.index(row))
        else:
            self.details.show_entry(None)

    def selected(self):
        return {i.data(Qt.UserRole).path for i in self.view.selectionModel().selectedIndexes()}
