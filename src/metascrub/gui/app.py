"""Main window: header, menu and settings around the Clean and Watch pages."""
from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QAction, QIcon, QKeySequence
from PySide6.QtWidgets import (QApplication, QButtonGroup, QDialog, QDialogButtonBox, QFrame,
                               QGroupBox, QHBoxLayout, QLabel, QMainWindow, QMenu, QMessageBox,
                               QStackedWidget, QVBoxLayout, QWidget)

from ..core import settings, updater
from . import theme
from .clean import CleanPage, button
from .details import label
from .update import UpdateController
from .watch import WatchPage


class SettingsDialog(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.setWindowTitle("Settings")
        self.setMinimumWidth(460)
        lay = QVBoxLayout(self)
        lay.setSpacing(12)
        self.themes = self._group(lay, "Appearance", (
            ("system", "Same as the system", ""), ("light", "Light", ""), ("dark", "Dark", "")),
            theme.chosen(), window.set_theme)
        self.updates = self._group(lay, "Updates", (
            (updater.AUTOMATIC, "Automatic", "Checks once a day and asks before installing."),
            (updater.MANUAL, "Manual", "Checks only when you choose Check for updates."),
            (updater.OFF, "Off", "Never checks.")), updater.get_mode(), window.updates.set_mode)
        lay.addWidget(label("An update check asks GitHub for the newest version. "
                            "Nothing about you or your files is sent.", "muted"))
        box = QDialogButtonBox(QDialogButtonBox.Close)
        box.rejected.connect(self.reject)
        lay.addWidget(box)

    def _group(self, lay, title, rows, current, slot):
        """Radio buttons that take effect at once."""
        box = QGroupBox(title)
        col = QVBoxLayout(box)
        radios = {}
        for value, text, note in rows:
            radio = radios[value] = theme.RadioButton(text)
            radio.setChecked(value == current)
            radio.setAccessibleDescription(note)
            radio.toggled.connect(lambda on, v=value: on and slot(v))
            col.addWidget(radio)
            if note:
                line = label(note, "muted")
                line.setContentsMargins(24, 0, 0, 4)
                col.addWidget(line)
        lay.addWidget(box)
        return radios


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Metascrub")
        self._restore_size()
        self.clean_page, self.watch_page = CleanPage(), WatchPage()
        self.pages = QStackedWidget()
        self.menu = QMenu(self)
        central = QWidget()
        lay = QVBoxLayout(central)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self._header())
        lay.addWidget(self.pages, 1)
        self.setCentralWidget(central)
        self._actions()
        self.updates = UpdateController(self)
        self.retheme()
        QApplication.styleHints().colorSchemeChanged.connect(self._scheme_changed)

    def _restore_size(self):
        size = settings.load().get("window")
        try:
            width, height, maximized = (int(n) for n in size)
        except (TypeError, ValueError):
            width, height, maximized = 1100, 740, 0
        self.setMinimumSize(760, 520)
        self.resize(min(width, 6000), min(height, 4000))
        if maximized:
            self.setWindowState(Qt.WindowMaximized)

    def _save_size(self):
        size = self.normalGeometry().size() if self.isMaximized() else self.size()
        try:
            settings.save(window=[size.width(), size.height(), int(self.isMaximized())])
        except OSError:
            pass

    def _header(self):
        self.logo = QLabel()
        bar = QFrame()
        bar.setObjectName("header")
        row = QHBoxLayout(bar)
        row.setContentsMargins(20, 10, 12, 10)
        row.setSpacing(6)
        row.addWidget(self.logo)
        row.addSpacing(4)
        row.addWidget(label("Metascrub", "wordmark", wrap=False))
        row.addSpacing(22)
        self.nav = QButtonGroup(self)
        for i, (text, page) in enumerate((("Clean files", self.clean_page),
                                          ("Watch a folder", self.watch_page))):
            tab = button(text, lambda i=i: self.pages.setCurrentIndex(i), "tab")
            tab.setCheckable(True)
            tab.setChecked(i == 0)
            self.nav.addButton(tab, i)
            self.pages.addWidget(page)
            row.addWidget(tab)
        row.addStretch(1)
        self.notice = label(name="muted", wrap=False)
        row.addWidget(self.notice)
        self.menu_btn = button("", lambda: None, "quiet")
        self.menu_btn.setMenu(self.menu)
        self.menu_btn.setIconSize(QSize(20, 20))
        self.menu_btn.setAccessibleName("Menu")
        self.menu_btn.setToolTip("Menu")
        row.addWidget(self.menu_btn)
        return bar

    def _actions(self):
        page = self.clean_page

        def add(text, keys, slot, parent=self):
            action = QAction(text, self)
            action.setShortcuts([QKeySequence(k) for k in keys])
            action.triggered.connect(lambda: slot())
            parent.addAction(action)
            return action
        self.menu.addAction(add("Add files…", ["Ctrl+O"], page.pick_files))
        self.menu.addAction(add("Add folder…", ["Ctrl+Shift+O"], page.pick_folder))
        self.menu.addAction(add("Clean", ["Ctrl+Return"], page.clean))
        self.menu.addSeparator()
        self.menu.addAction(add("Settings…", ["Ctrl+,"], lambda: SettingsDialog(self).exec()))
        self.quit_action = add("Quit", ["Ctrl+Q"], self.close)
        remove = add("Remove from list", ["Delete"], page.remove_selected, page.view)
        remove.setShortcutContext(Qt.WidgetShortcut)

    def retheme(self):
        self.logo.setPixmap(theme.logo(26))
        self.menu_btn.setIcon(theme.icon("menu"))
        self.clean_page.retheme()
        self.watch_page.retheme()

    def set_theme(self, name):
        try:
            settings.save(theme=name)
        except OSError as exc:
            QMessageBox.warning(self, "Setting not saved", str(exc))
        self._scheme_changed()

    def _scheme_changed(self, _=None):
        theme.apply_chosen(QApplication.instance())
        self.retheme()

    def notify(self, text: str) -> None:
        self.notice.setText(text)
        QTimer.singleShot(10000, self.notice, self.notice.clear)

    def working(self) -> bool:
        return (self.watch_page.timer.isActive() or self.clean_page.busy()
                or self.watch_page.busy())

    def closeEvent(self, event):
        self._save_size()
        self.watch_page.timer.stop()
        self.updates.shutdown()
        self.clean_page.shutdown()
        self.watch_page.shutdown()
        super().closeEvent(event)


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("Metascrub")
    app.setDesktopFileName("metascrub")
    app.setStyle("Fusion")
    theme.apply_chosen(app)
    app.setWindowIcon(QIcon(theme.logo(128)))
    win = MainWindow()
    win.show()
    win.clean_page.setFocus()
    win.clean_page.add(p for p in sys.argv[1:] if Path(p).exists())
    win.updates.start()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
