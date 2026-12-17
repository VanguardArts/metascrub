"""Find, verify and install new releases from GitHub.

Nothing here runs unless the user asks for it or chose automatic checks. A check
is one anonymous request to GitHub's API; no version, id or file data is sent.
Each release carries a list of its files and their SHA-256, signed with a key that
is kept off GitHub. Nothing is installed unless that signature and the file match,
so even a hijacked GitHub account cannot ship an update. See docs/RELEASING.md.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from .. import __version__
from . import ed25519, settings

REPO = "VanguardArts/metascrub"
API_URL = f"https://api.github.com/repos/{REPO}/releases/latest"
PAGE_URL = f"https://github.com/{REPO}/releases/latest"
DOWNLOAD_PREFIX = f"https://github.com/{REPO}/releases/download/"
MANIFEST = "metascrub-update.json"           # its signature is MANIFEST + ".sig"
# To change keys, first ship a release that lists both the old and the new one.
PUBLIC_KEYS = ("1c4a371a13195d7ca388479eea20d463a59853f22eba8b4c46295d4339b46c9e",)
MAX_BYTES = 500 * 1024 * 1024
CHECK_EVERY = 24 * 3600

AUTOMATIC, MANUAL, OFF = MODES = ("automatic", "manual", "off")

# Install kind -> release file. Kinds that are not listed cannot update themselves.
_ASSETS = {
    "windows-setup": r"metascrub-setup-windows\.exe",
    "windows-cli": r"metascrub-cli-windows\.zip",
    "macos-app": r"metascrub-gui-macos\.dmg",
    "macos-cli": r"metascrub-cli-macos\.tar\.gz",
    "linux-cli": r"metascrub-cli-linux\.tar\.gz",
    "deb": r"metascrub_[\d.]+_all\.deb",
    "rpm": r"metascrub-[\d.]+-\d+\.noarch\.rpm",
}
_HOWTO = {
    "flatpak": "Update the Flatpak the way you installed it.",
    "nix": "Run: nix profile upgrade metascrub",
    "source": "Download the new version and install it the way you installed this one.",
}


class UpdateError(Exception):
    """Something the user should be told, in plain words."""


class _Missing(UpdateError):
    pass


@dataclass(frozen=True)
class Install:
    kind: str
    path: Path          # the program file, or the .app folder on macOS


@dataclass(frozen=True)
class Update:
    version: str
    page: str
    name: str = ""      # empty: this install cannot update itself
    url: str = ""
    sha256: str = ""
    size: int = 0


def get_mode() -> str:
    mode = settings.load().get("updates")
    return mode if mode in MODES else MANUAL


def set_mode(mode: str) -> None:
    if mode not in MODES:
        raise ValueError(mode)
    settings.save(updates=mode)


def check_due(now: Optional[float] = None) -> bool:
    """Automatic mode only, and at most once a day."""
    if get_mode() != AUTOMATIC:
        return False
    last = settings.load().get("last_update_check", 0)
    age = (time.time() if now is None else now) - (last if isinstance(last, (int, float)) else 0)
    return not 0 <= age < CHECK_EVERY


# ---------------------------------------------------------------- this install

def _owned_by(command: List[str]) -> bool:
    try:
        return subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              timeout=20).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def detect() -> Install:
    if getattr(sys, "frozen", False):
        exe = Path(sys.executable).resolve()
        if sys.platform == "win32":
            return Install("windows-setup" if (exe.parent / "unins000.exe").exists()
                           else "windows-cli", exe)
        if sys.platform == "darwin":
            app = next((p for p in exe.parents if p.suffix == ".app"), None)
            return Install("macos-app", app) if app else Install("macos-cli", exe)
        return Install("linux-cli", exe)
    here = Path(__file__).resolve()
    if os.environ.get("FLATPAK_ID"):
        return Install("flatpak", here)
    if str(here).startswith("/nix/"):
        return Install("nix", here)
    if str(here).startswith("/usr/lib/metascrub/"):
        if _owned_by(["dpkg-query", "-S", str(here)]):
            return Install("deb", here)
        if _owned_by(["rpm", "-qf", str(here)]):
            return Install("rpm", here)
    return Install("source", here)


def howto(install: Install) -> str:
    return _HOWTO.get(install.kind, _HOWTO["source"])


# --------------------------------------------------------------------- network

class _HttpsOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.lower().startswith("https://"):
            raise UpdateError("The download was redirected to an insecure address.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _tls() -> ssl.SSLContext:
    context = ssl.create_default_context()
    # A standalone build looks for certificates where its build machine kept them.
    if sys.platform != "win32" and not context.get_ca_certs():
        for bundle in ("/etc/ssl/certs/ca-certificates.crt", "/etc/pki/tls/certs/ca-bundle.crt",
                       "/etc/ssl/ca-bundle.pem", "/etc/ssl/cert.pem"):
            if os.path.exists(bundle):
                context.load_verify_locations(bundle)
                break
    return context


def _open(url: str):
    opener = urllib.request.build_opener(
        urllib.request.HTTPSHandler(context=_tls()), _HttpsOnly())
    request = urllib.request.Request(url, headers={"User-Agent": "metascrub"})
    try:
        return opener.open(request, timeout=20)
    except urllib.error.HTTPError as exc:
        if exc.code in (403, 429):
            raise UpdateError("GitHub is limiting requests from your network. "
                              "Try again in an hour.") from None
        raise (_Missing if exc.code == 404 else UpdateError)(
            f"GitHub answered with error {exc.code}.") from None
    except OSError as exc:
        raise UpdateError(f"Could not reach GitHub: {getattr(exc, 'reason', exc)}") from None


def _version(text) -> Tuple[int, ...]:
    match = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", str(text))
    if not match:
        raise UpdateError(f"Unexpected version number: {text!r}")
    return tuple(map(int, match.groups()))


def _signed_files(version: str) -> dict:
    """The release's file list, but only if it is signed and for this version."""
    base = f"{DOWNLOAD_PREFIX}v{version}/{MANIFEST}"
    unsigned = UpdateError(f"Version {version} is out, but it is not signed by Vanguard Arts, "
                           "so it was refused. Do not install it.")
    try:
        with _open(base) as response:
            manifest = response.read(1024 * 1024)
        with _open(base + ".sig") as response:
            signature = base64.b64decode(response.read(1024).strip(), validate=True)
    except _Missing:
        raise UpdateError(f"Version {version} is out, but its signature is missing, "
                          "so it cannot be installed from here.") from None
    except binascii.Error:
        raise unsigned from None
    if not any(ed25519.verify(bytes.fromhex(key), manifest, signature) for key in PUBLIC_KEYS):
        raise unsigned
    data = json.loads(manifest)
    if data["app"] != "metascrub" or data["version"] != version:     # an old list, replayed
        raise unsigned
    return data["files"]


