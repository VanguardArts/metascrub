"""Audio engine — MP3, WAV, FLAC, Ogg Vorbis/Opus and M4A metadata hygiene.

Never re-encodes: the encoded audio is compared before and after every rewrite.
Ordinary release credits (title, artist, album, track number …) are kept and
can be overridden; everything else — comments, lyrics, URLs, C2PA manifests,
encoder fingerprints, purchase account ids, private frames, cover art — goes.
"""
from __future__ import annotations

import io
import re
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from ..core.model import Finding
from . import _finding, preview

DEFAULT_SIGNATURES = [
    "suno", "udio", "stable audio", "mubert", "boomy", "aiva", "soundraw",
    "made with", "c2pa", "content credentials", "lavf",
]

CREDIT_FIELDS = ("title", "artist", "album_artist", "album", "year", "genre",
                 "composer", "label", "copyright")

# credit -> tag name, per container
_ID3 = {"title": "TIT2", "artist": "TPE1", "album_artist": "TPE2", "album": "TALB",
        "year": "TDRC", "genre": "TCON", "composer": "TCOM", "label": "TPUB",
        "copyright": "TCOP"}
_RIFF = {"title": "INAM", "artist": "IART", "album": "IPRD", "year": "ICRD",
         "genre": "IGNR", "copyright": "ICOP", "composer": "IENG"}
_VORBIS = {"title": "title", "artist": "artist", "album_artist": "albumartist",
           "album": "album", "year": "date", "genre": "genre", "composer": "composer",
           "label": "organization", "copyright": "copyright"}
_MP4 = {"title": "©nam", "artist": "©ART", "album_artist": "aART", "album": "©alb",
        "year": "©day", "genre": "©gen", "composer": "©wrt", "copyright": "cprt"}

# harmless, functional tags kept alongside the credits
_ID3_KEEP = {"TRCK", "TPOS", "TBPM", "TKEY", "TLAN", "TLEN", "TSRC", "TCMP", "TIT1",
             "TIT3", "TPE3", "TPE4", "RVA2", "CHAP", "CTOC"}
_RIFF_KEEP = {"ITRK", "IPRT"}
_VORBIS_KEEP = {"tracknumber", "tracktotal", "totaltracks", "discnumber", "disctotal",
                "totaldiscs", "isrc", "bpm", "compilation", "waveformatextensible_channel_mask",
                "r128_track_gain", "r128_album_gain"}
_MP4_KEEP = {"trkn", "disk", "tmpo", "cpil", "pgap", "gnre"}
_WAV_KEEP = {b"fmt ", b"data", b"fact", b"cue ", b"smpl", b"inst", b"plst", b"wavl", b"slnt"}


@dataclass
class Credits:
    title: Optional[str] = None
    artist: Optional[str] = None
    album_artist: Optional[str] = None
    album: Optional[str] = None
    year: Optional[str] = None
    genre: Optional[str] = None
    composer: Optional[str] = None
    label: Optional[str] = None
    copyright: Optional[str] = None

    def values(self) -> Dict[str, str]:
        out = {f: getattr(self, f) for f in CREDIT_FIELDS if getattr(self, f)}
        if "artist" in out:
            out.setdefault("album_artist", out["artist"])
        return out


@dataclass
class AudioOptions:
    credits: Credits = field(default_factory=Credits)
    remove_cover_art: bool = True
    remove_unset_credits: bool = False
    extra_signatures: List[str] = field(default_factory=list)

    def signatures(self) -> List[str]:
        return [s.lower() for s in DEFAULT_SIGNATURES + self.extra_signatures]

    def matches_signature(self, text: str) -> bool:
        # Whole words only: "udio" must not fire on "Studio Audio".
        t = text.lower()
        return any(re.search(rf"(?<![^\W\d_]){re.escape(s)}(?![^\W\d_])", t)
                   for s in self.signatures())


