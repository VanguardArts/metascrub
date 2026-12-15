"""Image engine — EXIF / XMP / IPTC / C2PA detection and stripping.

Level 0 edits the container and never touches pixels:

* PNG/APNG — chunk surgery; critical, colour and animation chunks are kept.
* JPEG     — marker surgery; entropy-coded data and the ICC profile are kept.
             Data appended after the image (motion photos, previews) is dropped.
* WebP     — RIFF surgery, with the VP8X flags and RIFF size kept consistent.
* GIF      — comment and application extensions removed, looping kept.
* TIFF     — non-structural tags removed from every page and their data zeroed.
* HEIC/AVIF— EXIF/XMP items blanked in place (see :mod:`.isobmff`).

A display orientation other than "normal" is preserved as a one-tag EXIF block,
because dropping it would visibly rotate the picture.

Levels 1-3 additionally re-encode: 1 = clean re-encode; 2 = q90 + resample +
faint noise; 3 = micro-crop + resample + jitter + noise + q88.
"""
from __future__ import annotations

import io
import struct
import zlib
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from PIL import Image, ImageChops, ImageEnhance, ImageOps

from ..core.model import Finding
from . import (_finding, exif_findings, exif_orientation, load_exif,
               orientation_exif, preview, xmp_findings)

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
PNG_KEEP = {b"IHDR", b"PLTE", b"IDAT", b"IEND",
            b"tRNS", b"gAMA", b"cHRM", b"sRGB", b"iCCP", b"sBIT", b"pHYs",
            b"bKGD", b"hIST", b"sPLT", b"cICP", b"mDCV", b"cLLI",
            b"acTL", b"fcTL", b"fdAT"}
WEBP_KEEP = {b"VP8 ", b"VP8L", b"VP8X", b"ANIM", b"ANMF", b"ALPH", b"ICCP"}

_LEVELS = (0, 1, 2, 3)
_GENERATOR_KEYS = {"parameters", "prompt", "workflow", "dream", "sd-metadata",
                   "invokeai_metadata", "generation_data"}

Scrubbed = Tuple[bytes, List[Finding]]


def _c2pa(key: str, size: int) -> Finding:
    return _finding(key, f"C2PA / Content Credentials manifest ({size} bytes)",
                    "strip", "provenance", "critical")


def _trailing(prefix: str, data: bytes) -> Finding:
    what = "embedded video (motion photo)" if b"ftyp" in data[:4096] else "data"
    return _finding(f"{prefix}:trailing", f"{what} appended after the image ({len(data)} bytes)",
                    "strip", "personal", "critical")


# --- PNG -----------------------------------------------------------------

def _png_text(ctype: bytes, body: bytes) -> List[Finding]:
    kw, _, rest = body.partition(b"\x00")
    key = kw.decode("latin-1")
    value = rest
    if ctype == b"zTXt":
        value = _inflate(rest[1:])
    elif ctype == b"iTXt" and len(rest) >= 2:
        parts = rest[2:].split(b"\x00", 2)
        value = parts[2] if len(parts) == 3 else b""
        if rest[0] == 1:
            value = _inflate(value)
    if ctype == b"tEXt":
        text = value[:4000].decode("latin-1")
    else:
        text = value[:4000].decode("utf-8", "replace")
    if key == "XML:com.adobe.xmp":
        return xmp_findings(value, "PNG:XMP")
    gen = key.lower() in _GENERATOR_KEYS
    return [_finding(f"PNG:{ctype.decode()}:{key}", preview(text), "strip",
                     "provenance" if gen else "personal", "critical" if gen else "warning")]


def _inflate(data: bytes) -> bytes:
    try:
        return zlib.decompressobj().decompress(data, 65536)
    except zlib.error:
        return b""


