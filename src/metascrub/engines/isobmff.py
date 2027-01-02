"""ISO base-media engine — MP4 / MOV / M4V / 3GP video and HEIC / AVIF stills.

All edits are same-size and in place: a metadata box becomes a zeroed ``free``
box, a timestamp becomes zero. No byte of media moves, so chunk offsets stay
valid and multi-gigabyte videos never need to be loaded into memory.
"""
from __future__ import annotations

import mmap
import struct
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator, List, NamedTuple

from ..core.model import Finding
from . import _finding, exif_findings, preview, xmp_findings

# uuid boxes that carry DRM / streaming structure rather than metadata
_KEEP_UUIDS = {bytes.fromhex(x) for x in (
    "a2394f525a9b4f14a2446c427c648df4", "8974dbce7be74c5184f97148f9882554",
    "d08a4f1810f34a82b6c832d8aba183d3", "6d1d9b0542d544e680e2141daff757b2",
    "d4807ef2ca3946958e5426cb9e46a79f")}
_XMP_UUID = bytes.fromhex("be7acfcb97a942e89c71999491e3afac")
_C2PA_UUID = bytes.fromhex("d8fec3d61b0e483c92975828877ec481")
_EMPTY_EXIF = b"\x00\x00\x00\x00MM\x00\x2a\x00\x00\x00\x08\x00\x00\x00\x00\x00\x00"
_EMPTY_XMP = b"<x:xmpmeta xmlns:x='adobe:ns:meta/'/>"
_EPOCH = datetime(1904, 1, 1, tzinfo=timezone.utc)


class Box(NamedTuple):
    type: bytes
    start: int
    body: int
    end: int


def boxes(buf, start: int, end: int) -> Iterator[Box]:
    while start + 8 <= end:
        size, btype = struct.unpack_from(">I4s", buf, start)
        body = start + 8
        if size == 1:
            if start + 16 > end:
                raise ValueError("damaged box structure")
            size = struct.unpack_from(">Q", buf, start + 8)[0]
            body = start + 16
        elif size == 0:
            size = end - start
        if size < body - start or start + size > end:
            raise ValueError(f"damaged or truncated box {btype!r}")
        yield Box(btype, start, body, start + size)
        start += size


def _name(btype: bytes) -> str:
    return preview(btype.decode("latin-1").replace("\xa9", "©")) or "?"


def _loci(raw: bytes) -> str:
    """3GPP location box: name, role, then 16.16 fixed-point lon/lat/altitude."""
    try:
        name, _, rest = raw[6:].partition(b"\x00")
        lon, lat = (v / 65536 for v in struct.unpack_from(">ii", rest, 1))
        return f"{lat:+.4f}{lon:+.4f} {name.decode('utf-8', 'replace')}"
    except struct.error:
        return f"{len(raw)} bytes"


