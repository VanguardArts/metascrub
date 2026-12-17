"""Helpers for the end-to-end update test (.github/workflows/update-test.yml).

patch VERSION      make the source build as VERSION, trusting a throwaway key and
                   a local server instead of GitHub
sign FOLDER        write the signed file list for the files in FOLDER
forge FOLDER       sign the list with a different key
"""
import base64
import hashlib
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_updater import sign  # noqa: E402

SITE = "http://127.0.0.1:8765/"
MANIFEST = "metascrub-update.json"


def patch(version):
    src = Path(__file__).parent.parent / "src" / "metascrub"
    for path, rules in {
        src / "__init__.py": [(r'__version__ = ".*"', f'__version__ = "{version}"')],
        src / "core" / "updater.py": [
            (r"(?m)^API_URL = .*", f'API_URL = "{SITE}latest.json"'),
            (r"(?m)^DOWNLOAD_PREFIX = .*", f'DOWNLOAD_PREFIX = "{SITE}"'),
            (r"(?m)^PUBLIC_KEYS = .*", f'PUBLIC_KEYS = ("{sign(b"")[0].hex()}",)')],
    }.items():
        text = path.read_text(encoding="utf-8")
        for pattern, new in rules:
            text, count = re.subn(pattern, new, text)
            assert count == 1, pattern
        path.write_text(text, encoding="utf-8")


def publish(folder, **key):
    folder = Path(folder)
    version = folder.name[1:]
    files = {p.name: {"sha256": hashlib.sha256(p.read_bytes()).hexdigest(), "size": p.stat().st_size}
             for p in folder.iterdir() if not p.name.startswith(MANIFEST)}
    data = json.dumps({"app": "metascrub", "version": version, "files": files}).encode()
    (folder / MANIFEST).write_bytes(data)
    (folder / (MANIFEST + ".sig")).write_bytes(base64.b64encode(sign(data, **key)[1]))
    (folder.parent / "latest.json").write_text(json.dumps({"tag_name": folder.name}))


if __name__ == "__main__":
    action, value = sys.argv[1:]
    if action == "patch":
        patch(value)
    else:
        publish(value, **({"seed": b"x" * 32} if action == "forge" else {}))