class _Policy:
    """Decides what happens to each tag, uniformly across containers."""

    def __init__(self, opts: AudioOptions, prefix: str, credit_map: Dict[str, str], keep):
        self.opts, self.prefix, self.keep = opts, prefix, keep
        self.credit_tags = set(credit_map.values())
        self.set = {credit_map[k]: v for k, v in opts.credits.values().items() if k in credit_map}
        self.found: List[Finding] = []

    def strips(self, tag: str, value: str, label: str = "", art: bool = False) -> bool:
        key = f"{self.prefix}:{label or tag}"
        if art:
            strip, kind = self.opts.remove_cover_art, "personal"
        elif tag in self.set:
            if self.set[tag] == value:
                self.found.append(_finding(key, preview(value), "keep", "tag"))
                del self.set[tag]
                return False
            strip, kind = True, "tag"
        elif tag in self.credit_tags:
            strip, kind = self.opts.remove_unset_credits, "tag"
        else:
            strip, kind = tag not in self.keep, "personal"
        signed = not art and self.opts.matches_signature(f"{tag} {value}")
        if strip:
            self.found.append(_finding(key, preview(value), "strip",
                                       "provenance" if signed else kind,
                                       "critical" if signed else "warning"))
        else:
            self.found.append(_finding(key, preview(value), "flag" if signed else "keep",
                                       "provenance" if signed else "tag",
                                       "critical" if signed else "info"))
        return strip

    def extra(self, label: str, value: str, severity: str = "warning", kind: str = "personal"):
        self.found.append(_finding(f"{self.prefix}:{label}", preview(value), "strip", kind, severity))

    def finish(self) -> List[Finding]:
        self.found += [_finding(f"{self.prefix}:{t}", preview(v), "set", "tag")
                       for t, v in self.set.items()]
        return self.found


# --- MP3 -----------------------------------------------------------------

def _mp3_span(data: bytes) -> Tuple[int, int, List[str]]:
    """(start, end) of the MPEG audio, plus the names of legacy trailing tags."""
    start, end, tail = 0, len(data), []
    while data[start: start + 3] == b"ID3" and start + 10 <= end:
        size = 0
        for b in data[start + 6: start + 10]:
            size = size << 7 | b & 127
        start += 10 + size + (10 if data[start + 5] & 0x10 else 0)
    if start > end:
        raise ValueError("ID3 tag is truncated")
    while True:
        if end - start >= 128 and data[end - 128: end - 125] == b"TAG":
            end -= 128
            tail.append("ID3v1")
        elif end - start >= 32 and data[end - 32: end - 24] == b"APETAGEX":
            size, _, flags = struct.unpack_from("<III", data, end - 20)
            size += 32 if flags & 0x80000000 else 0
            if size > end - start:
                break
            end -= size
            tail.append("APEv2")
        elif data[end - 9: end] == b"LYRICS200" and data[end - 15: end - 9].isdigit():
            size = int(data[end - 15: end - 9]) + 15
            if size > end - start:
                break
            end -= size
            tail.append("Lyrics3")
        else:
            break
    return start, end, tail


def _id3_text(frame) -> str:
    data = getattr(frame, "data", None)
    if isinstance(data, bytes):
        what = getattr(frame, "mime", "") or getattr(frame, "owner", "") or "binary"
        return f"{what} ({len(data)} bytes)"
    if getattr(frame, "url", None):
        return frame.url
    text = getattr(frame, "text", None)
    if isinstance(text, list):
        return "; ".join(str(t) for t in text)
    return str(text if text is not None else frame)


def _process_mp3(path: Path, opts: AudioOptions, write: bool) -> List[Finding]:
    from mutagen import id3

    data = path.read_bytes()
    start, end, tail = _mp3_span(data)
    audio = data[start:end]
    if b"\xff" not in audio[:65536]:
        raise ValueError("no MPEG audio found")
    try:
        tags = id3.ID3(io.BytesIO(data))
    except id3.ID3NoHeaderError:
        tags = id3.ID3()
    policy = _Policy(opts, "ID3", _ID3, _ID3_KEEP)
    for key in sorted(tags.keys()):
        frame = tags[key]
        if policy.strips(frame.FrameID, _id3_text(frame), label=key, art=frame.FrameID == "APIC"):
            del tags[key]
    for unknown in tags.unknown_frames:
        policy.extra("unknown", f"unrecognised frame ({len(unknown)} bytes)")
    tags.unknown_frames = []
    for name in tail:
        policy.extra(name, "legacy tag at end of file")
    if write:
        for tag, value in policy.set.items():
            tags.add(getattr(id3, tag)(encoding=3, text=[value]))
        head = b""
        if tags:
            v23 = tags.version[:2] == (2, 3)     # stay readable by older players
            if v23:
                tags.update_to_v23()
            buf = io.BytesIO()
            tags.save(buf, v1=0, v2_version=3 if v23 else 4, padding=lambda info: 0)
            head = buf.getvalue()
        path.write_bytes(head + audio)
    return policy.finish()


