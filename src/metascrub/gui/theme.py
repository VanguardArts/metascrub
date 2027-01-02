"""Colours, style sheet and icons. Everything is drawn in code: the Linux
packages do not ship QtSvg, and the bundled builds need no data files."""
from __future__ import annotations

from PySide6.QtCore import QMargins, QPointF, QRectF, Qt
from PySide6.QtGui import (QColor, QGuiApplication, QIcon, QPainter, QPainterPath,
                           QPalette, QPen, QPixmap)
from PySide6.QtWidgets import QCheckBox, QRadioButton, QStyle, QStyleOptionButton

from ..core import settings

THEMES = ("system", "light", "dark")

LIGHT = {
    "bg": "#F4F5F8", "surface": "#FFFFFF", "raised": "#F0F2F6", "border": "#DDE1E9",
    "strong": "#7C859A", "text": "#1D2033", "muted": "#586076", "accent": "#0A7A51",
    "accent_hover": "#086643", "on_accent": "#FFFFFF", "accent_soft": "#E2F5EC",
    "ok": "#0A7A51", "ok_soft": "#E2F5EC", "warn": "#855000", "warn_soft": "#FFF1D9",
    "bad": "#B3261E", "bad_soft": "#FDE9E7", "off_soft": "#ECEEF3",
}
DARK = {
    "bg": "#14161E", "surface": "#1C1F2A", "raised": "#262A37", "border": "#313646",
    "strong": "#737C93", "text": "#E9EBF2", "muted": "#A3ABBF", "accent": "#2CCB8F",
    "accent_hover": "#4BD9A4", "on_accent": "#06271A", "accent_soft": "#17372F",
    "ok": "#4BD9A4", "ok_soft": "#17372F", "warn": "#FFC069", "warn_soft": "#3B2F1E",
    "bad": "#FF9A91", "bad_soft": "#40242A", "off_soft": "#2A2E3B",
}

_current = dict(LIGHT)


def color(name: str) -> QColor:
    return QColor(_current[name])


def is_dark() -> bool:
    return _current["bg"] == DARK["bg"]


def system_is_dark() -> bool:
    return QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark


def chosen() -> str:
    """The user's theme: system, light or dark."""
    value = settings.load().get("theme")
    return value if value in THEMES else "system"


def apply_chosen(app) -> None:
    name = chosen()
    apply(app, system_is_dark() if name == "system" else name == "dark")


def apply(app, dark: bool) -> None:
    _current.clear()
    _current.update(DARK if dark else LIGHT)
    c, pal = color, QPalette()
    for role, name in ((QPalette.Window, "bg"), (QPalette.WindowText, "text"),
                       (QPalette.Base, "surface"), (QPalette.AlternateBase, "raised"),
                       (QPalette.Text, "text"), (QPalette.Button, "raised"),
                       (QPalette.ButtonText, "text"), (QPalette.ToolTipBase, "raised"),
                       (QPalette.ToolTipText, "text"), (QPalette.PlaceholderText, "muted"),
                       (QPalette.Highlight, "accent"), (QPalette.HighlightedText, "on_accent"),
                       (QPalette.Link, "accent")):
        pal.setColor(role, c(name))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        pal.setColor(QPalette.Disabled, role, c("strong"))
    app.setPalette(pal)
    app.setStyleSheet(_QSS % _current)


