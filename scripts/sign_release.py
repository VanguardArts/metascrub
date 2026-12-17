#!/usr/bin/env python3
"""Sign a draft release with the offline key, then publish it.

    python3 scripts/sign_release.py v1.2.3            # sign, upload, publish
    python3 scripts/sign_release.py v1.2.3 --no-publish

Needs `gh` (signed in) and `openssl`. Key: ~/.tauri/metascrub-updater.key, or
METASCRUB_SIGNING_KEY. Run it on your own computer; never put the key on GitHub.
"""
import argparse
import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from metascrub.core import ed25519, updater  # noqa: E402

KEY = Path(os.environ.get("METASCRUB_SIGNING_KEY", "~/.tauri/metascrub-updater.key")).expanduser()


def run(*command) -> str:
    return subprocess.run(command, check=True, stdout=subprocess.PIPE, cwd=ROOT).stdout.decode().strip()


def sign(folder: Path, version: str, key: Path, public_keys=updater.PUBLIC_KEYS) -> None:
    """Write the signed file list for every release file in ``folder``."""
    names = sorted(p.name for p in folder.iterdir())
    for kind, pattern in updater._ASSETS.items():
        found = [n for n in names if re.fullmatch(pattern, n)]
        if len(found) != 1 or (kind in ("deb", "rpm") and version not in found[0]):
            sys.exit(f"The release file for {kind} is missing or wrong: {found}")
    files = {n: {"sha256": hashlib.sha256((folder / n).read_bytes()).hexdigest(),
                 "size": (folder / n).stat().st_size} for n in names}
    manifest = folder / updater.MANIFEST
    manifest.write_text(json.dumps({"app": "metascrub", "version": version, "files": files},
                                   indent=2) + "\n", encoding="utf-8", newline="\n")
    signature = subprocess.run(["openssl", "pkeyutl", "-sign", "-rawin", "-inkey", str(key),
                                "-in", str(manifest)], check=True, stdout=subprocess.PIPE).stdout
    if not any(ed25519.verify(bytes.fromhex(k), manifest.read_bytes(), signature)
               for k in public_keys):
        sys.exit("This key does not match the public key in updater.py: nothing was signed.")
    (folder / (updater.MANIFEST + ".sig")).write_text(base64.b64encode(signature).decode() + "\n")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("tag", help="for example v1.2.3")
    ap.add_argument("--no-publish", action="store_true", help="leave the release as a draft")
    args = ap.parse_args()
    version = ".".join(map(str, updater._version(args.tag)))
    tag = "v" + version
    if not KEY.is_file():
        sys.exit(f"Signing key not found: {KEY}")
    release = json.loads(run("gh", "release", "view", tag, "--json", "isDraft,targetCommitish"))
    if not release["isDraft"]:
        sys.exit(f"{tag} is already published. Publish a new version instead.")
    run("git", "fetch", "--quiet", "origin", "main")
    remote = run("git", "ls-remote", "origin", f"refs/tags/{tag}", f"refs/tags/{tag}^{{}}").splitlines()
    commit = remote[-1].split()[0] if remote else ""
    if not commit or subprocess.run(["git", "merge-base", "--is-ancestor", commit, "origin/main"],
                                    cwd=ROOT).returncode:
        sys.exit(f"{tag} does not point to a commit on main. Not signing.")
    print(f"{tag} is commit {run('git', 'log', '-1', '--format=%h %s (%an, %ad)', commit)}")
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        run("gh", "release", "download", tag, "-D", tmp)
        for name in (updater.MANIFEST, updater.MANIFEST + ".sig"):      # from an earlier try
            (folder / name).unlink(missing_ok=True)
        sign(folder, version, KEY)
        print((folder / updater.MANIFEST).read_text())
        run("gh", "release", "upload", tag, "--clobber", str(folder / updater.MANIFEST),
            str(folder / (updater.MANIFEST + ".sig")))
    if args.no_publish:
        print("Signed. Still a draft.")
        return
    run("gh", "release", "edit", tag, "--draft=false", "--latest")
    print(f"Signed and published: {updater.PAGE_URL}")


if __name__ == "__main__":
    main()
