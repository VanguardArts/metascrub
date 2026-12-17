import pytest

from metascrub.core import settings


@pytest.fixture(autouse=True)
def private_settings(tmp_path_factory, monkeypatch):
    """Never read or write the real user's settings."""
    target = tmp_path_factory.mktemp("config") / "metascrub" / "settings.json"
    monkeypatch.setattr(settings, "path", lambda: target)
    return target