_QSS = """
QWidget { color: %(text)s; }
QMainWindow, QDialog, QMessageBox { background: %(bg)s; }
QToolTip { background: %(raised)s; color: %(text)s; border: 1px solid %(border)s; padding: 4px; }

#header, #footer { background: %(surface)s; }
#header { border-bottom: 1px solid %(border)s; }
#footer { border-top: 1px solid %(border)s; }
#wordmark { font-size: 17px; font-weight: 700; }
#title { font-size: 24px; font-weight: 700; }
#headline { font-size: 18px; font-weight: 700; }
#fileName { font-size: 16px; font-weight: 700; }
#groupTitle { font-weight: 700; }
#muted, #rowLabel { color: %(muted)s; }
#technical { color: %(muted)s; font-size: 11px; }

#card { background: %(surface)s; border: 1px solid %(border)s; border-radius: 12px; }
#drop { background: %(surface)s; border: 2px dashed %(strong)s; border-radius: 18px; }
#drop[active="true"] { background: %(accent_soft)s; border-color: %(accent)s; }

QGroupBox { background: %(surface)s; border: 1px solid %(border)s; border-radius: 12px;
            margin-top: 26px; padding: 12px; }
QGroupBox::title { subcontrol-origin: margin; left: 2px; top: 2px; font-weight: 700; }
#problem { color: %(bad)s; font-weight: 600; }

QPushButton { background: %(surface)s; border: 1px solid %(border)s; border-radius: 8px;
              padding: 7px 14px; min-height: 20px; }
QPushButton:hover { background: %(raised)s; border-color: %(strong)s; }
QPushButton:focus { border: 2px solid %(accent)s; padding: 6px 13px; }
QPushButton:disabled { color: %(strong)s; background: %(raised)s; border-color: %(border)s; }
QPushButton::menu-indicator { width: 0; }
QPushButton[kind="primary"] { background: %(accent)s; color: %(on_accent)s; font-weight: 700;
                              border-color: %(accent)s; padding: 7px 20px; }
QPushButton[kind="primary"]:hover { background: %(accent_hover)s; border-color: %(accent_hover)s; }
QPushButton[kind="primary"]:focus { border: 2px solid %(text)s; padding: 6px 19px; }
QPushButton[kind="primary"]:disabled { background: %(raised)s; color: %(strong)s;
                                       border-color: %(border)s; }
QPushButton[kind="quiet"] { background: transparent; border-color: transparent; }
QPushButton[kind="quiet"]:hover { background: %(raised)s; }
QPushButton[kind="quiet"]:focus { border: 2px solid %(accent)s; }
QPushButton[kind="tab"] { background: transparent; border-color: transparent; color: %(muted)s;
                          font-weight: 600; }
QPushButton[kind="tab"]:hover { background: %(raised)s; }
QPushButton[kind="tab"]:checked { background: %(accent_soft)s; color: %(accent)s; }
QPushButton[kind="tab"]:focus { border: 2px solid %(accent)s; }

QListView { background: %(surface)s; border: 1px solid %(border)s; border-radius: 12px;
            padding: 6px; outline: 0; }
QListView:focus { border-color: %(accent)s; }
QScrollArea { background: transparent; border: 0; }
#scrollBody { background: transparent; }
QLineEdit, QPlainTextEdit { background: %(surface)s; border: 1px solid %(strong)s;
                            border-radius: 8px; padding: 6px 9px; }
QLineEdit:focus, QPlainTextEdit:focus { border: 2px solid %(accent)s; padding: 5px 8px; }
QMenu { background: %(surface)s; border: 1px solid %(border)s; padding: 6px; }
QMenu::item { padding: 7px 26px 7px 26px; border-radius: 6px; }
QMenu::item:selected { background: %(accent_soft)s; color: %(text)s; }
QMenu::item:disabled { color: %(strong)s; }
QMenu::separator { height: 1px; background: %(border)s; margin: 5px 8px; }
QProgressBar { background: %(raised)s; border: 0; border-radius: 3px; max-height: 6px;
               min-height: 6px; }
QProgressBar::chunk { background: %(accent)s; border-radius: 3px; }
QSplitter::handle { background: transparent; }
QScrollBar:vertical { background: transparent; width: 12px; margin: 2px; }
QScrollBar::handle:vertical { background: %(strong)s; border-radius: 4px; min-height: 36px; }
QScrollBar:horizontal { background: transparent; height: 12px; margin: 2px; }
QScrollBar::handle:horizontal { background: %(strong)s; border-radius: 4px; min-width: 36px; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
"""


# --- check boxes and radio buttons ------------------------------------------
# Fusion draws their outline from the window colour, which is invisible when dark.