def check(install: Optional[Install] = None) -> Optional[Update]:
    """The newest release if it is newer than this one, else None."""
    if get_mode() == OFF:
        raise UpdateError("Updates are turned off.")
    install = install or detect()
    if install.kind == "flatpak":                # sandboxed without network access
        raise UpdateError(howto(install))
    try:
        with _open(API_URL) as response:
            data = json.loads(response.read(4 * 1024 * 1024))
        newest = _version(data["tag_name"])
        try:
            settings.save(last_update_check=int(time.time()))
        except OSError:
            pass
        if newest <= _version(__version__):
            return None
        version = ".".join(map(str, newest))
        page = f"https://github.com/{REPO}/releases/tag/v{version}"
        if install.kind not in _ASSETS:
            return Update(version, page)
        for name, entry in _signed_files(version).items():
            if re.fullmatch(_ASSETS[install.kind], name):
                return Update(version, page, name, f"{DOWNLOAD_PREFIX}v{version}/{name}",
                              entry["sha256"], int(entry["size"]))
    except (KeyError, TypeError, ValueError, AttributeError, OSError) as exc:
        raise UpdateError(f"GitHub sent an answer that could not be read: {exc}") from None
    raise UpdateError(f"Version {version} is out, but its download for this system "
                      "is missing. Try again later.")


