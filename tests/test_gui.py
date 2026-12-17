import os
import time

import pytest
from helpers import jpeg_bytes, leaks

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from metascrub.core import updater  # noqa: E402
from metascrub.gui.app import MainWindow  # noqa: E402
from metascrub.licensing import License  # noqa: E402


def wait(tab):
    end = time.time() + 20
    while tab.busy():
        QApplication.processEvents()
        assert time.time() < end


@pytest.fixture
def win():
    app = QApplication.instance() or QApplication([])
    w = MainWindow(License(tier="pro"))
    yield w
    w.close()
    app.processEvents()


@pytest.fixture
def photos(tmp_path):
    for n in "ab":
        (tmp_path / f"{n}.jpg").write_bytes(jpeg_bytes())
    return tmp_path


def test_inspect_multiple_paths(win, photos):
    win.inspect_tab.paths.add([photos / "a.jpg", photos / "b.jpg", photos / "a.jpg"])
    win.inspect_tab.scan()
    wait(win.inspect_tab)
    assert win.inspect_tab.tree.topLevelItemCount() == 2
    assert "Location data found in 2" in win.inspect_tab.status.text()


def test_clean_preview_then_write(win, photos):
    tab = win.clean_tab
    tab.paths.add([photos])
    tab.clean()
    wait(tab)
    assert leaks(photos / "a.jpg")
    tab.dry_btn.setChecked(False)
    tab.clean()
    wait(tab)
    assert not leaks(photos / "a.jpg") and (photos / "a.jpg.bak").exists()


def test_replace_without_backup_asks_first(win, photos, monkeypatch):
    tab = win.clean_tab
    tab.paths.add([photos])
    tab.dry_btn.setChecked(False)
    tab.mode.setCurrentIndex(tab.REPLACE)
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.No)
    tab.clean()
    assert not tab.busy() and leaks(photos / "a.jpg")


def test_compare(win, photos):
    win.compare_tab.path_edit.setText(str(photos / "a.jpg"))
    win.compare_tab.compare()
    wait(win.compare_tab)
    assert win.compare_tab.before.topLevelItemCount() > win.compare_tab.after.topLevelItemCount()
    assert leaks(photos / "a.jpg")


def test_watch_cleans_new_files(win, photos):
    tab = win.watch_tab
    tab.path_edit.setText(str(photos))
    tab.auto_clean.setChecked(True)
    tab.start_watching()
    (photos / "new.jpg").write_bytes(jpeg_bytes())
    for _ in range(3):
        tab._poll()
        wait(tab)
    assert not leaks(photos / "new.jpg") and leaks(photos / "a.jpg")
    assert "new.jpg" in tab.log.toPlainText()
    tab.stop_watching()


def test_closing_while_busy_is_safe(photos):
    QApplication.instance() or QApplication([])
    w = MainWindow()
    w.inspect_tab.paths.add([photos])
    w.inspect_tab.scan()
    w.close()


def wait_update(win):
    end = time.time() + 20
    while win.updates.job is not None:
        QApplication.processEvents()
        assert time.time() < end


@pytest.fixture
def said(monkeypatch):
    shown = []
    for name in ("information", "warning", "question"):
        monkeypatch.setattr(QMessageBox, name,
                            lambda *a, n=name: shown.append((n, a[2])) or QMessageBox.No)
    return shown


def test_no_update_check_unless_chosen(win, monkeypatch):
    calls = []
    monkeypatch.setattr(updater, "check", lambda *a: calls.append(1))
    win.updates.start()
    assert win.updates.mode_actions["manual"].isChecked()
    win.updates.set_mode("off")
    assert not win.updates.check_action.isEnabled()
    win.updates.start()
    assert not calls and updater.get_mode() == "off"


def test_update_check_results(win, monkeypatch, said):
    monkeypatch.setattr(updater, "check", lambda *a: None)
    win.updates.check()
    wait_update(win)
    win.updates.check(quiet=True)
    wait_update(win)
    assert len(said) == 1 and "newest version" in said[0][1]

    def fail(*a):
        raise updater.UpdateError("no network")
    monkeypatch.setattr(updater, "check", fail)
    win.updates.check(quiet=True)
    wait_update(win)
    assert len(said) == 1
    win.updates.check()
    wait_update(win)
    assert said[1] == ("warning", "no network")


def test_update_install(win, monkeypatch, said):
    update = updater.Update("99.0.0", "", "x", "", "", 100)

    def apply(u, progress, cancelled, gui):
        for n in (50, 100):
            progress(n, 100)
        return False
    monkeypatch.setattr(updater, "apply", apply)
    win.updates.install(update)
    assert not win.centralWidget().isEnabled()
    wait_update(win)
    assert win.centralWidget().isEnabled() and win.updates.dialog is None
    assert said[0][0] == "question" and "99.0.0 is installed" in said[0][1]


def test_update_waits_for_running_work(win, photos, said, monkeypatch):
    monkeypatch.setattr(updater, "apply", lambda *a, **k: pytest.fail("must not start"))
    win.watch_tab.path_edit.setText(str(photos))
    win.watch_tab.start_watching()
    win.updates.install(updater.Update("99.0.0", "", "x", "", "", 1))
    assert win.updates.job is None and "stop watching" in said[0][1]
    win.watch_tab.stop_watching()