def _paint_mark(widget, element, draw) -> None:
    option = QStyleOptionButton()
    widget.initStyleOption(option)
    p = QPainter(widget)
    p.setRenderHint(QPainter.Antialiasing)
    box = QRectF(widget.style().subElementRect(element, option, widget))
    side = min(box.width(), box.height(), 16.0)
    box = QRectF(box.center().x() - side / 2, box.center().y() - side / 2, side, side)
    left = int(box.right()) + 8
    on, usable = widget.isChecked(), widget.isEnabled()
    fill = color("accent" if usable else "strong") if on else color("surface")
    p.setPen(QPen(fill if on else color("strong"), 1.5))
    p.setBrush(fill)
    draw(p, box.adjusted(1, 1, -1, -1), on)
    if widget.hasFocus():
        p.setPen(QPen(color("accent"), 1.5))
        p.setBrush(Qt.NoBrush)
        width = widget.fontMetrics().size(Qt.TextShowMnemonic, widget.text()).width()
        p.drawRoundedRect(QRectF(left - 4, 1, width + 8, widget.height() - 2), 5, 5)
    p.setPen(color("text" if usable else "strong"))
    p.drawText(widget.rect().adjusted(left, 0, 0, 0), Qt.AlignVCenter | Qt.TextShowMnemonic,
               widget.text())


class CheckBox(QCheckBox):
    def sizeHint(self):
        return super().sizeHint().grownBy(QMargins(0, 2, 8, 2))

    def paintEvent(self, _):
        def draw(p, box, on):
            p.drawRoundedRect(box, 4, 4)
            if on:
                draw_icon(p, "check", box, color("on_accent"), 3.4)
        _paint_mark(self, QStyle.SE_CheckBoxIndicator, draw)


class RadioButton(QRadioButton):
    def sizeHint(self):
        return super().sizeHint().grownBy(QMargins(0, 2, 8, 2))

    def paintEvent(self, _):
        def draw(p, box, on):
            p.drawEllipse(box)
            if on:
                p.setPen(Qt.NoPen)
                p.setBrush(color("on_accent"))
                p.drawEllipse(box.center(), 3, 3)
        _paint_mark(self, QStyle.SE_RadioButtonIndicator, draw)


# --- icons: 24 x 24 line drawings ------------------------------------------
# L = polyline, P = closed polygon, O = circle (cx, cy, r), R = rounded rect (x, y, w, h, r),
# A = arc (cx, cy, r, start, span), D = filled dot
_ICONS = {
    "location": [("C", ((12, 21), (5, 14.5), (5, 11), (5, 10)), ((12, 21), (19, 14.5), (19, 11), (19, 10))),
                 ("A", 12, 10, 7, 0, 180), ("O", 12, 10, 2.6)],
    "people": [("O", 12, 8, 4), ("A", 12, 21, 8, 0, 180)],
    "device": [("R", 3, 7, 18, 13, 2.5), ("O", 12, 13.5, 3.6), ("L", 8, 7, 9.5, 4, 14.5, 4, 16, 7)],
    "dates": [("R", 4, 5, 16, 15, 2.5), ("L", 4, 10, 20, 10), ("L", 8.5, 3, 8.5, 7), ("L", 15.5, 3, 15.5, 7)],
    "origin": [("L", 8, 7, 3, 12, 8, 17), ("L", 16, 7, 21, 12, 16, 17), ("L", 13.5, 5, 10.5, 19)],
    "hidden": [("P", 12, 3, 21, 8, 12, 13, 3, 8), ("L", 3, 12.5, 12, 17.5, 21, 12.5),
               ("L", 3, 16.5, 12, 21.5, 21, 16.5)],
    "other": [("O", 12, 12, 9), ("L", 12, 11, 12, 16.5), ("D", 12, 7.6)],
    "image": [("R", 3, 4, 18, 16, 2.5), ("O", 8.5, 9.5, 1.8), ("L", 4, 18, 10, 12.5, 13.5, 16, 16.5, 13, 20.5, 17)],
    "video": [("R", 3, 5, 18, 14, 2.5), ("P", 10, 9, 15.5, 12, 10, 15)],
    "audio": [("O", 7, 17.5, 2.6), ("O", 17, 15.5, 2.6), ("L", 9.6, 17.5, 9.6, 6, 19.6, 4, 19.6, 15.5)],
    "document": [("P", 6, 3, 14, 3, 19, 8, 19, 21, 6, 21), ("L", 14, 3, 14, 8, 19, 8),
                 ("L", 9, 13, 16, 13), ("L", 9, 17, 14, 17)],
    "file": [("P", 6, 3, 14, 3, 19, 8, 19, 21, 6, 21), ("L", 14, 3, 14, 8, 19, 8)],
    "check": [("L", 5, 12.5, 10, 17.5, 19.5, 7)],
    "alert": [("P", 12, 4, 21.5, 20, 2.5, 20), ("L", 12, 10, 12, 14.5), ("D", 12, 17.2)],
    "plus": [("L", 12, 5, 12, 19), ("L", 5, 12, 19, 12)],
    "folder": [("P", 3, 6, 9.5, 6, 11.5, 8.5, 21, 8.5, 21, 19, 3, 19)],
    "dot": [("O", 12, 12, 6), ("O", 12, 12, 3)],
    "menu": [("L", 4, 7, 20, 7), ("L", 4, 12, 20, 12), ("L", 4, 17, 20, 17)],
    "chevron": [("L", 7, 10, 12, 15, 17, 10)],
    "options": [("L", 4, 8, 11, 8), ("L", 17, 8, 20, 8), ("O", 14, 8, 2.6),
                ("L", 4, 16, 7, 16), ("L", 13, 16, 20, 16), ("O", 10, 16, 2.6)],
    "keep": [("R", 5, 11, 14, 9, 2), ("A", 12, 11, 4, 0, 180)],
}


