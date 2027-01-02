import os
import time

import pytest
from helpers import jpeg_bytes, leaks

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
from PySide6.QtGui import QColor  # noqa: E402
from PySide6.QtWidgets import (QAbstractButton, QApplication, QFileDialog, QLabel,  # noqa: E402
                               QLineEdit, QMessageBox, QWidget)

from metascrub.core import settings, updater  # noqa: E402
from metascrub.engines.audio import AudioOptions, Credits  # noqa: E402
from metascrub.gui import clean, theme  # noqa: E402
from metascrub.gui.app import MainWindow, SettingsDialog  # noqa: E402


def wait(tab):
    end = time.time() + 20
    while tab.busy():
        QApplication.processEvents()
        assert time.time() < end


@pytest.fixture
def win():
    app = QApplication.instance() or QApplication([])
    w = MainWindow()
    yield w
    w.close()
    app.processEvents()


@pytest.fixture
def photos(tmp_path):
    for n in "ab":
        (tmp_path / f"{n}.jpg").write_bytes(jpeg_bytes())
    return tmp_path


def add(win, *paths):
    win.clean_page.add(paths)
    wait(win.clean_page)
    return win.clean_page


def test_adding_files_checks_them(win, photos):
    page = add(win, photos / "a.jpg", photos / "b.jpg", photos / "a.jpg")
    assert len(page.model.entries) == 2
    assert "2 of 2 files contain hidden information" in page.headline.text()
    assert "2 show a location" in page.subline.text()
    add(win, photos)                                    # same files again
    assert len(page.model.entries) == 2


def test_unsupported_and_missing_files_are_listed(win, photos):
    (photos / "movie.mkv").write_bytes(b"x")
    page = add(win, photos, photos / "gone.jpg")
    assert {e.path.name: e.badge()[0] for e in page.model.entries if e.path.name[0] in "mg"} == {
        "movie.mkv": "Not checked", "gone.jpg": "Problem"}
    assert "1 not checked" in page.subline.text() and "1 had a problem" in page.subline.text()


def test_files_dropped_while_busy_are_not_lost(win, photos):
    win.clean_page.add([photos / "a.jpg"])
    win.clean_page.add([photos / "b.jpg"])
    wait(win.clean_page)
    assert len(win.clean_page.entries) == 2


def test_details_use_plain_words(win, photos):
    page = add(win, photos / "a.jpg")

    def words():
        return " ".join(w.text() for w in page.details.findChildren(QLabel) if not w.isHidden())
    assert "GPS position" in words() and "EXIF:GPS" not in words()
    page.details.technical.setChecked(True)
    assert "EXIF:GPS" in words()


def test_clean_keeps_a_backup_by_default(win, photos):
    page = add(win, photos)
    assert page.clean_btn.text() == "Clean 2 files" and leaks(photos / "a.jpg")
    page.clean()
    wait(page)
    assert not leaks(photos / "a.jpg") and (photos / "a.jpg.bak").exists()
    assert page.headline.text() == "2 files cleaned" and not page.clean_btn.isEnabled()
    assert ".bak" in page.subline.text()


def test_replace_without_backup_asks_first(win, photos, monkeypatch):
    page = add(win, photos)
    page.set_mode(clean.REPLACE)
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.No)
    page.clean()
    assert not page.busy() and leaks(photos / "a.jpg")


def test_save_to_folder_and_retry_after_a_failure(win, photos, tmp_path_factory, monkeypatch):
    out = tmp_path_factory.mktemp("out")
    (out / "a.jpg").write_bytes(b"already here")
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a: str(out))
    page = add(win, photos / "a.jpg")
    page.set_mode(clean.FOLDER)
    page.clean()
    wait(page)
    assert "1 had a problem" in page.subline.text() and page.clean_btn.isEnabled()
    (out / "a.jpg").unlink()
    page.clean()
    wait(page)
    assert leaks(photos / "a.jpg") and not leaks(out / "a.jpg")
    other = MainWindow()                                # the choice is remembered
    assert (other.clean_page.mode, other.clean_page.folder) == (clean.FOLDER, str(out))
    other.close()


def test_remove_and_start_over(win, photos):
    page = add(win, photos)
    page.remove_selected()
    assert len(page.entries) == 1 and page.stack.currentIndex() == 1
    page.clear()
    assert not page.entries and page.stack.currentIndex() == 0
    assert leaks(photos / "a.jpg")


