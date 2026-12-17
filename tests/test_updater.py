import base64
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import time
import zipfile
from pathlib import Path

import pytest

from metascrub import __version__, cli
from metascrub.core import ed25519, settings, updater
from metascrub.core.updater import Install, Update, UpdateError

NAMES = ["metascrub-setup-windows.exe", "metascrub-cli-windows.zip", "metascrub-gui-macos.dmg",
         "metascrub-cli-macos.tar.gz", "metascrub-cli-linux.tar.gz", "metascrub_99.0.0_all.deb",
         "metascrub-99.0.0-1.noarch.rpm"]
PAYLOAD = b"new version" * 1000
posix = pytest.mark.skipif(sys.platform == "win32", reason="uses shell scripts as programs")


SEED = b"k" * 32


def sign(message, seed=SEED):
    """Textbook Ed25519 signing (RFC 8032), for tests only. Returns (public, signature)."""
    def encode(point):
        z = pow(point[2], ed25519._P - 2, ed25519._P)
        x, y = point[0] * z % ed25519._P, point[1] * z % ed25519._P
        return (y | (x & 1) << 255).to_bytes(32, "little")

    def number(data):
        return int.from_bytes(hashlib.sha512(data).digest(), "little")
    digest = hashlib.sha512(seed).digest()
    a = int.from_bytes(digest[:32], "little") & (2 ** 254 - 8) | 2 ** 254
    public = encode(ed25519._mul(a, ed25519._BASE))
    nonce = number(digest[32:] + message) % ed25519._L
    r = encode(ed25519._mul(nonce, ed25519._BASE))
    s = (nonce + number(r + public + message) * a) % ed25519._L
    return public, r + s.to_bytes(32, "little")


def release(payload=PAYLOAD, seed=SEED, names=NAMES, **changes):
    """(manifest, signature file) as a release would carry them."""
    manifest = json.dumps({"app": "metascrub", "version": "99.0.0", "files": {
        n: {"size": len(payload), "sha256": hashlib.sha256(payload).hexdigest()} for n in names},
        **changes}).encode()
    return manifest, base64.b64encode(sign(manifest, seed)[1]) + b"\n"


@pytest.fixture
def github(monkeypatch):
    manifest, signature = release()
    state = {"api": {"tag_name": "v99.0.0"}, "file": PAYLOAD, "calls": [],
             "manifest": manifest, "sig": signature}

    def fake_open(url):
        state["calls"].append(url)
        assert url == updater.API_URL or url.startswith(updater.DOWNLOAD_PREFIX + "v99.0.0/")
        body = state["api"] if url == updater.API_URL else state["sig"] if url.endswith(".sig") \
            else state["manifest"] if url.endswith(updater.MANIFEST) else state["file"]
        if body is None:
            raise updater._Missing("404")
        return io.BytesIO(body if isinstance(body, bytes) else json.dumps(body).encode())
    monkeypatch.setattr(updater, "_open", fake_open)
    monkeypatch.setattr(updater, "PUBLIC_KEYS", (sign(b"")[0].hex(),))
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
    github["api"] = {"tag_name": tag}
    assert updater.check() is None


def test_versions_compare_as_numbers():
    assert updater._version("v0.10.0") > updater._version("0.9.9")


@pytest.mark.parametrize("api", [b"not json", [], {}, {"tag_name": "nightly"}])
def test_unreadable_answers_are_refused(github, tmp_path, api):
    github["api"] = api
    with pytest.raises(UpdateError):
        updater.check(linux(tmp_path))


def test_rfc8032_vectors():
    key = bytes.fromhex("3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c")
    sig = bytes.fromhex("92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da"
                        "085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00")
    assert ed25519.verify(key, b"\x72", sig)
    assert not ed25519.verify(key, b"\x73", sig)
    s = int.from_bytes(sig[32:], "little") + ed25519._L          # malleated signature
    assert not ed25519.verify(key, b"\x72", sig[:32] + s.to_bytes(32, "little"))
    for i in (0, 31, 32, 63):
        bad = bytearray(sig)
        bad[i] ^= 1
        assert not ed25519.verify(key, b"\x72", bytes(bad))
    assert not ed25519.verify(key, b"\x72", sig[:-1]) and not ed25519.verify(b"", b"\x72", sig)


