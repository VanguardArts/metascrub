"""Engine adapters: image, audio, video (ISO-BMFF), pdf, document.

Every engine exposes one function::

    process(path, write=False, ...) -> list[Finding]

The same code path detects and removes, so what is reported and what is
stripped cannot drift apart. With ``write=True`` the file at ``path`` is
modified in place; :mod:`metascrub.core.service` only ever passes a private
temporary copy, re-scans it, and then commits it atomically.
"""
from __future__ import annotations

import re
from typing import List

from ..core.model import FileReport, Finding


def _finding(key: str, value: str, action: str, kind: str = "",
             severity: str = "info") -> Finding:
    return Finding(key=key, value=value, action=action, kind=kind, severity=severity)


def preview(value, limit: int = 100) -> str:
    """One-line, printable, bounded rendering of any metadata value."""
    if isinstance(value, bytes):
        try:
            value = value.decode("utf-8")
        except UnicodeDecodeError:
            return f"<{len(value)} bytes>"
    s = " ".join("".join(c if c.isprintable() else " " for c in str(value)).split())
    return s if len(s) <= limit else s[: limit - 1] + "…"


# --- EXIF ---------------------------------------------------------------

_ORIENTATION = 0x0112
_PERSONAL_EXIF = {"Artist", "Copyright", "Make", "Model", "BodySerialNumber",
                  "LensSerialNumber", "CameraOwnerName", "MakerNote", "UserComment",
                  "XPAuthor", "XPComment", "HostComputer", "ImageUniqueID",
                  "DateTimeOriginal", "DateTimeDigitized", "DateTime"}


def _gps_text(gps) -> str:
    def deg(v, ref):
        d, m, s = (float(x) for x in v)
        out = d + m / 60 + s / 3600
        return -out if str(ref).upper().startswith(("S", "W")) else out
    try:
        return f"{deg(gps[2], gps.get(1, 'N')):.6f}, {deg(gps[4], gps.get(3, 'E')):.6f}"
    except Exception:
        return f"{len(gps)} GPS field(s)"


def load_exif(tiff: bytes):
    """Parse a TIFF-structured EXIF payload, or None when it is unreadable."""
    from PIL import Image

    if tiff[:6] == b"Exif\x00\x00":
        tiff = tiff[6:]
    exif = Image.Exif()
    try:
        exif.load(b"Exif\x00\x00" + tiff)
        dict(exif)
    except Exception:
        return None
    return exif


def exif_orientation(exif) -> int:
    value = exif.get(_ORIENTATION, 1) if exif is not None else 1
    return value if isinstance(value, int) and 1 <= value <= 8 else 1


def orientation_exif(value: int) -> bytes:
    """Smallest valid EXIF payload carrying only the display orientation."""
    return (b"MM\x00\x2a\x00\x00\x00\x08\x00\x01\x01\x12\x00\x03\x00\x00\x00\x01"
            + value.to_bytes(2, "big") + b"\x00\x00\x00\x00\x00\x00")


def exif_findings(tiff: bytes, prefix: str) -> List[Finding]:
    """Named EXIF tags, with GPS decoded and embedded thumbnails called out."""
    from PIL import ExifTags

    exif = load_exif(tiff)
    if exif is None:
        return [_finding(prefix, f"unreadable EXIF block ({len(tiff)} bytes)",
                         "strip", "personal", "warning")]
    out: List[Finding] = []

    def add(tag, value):
        name = ExifTags.TAGS.get(tag, f"0x{tag:04X}")
        if name.startswith("XP") and isinstance(value, (bytes, tuple)):
            value = bytes(value).decode("utf-16-le", "replace").rstrip("\x00")
        out.append(_finding(f"EXIF:{name}", preview(value), "strip", "personal",
                            "warning" if name in _PERSONAL_EXIF else "info"))

    for tag, value in exif.items():
        if tag == _ORIENTATION:
            if exif_orientation(exif) > 1:
                out.append(_finding("EXIF:Orientation", f"{value} (display rotation)", "keep", "image"))
        elif tag not in (0x8769, 0x8825, 0xA005):
            add(tag, value)
    thumb_ifd = getattr(getattr(ExifTags, "IFD", None), "IFD1", -1)
    for ifd in (0x8769, 0x8825, thumb_ifd):
        try:
            sub = exif.get_ifd(ifd)
        except Exception:
            sub = None
        if not sub:
            continue
        if ifd == 0x8825:
            out.append(_finding("EXIF:GPS", _gps_text(sub), "strip", "location", "critical"))
        elif ifd == thumb_ifd:
            out.append(_finding("EXIF:Thumbnail", "embedded preview (may show the uncropped original)",
                                "strip", "personal", "critical"))
        else:
            for tag, value in sub.items():
                if tag != 0xA005:
                    add(tag, value)
    if not any(f.action == "strip" for f in out):
        out.append(_finding(prefix, f"EXIF block ({len(tiff)} bytes)", "strip", "personal", "warning"))
    return out


# --- XMP ----------------------------------------------------------------

_XMP_FIELDS = ["xmp:CreatorTool", "dc:creator", "dc:rights", "xmp:CreateDate",
               "xmpMM:DocumentID", "xmpMM:OriginalDocumentID", "photoshop:AuthorsPosition",
               "photoshop:Credit", "exif:GPSLatitude", "exif:GPSLongitude",
               "aux:SerialNumber", "pdf:Producer", "Iptc4xmpExt:DigitalSourceType"]


def xmp_findings(packet: bytes, prefix: str) -> List[Finding]:
    text = packet.decode("utf-8", "replace")
    out = [_finding(prefix, f"XMP packet ({len(packet)} bytes)", "strip", "provenance",
                    "critical" if "trainedAlgorithmicMedia" in text else "warning")]
    for field in _XMP_FIELDS:
        m = re.search(re.escape(field) + r'(?:\s*=\s*"([^"]*)"|[^>]*>(.*?)</' + re.escape(field) + ")",
                      text, re.DOTALL)
        if m:
            value = re.sub(r"<[^>]+>", " ", m.group(1) or m.group(2) or "").strip()
            if value:
                gps = "GPS" in field
                out.append(_finding(f"XMP:{field}", preview(value), "strip",
                                    "location" if gps else "personal",
                                    "critical" if gps else "warning"))
    return out


__all__ = ["Finding", "FileReport", "_finding", "preview", "exif_findings", "xmp_findings"]
