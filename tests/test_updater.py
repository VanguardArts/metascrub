import hashlib
import io
import json
import os
import sys
import tarfile
import time
import zipfile

import pytest

from metascrub import __version__, cli
from metascrub.core import settings, updater
from metascrub.core.updater import Install, Update, UpdateError

NAMES = ["metascrub-setup-windows.exe", "metascrub-cli-windows.zip", "metascrub-gui-macos.dmg",
         "metascrub-cli-macos.tar.gz", "metascrub-cli-linux.tar.gz", "metascrub_99.0.0_all.deb",
         "metascrub-99.0.0-1.noarch.rpm"]
PAYLOAD = b"new version" * 1000
posix = pytest.mark.skipif(sys.platform == "win32", reason="uses shell scripts as programs")


def release(tag="v99.0.0", payload=PAYLOAD, **changes):
    return {"tag_name": tag, "assets": [
        {"name": n, "size": len(payload), "digest": "sha256:" + hashlib.sha256(payload).hexdigest(),
         "browser_download_url": updater.DOWNLOAD_PREFIX + f"{tag}/{n}", **changes} for n in NAMES]}


@pytest.fixture
def github(monkeypatch):
    state = {"api": release(), "file": PAYLOAD, "calls": []}

    def fake_open(url):
        state["calls"].append(url)
        body = state["api"] if url == updater.API_URL else state["file"]
        return io.BytesIO(body if isinstance(body, bytes) else json.dumps(body).encode())
    monkeypatch.setattr(updater, "_open", fake_open)
    return state


def linux(tmp_path):
    target = tmp_path / "metascrub-cli"
    target.write_text("#!/bin/sh\necho metascrub 0.0.1\n")
    target.chmod(0o755)
    return Install("linux-cli", target)


def archive(version, member="metascrub-cli"):
    data = f"#!/bin/sh\necho metascrub {version}\n".encode()
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as tf:
        info = tarfile.TarInfo(member)
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))
    return out.getvalue()


@pytest.mark.parametrize("kind, name", [
    ("windows-setup", NAMES[0]), ("windows-cli", NAMES[1]), ("macos-app", NAMES[2]),
    ("macos-cli", NAMES[3]), ("linux-cli", NAMES[4]), ("deb", NAMES[5]), ("rpm", NAMES[6]),
    ("source", "")])
def test_check_picks_the_right_file(github, tmp_path, kind, name):
    found = updater.check(Install(kind, tmp_path))
    assert (found.version, found.name) == ("99.0.0", name)


@pytest.mark.parametrize("tag", ["v" + __version__, "v0.0.1"])
def test_same_or_older_release_is_not_an_update(github, tag):
    github["api"] = release(tag)
    assert updater.check() is None


def test_versions_compare_as_numbers():
    assert updater._version("v0.10.0") > updater._version("0.9.9")


@pytest.mark.parametrize("api", [
    b"not json", [], {}, {"tag_name": "nightly", "assets": []}, {"tag_name": "v99.0.0", "assets": []},
    release(digest=None), release(digest="md5:00"),
    release(browser_download_url="https://example.com/metascrub-cli-linux.tar.gz")])
def test_bad_or_unverifiable_answers_are_refused(github, tmp_path, api):
    github["api"] = api
    with pytest.raises(UpdateError):
        updater.check(linux(tmp_path))


@pytest.mark.parametrize("body", [PAYLOAD[:-1], PAYLOAD + b"x", b"X" + PAYLOAD[1:], b""])
def test_altered_download_is_refused(github, tmp_path, body):
    update = updater.check(linux(tmp_path))
    github["file"] = body
    folder = tmp_path / "dl"
    folder.mkdir()
    with pytest.raises(UpdateError):
        updater.download(update, folder)
    assert not list(folder.iterdir())


def test_cancel_download(github, tmp_path):
    update = updater.check(linux(tmp_path))
    with pytest.raises(UpdateError, match="cancelled"):
        updater.download(update, tmp_path, cancelled=lambda: True)


def test_insecure_redirect_is_refused():
    with pytest.raises(UpdateError):
        updater._HttpsOnly().redirect_request(None, None, 302, "", {}, "http://example.com/x")