def test_strongest_image_level_is_available(win, photos):
    page = add(win, photos)
    page.set_options(3, page.audio)
    page.clean()
    wait(page)
    assert all(e.report.sanitized and not e.report.error for e in page.entries.values())
    assert not leaks(photos / "a.jpg")


def test_options_dialog_round_trip(win):
    audio = AudioOptions(credits=Credits(artist="Ann"), remove_cover_art=False)
    dialog = clean.OptionsDialog(win, 2, audio, True)
    assert dialog.level() == 2 and dialog.audio() == audio


def test_settings_apply_at_once(win):
    dialog = SettingsDialog(win)
    dialog.themes["dark"].click()
    assert theme.is_dark() and settings.load()["theme"] == "dark"
    dialog.themes["light"].click()
    assert not theme.is_dark()
    dialog.updates["off"].click()
    assert updater.get_mode() == "off" and not win.updates.check_action.isEnabled()


@pytest.mark.parametrize("saved", [None, [900, 600, 0], ["x"], {"a": 1}, [-5, 10**9, 0]])
def test_window_size_is_remembered_and_bad_values_ignored(saved):
    QApplication.instance() or QApplication([])
    settings.save(window=saved)
    w = MainWindow()
    if saved == [900, 600, 0]:
        assert (w.width(), w.height()) == (900, 600)
    w.close()
    assert len(settings.load()["window"]) == 3


def _contrast(a, b):
    def lum(c):
        parts = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
                 for v in (c.redF(), c.greenF(), c.blueF())]
        return 0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2]
    hi, lo = sorted((lum(QColor(a)), lum(QColor(b))), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


@pytest.mark.parametrize("c", [theme.LIGHT, theme.DARK], ids=["light", "dark"])
def test_text_contrast(c):
    """WCAG AA: 4.5 for text, 3 for outlines of controls."""
    pairs = [(t, b) for t in ("text", "muted") for b in ("bg", "surface", "raised")]
    pairs += [("text", "accent_soft"), ("muted", "accent_soft"), ("accent", "accent_soft"),
              ("on_accent", "accent"), ("on_accent", "accent_hover"), ("muted", "off_soft")]
    pairs += [(t, b) for t in ("ok", "warn", "bad") for b in (t + "_soft", "bg")]
    bad = {p: round(_contrast(c[p[0]], c[p[1]]), 2) for p in pairs if _contrast(c[p[0]], c[p[1]]) < 4.5}
    assert not bad
    assert _contrast(c["strong"], c["surface"]) >= 3 and _contrast(c["strong"], c["bg"]) >= 3


def test_every_control_has_a_name(win, photos):
    """Screen readers need a name for each thing that can take focus."""
    add(win, photos)
    for w in win.findChildren(QWidget):
        if isinstance(w, (QAbstractButton, QLineEdit)):
            assert w.accessibleName() or getattr(w, "text", str)() or w.toolTip(), w


def test_watch_cleans_new_files(win, photos):
    page = win.watch_page
    page.path_edit.setText(str(photos))
    page.auto_clean.setChecked(True)
    page.start_watching()
    (photos / "new.jpg").write_bytes(jpeg_bytes())
    for _ in range(3):
        page._poll()
        wait(page)
    assert not leaks(photos / "new.jpg") and leaks(photos / "a.jpg")
    assert [e.path.name for e in page.browser.model.entries] == ["new.jpg"]
    assert "1 file checked, 1 cleaned" in page.status.text()
    page.stop_watching()
    assert "Not watching" in page.status.text()


def test_watch_missing_folder(win, tmp_path):
    win.watch_page.path_edit.setText(str(tmp_path / "gone"))
    win.watch_page.start_watching()
    assert not win.watch_page.timer.isActive() and "not exist" in win.watch_page.status.text()


def test_closing_while_busy_is_safe(photos):
    QApplication.instance() or QApplication([])
    w = MainWindow()
    w.clean_page.add([photos])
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
    assert updater.get_mode() == "manual"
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
    win.watch_page.path_edit.setText(str(photos))
    win.watch_page.start_watching()
    win.updates.install(updater.Update("99.0.0", "", "x", "", "", 1))
    assert win.updates.job is None and "stop watching" in said[0][1]
    win.watch_page.stop_watching()