def _scrub_png(data: bytes) -> Scrubbed:
    out, found = bytearray(data[:8]), []
    off, orientation = 8, 1
    while True:
        if off + 12 > len(data):
            raise ValueError("PNG is truncated (no IEND chunk)")
        length, ctype = struct.unpack_from(">I4s", data, off)
        end = off + 12 + length
        if end > len(data):
            raise ValueError("PNG is truncated")
        body = data[off + 8: off + 8 + length]
        if ctype in PNG_KEEP:
            if ctype in (b"IDAT", b"IEND") and orientation > 1:
                exif = orientation_exif(orientation)
                out += (struct.pack(">I", len(exif)) + b"eXIf" + exif
                        + struct.pack(">I", zlib.crc32(b"eXIf" + exif)))
                orientation = 1
            out += data[off:end]
        elif ctype == b"eXIf":
            orientation = exif_orientation(load_exif(body))
            if body == orientation_exif(orientation):
                found.append(_finding("PNG:orientation", str(orientation), "keep", "image"))
            else:
                found += exif_findings(body, "PNG:eXIf")
        elif ctype in (b"tEXt", b"iTXt", b"zTXt"):
            found += _png_text(ctype, body)
        elif ctype == b"caBX":
            found.append(_c2pa("PNG:caBX", length))
        else:
            name = ctype.decode("latin-1")
            found.append(_finding(f"PNG:{preview(name)}", f"ancillary chunk ({length} bytes)",
                                  "strip", "tag", "warning"))
        off = end
        if ctype == b"IEND":
            break
    if off < len(data):
        found.append(_trailing("PNG", data[off:]))
    return bytes(out), found


# --- JPEG ----------------------------------------------------------------

def _jpeg_segments(data: bytes):
    """Yield (marker, start, end); SOS segments include their entropy data."""
    off, n = 2, len(data)
    while off < n:
        if data[off] != 0xFF:
            raise ValueError("JPEG marker structure is damaged")
        start = off
        while off < n and data[off] == 0xFF:
            off += 1
        if off >= n:
            return
        marker = data[off]
        off += 1
        if marker == 0xD9:
            yield marker, start, off
            return
        if marker == 0x01 or 0xD0 <= marker <= 0xD8:
            yield marker, start, off
            continue
        if off + 2 > n:
            raise ValueError("JPEG is truncated")
        off += struct.unpack_from(">H", data, off)[0]
        if off > n:
            raise ValueError("JPEG is truncated")
        if marker == 0xDA:
            while True:
                off = data.find(b"\xff", off)
                if off < 0 or off + 1 >= n:
                    off = n
                    break
                nxt = data[off + 1]
                if nxt == 0 or 0xD0 <= nxt <= 0xD7:
                    off += 2
                elif nxt == 0xFF:
                    off += 1
                else:
                    break
        yield marker, start, off