class _Scrubber:
    def __init__(self, buf, write: bool, keep_tags: bool):
        self.buf, self.write, self.keep_tags = buf, write, keep_tags
        self.found: List[Finding] = []

    # -- edits --
    def put(self, pos: int, data: bytes):
        if self.write:
            self.buf[pos: pos + len(data)] = data

    def zero(self, start: int, end: int):
        if self.write:
            for pos in range(start, end, 1 << 20):
                self.put(pos, bytes(min(1 << 20, end - pos)))

    def free(self, box: Box):
        self.put(box.start + 4, b"free")
        self.zero(box.body, box.end)

    def add(self, key, value, kind="personal", severity="warning", action="strip"):
        self.found.append(_finding(key, preview(value), action, kind, severity))

    def kids(self, box: Box, skip: int = 0):
        return boxes(self.buf, box.body + skip, box.end)

    def child(self, box: Box, *path: bytes):
        for want in path:
            box = next((b for b in self.kids(box) if b.type == want), None)
            if box is None:
                return None
        return box

    # -- top level --
    def run(self) -> List[Finding]:
        buf = self.buf
        if bytes(buf[4:8]) not in (b"ftyp", b"moov", b"wide", b"mdat", b"free", b"skip"):
            raise ValueError("not an MP4/MOV/HEIF file")
        brands = b""
        for box in boxes(buf, 0, len(buf)):
            t = box.type
            if t == b"ftyp":
                brands = bytes(buf[box.body: box.end])
            elif t == b"moov":
                self.moov(box)
            elif t == b"meta":
                if any(b in brands for b in (b"mif1", b"heic", b"heix", b"avif", b"msf1")):
                    self.heif_items(box)
                else:
                    self.describe_meta(box)
                    self.free(box)
            elif t == b"uuid":
                self.uuid(box)
            elif t in (b"free", b"skip", b"wide"):
                self.padding(box)
            elif t in (b"mpvd", b"udta", b"pnot", b"PICT", b"jumb"):
                self.add(f"MP4:{_name(t)}", "embedded motion-photo video" if t == b"mpvd"
                         else f"{box.end - box.body} bytes", severity="critical")
                self.free(box)
        return self.found

    def uuid(self, box: Box):
        uid = bytes(self.buf[box.body: box.body + 16])
        if uid in _KEEP_UUIDS:
            return
        payload = bytes(self.buf[box.body + 16: min(box.end, box.body + (1 << 20))])
        if uid == _XMP_UUID:
            self.found += xmp_findings(payload, "MP4:XMP")
        elif uid == _C2PA_UUID:
            self.add("MP4:C2PA", f"C2PA / Content Credentials manifest ({box.end - box.body} bytes)",
                     "provenance", "critical")
        else:
            self.add(f"MP4:uuid:{uid.hex()[:8]}", f"vendor data ({box.end - box.body} bytes)", "tag")
        self.free(box)

    def padding(self, box: Box):
        for pos in range(box.body, box.end, 1 << 20):
            if any(self.buf[pos: min(pos + (1 << 20), box.end)]):
                self.add("MP4:padding", f"leftover data in padding ({box.end - box.body} bytes)", "tag")
                self.zero(box.body, box.end)
                return

    # -- moov --
    def times(self, box: Box, label: str):
        wide = self.buf[box.body] == 1
        pos, size = box.body + 4, 16 if wide else 8
        created, modified = struct.unpack_from(">QQ" if wide else ">II", self.buf, pos)
        if created or modified:
            try:
                when = (_EPOCH + timedelta(seconds=created or modified)).strftime("%Y-%m-%d %H:%M:%S UTC")
            except OverflowError:
                when = "set"
            self.add(f"MP4:{label}:created", when)
            self.zero(pos, pos + size)

    def moov(self, moov: Box):
        for box in self.kids(moov):
            if box.type == b"mvhd":
                self.times(box, "movie")
            elif box.type == b"udta":
                self.udta(box)
            elif box.type == b"meta":
                self.describe_meta(box)
                self.free(box)
            elif box.type == b"uuid":
                self.uuid(box)
            elif box.type in (b"free", b"skip"):
                self.padding(box)
            elif box.type == b"trak":
                self.trak(box)

    def trak(self, trak: Box):
        hdlr = self.child(trak, b"mdia", b"hdlr")
        kind = bytes(self.buf[hdlr.body + 8: hdlr.body + 12]) if hdlr else b""
        if kind == b"meta":
            self.add("MP4:telemetry-track", "timed metadata track (GPS / sensor / camera data)",
                     "location", "critical")
            for start, end in self.samples(trak):
                self.zero(start, end)
            self.free(trak)
            return
        if kind in (b"text", b"sbtl", b"subt"):
            self.add("MP4:text-track", "subtitle/text track kept; some drones store GPS here",
                     "location", action="review")
        for box in self.kids(trak):
            if box.type == b"tkhd":
                self.times(box, "track")
            elif box.type == b"udta":
                self.udta(box)
            elif box.type == b"meta":
                self.describe_meta(box)
                self.free(box)
            elif box.type == b"uuid":
                self.uuid(box)
        mdhd = self.child(trak, b"mdia", b"mdhd")
        if mdhd:
            self.times(mdhd, "media")
        if hdlr:
            start = hdlr.body + 24
            if any(self.buf[start: hdlr.end]):
                self.add("MP4:handler-name", bytes(self.buf[start: hdlr.end]).decode("latin-1"),
                         "tag", "info")
                self.zero(start, hdlr.end)
        stsd = self.child(trak, b"mdia", b"minf", b"stbl", b"stsd")
        for entry in self.kids(stsd, 8) if stsd and kind in (b"vide", b"soun") else ():
            pos = entry.start + 20              # which program wrote it, e.g. "FFMP", "appl"
            if pos + 4 <= entry.end and any(self.buf[pos: pos + 4]):
                self.add("MP4:encoder-vendor", bytes(self.buf[pos: pos + 4]).decode("latin-1"),
                         "provenance", "info")
                self.zero(pos, pos + 4)
        if stsd and kind == b"vide":
            for entry in self.kids(stsd, 8):
                pos = entry.start + 50
                if pos + 32 <= entry.end and any(self.buf[pos: pos + 32]):
                    self.add("MP4:encoder", bytes(self.buf[pos + 1: pos + 32]).decode("latin-1"),
                             "provenance", "info")
                    self.zero(pos, pos + 32)

    def samples(self, trak: Box):
        """Byte ranges of every sample in a track, from its sample tables."""
        stbl = self.child(trak, b"mdia", b"minf", b"stbl")
        tables = {b.type: b for b in self.kids(stbl)} if stbl else {}
        stsz, stsc = tables.get(b"stsz"), tables.get(b"stsc")
        stco = tables.get(b"stco") or tables.get(b"co64")
        if not (stsz and stsc and stco):
            raise ValueError("cannot locate telemetry samples to remove them")
        fixed, total = struct.unpack_from(">II", self.buf, stsz.body + 4)
        nchunks = struct.unpack_from(">I", self.buf, stco.body + 4)[0]
        fmt, width = (">Q", 8) if stco.type == b"co64" else (">I", 4)
        nruns = struct.unpack_from(">I", self.buf, stsc.body + 4)[0]
        runs = [struct.unpack_from(">II", self.buf, stsc.body + 8 + i * 12) for i in range(nruns)]
        sample = run = 0
        for chunk in range(1, nchunks + 1):
            while run + 1 < len(runs) and runs[run + 1][0] <= chunk:
                run += 1
            start = pos = struct.unpack_from(fmt, self.buf, stco.body + 8 + (chunk - 1) * width)[0]
            for _ in range(runs[run][1] if runs else 0):
                if sample >= total:
                    break
                pos += fixed or struct.unpack_from(">I", self.buf, stsz.body + 12 + sample * 4)[0]
                sample += 1
            if pos > len(self.buf):
                raise ValueError("telemetry samples point outside the file")
            yield start, pos

    # -- user data --
    def udta(self, udta: Box):
        end = udta.end
        if end - udta.body >= 4 and not any(self.buf[end - 4: end]):
            end -= 4                       # optional QuickTime 32-bit terminator
        try:
            kids = list(boxes(self.buf, udta.body, end))
        except ValueError:
            kids = list(boxes(self.buf, udta.body, udta.end))
        for box in kids:
            if box.type == b"meta" and self.keep_tags:
                continue
            if box.type in (b"free", b"skip"):
                self.padding(box)
                continue
            raw = bytes(self.buf[box.body: min(box.end, box.body + 4000)])
            if box.type == b"meta":
                self.describe_meta(box)
            elif box.type == b"loci":
                self.add("MP4:GPS", _loci(raw), "location", "critical")
            elif box.type == b"\xa9xyz":
                self.add("MP4:GPS", raw[4:].decode("latin-1"), "location", "critical")
            elif box.type[:1] == b"\xa9":
                self.add(f"MP4:{_name(box.type)}", raw[4:].decode("utf-8", "replace"))
            elif box.type == b"XMP_":
                self.found += xmp_findings(raw, "MP4:XMP")
            else:
                self.add(f"MP4:{_name(box.type)}", f"{box.end - box.body} bytes", "tag")
        if kids and not self.keep_tags:
            self.free(udta)
        elif self.keep_tags:
            for box in kids:
                if box.type not in (b"meta", b"free", b"skip"):
                    self.free(box)

    def describe_meta(self, meta: Box):
        """Report iTunes-style and QuickTime key/value metadata."""
        before = len(self.found)
        skip = 0 if bytes(self.buf[meta.body + 4: meta.body + 8]) == b"hdlr" else 4
        try:
            kids = {b.type: b for b in self.kids(meta, skip)}
            keys = []
            if b"keys" in kids:
                keys = [bytes(self.buf[b.body: b.end]).decode("utf-8", "replace")
                        for b in self.kids(kids[b"keys"], 8)]
            for item in self.kids(kids[b"ilst"]) if b"ilst" in kids else ():
                index = int.from_bytes(item.type, "big")
                name = keys[index - 1] if 0 < index <= len(keys) else _name(item.type)
                data = next((b for b in self.kids(item) if b.type == b"data"), None)
                if data is None:
                    continue
                kind = struct.unpack_from(">I", self.buf, data.body)[0]
                raw = bytes(self.buf[data.body + 8: min(data.end, data.body + 4008)])
                loc = "location" in name.lower()
                self.add("MP4:GPS" if "ISO6709" in name else f"MP4:{name}",
                         raw.decode("utf-8", "replace") if kind == 1
                         else f"{data.end - data.body - 8} bytes",
                         "location" if loc else "personal", "critical" if loc else "warning")
        except (ValueError, struct.error):
            pass                            # still removed; only the description is lost
        if len(self.found) == before:
            self.add("MP4:meta", f"metadata box ({meta.end - meta.body} bytes)", "tag")

    # -- HEIF --
    def heif_items(self, meta: Box):
        buf = self.buf
        kids = {b.type: b for b in self.kids(meta, 4)}
        iinf, iloc = kids.get(b"iinf"), kids.get(b"iloc")
        if not iinf or not iloc:
            return
        targets = {}
        for infe in self.kids(iinf, 6 if buf[iinf.body] == 0 else 8):
            version = buf[infe.body]
            if version < 2:
                continue
            id_size = 2 if version == 2 else 4
            pos = infe.body + 4
            item_id = int.from_bytes(buf[pos: pos + id_size], "big")
            pos += id_size + 2
            itype = bytes(buf[pos: pos + 4])
            rest = bytes(buf[pos + 4: infe.end]).split(b"\x00")
            mime = rest[1] if len(rest) > 1 else b""
            if itype == b"Exif":
                targets[item_id] = "exif"
            elif itype == b"mime" and b"rdf+xml" in mime:
                targets[item_id] = "xmp"
            elif itype in (b"mime", b"uri ", b"jumb"):
                targets[item_id] = "other"
        for item_id, ranges in self.iloc(iloc, kids.get(b"idat")):
            what = targets.get(item_id)
            if what is None:
                continue
            raw = b"".join(bytes(buf[a:b]) for a, b in ranges)
            blank = {"exif": _EMPTY_EXIF, "xmp": _EMPTY_XMP}.get(what, b"")
            fill = b" " if what == "xmp" else b"\x00"
            clean = blank.ljust(len(raw), fill) if len(raw) >= len(blank) else bytes(len(raw))
            if raw == clean:
                continue
            if what == "exif":
                skip = int.from_bytes(raw[:4], "big") + 4
                self.found += exif_findings(raw[skip:], "HEIF:EXIF")
            elif what == "xmp":
                self.found += xmp_findings(raw, "HEIF:XMP")
            else:
                self.add("HEIF:item", f"embedded metadata item ({len(raw)} bytes)",
                         "provenance", "critical")
            done = 0
            for a, b in ranges:
                self.put(a, clean[done: done + b - a])
                done += b - a

    def iloc(self, box: Box, idat):
        buf, pos = self.buf, box.body
        version = buf[pos]
        a, b = buf[pos + 4], buf[pos + 5]
        off_size, len_size, base_size = a >> 4, a & 15, b >> 4
        idx_size = b & 15 if version in (1, 2) else 0
        pos += 6

        def take(n):
            nonlocal pos
            if pos + n > box.end:
                raise ValueError("damaged HEIF item table")
            pos += n
            return int.from_bytes(buf[pos - n: pos], "big")

        for _ in range(take(4 if version == 2 else 2)):
            item_id = take(4 if version == 2 else 2)
            method = take(2) & 15 if version in (1, 2) else 0
            take(2)
            base = take(base_size)
            ranges = []
            for _ in range(take(2)):
                take(idx_size)
                start = base + take(off_size)
                length = take(len_size)
                if method == 1 and idat:
                    start += idat.body
                end = start + length if length else len(buf)
                if end > len(buf):
                    raise ValueError("HEIF item points outside the file")
                ranges.append((start, end))
            if method in (0, 1):
                yield item_id, ranges


def scrub(buf, write: bool = False, keep_tags: bool = False) -> List[Finding]:
    """Scan (and with ``write`` blank) metadata in a mutable buffer."""
    try:
        return _Scrubber(buf, write, keep_tags).run()
    except (struct.error, IndexError):
        raise ValueError("damaged or truncated file") from None


def process(path: str | Path, write: bool = False, keep_tags: bool = False) -> List[Finding]:
    if Path(path).stat().st_size < 8:
        raise ValueError("file is empty or truncated")
    with open(path, "r+b" if write else "rb") as fh:
        access = mmap.ACCESS_WRITE if write else mmap.ACCESS_READ
        with mmap.mmap(fh.fileno(), 0, access=access) as buf:
            return scrub(buf, write, keep_tags)
