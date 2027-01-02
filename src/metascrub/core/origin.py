"""Where a file was downloaded from, as the operating system remembers it.

Browsers store this next to the file, not in it: extended attributes on Linux
and macOS, a ``Zone.Identifier`` stream on Windows. A cleaned file is a new file,
so none of it is carried over, except Windows' plain "came from the internet"
mark, which makes Windows and Office warn before they open risky files.
"""
from __future__ import annotations

import os
import plistlib
import sys
from pathlib import Path
from typing import List, Optional, Tuple

_LINUX = ("user.xdg.origin.url", "user.xdg.referrer.url")
_MACOS = "com.apple.metadata:kMDItemWhereFroms"
_STREAM = ":Zone.Identifier"


def read(path: Path) -> List[Tuple[str, str]]:
    """(key, address) for every recorded origin."""
    try:
        if sys.platform == "win32":
            return _zone_urls(_zone(path))
        if sys.platform == "darwin":
            return _where_froms(_mac_xattr(path, _MACOS))
        if hasattr(os, "getxattr"):
            return [(f"file:{name[5:]}", raw.decode("utf-8", "replace"))
                    for name in _LINUX for raw in [_linux_xattr(path, name)] if raw]
    except (OSError, ValueError):
        pass
    return []


def keep_warning(src: Path, dest: Path) -> None:
    """Carry over the Windows zone number, without the addresses."""
    if sys.platform != "win32":
        return
    try:
        zone = [line for line in _zone(src).splitlines() if line.lower().startswith("zoneid=")]
        if zone:
            with open(str(dest) + _STREAM, "w", encoding="ascii", newline="") as fh:
                fh.write(f"[ZoneTransfer]\r\n{zone[0]}\r\n")
    except (OSError, ValueError):
        pass


def _zone(path: Path) -> str:
    try:
        with open(str(path) + _STREAM, "rb") as fh:
            return fh.read(65536).decode("utf-8", "replace")
    except OSError:
        return ""


def _zone_urls(text: str) -> List[Tuple[str, str]]:
    out = []
    for line in text.splitlines():
        name, _, value = line.partition("=")
        if name.strip().lower() in ("hosturl", "referrerurl") and value.strip():
            out.append((f"file:{name.strip()}", value.strip()))
    return out


def _where_froms(raw: Optional[bytes]) -> List[Tuple[str, str]]:
    if not raw:
        return []
    try:
        values = plistlib.loads(raw)
    except Exception:                           # still an origin record, just not readable
        return [("file:WhereFroms", f"{len(raw)} bytes")]
    values = values if isinstance(values, list) else [values]
    return [("file:WhereFroms", str(v)) for v in values if str(v).strip()]


def _linux_xattr(path: Path, name: str) -> bytes:
    try:
        return os.getxattr(path, name)
    except OSError:
        return b""


def _mac_xattr(path: Path, name: str) -> Optional[bytes]:
    """Python has no os.getxattr on macOS."""
    import ctypes
    libc = ctypes.CDLL(None, use_errno=True)
    libc.getxattr.restype = ctypes.c_ssize_t
    libc.getxattr.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_void_p, ctypes.c_size_t,
                              ctypes.c_uint32, ctypes.c_int]
    args = os.fsencode(path), name.encode()
    size = libc.getxattr(*args, None, 0, 0, 0)
    if size <= 0:
        return None
    buf = ctypes.create_string_buffer(size)
    size = libc.getxattr(*args, buf, size, 0, 0)
    return buf.raw[:size] if size > 0 else None