def _scrub_jpeg(data: bytes) -> Scrubbed:
    head, rest, found = bytearray(data[:2]), bytearray(), []
    orientation, end = 1, 2
    for marker, start, end in _jpeg_segments(data):
        seg = data[start:end]
        body = seg[seg.index(bytes([marker])) + 3:] if 0xE0 <= marker <= 0xFE else b""
        size = len(body)
        if marker == 0xE0 and body[:5] == b"JFIF\x00":
            if size > 14:
                found.append(_finding("JPEG:JFIF-thumbnail", f"{size - 14} bytes",
                                      "strip", "personal", "warning"))
            head += b"\xff\xe0\x00\x10" + body[:12].ljust(12, b"\x00") + b"\x00\x00"
        elif marker == 0xE2 and body[:12] == b"ICC_PROFILE\x00":
            found.append(_finding("JPEG:ICC", f"colour profile ({size} bytes)", "keep", "image"))
            rest += seg
        elif marker == 0xEE and body[:5] == b"Adobe" and size == 12:
            rest += seg          # colour-transform flag: needed to decode correctly
        elif marker == 0xE1 and body[:4] == b"Exif":
            exif = load_exif(body)
            orientation = exif_orientation(exif)
            if body[6:] == orientation_exif(orientation):
                found.append(_finding("JPEG:orientation", str(orientation), "keep", "image"))
            else:
                found += exif_findings(body, "JPEG:EXIF")
        elif marker == 0xE1 and (b"ns.adobe.com/x" in body[:64] or b"<x:xmpmeta" in body):
            found += xmp_findings(body.partition(b"\x00")[2], "JPEG:XMP")
        elif marker == 0xEB:
            found.append(_c2pa("JPEG:APP11", size))
        elif marker == 0xED:
            found.append(_finding("JPEG:IPTC", f"IPTC / Photoshop resources ({size} bytes)",
                                  "strip", "personal", "warning"))
        elif marker == 0xFE:
            found.append(_finding("JPEG:comment", preview(body), "strip", "personal", "warning"))
        elif 0xE0 <= marker <= 0xEF:
            name = preview(body[:16].split(b"\x00")[0].decode("latin-1"))
            found.append(_finding(f"JPEG:APP{marker - 0xE0}", f"{name or 'data'} ({size} bytes)",
                                  "strip", "tag", "warning"))
        else:
            rest += seg
    if end < len(data):
        found.append(_trailing("JPEG", data[end:]))
    if orientation > 1:
        exif = b"Exif\x00\x00" + orientation_exif(orientation)
        head += b"\xff\xe1" + struct.pack(">H", len(exif) + 2) + exif
    return bytes(head + rest), found


# --- WebP ----------------------------------------------------------------

def _scrub_webp(data: bytes) -> Scrubbed:
    found: List[Finding] = []
    total = min(len(data), struct.unpack_from("<I", data, 4)[0] + 8)
    chunks, off, orientation = [], 12, 1
    while off + 8 <= total:
        ctype, length = struct.unpack_from("<4sI", data, off)
        body = data[off + 8: off + 8 + length]
        if len(body) < length:
            raise ValueError("WebP is truncated")
        if ctype in WEBP_KEEP:
            chunks.append((ctype, body))
        elif ctype == b"EXIF":
            orientation = exif_orientation(load_exif(body))
            if body == orientation_exif(orientation):
                found.append(_finding("WebP:orientation", str(orientation), "keep", "image"))
            else:
                found += exif_findings(body, "WebP:EXIF")
        elif ctype == b"XMP ":
            found += xmp_findings(body, "WebP:XMP")
        elif ctype == b"C2PA":
            found.append(_c2pa("WebP:C2PA", length))
        else:
            found.append(_finding(f"WebP:{preview(ctype.decode('latin-1'))}",
                                  f"unknown chunk ({length} bytes)", "strip", "tag", "warning"))
        off += 8 + length + (length & 1)
    if off < len(data):
        found.append(_trailing("WebP", data[off:]))
    extended = bool(chunks) and chunks[0][0] == b"VP8X"
    if extended:
        flags = chunks[0][1][0] & ~0x0C
        if orientation > 1:
            flags |= 0x08
            chunks.append((b"EXIF", orientation_exif(orientation)))
        chunks[0] = (b"VP8X", bytes([flags]) + chunks[0][1][1:])
    out = b"".join(c + struct.pack("<I", len(b)) + b + b"\x00" * (len(b) & 1)
                   for c, b in chunks)
    return b"RIFF" + struct.pack("<I", len(out) + 4) + b"WEBP" + out, found


# --- GIF -----------------------------------------------------------------

