"""Help menu entries for updates, and the dialogs behind them."""
from __future__ import annotations

from PySide6.QtCore import QObject, QTimer, QUrl
from PySide6.QtGui import QActionGroup, QDesktopServices
from PySide6.QtWidgets import QMessageBox, QProgressDialog

from .. import __version__
from ..core import updater
from .workers import Job

_MODES = ((updater.AUTOMATIC, "Automatic (check once a day, ask before installing)"),
          (updater.MANUAL, "Manual (only when I ask)"), (updater.OFF, "Off"))


class UpdateController(QObject):
    """``window`` must provide ``working()``: is there work an update would interrupt?"""

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.job = None
        self.dialog = None
        menu = window.menuBar().addMenu("&Help")
        self.check_action = menu.addAction("Check for updates…", lambda: self.check())
        modes = menu.addMenu("Update checks")
        group = QActionGroup(self)
        self.mode_actions = {}
        for mode, label in _MODES:
            action = modes.addAction(label)
            action.setCheckable(True)
            action.triggered.connect(lambda _=False, m=mode: self.set_mode(m))
            group.addAction(action)
            self.mode_actions[mode] = action
        menu.addSeparator()
        menu.addAction("About Metascrub", self._about)
        self._show_mode()

    def start(self):
        """Run the automatic check, if the user chose that and one is due."""
        if updater.check_due():
            QTimer.singleShot(1500, lambda: self.check(quiet=True))

    def set_mode(self, mode):
        try:
            updater.set_mode(mode)
        except OSError as exc:
            QMessageBox.warning(self.window, "Setting not saved", str(exc))
        self._show_mode()

    def _show_mode(self):
        mode = updater.get_mode()
        self.mode_actions[mode].setChecked(True)
        self.check_action.setEnabled(mode != updater.OFF and self.job is None)

    def _about(self):
        QMessageBox.about(self.window, "About Metascrub",
                          f"<b>Metascrub {__version__}</b><br>Vanguard Arts SRL<br>"
                          "<a href='https://vanguardarts.vip/'>vanguardarts.vip</a>")

    def _run(self, fn, done, failed):
        self.job = Job(fn, self)
        outcome = []
        self.job.succeeded.connect(lambda value: outcome.append((done, value)))
        self.job.failed.connect(lambda text: outcome.append((failed, text)))

        def finished():
            self.job.deleteLater()
            self.job = None
            self._show_mode()
            if self.dialog is not None:
                self.dialog.close()
                self.dialog.deleteLater()
                self.dialog = None
            for handler, value in outcome:
                handler(value)
        self.job.finished.connect(finished)
        self._show_mode()
        self.job.start()

    def check(self, quiet=False):
        if self.job is not None:
            return

        def failed(text):
            if quiet:
                self.window.statusBar().showMessage(f"Update check failed: {text}", 10000)
            else:
                QMessageBox.warning(self.window, "Update check failed", text)

        def done(update):
            if update is not None:
                self._offer(update)
            elif not quiet:
                QMessageBox.information(self.window, "Up to date",
                                        f"Metascrub {__version__} is the newest version.")
        self._run(lambda progress, cancel: updater.check(), done, failed)

    def _offer(self, update):
        box = QMessageBox(self.window)
        box.setWindowTitle("Update available")
        box.setText(f"Metascrub {update.version} is available. You have {__version__}.")
        install = None
        if update.name:
            box.setInformativeText(f"The download is {update.size / 1e6:.1f} MB.")
            install = box.addButton("Update now", QMessageBox.AcceptRole)
        else:
            box.setInformativeText(updater.howto(updater.detect()))
        notes = box.addButton("What's new", QMessageBox.HelpRole)
        box.addButton("Later", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is notes:
            QDesktopServices.openUrl(QUrl(update.page))
        elif install is not None and box.clickedButton() is install:
            self.install(update)

    def install(self, update):
        if self.window.working():
            QMessageBox.information(self.window, "Metascrub is busy",
                                    "Wait for the current work to finish, or stop watching, "
                                    "then update.")
            return
        self.window.centralWidget().setEnabled(False)       # no new work during the update
        self.dialog = QProgressDialog("Downloading the update…", "Cancel", 0, 100, self.window)
        self.dialog.setWindowTitle("Updating Metascrub")
        self.dialog.setAutoClose(False)
        self.dialog.setAutoReset(False)
        self.dialog.setMinimumDuration(0)

        def work(progress, cancel):
            return updater.apply(update, lambda done, total: progress(done, total, None),
                                 cancel.is_set, gui=True)

        def failed(text):
            self.window.centralWidget().setEnabled(True)
            QMessageBox.warning(self.window, "Not updated", text)

        def done(must_quit):
            self.window.centralWidget().setEnabled(True)
            if must_quit:
                self.window.close()
            elif QMessageBox.question(self.window, "Update installed",
                                      f"Metascrub {update.version} is installed. "
                                      "Restart now?") == QMessageBox.Yes:
                try:
                    updater.restart()
                except OSError as exc:
                    QMessageBox.warning(self.window, "Restart failed", str(exc))
                else:
                    self.window.close()
        self._run(work, done, failed)
        self.job.progressed.connect(self._progress)
        self.dialog.canceled.connect(self.job.cancel)
        self.dialog.show()

    def _progress(self, done, total, _):
        if self.dialog is not None:
            self.dialog.setValue(int(done * 100 / total))
            if done >= total:
                self.dialog.setLabelText("Installing…")
                self.dialog.setCancelButton(None)

    def shutdown(self):
        if self.job is not None:
            self.job.cancel()
            self.job.wait()