# --- WAV -----------------------------------------------------------------

def _parse_chunks(data: bytes) -> List[Tuple[bytes, bytes]]:
    if data[:4] in (b"RF64", b"BW64"):
        raise ValueError("64-bit WAV (RF64) is not supported")
    if data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise ValueError("not a RIFF/WAVE file")
    chunks, pos = [], 12
    while pos + 8 <= len(data):
        cid, size = struct.unpack_from("<4sI", data, pos)
        chunks.append((cid, data[pos + 8: pos + 8 + size]))
        pos += 8 + size + (size & 1)
    return chunks


def _pack_chunk(cid: bytes, body: bytes) -> bytes:
    return cid + struct.pack("<I", len(body)) + body + b"\x00" * (len(body) & 1)


def _process_wav(path: Path, opts: AudioOptions, write: bool) -> List[Finding]:
    chunks = _parse_chunks(path.read_bytes())
    if not any(cid == b"data" for cid, _ in chunks):
        raise ValueError("WAV has no audio data")
    policy = _Policy(opts, "WAV", _RIFF, _RIFF_KEEP)
    out: List[Tuple[bytes, bytes]] = []
    info = b""
    for cid, body in chunks:
        name = preview(cid.decode("latin-1")).strip()
        if cid == b"LIST" and body[:4] == b"INFO":
            pos = 4
            while pos + 8 <= len(body):
                code, size = struct.unpack_from("<4sI", body, pos)
                raw = body[pos + 8: pos + 8 + size]
                text = raw.rstrip(b"\x00")
                try:
                    value = text.decode("utf-8")
                except UnicodeDecodeError:
                    value = text.decode("latin-1")
                if not policy.strips(code.decode("latin-1"), value):
                    info += _pack_chunk(code, raw)       # original bytes, original encoding
                pos += 8 + size + (size & 1)
        elif cid in _WAV_KEEP or (cid == b"LIST" and body[:4] == b"adtl"):
            policy.found.append(_finding(f"WAV:chunk:{name}", f"{len(body)} bytes", "keep", "audio"))
            out.append((cid, body))
        elif cid in (b"JUNK", b"junk", b"FLLR", b"PAD ") and not any(body):
            out.append((cid, body))
        else:
            label = {"bext": "broadcast info (originator, date, history)",
                     "iXML": "production metadata", "_PMX": "XMP packet", "id3": "embedded ID3 tag",
                     "ID3": "embedded ID3 tag", "C2PA": "C2PA manifest"}.get(name, "data")
            c2pa = cid == b"C2PA"
            policy.extra(f"chunk:{name}", f"{label} ({len(body)} bytes)",
                         "critical" if c2pa else "warning", "provenance" if c2pa else "personal")
    if write:
        for code, value in policy.set.items():
            info += _pack_chunk(code.encode(), value.encode("utf-8") + b"\x00")
        if info:
            at = next((i + 1 for i, (c, _) in enumerate(out) if c == b"fmt "), 0)
            out.insert(at, (b"LIST", b"INFO" + info))
        payload = b"WAVE" + b"".join(_pack_chunk(c, b) for c, b in out)
        path.write_bytes(b"RIFF" + struct.pack("<I", len(payload)) + payload)
    return policy.finish()


# --- FLAC / Ogg ------------------------------------------------------------

def _vorbis(tags, policy: _Policy) -> None:
    for key in sorted({k.lower() for k in tags.keys()}):
        value = "; ".join(tags[key])
        art = key in ("metadata_block_picture", "coverart")
        if key.startswith("replaygain_"):
            policy.found.append(_finding(f"{policy.prefix}:{key}", preview(value), "keep", "tag"))
        elif policy.strips(key, f"embedded image ({len(value)} bytes)" if art else value, art=art):
            del tags[key]
    if tags.vendor:
        policy.extra("encoder", tags.vendor, "info", "provenance")