def download(update: Update, folder: Path, progress: Callable[[int, int], None] = None,
             cancelled: Callable[[], bool] = lambda: False) -> Path:
    """Fetch and verify the release file. Nothing unverified is left behind."""
    if not update.name or not update.url.startswith(DOWNLOAD_PREFIX):
        raise UpdateError("This install cannot update itself.")
    if not 0 < update.size <= MAX_BYTES:
        raise UpdateError("The download has an unexpected size.")
    target = Path(folder) / update.name
    digest, done = hashlib.sha256(), 0
    try:
        with _open(update.url) as response, open(target, "wb") as out:
            while True:
                if cancelled():
                    raise UpdateError("Update cancelled.")
                chunk = response.read(256 * 1024)
                if not chunk:
                    break
                done += len(chunk)
                if done > update.size:
                    break
                digest.update(chunk)
                out.write(chunk)
                if progress:
                    progress(done, update.size)
        if done != update.size or digest.hexdigest() != update.sha256:
            raise UpdateError("The download is damaged or was changed, so it was not installed.")
    except (OSError, UpdateError) as exc:
        target.unlink(missing_ok=True)
        if isinstance(exc, UpdateError):
            raise
        raise UpdateError(f"The download failed: {exc}") from None
    return target


# --------------------------------------------------------------------- install