def _scrub_gif(data: bytes) -> Scrubbed:
    found: List[Finding] = []

    def blocks(pos):
        while data[pos]:
            pos += data[pos] + 1
        return pos + 1

    try:
        off = 13 + (3 << ((data[10] & 7) + 1) if data[10] & 0x80 else 0)
        out = bytearray(data[:off])
        while data[off] != 0x3B:
            start = off
            if data[off] == 0x2C:
                flags = data[off + 9]
                off = blocks(off + 11 + (3 << ((flags & 7) + 1) if flags & 0x80 else 0))
                out += data[start:off]
            elif data[off] == 0x21:
                label = data[off + 1]
                off = blocks(off + 2)
                app = data[start + 3: start + 14]
                if label == 0xFE:
                    found.append(_finding("GIF:comment", preview(data[start + 3: off - 1].decode("latin-1")),
                                          "strip", "personal", "warning"))
                elif label == 0xFF and app not in (b"NETSCAPE2.0", b"ANIMEXTS1.0"):
                    if app == b"XMP DataXMP":
                        found += xmp_findings(data[start + 14: off], "GIF:XMP")
                    else:
                        found.append(_finding(f"GIF:app:{preview(app.decode('latin-1'))}",
                                              f"{off - start} bytes", "strip", "tag", "warning"))
                else:
                    out += data[start:off]
            else:
                raise ValueError("GIF block structure is damaged")
        out.append(0x3B)
    except IndexError:
        raise ValueError("GIF is truncated") from None
    if off + 1 < len(data):
        found.append(_trailing("GIF", data[off + 1:]))
    return bytes(out), found


# --- TIFF ----------------------------------------------------------------

# Tags needed to decode pixels. Everything else is descriptive and is removed.
TIFF_KEEP = ({254, 255, 256, 257, 258, 259, 262, 263, 264, 265, 266, 273, 274, 277, 278,
              279, 280, 281, 282, 283, 284, 290, 291, 292, 293, 296, 297, 301, 317, 318,
              319, 320, 321, 322, 323, 324, 325, 330, 332, 334, 336, 338, 339, 340, 341,
              342, 347, 529, 530, 531, 532, 34675, 32995, 32996, 32997, 32998, 50674}
             | set(range(512, 522)))
_TIFF_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4,
              12: 8, 13: 4, 16: 8, 17: 8, 18: 8}
_GEO_TAGS = {33550, 33922, 34264, 34735, 34736, 34737}


def _scrub_tiff(data: bytes) -> Scrubbed:
    from PIL import ExifTags, TiffTags

    bo = "<" if data[:2] == b"II" else ">"
    big = struct.unpack_from(bo + "H", data, 2)[0] == 43
    esize, cfmt, csize, pfmt, psize = (20, "Q", 8, "Q", 8) if big else (12, "H", 2, "I", 4)
    out, found = bytearray(data), []
    keep, drop, seen = [], [], set()

    def ints(typ, count, pos):
        fmt = {1: "B", 3: "H", 4: "I", 13: "I", 16: "Q", 18: "Q"}.get(typ)
        return list(struct.unpack_from(f"{bo}{count}{fmt}", data, pos)) if fmt else []

    def walk(pos, removing):
        while pos:
            if pos in seen:
                return
            seen.add(pos)
            count = struct.unpack_from(bo + cfmt, data, pos)[0]
            table = pos + csize
            after = table + count * esize
            nxt = struct.unpack_from(bo + pfmt, data, after)[0]
            kept, values = [], {}
            for i in range(count):
                entry = data[table + i * esize: table + (i + 1) * esize]
                tag, typ = struct.unpack_from(bo + "HH", entry)
                n = struct.unpack_from(bo + pfmt, entry, 4)[0]
                size = _TIFF_SIZE.get(typ, 1) * n
                inline = size <= psize
                vpos = (table + i * esize + 4 + psize if inline
                        else struct.unpack_from(bo + pfmt, entry, 4 + psize)[0])
                if vpos + size > len(data):
                    raise ValueError("TIFF is truncated")
                if removing or tag not in TIFF_KEEP:
                    if not inline:
                        drop.append((vpos, vpos + size))
                    if tag in (34665, 34853, 40965):
                        for sub in ints(typ, n, vpos):
                            walk(sub, True)
                    if removing:
                        continue
                    name = TiffTags.lookup(tag).name
                    if name == "unknown":
                        name = ExifTags.TAGS.get(tag, f"0x{tag:04X}")
                    loc = tag == 34853 or tag in _GEO_TAGS
                    raw = data[vpos: vpos + min(size, 4000)]
                    value = (raw.split(b"\x00")[0].decode("utf-8", "replace") if typ == 2
                             else f"{size} bytes")
                    found.append(_finding(f"TIFF:{name}", preview(value), "strip",
                                          "location" if loc else "personal",
                                          "critical" if loc else "warning"))
                else:
                    kept.append(entry)
                    if not inline:
                        keep.append((vpos, vpos + size))
                    if tag in (273, 279, 324, 325, 513, 514):
                        values[tag] = ints(typ, n, vpos)
                    if tag == 330:
                        for sub in ints(typ, n, vpos):
                            walk(sub, False)
            if removing:
                drop.append((pos, after + psize))
            else:
                keep.append((pos, after + psize))
                for o, c in ((273, 279), (324, 325), (513, 514)):
                    keep.extend((a, a + b) for a, b in zip(values.get(o, []), values.get(c, [])))
                table_bytes = (struct.pack(bo + cfmt, len(kept)) + b"".join(kept)
                               + struct.pack(bo + pfmt, nxt))
                out[pos: after + psize] = table_bytes.ljust(after + psize - pos, b"\x00")
            pos = nxt

    try:
        walk(struct.unpack_from(bo + pfmt, data, 8 if big else 4)[0], False)
    except struct.error:
        raise ValueError("TIFF is truncated") from None

    # Blank the removed values, never touching bytes shared with kept data.
    keep.sort()
    for start, end in drop:
        for a, b in keep:
            if b <= start:
                continue
            if a >= end:
                break
            if a > start:
                out[start:a] = bytes(a - start)
            start = max(start, b)
        if start < end:
            out[start:end] = bytes(end - start)
    return bytes(out), found