def draw_icon(p: QPainter, name: str, rect: QRectF, tint: QColor, width: float = 1.9) -> None:
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.translate(rect.topLeft())
    p.scale(rect.width() / 24, rect.height() / 24)
    p.setPen(QPen(tint, width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(Qt.NoBrush)
    for op, *a in _ICONS[name]:
        if op in "LP":
            pts = [QPointF(a[i], a[i + 1]) for i in range(0, len(a), 2)]
            p.drawPolyline(pts) if op == "L" else p.drawPolygon(pts)
        elif op == "O":
            p.drawEllipse(QPointF(a[0], a[1]), a[2], a[2])
        elif op == "R":
            p.drawRoundedRect(QRectF(*a[:4]), a[4], a[4])
        elif op == "A":
            x, y, r, start, span = a
            p.drawArc(QRectF(x - r, y - r, 2 * r, 2 * r), start * 16, span * 16)
        elif op == "C":
            for curve in a:
                path = QPainterPath(QPointF(*curve[0]))
                path.cubicTo(*(QPointF(*pt) for pt in curve[1:]))
                p.drawPath(path)
        elif op == "D":
            p.setBrush(tint)
            p.drawEllipse(QPointF(a[0], a[1]), 0.6, 0.6)
            p.setBrush(Qt.NoBrush)
    p.restore()


def _pixmap(size: int, paint) -> QPixmap:
    pm = QPixmap(size * 3, size * 3)
    pm.setDevicePixelRatio(3)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    paint(p, QRectF(0, 0, size, size))
    p.end()
    return pm


def pixmap(name: str, size: int = 18, tint: str = "text") -> QPixmap:
    return _pixmap(size, lambda p, r: draw_icon(p, name, r, color(tint)))


def icon(name: str, tint: str = "text") -> QIcon:
    return QIcon(pixmap(name, 20, tint))


def _paint_logo(p: QPainter, r: QRectF) -> None:
    """packaging/metascrub.svg, without the small lines that blur at this size."""
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(r.width() / 384, r.height() / 384)
    p.translate(-64, -64)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#454A6B" if is_dark() else "#2B2D42"))
    p.drawRoundedRect(QRectF(96, 64, 320, 384), 44, 44)
    shield = QPainterPath(QPointF(256, 128))
    shield.lineTo(350, 162)
    shield.lineTo(350, 262)
    shield.cubicTo(350, 322, 312, 366, 256, 390)
    shield.cubicTo(200, 366, 162, 322, 162, 262)
    shield.lineTo(162, 162)
    shield.closeSubpath()
    p.setBrush(QColor("#19B77A"))
    p.drawPath(shield)
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(QColor("#FFFFFF"), 30, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.drawPolyline([QPointF(214, 262), QPointF(245, 293), QPointF(302, 220)])


def logo(size: int) -> QPixmap:
    return _pixmap(size, _paint_logo)
