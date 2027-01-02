#!/usr/bin/env python3
"""Recreate the README screenshots from the real window and generated sample files.

Usage: python3 scripts/make_screenshots.py      (needs the gui extra and ffmpeg)

Everything happens in a temporary home folder, so no personal file, path or
setting can end up in a picture.
"""
from __future__ import annotations

import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "screenshots"
HOME = Path(tempfile.mkdtemp())
os.environ.update(HOME=str(HOME), XDG_CONFIG_HOME=str(HOME / ".config"),
                  QT_QPA_PLATFORM="offscreen", QT_SCALE_FACTOR="1.5")
sys.path.insert(0, str(ROOT / "src"))

from PIL import Image, ImageDraw  # noqa: E402
from pypdf import PdfWriter  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from metascrub.gui import theme  # noqa: E402
from metascrub.gui.app import MainWindow  # noqa: E402


def picture(path: Path, top, bottom, seed: int, **save) -> None:
    im = Image.new("RGB", (1200, 900))
    d = ImageDraw.Draw(im)
    for y in range(900):
        t = y / 900
        d.line((0, y, 1200, y), fill=tuple(int(a * (1 - t) + b * t) for a, b in zip(top, bottom)))
    d.ellipse((820 - seed * 90, 150, 1000 - seed * 90, 330), fill=(255, 244, 214))
    for j, shade in enumerate(((70, 90, 120), (45, 62, 90), (25, 38, 60))):
        ridge = [(x, 560 + j * 90 + int(70 * math.sin(x / (130 + 40 * j) + seed + j)))
                 for x in range(0, 1210, 10)]
        d.polygon([(0, 900), *ridge, (1200, 900)], fill=shade)
    im.save(path, **save)


def exif(gps=True, author=True) -> Image.Exif:
    x = Image.Exif()
    x[271], x[272], x[305], x[306] = ("Canon", "Canon EOS R5", "Adobe Lightroom 9.1",
                                      "2026:08:14 18:22:05")
    if author:
        x[315], x[0x8298] = "Sam Example", "2026 Sam Example"
    x.get_ifd(0x8769).update({0x9003: "2026:08:14 18:22:05", 0xA431: "052021001234",
                              0xA434: "RF24-105mm F4 L IS USM"})
    if gps:                                     # the Eiffel Tower
        x.get_ifd(0x8825).update({1: "N", 2: (48.0, 51.0, 29.6), 3: "E", 4: (2.0, 17.0, 40.2)})
    return x


def samples(folder: Path) -> None:
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    picture(folder / "Sunset over the bay.jpg", (250, 150, 90), (250, 215, 170), 1, exif=exif())
    picture(folder / "IMG_4821.jpg", (90, 150, 220), (210, 230, 245), 3, exif=exif(author=False))
    picture(folder / "Mountains.webp", (130, 100, 190), (250, 190, 180), 0, exif=exif(gps=False))
    picture(folder / "Poster.png", (40, 120, 120), (190, 230, 210), 5)
    pdf = PdfWriter()
    pdf.add_blank_page(595, 842)
    pdf.add_metadata({"/Author": "Sam Example", "/Producer": "Microsoft Word",
                      "/CreationDate": "D:20260812091500"})
    pdf.write(str(folder / "Travel itinerary and booking confirmation.pdf"))
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=d=2",
                    "-metadata", "title=Evening song", "-metadata", "artist=Sam Example",
                    "-metadata", "comment=Recorded at home", str(folder / "Evening song.mp3")],
                   check=True)


def main() -> None:
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    OUT.mkdir(parents=True, exist_ok=True)
    win = MainWindow()
    win.show()
    clean, watch = win.clean_page, win.watch_page
    clean.setFocus()

    def shot(name: str, dark: bool) -> None:
        theme.apply(app, dark)
        win.retheme()
        end = time.time() + 0.6                 # let the thumbnails arrive
        while time.time() < end or clean.busy() or watch.busy():
            app.processEvents()
        win.grab().save(str(OUT / f"{name}.png"), None, 0)
        print("wrote", OUT / f"{name}.png")

    def wait(page) -> None:
        while page.busy():
            app.processEvents()

    samples(HOME / "Pictures" / "Holiday")
    clean.add([HOME / "Pictures" / "Holiday"])
    wait(clean)
    shot("results-light", False)
    shot("results-dark", True)
    clean.clean()
    wait(clean)
    shot("cleaned", False)

    outbox = HOME / "Pictures" / "Outbox"
    outbox.mkdir()
    win.nav.button(1).click()
    watch.path_edit.setText("~/Pictures/Outbox")
    watch.auto_clean.setChecked(True)
    watch.start_watching()
    watch.timer.setInterval(10**6)              # polled by hand below
    picture(outbox / "Poster.png", (40, 120, 120), (190, 230, 210), 5)
    picture(outbox / "Garden.jpg", (120, 180, 120), (230, 240, 200), 2, exif=exif())
    for _ in range(3):
        watch._poll()
        wait(watch)
    view = watch.browser.view
    names = [e.path.name for e in watch.browser.model.entries]
    view.setCurrentIndex(watch.browser.model.index(names.index("Garden.jpg")))
    watch.toggle_btn.clearFocus()
    shot("watch", True)
    win.close()


if __name__ == "__main__":
    try:
        main()
    finally:
        shutil.rmtree(HOME, ignore_errors=True)