# --- BMP / dispatch --------------------------------------------------------

def _scrub_bmp(data: bytes) -> Scrubbed:
    declared, offset = struct.unpack_from("<I4xI", data, 2)
    if len(data) < 54 or struct.unpack_from("<I", data, 14)[0] < 40:
        return data, []
    w, h, _, bpp, comp, size = struct.unpack_from("<iiHHII", data, 18)
    need = offset + (size if comp else ((w * bpp + 31) // 32) * 4 * abs(h))
    if need <= declared < len(data):     # only trust a consistent size field
        return data[:declared], [_trailing("BMP", data[declared:])]
    return data, []


def sniff(data: bytes) -> str:
    """Identify an image by content, since extensions are often wrong."""
    if data.startswith(PNG_SIGNATURE):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if data[:4] in (b"II*\x00", b"MM\x00*", b"II+\x00", b"MM\x00+"):
        return "tiff"
    if data[:2] == b"BM":
        return "bmp"
    if data[4:8] == b"ftyp":
        return "heif"
    return ""


def _scrub_heif(data: bytes) -> Scrubbed:
    from . import isobmff

    buf = bytearray(data)
    return buf, isobmff.scrub(buf, write=True)     # type: ignore[return-value]


_SCRUBBERS: dict[str, Callable[[bytes], Scrubbed]] = {
    "png": _scrub_png, "jpeg": _scrub_jpeg, "webp": _scrub_webp, "gif": _scrub_gif,
    "tiff": _scrub_tiff, "bmp": _scrub_bmp, "heif": _scrub_heif,
}


def scrub_bytes(data: bytes) -> Optional[Scrubbed]:
    """Losslessly scrub image bytes; None when the format is not recognised."""
    scrub = _SCRUBBERS.get(sniff(data))
    if scrub is None:
        return None
    clean, found = scrub(data)
    return bytes(clean), found


# --- transform ladder ------------------------------------------------------

def _psnr(a: Image.Image, b: Image.Image) -> float:
    import math

    hist = ImageChops.difference(a.convert("RGB"), b.convert("RGB")).histogram()
    mse = sum(v * ((i % 256) ** 2) for i, v in enumerate(hist)) / (a.size[0] * a.size[1] * 3)
    return float("inf") if mse == 0 else 10 * math.log10(255.0 ** 2 / mse)


def _resample(im: Image.Image, factor: float) -> Image.Image:
    w, h = im.size
    small = im.resize((max(1, round(w * factor)), max(1, round(h * factor))), Image.LANCZOS)
    return small.resize((w, h), Image.LANCZOS)


def _noise(im: Image.Image, sigma: float) -> Image.Image:
    gray = Image.effect_noise(im.size, max(1.0, sigma * 4))      # centred on 128
    return ImageChops.add(im, Image.merge("RGB", (gray, gray, gray)), 1, -128)


def _color_jitter(im: Image.Image, pct: float, seed: int) -> Image.Image:
    import random

    rnd = random.Random(seed)
    for enhancer in (ImageEnhance.Contrast, ImageEnhance.Brightness, ImageEnhance.Color):
        im = enhancer(im).enhance(1 + rnd.uniform(-pct, pct))
    return im


def _micro_crop(im: Image.Image, max_px: int, seed: int) -> Image.Image:
    import random

    rnd = random.Random(seed)
    w, h = im.size
    max_px = min(max_px, (min(w, h) - 1) // 4)
    left, top, right, bottom = (rnd.randint(0, max_px) for _ in range(4))
    return im.crop((left, top, w - right, h - bottom)).resize((w, h), Image.LANCZOS)


def _transform(data: bytes, level: int, seed: int):
    """Re-encode in the same format. None when that would lose content."""
    with Image.open(io.BytesIO(data)) as im:
        fmt, icc = im.format, im.info.get("icc_profile")
        if (fmt not in ("JPEG", "PNG", "WEBP") or getattr(im, "n_frames", 1) > 1
                or im.mode not in ("1", "L", "LA", "P", "RGB", "RGBA")):
            return None
        im.load()
        src = ImageOps.exif_transpose(im)
        has_alpha = src.mode in ("LA", "RGBA") or "transparency" in src.info
        src = src.convert("RGBA" if has_alpha else "RGB")
    alpha = src.getchannel("A") if has_alpha else None
    base = im = src.convert("RGB")
    if level == 2:
        im = _noise(_resample(im, 0.97), 0.8)
    elif level == 3:
        im = _noise(_color_jitter(_resample(_micro_crop(im, 2, seed), 0.96), 0.015, seed), 1.2)
    if alpha is not None:
        im.putalpha(alpha)
    quality = {1: 97, 2: 90, 3: 88}[level]
    opts = {"JPEG": {"quality": quality, "subsampling": 1, "optimize": True},
            "WEBP": {"quality": quality, "method": 6},
            "PNG": {"optimize": True}}[fmt]
    buf = io.BytesIO()
    im.save(buf, fmt, icc_profile=icc, exif=b"", **opts)
    with Image.open(io.BytesIO(buf.getvalue())) as result:
        psnr = _psnr(base, result)
    return buf.getvalue(), psnr


# --- engine entry point ----------------------------------------------------

def process(path: str | Path, write: bool = False, level: int = 0, seed: int = 0) -> List[Finding]:
    if level not in _LEVELS:
        raise ValueError(f"level must be one of {_LEVELS}")
    path = Path(path)
    data = path.read_bytes()
    if not data:
        raise ValueError("file is empty")
    result = scrub_bytes(data)
    if result is None:
        raise ValueError("not a recognised image (content does not match any supported format)")
    clean, found = result
    if level:
        transformed = _transform(clean, level, seed)
        if transformed is None:
            found.append(_finding("image:level", f"level {level} re-encode not available for this "
                                  "image type; metadata is stripped losslessly", "review", "image"))
        else:
            clean, psnr = transformed
            note = "identical pixels" if psnr == float("inf") else f"PSNR {psnr:.1f} dB"
            found.append(_finding("image:level", f"re-encoded at level {level} ({note})",
                                  "set", "image"))
    if write:
        path.write_bytes(clean)
    return found