def _set_vorbis(tags, policy: _Policy) -> None:
    tags.vendor = ""
    for key, value in policy.set.items():
        tags[key] = [value]


def _flac_audio(data: bytes) -> bytes:
    pos = data.index(b"fLaC") + 4
    while True:
        head = data[pos]
        pos += 4 + int.from_bytes(data[pos + 1: pos + 4], "big")
        if head & 0x80:
            return data[pos:]


def _process_flac(path: Path, opts: AudioOptions, write: bool) -> List[Finding]:
    from mutagen.flac import FLAC

    before = path.read_bytes()
    flac = FLAC(path)
    policy = _Policy(opts, "FLAC", _VORBIS, _VORBIS_KEEP)
    if flac.tags is None:
        flac.add_tags()
        flac.tags.vendor = ""
    _vorbis(flac.tags, policy)
    for pic in flac.pictures:
        policy.strips("picture", f"{pic.mime} ({len(pic.data)} bytes)", art=True)
    if opts.remove_cover_art:
        flac.clear_pictures()
    for block in [b for b in flac.metadata_blocks if b.code == 2 or b.code > 6]:
        policy.extra("application", f"application block ({len(block.write())} bytes)")
        flac.metadata_blocks.remove(block)
    if not before.startswith(b"fLaC"):
        policy.extra("ID3", "ID3 tag before the FLAC stream")
    if before[-128:-125] == b"TAG":
        policy.extra("ID3v1", "legacy tag at end of file")
    if write:
        _set_vorbis(flac.tags, policy)
        flac.save(deleteid3=True, padding=lambda info: 0)
        audio = _flac_audio(before)
        if before[-128:-125] == b"TAG":
            audio = audio[:-128]
        if _flac_audio(path.read_bytes()) != audio:
            raise ValueError("audio payload changed (safety check)")
    return policy.finish()


def _process_ogg(path: Path, opts: AudioOptions, write: bool) -> List[Finding]:
    from mutagen import File

    ogg = File(path)
    if ogg is None or not hasattr(ogg.tags, "vendor"):
        raise ValueError("unsupported Ogg stream (only Vorbis, Opus and Ogg FLAC)")
    policy = _Policy(opts, "OGG", _VORBIS, _VORBIS_KEEP)
    _vorbis(ogg.tags, policy)
    if write:
        _set_vorbis(ogg.tags, policy)
        ogg.save(padding=lambda info: 0)
    return policy.finish()


# --- M4A -------------------------------------------------------------------

def _process_m4a(path: Path, opts: AudioOptions, write: bool) -> List[Finding]:
    from mutagen.mp4 import MP4

    from . import isobmff

    mp4 = MP4(path)
    policy = _Policy(opts, "M4A", _MP4, _MP4_KEEP)
    for key in sorted((mp4.tags or {}).keys()):
        value = mp4.tags[key]
        values = value if isinstance(value, list) else [value]
        text = "; ".join(f"{len(v)} bytes" if isinstance(v, bytes) else str(v) for v in values)
        if policy.strips(key, text, art=key == "covr"):
            del mp4.tags[key]
    if write and (policy.set or mp4.tags is not None):
        if mp4.tags is None:
            mp4.add_tags()
        for key, value in policy.set.items():
            mp4.tags[key] = [value]
        mp4.save(padding=lambda info: 0)
    return policy.finish() + isobmff.process(path, write, keep_tags=True)


_PROCESSORS = {".mp3": _process_mp3, ".wav": _process_wav, ".flac": _process_flac,
               ".ogg": _process_ogg, ".oga": _process_ogg, ".opus": _process_ogg,
               ".m4a": _process_m4a}


def process(path: str | Path, write: bool = False,
            opts: Optional[AudioOptions] = None) -> List[Finding]:
    from mutagen import MutagenError

    path = Path(path)
    try:
        return _PROCESSORS[path.suffix.lower()](path, opts or AudioOptions(), write)
    except (MutagenError, IndexError, struct.error) as exc:
        raise ValueError(f"audio file is damaged or not really {path.suffix}: {exc}") from exc
