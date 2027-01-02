"""The file list: entries, model, row painting and lazy thumbnails."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

from PySide6.QtCore import (QAbstractListModel, QModelIndex, QObject, QRectF, QRunnable, QSize,
                            Qt, QThreadPool, Signal)
from PySide6.QtGui import QFont, QFontMetrics, QImage, QPainter, QPainterPath
from PySide6.QtWidgets import QStyle, QStyledItemDelegate

from ..core import report
from ..core.dispatch import category_for
from ..core.model import FileReport
from . import theme

THUMB = 192


@dataclass
class Entry:
    path: Path
    rel: Path
    report: Optional[FileReport] = None      # None: this type is not supported

    @property
    def category(self) -> str:
        return category_for(self.path)

    def located(self) -> bool:
        return bool(self.report) and any(
            f.kind == "location" and f.action == "strip" for f in self.report.findings)

    def removable(self) -> bool:
        """Something can still be removed from the file on disk."""
        return bool(self.report) and not self.report.sanitized and any(
            f.action == "strip" for f in self.report.findings)

    def state(self) -> str:
        return report.status(self.report) if self.report else "not checked"

    def badge(self):
        """(text, colour name) for the pill at the end of the row."""
        state = self.state()
        if state == "has metadata":
            n = sum(f.action == "strip" for f in self.report.findings)
            return (f"{n} to remove", "warn") if n else ("Needs a look", "warn")
        return {"error": ("Problem", "bad"), "needs review": ("Needs a look", "warn"),
                "cleaned": ("Cleaned", "ok"), "clean": ("Nothing found", "ok")}.get(
                    state, ("Not checked", "muted"))

    def rank(self):
        order = ("error", "needs review", "has metadata", "cleaned", "clean", "not checked")
        return order.index(self.state()), not self.located(), str(self.path).lower()


class FileModel(QAbstractListModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.entries: List[Entry] = []

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.entries)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        entry = self.entries[index.row()]
        if role == Qt.DisplayRole:
            return entry.path.name
        if role == Qt.ToolTipRole:
            return str(entry.path)
        if role == Qt.AccessibleTextRole:
            where = ", contains a location" if entry.located() else ""
            return f"{entry.path.name}, {entry.badge()[0]}{where}"
        if role == Qt.UserRole:
            return entry
        return None

    def set_entries(self, entries, ranked=True) -> None:
        self.beginResetModel()
        self.entries = sorted(entries, key=Entry.rank) if ranked else list(entries)
        self.endResetModel()


class _ThumbTask(QRunnable):
    def __init__(self, path, done):
        super().__init__()
        self.path, self.done = path, done

    def run(self):
        image = QImage()
        try:
            from PIL import Image, ImageOps
            with Image.open(self.path) as im:
                im.draft("RGB", (THUMB * 2, THUMB * 2))       # fast path for large JPEGs
                im = ImageOps.exif_transpose(im)
                im.thumbnail((THUMB, THUMB))
                im = im.convert("RGBA")
                image = QImage(im.tobytes(), im.width, im.height, im.width * 4,
                               QImage.Format_RGBA8888).copy()
        except Exception:                       # the row simply keeps its icon
            pass
        self.done.emit(str(self.path), image)


class Thumbnails(QObject):
    """Decodes only the thumbnails that are asked for, away from the GUI thread."""

    ready = Signal()
    _done = Signal(str, QImage)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.cache = {}
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(2)
        self._done.connect(self._store)

    def get(self, entry: Entry) -> Optional[QImage]:
        key = str(entry.path)
        if entry.category != "image" or entry.report is None or entry.report.error:
            return None
        if key not in self.cache:
            self.cache[key] = None
            self.pool.start(_ThumbTask(entry.path, self._done))
        return self.cache[key]

    def _store(self, key, image):
        if not image.isNull():
            self.cache[key] = image
            self.ready.emit()

    def shutdown(self):
        self.pool.clear()
        self.pool.waitForDone()


def paint_thumb(p: QPainter, rect: QRectF, entry: Entry, image: Optional[QImage]) -> None:
    p.save()
    clip = QPainterPath()
    clip.addRoundedRect(rect, 8, 8)
    p.setClipPath(clip)
    if image is None:
        p.fillRect(rect, theme.color("raised"))
        side = rect.width() * 0.5
        name = entry.category if entry.category != "other" else "file"
        theme.draw_icon(p, name, QRectF(rect.center().x() - side / 2, rect.center().y() - side / 2,
                                        side, side), theme.color("muted"))
    else:
        side = min(image.width(), image.height())
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.drawImage(rect, image, QRectF((image.width() - side) / 2, (image.height() - side) / 2,
                                        side, side))
    p.restore()


class FileDelegate(QStyledItemDelegate):
    def __init__(self, thumbs: Thumbnails, parent=None):
        super().__init__(parent)
        self.thumbs = thumbs

    def sizeHint(self, option, index):
        return QSize(200, max(64, QFontMetrics(option.font).height() * 2 + 26))

    def paint(self, p, option, index):
        entry = index.data(Qt.UserRole)
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        box = QRectF(option.rect).adjusted(2, 2, -2, -2)
        chosen = bool(option.state & QStyle.State_Selected)
        if chosen or option.state & QStyle.State_MouseOver:
            p.setPen(Qt.NoPen)
            p.setBrush(theme.color("accent_soft" if chosen else "raised"))
            p.drawRoundedRect(box, 9, 9)
        side = 44
        thumb = QRectF(box.left() + 8, box.center().y() - side / 2, side, side)
        paint_thumb(p, thumb, entry, self.thumbs.get(entry))

        small = QFont(option.font)
        small.setPointSizeF(max(7.5, option.font.pointSizeF() * 0.9))
        sm = QFontMetrics(small)
        text, tone = entry.badge()
        width = sm.horizontalAdvance(text) + 18
        pill = QRectF(box.right() - 8 - width, box.center().y() - sm.height() / 2 - 3,
                      width, sm.height() + 6)
        p.setPen(Qt.NoPen)
        p.setBrush(theme.color({"muted": "off_soft"}.get(tone, tone + "_soft")))
        p.drawRoundedRect(pill, pill.height() / 2, pill.height() / 2)
        p.setFont(small)
        p.setPen(theme.color(tone))
        p.drawText(pill, Qt.AlignCenter, text)
        right = pill.left() - 8
        if entry.located() and not entry.report.sanitized:
            theme.draw_icon(p, "location", QRectF(right - 18, box.center().y() - 9, 18, 18),
                            theme.color("bad"))
            right -= 24

        left = thumb.right() + 12
        bold = QFont(option.font)
        bold.setWeight(QFont.DemiBold)
        bm = QFontMetrics(bold)
        room = max(0, int(right - left))
        top = box.center().y() - (bm.height() + sm.height() + 2) / 2
        p.setFont(bold)
        p.setPen(theme.color("text"))
        p.drawText(QRectF(left, top, room, bm.height()), Qt.AlignVCenter,
                   bm.elidedText(entry.path.name, Qt.ElideMiddle, room))
        p.setFont(small)
        p.setPen(theme.color("muted"))
        p.drawText(QRectF(left, top + bm.height() + 2, room, sm.height()), Qt.AlignVCenter,
                   sm.elidedText(short_folder(entry.path), Qt.ElideMiddle, room))
        p.restore()


def short_folder(path: Path) -> str:
    """The folder, with the home directory written as ~."""
    try:
        return str(Path("~") / path.parent.relative_to(Path.home()))
    except ValueError:
        return str(path.parent)