@posix
def test_binary_is_replaced(github, tmp_path, capsys, monkeypatch):
    github["file"] = archive("99.0.0")
    github["api"] = release(payload=github["file"])
    target = linux(tmp_path)
    monkeypatch.setattr(updater, "detect", lambda: target)
    assert cli.main(["update", "--yes"]) == 0
    assert "99.0.0" in target.path.read_text() and os.access(target.path, os.X_OK)
    assert "Updated to metascrub 99.0.0" in capsys.readouterr().out
    assert os.listdir(tmp_path) == ["metascrub-cli"]


@posix
@pytest.mark.parametrize("data", [archive("98.0.0"), archive("99.0.0", "other"), b"junk"])
def test_failed_install_keeps_current_version(github, tmp_path, data):
    github["file"], github["api"] = data, release(payload=data)
    target = linux(tmp_path)
    before = target.path.read_bytes()
    with pytest.raises(UpdateError):
        updater.apply(updater.check(target), target=target)
    assert target.path.read_bytes() == before and os.listdir(tmp_path) == ["metascrub-cli"]


@posix
@pytest.mark.parametrize("gui, code, expected", [
    (True, 126, "permission was not given"), (False, 100, "apt-get reported error 100")])
def test_package_install(monkeypatch, tmp_path, gui, code, expected):
    seen = []
    monkeypatch.setattr(os, "geteuid", lambda: 1000)
    monkeypatch.setattr(updater.shutil, "which", lambda name: "/usr/bin/" + name)

    def run(command, **kw):
        seen.append(command)
        return updater.subprocess.CompletedProcess(command, code)
    monkeypatch.setattr(updater, "_run", run)
    deb = tmp_path / "m.deb"
    with pytest.raises(UpdateError, match=expected):
        updater.install(Update("99.0.0", ""), deb, Install("deb", tmp_path), gui)
    assert seen == [["pkexec" if gui else "sudo", "apt-get", "install", "-y", str(deb)]]


def test_default_is_manual_and_off_means_off(github, capsys):
    assert updater.get_mode() == "manual" and not updater.check_due()
    assert cli.main(["update", "--mode", "off"]) == 0
    assert cli.main(["update", "--check"]) == 2
    assert github["calls"] == []
    assert "turned off" in capsys.readouterr().err


def test_automatic_checks_once_a_day(github, tmp_path):
    updater.set_mode("automatic")
    assert updater.check_due()
    updater.check(linux(tmp_path))
    assert not updater.check_due()
    assert updater.check_due(time.time() + updater.CHECK_EVERY + 1)
    assert updater.get_mode() == "automatic"


@pytest.mark.parametrize("text", ["junk", "[]", '{"updates": 5, "last_update_check": "x"}'])
def test_damaged_settings_fall_back_to_manual(private_settings, text):
    private_settings.parent.mkdir(parents=True)
    private_settings.write_text(text)
    assert updater.get_mode() == "manual"
    settings.save(updates="automatic")
    assert updater.check_due()


def test_cli_check_and_source_install(github, capsys, monkeypatch, tmp_path):
    monkeypatch.setattr(updater, "detect", lambda: Install("source", tmp_path))
    assert cli.main(["update", "--check"]) == 1
    assert cli.main(["update", "--yes"]) == 0
    assert "install it the way you installed this one" in capsys.readouterr().out
    assert github["calls"] == [updater.API_URL] * 2


def test_other_commands_never_use_the_network(github, tmp_path):
    updater.set_mode("automatic")
    (tmp_path / "a.html").write_text("<p>hi</p>")
    for command in ("scan", "clean", "verify"):
        cli.main([command, str(tmp_path)])
    assert github["calls"] == []


def test_windows_zip_member(tmp_path, monkeypatch):
    """The .zip path: run the program check through a stub so it works anywhere."""
    pack = tmp_path / "metascrub-cli-windows.zip"
    with zipfile.ZipFile(pack, "w") as zf:
        zf.writestr("metascrub-cli.exe", "new")
    target = tmp_path / "metascrub-cli.exe"
    target.write_text("old")
    monkeypatch.setattr(updater, "_run", lambda command, **kw: updater.subprocess.CompletedProcess(
        command, 0, b"metascrub 99.0.0\r\n"))
    updater._replace_binary(pack, target, "99.0.0")
    assert target.read_text() == "new"
