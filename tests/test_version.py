"""The version is repeated in every packaging file; keep them all in step."""
import re
from pathlib import Path

import pytest

from metascrub import __version__

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize("name, pattern", [
    ("pyproject.toml", r'^version = "(.+)"'),
    ("Makefile", r"^VERSION := (.+)"),
    ("default.nix", r'^\s*version = "(.+)"'),
    ("arch/PKGBUILD", r"^pkgver=(.+)"),
    ("scripts/build-deb.sh", r'^VERSION="(.+)"'),
    ("scripts/build-rpm.sh", r'^VERSION="(.+)"'),
    ("packaging/debian/control", r"^Version: (.+)"),
    ("packaging/rpm/metascrub.spec", r"^Version:\s+(.+)"),
    ("packaging/flatpak/com.vanguardarts.Metascrub.yml", r"^\s*tag: v(.+)"),
    ("packaging/flatpak/com.vanguardarts.Metascrub.metainfo.xml",
     r'<release version="([^"]+)"'),
    ("CHANGELOG.md", r"^## (\d\S*)"),
])
def test_version_matches(name, pattern):
    text = (ROOT / name).read_text(encoding="utf-8")
    assert re.search(pattern, text, re.M).group(1) == __version__