def _child_env() -> dict:
    """Undo what a standalone build puts in its environment for itself."""
    env = {**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"}
    if getattr(sys, "frozen", False):
        for name in ("LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH"):
            original = env.pop(name + "_ORIG", None)
            env.pop(name, None)
            if original is not None:
                env[name] = original
    return env


def _run(command: List[str], **kw) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(command, env=_child_env(), **kw)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise UpdateError(f"Could not run {command[0]}: {exc}") from None


def _replace_binary(archive: Path, target: Path, version: str) -> None:
    name = "metascrub-cli.exe" if archive.suffix == ".zip" else "metascrub-cli"
    old = target.with_name(target.name + ".old")
    try:
        fd, tmp = tempfile.mkstemp(prefix=".metascrub-update-", suffix=target.suffix,
                                   dir=target.parent)
    except OSError:
        raise UpdateError(f"No permission to write to {target.parent}. Run the update "
                          "with the rights you used to install it.") from None
    new = Path(tmp)
    try:
        with os.fdopen(fd, "wb") as out:
            if archive.suffix == ".zip":
                with zipfile.ZipFile(archive) as zf, zf.open(name) as src:
                    shutil.copyfileobj(src, out)
            else:
                with tarfile.open(archive) as tf:
                    shutil.copyfileobj(tf.extractfile(name), out)
        os.chmod(new, 0o755)
        test = _run([str(new), "--version"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    timeout=120)
        if test.returncode or test.stdout.decode(errors="replace").split()[-1:] != [version]:
            raise UpdateError("The new version does not start on this system, "
                              "so the current one was kept.")
        if sys.platform == "win32":              # a running .exe can be renamed, not replaced
            old.unlink(missing_ok=True)
            os.rename(target, old)
            try:
                os.rename(new, target)
            except OSError:
                os.rename(old, target)
                raise
        else:
            os.replace(new, target)
    except (OSError, KeyError, AttributeError, tarfile.TarError, zipfile.BadZipFile) as exc:
        raise UpdateError(f"Could not install the update: {exc}") from None
    finally:
        new.unlink(missing_ok=True)


def _replace_app(dmg: Path, app: Path) -> None:
    if "/AppTranslocation/" in str(app) or not os.access(app.parent, os.W_OK):
        raise UpdateError("Move Metascrub to your Applications folder and open it from there, "
                          "then update again.")
    work = Path(tempfile.mkdtemp(prefix=".metascrub-update-", dir=app.parent))
    mount = dmg.parent / "mount"
    mount.mkdir()
    quiet = dict(stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
    try:
        if _run(["hdiutil", "attach", str(dmg), "-nobrowse", "-readonly", "-mountpoint",
                 str(mount)], **quiet).returncode:
            raise UpdateError("The disk image could not be opened.")
        try:
            copied = _run(["ditto", str(mount / "metascrub-gui.app"), str(work / "new.app")],
                          **quiet).returncode == 0
        finally:
            _run(["hdiutil", "detach", str(mount), "-force"], **quiet)
        if not copied or _run(["codesign", "--verify", "--deep", str(work / "new.app")],
                              **quiet).returncode:
            raise UpdateError("The new version could not be copied, so the current one was kept.")
        os.rename(app, work / "old.app")
        try:
            os.rename(work / "new.app", app)
        except OSError:
            os.rename(work / "old.app", app)
            raise
    except OSError as exc:
        raise UpdateError(f"Could not install the update: {exc}") from None
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _package_command(package: Path) -> List[str]:
    if package.suffix == ".deb":
        return ["apt-get", "install", "-y", str(package)]
    if shutil.which("dnf"):
        return ["dnf", "install", "-y", str(package)]
    if shutil.which("zypper"):
        return ["zypper", "--non-interactive", "install", "--allow-unsigned-rpm", str(package)]
    raise UpdateError("No supported package manager was found. Download the new version instead.")


def _install_package(package: Path, gui: bool) -> None:
    command = _package_command(package)
    manager = command[0]
    if os.geteuid() != 0:
        tool = "pkexec" if gui else "sudo"
        if not shutil.which(tool):
            raise UpdateError(f"Installing needs administrator rights, but {tool} was not found.")
        command = [tool, *command]
    code = _run(command).returncode
    if code:
        raise UpdateError("The update was not installed"
                          + (": permission was not given." if gui and code in (126, 127)
                             else f" ({manager} reported error {code})."))


def install(update: Update, file: Path, target: Optional[Install] = None,
            gui: bool = False) -> bool:
    """Install a verified download. True means the app must quit now to let it finish."""
    target = target or detect()
    if target.kind == "windows-setup":
        # The installer asks for administrator rights itself, which needs the shell.
        os.environ["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
        args = "/SILENT /NORESTART /CLOSEAPPLICATIONS /FORCECLOSEAPPLICATIONS"
        try:
            os.startfile(str(file), arguments=args + (" /RELAUNCH=1" if gui else ""))
        except OSError as exc:
            raise UpdateError(f"The installer was not started: {exc.strerror or exc}") from None
        return True
    if target.kind == "macos-app":
        _replace_app(file, target.path)
    elif target.kind in ("deb", "rpm"):
        _install_package(file, gui)
    elif target.kind in _ASSETS:
        _replace_binary(file, target.path, update.version)
    else:
        raise UpdateError(howto(target))
    return False


def apply(update: Update, progress=None, cancelled=lambda: False, gui: bool = False,
          target: Optional[Install] = None) -> bool:
    """Download, verify and install. See :func:`install` for the return value."""
    folder = Path(tempfile.mkdtemp(prefix="metascrub-update-"))
    handed_over = False
    try:
        file = download(update, folder, progress, cancelled)
        handed_over = install(update, file, target, gui)
        return handed_over
    finally:
        if not handed_over:                      # the Windows installer still needs its file
            shutil.rmtree(folder, ignore_errors=True)


def restart_command(target: Optional[Install] = None) -> List[str]:
    target = target or detect()
    return ["open", "-n", str(target.path)] if target.kind == "macos-app" else ["metascrub-gui"]


def restart() -> None:
    subprocess.Popen(restart_command(), env=_child_env(), start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