def test_the_shipped_key_is_a_valid_key():
    for key in updater.PUBLIC_KEYS:
        assert len(key) == 64 and ed25519._point(bytes.fromhex(key))


FORGED = {
    "signed with another key": release(seed=b"x" * 32),
    "no signature": (release()[0], None),
    "no file list": (None, None),
    "altered file list": (release()[0].replace(b"99.0.0_all", b"99.0.1_all"), release()[1]),
    "signature is not base64": (release()[0], b"!!!"),
    "empty signature": (release()[0], b""),
    "genuine list of an older version": release(version="98.0.0"),
    "genuine list of another app": release(app="leaflet"),
}


@pytest.mark.parametrize("name", FORGED)
def test_forged_releases_are_refused(github, tmp_path, name, monkeypatch, capsys):
    github["manifest"], github["sig"] = FORGED[name]
    target = linux(tmp_path)
    monkeypatch.setattr(updater, "detect", lambda: target)
    before = target.path.read_bytes()
    assert cli.main(["update", "--yes"]) == 2
    assert "sign" in capsys.readouterr().err
    assert target.path.read_bytes() == before
    assert not any(url.endswith(".tar.gz") for url in github["calls"])


def test_signed_release_without_our_file(github, tmp_path):
    github["manifest"], github["sig"] = release(names=NAMES[:1])
    with pytest.raises(UpdateError, match="missing"):
        updater.check(linux(tmp_path))


def test_key_rotation_accepts_either_key(github, tmp_path, monkeypatch):
    old, new = updater.PUBLIC_KEYS[0], sign(b"", b"n" * 32)[0].hex()
    monkeypatch.setattr(updater, "PUBLIC_KEYS", (old, new))
    assert updater.check(linux(tmp_path))
    github["manifest"], github["sig"] = release(seed=b"n" * 32)
    assert updater.check(linux(tmp_path))


@pytest.mark.skipif(not shutil.which("openssl") or sys.version_info < (3, 10) or sys.platform != "linux",
                    reason="needs OpenSSL 3")
def test_release_script_signs_what_the_app_accepts(github, tmp_path, monkeypatch):
    sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))
    import sign_release
    key, folder = tmp_path / "k.key", tmp_path / "files"
    folder.mkdir()
    subprocess.run(["openssl", "genpkey", "-algorithm", "ed25519", "-out", str(key)], check=True)
    der = subprocess.run(["openssl", "pkey", "-in", str(key), "-pubout", "-outform", "DER"],
                         check=True, stdout=subprocess.PIPE).stdout
    for name in NAMES:
        (folder / name).write_bytes(PAYLOAD)
    with pytest.raises(SystemExit, match="does not match"):
        sign_release.sign(folder, "99.0.0", key)
    (folder / updater.MANIFEST).unlink()
    monkeypatch.setattr(updater, "PUBLIC_KEYS", (der[-32:].hex(),))
    sign_release.sign(folder, "99.0.0", key, updater.PUBLIC_KEYS)
    github["manifest"] = (folder / updater.MANIFEST).read_bytes()
    github["sig"] = (folder / (updater.MANIFEST + ".sig")).read_bytes()
    assert updater.check(linux(tmp_path)).sha256 == hashlib.sha256(PAYLOAD).hexdigest()
    (folder / NAMES[0]).unlink()
    with pytest.raises(SystemExit, match="missing"):
        sign_release.sign(folder, "99.0.0", key, updater.PUBLIC_KEYS)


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
    github["manifest"], github["sig"] = release(payload=github["file"])
    target = linux(tmp_path)
    monkeypatch.setattr(updater, "detect", lambda: target)
    assert cli.main(["update", "--yes"]) == 0
    assert "99.0.0" in target.path.read_text() and os.access(target.path, os.X_OK)
    assert "Updated to metascrub 99.0.0" in capsys.readouterr().out
    assert os.listdir(tmp_path) == ["metascrub-cli"]


@posix
@pytest.mark.parametrize("data", [archive("98.0.0"), archive("99.0.0", "other"), b"junk"])
def test_failed_install_keeps_current_version(github, tmp_path, data):
    github["file"] = data
    github["manifest"], github["sig"] = release(payload=data)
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
