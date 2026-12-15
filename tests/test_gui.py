import os
import time

import pytest
from helpers import jpeg_bytes, leaks

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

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
