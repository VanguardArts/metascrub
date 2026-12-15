"""Builders for realistic files. Every secret contains the marker SECRET."""
import io
import re
import shutil
import struct
import subprocess
import zipfile
import zlib

import pytest
from PIL import Image, ImageCms

from metascrub.core import service

SECRET = "SECRET"
needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")


def leaks(path) -> bool:
    """Is the marker present raw, in UTF-16, or inside a zip / flate stream?"""
    blobs = [path.read_bytes()]
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as zf:
            blobs += [zf.read(n) for n in zf.namelist()] + [n.encode() for n in zf.namelist()]
    for m in re.finditer(rb"stream\r?\n", blobs[0]):
        try:
            blobs.append(zlib.decompressobj().decompress(blobs[0][m.end():]))
        except zlib.error:
            pass
    return any(SECRET.encode(c) in b for b in blobs for c in ("ascii", "utf-16-le", "utf-16-be")) \
        or SECRET.encode().hex().encode() in re.sub(rb"\s", b"", blobs[0]).lower()


def clean(path, **kw):
    assert leaks(path), "fixture does not contain the marker"
    rep = service.sanitize(path, **kw)
    assert rep.error is None
    assert rep.sanitized
    assert not leaks(path)
    again = service.verify(path)
    assert again.error is None and again.findings == []
    before = path.read_bytes()
    assert not service.sanitize(path).sanitized, "second clean should be a no-op"
    assert path.read_bytes() == before
    return rep


def exif(orientation=1):
    ex = Image.Exif()
    ex[0x010F], ex[0x0110], ex[0x013B] = "SECRET Make", "SECRET Cam", "SECRET Artist"
    if orientation != 1:
        ex[0x0112] = orientation
    ex.get_ifd(0x8769)[0x9003] = "2026:01:02 03:04:05"
    ex.get_ifd(0x8825).update({1: "N", 2: (44.0, 25.0, 30.0), 3: "E", 4: (26.0, 6.0, 0.0)})
    return ex


def gradient(size=(64, 48), mode="RGB"):
    im = Image.merge("RGB", [Image.linear_gradient("L").resize(size),
                             Image.radial_gradient("L").resize(size),
                             Image.linear_gradient("L").rotate(90).resize(size)])
    return im.convert(mode)


ICC = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
XMP = (b'<?xpacket begin=""?><x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF><rdf:Description '
       b'xmp:CreatorTool="SECRET Tool"/></rdf:RDF></x:xmpmeta><?xpacket end="w"?>')


def jpeg_bytes(orientation=1, **kw):
    buf = io.BytesIO()
    gradient().save(buf, "JPEG", exif=exif(orientation), icc_profile=ICC, comment=b"SECRET c", **kw)
    return buf.getvalue()


def pixels(path_or_bytes):
    src = io.BytesIO(path_or_bytes) if isinstance(path_or_bytes, bytes) else path_or_bytes
    with Image.open(src) as im:
        out = []
        for i in range(getattr(im, "n_frames", 1)):
            im.seek(i)
            out.append((im.mode, im.size, im.tobytes()))
        return out


def ffmpeg(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, args)], check=True)


def media_hash(path, *maps):
    return subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), *maps, "-f", "md5", "-"],
                          check=True, capture_output=True, text=True).stdout


def riff(cid, body):
    return cid + struct.pack("<I", len(body)) + body + b"\0" * (len(body) & 1)
