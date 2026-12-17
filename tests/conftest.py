"""Test configuration: importable src layout, and no access to real settings."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from metascrub.core import settings  # noqa: E402


@pytest.fixture(autouse=True)
def private_settings(tmp_path_factory, monkeypatch):
    """Never read or write the real user's settings."""
    target = tmp_path_factory.mktemp("config") / "metascrub" / "settings.json"
    monkeypatch.setattr(settings, "path", lambda: target)
    return target
