import io
import struct
import wave

import pytest
from helpers import clean, ffmpeg, jpeg_bytes, leaks, media_hash, needs_ffmpeg, riff

from metascrub.core import service
from metascrub.engines.audio import AudioOptions, Credits


def wav_bytes(extra=b""):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(8000)
        w.writeframes(bytes(range(200)) * 4)
    body = buf.getvalue()[8:] + extra
    return b"RIFF" + struct.pack("<I", len(body)) + body


def frames(path):
    with wave.open(str(path)) as w:
        return w.readframes(w.getnframes())


def values(path):
    return {f.key: f.value for f in service.inspect(path).findings}


def test_wav_info_and_hidden_chunks(tmp_path):
    info = riff(b"ICMT", b"SECRET\0") + riff(b"IART", "Café".encode("latin-1") + b"\0")
    p = tmp_path / "a.wav"
    p.write_bytes(wav_bytes(riff(b"LIST", b"INFO" + info) + riff(b"bext", b"SECRET host")
                            + riff(b"id3 ", b"SECRET") + riff(b"C2PA", b"SECRET")))
    before = frames(p)
    clean(p)
    assert frames(p) == before
    assert values(p)["WAV:IART"] == "Café"
    assert "Café".encode("latin-1") in p.read_bytes()          # original encoding kept


def test_wav_credits(tmp_path):
    p = tmp_path / "a.wav"
    p.write_bytes(wav_bytes())
    opts = AudioOptions(credits=Credits(artist="New", title="T"))
    assert service.sanitize(p, audio_opts=opts).sanitized
    assert values(p)["WAV:IART"] == "New"
    frames(p)
    assert not service.sanitize(p, audio_opts=opts).sanitized   # idempotent


def test_signature_matches_whole_words():
    o = AudioOptions(extra_signatures=["acme"])
    for text in ("made with Suno", "suno.com/song/1", "Lavf60.3.100", "by ACME!", "UDIO_v2"):
        assert o.matches_signature(text), text
    for text in ("Studio Audio", "Sunoco", "naiva"):
        assert not o.matches_signature(text), text


def mp3(tmp_path, version="4"):
    p = tmp_path / "a.mp3"
    ffmpeg("-f", "lavfi", "-i", "sine=duration=1", "-id3v2_version", version, "-metadata", "title=Song",
           "-metadata", "artist=Band", "-metadata", "comment=SECRET", "-write_id3v1", "1", p)
    return p


@needs_ffmpeg
@pytest.mark.parametrize("version", ["3", "4"])
def test_mp3_all_tag_kinds(tmp_path, version):
    from mutagen.apev2 import APEv2
    from mutagen.id3 import APIC, ID3, PRIV, TOFN, UFID
    p = mp3(tmp_path, version)
    tags = ID3(p)
    tags.add(APIC(mime="image/jpeg", type=3, data=jpeg_bytes()))
    tags.add(PRIV(owner="SECRET", data=b"x"))
    tags.add(UFID(owner="SECRET", data=b"x"))
    tags.add(TOFN(encoding=3, text=["/home/SECRET/a.flp"]))
    tags.save(p, v2_version=int(version))
    ape = APEv2()
    ape["Comment"] = "SECRET"
    ape.save(p)
    before = media_hash(p, "-map", "0:a")
    clean(p)
    assert media_hash(p, "-map", "0:a") == before
    tags = ID3(p)
    assert str(tags["TIT2"]) == "Song" and str(tags["TPE1"]) == "Band"
    assert p.read_bytes()[3] == int(version)
    assert b"APETAGEX" not in p.read_bytes() and p.read_bytes()[-128:-125] != b"TAG"


@needs_ffmpeg
def test_mp3_flagged_title_is_not_called_clean(tmp_path):
    p = mp3(tmp_path)
    opts = AudioOptions(credits=Credits(title="My song (Suno)"))
    service.sanitize(p, audio_opts=opts)
    assert [f.action for f in service.verify(p).findings] == ["flag"]
    service.sanitize(p, audio_opts=AudioOptions(credits=Credits(title="My song")))
    assert service.verify(p).findings == []


@needs_ffmpeg
@pytest.mark.parametrize("ext,codec", [("flac", "flac"), ("ogg", "libvorbis"), ("opus", "libopus"), ("m4a", "aac")])
def test_other_audio(tmp_path, ext, codec):
    p = tmp_path / f"a.{ext}"
    ffmpeg("-f", "lavfi", "-i", "sine=duration=1", "-c:a", codec, "-metadata", "title=Song",
           "-metadata", "comment=SECRET", "-metadata", "creation_time=2026-01-02T03:04:05Z", p)
    if ext == "flac":
        from mutagen.flac import FLAC, Picture
        f = FLAC(p)
        pic = Picture()
        pic.data, pic.mime = jpeg_bytes(), "image/jpeg"
        f.add_picture(pic)
        f.save()
    if ext == "m4a":
        from mutagen.mp4 import MP4
        f = MP4(p)
        f["apID"] = "SECRET@example.com"
        f["----:com.apple.iTunes:X"] = [b"SECRET"]
        f.save()
    before = media_hash(p, "-map", "0:a")
    clean(p)
    assert media_hash(p, "-map", "0:a") == before
    assert "Song" in values(p).values()
    opts = AudioOptions(credits=Credits(artist="Band"))
    assert service.sanitize(p, audio_opts=opts).error is None
    assert "Band" in values(p).values()
    assert media_hash(p, "-map", "0:a") == before


@needs_ffmpeg
def test_keep_cover_art(tmp_path):
    from mutagen.id3 import APIC, ID3
    p = mp3(tmp_path)
    tags = ID3(p)
    tags.add(APIC(mime="image/png", type=3, data=b"png"))
    tags.save(p)
    opts = AudioOptions(remove_cover_art=False)
    service.sanitize(p, audio_opts=opts)
    assert ID3(p).getall("APIC") and service.verify(p, opts).findings == []


@needs_ffmpeg
@pytest.mark.parametrize("ext,flags", [("mp4", ()), ("mov", ()), ("mov", ("-movflags", "use_metadata_tags")),
                                       ("mp4", ("-movflags", "+faststart")),
                                       ("mp4", ("-movflags", "frag_keyframe+empty_moov"))])
def test_video(tmp_path, ext, flags):
    p = tmp_path / f"v.{ext}"
    ffmpeg("-f", "lavfi", "-i", "testsrc=duration=1:size=64x64:rate=10", "-f", "lavfi", "-i", "sine=duration=1",
           "-metadata", "location=+44.4250+026.1000/", "-metadata", "comment=SECRET", "-metadata", "title=SECRET",
           "-metadata", "com.apple.quicktime.location.ISO6709=+44.4250+026.1000/",
           "-metadata", "creation_time=2026-01-02T03:04:05Z", *flags, p)
    found = service.inspect(p)
    assert any(f.key == "MP4:GPS" and "+44.42" in f.value for f in found.findings)
    assert any("2026-01-02" in f.value for f in found.findings)
    before, size = media_hash(p), p.stat().st_size
    clean(p)
    assert media_hash(p) == before
    assert p.stat().st_size == size and b"+44.4250" not in p.read_bytes() and b"loci" not in p.read_bytes()
    assert b"FFMP" not in p.read_bytes()


@needs_ffmpeg
def test_telemetry_track_samples_are_destroyed(tmp_path):
    p = tmp_path / "v.mp4"
    ffmpeg("-f", "lavfi", "-i", "testsrc=duration=1:size=64x64:rate=10", "-f", "lavfi", "-i", "sine=duration=1",
           "-metadata", "comment=SECRET", p)
    video = media_hash(p, "-map", "0:v")
    data = bytearray(p.read_bytes())
    at = data.index(b"soun", data.index(b"hdlr", data.index(b"vmhd")))
    data[at:at + 4] = b"meta"              # what GoPro / iPhone telemetry looks like
    p.write_bytes(data)
    mdat = data.index(b"mdat")
    zeros = p.read_bytes()[mdat:].count(0)
    assert any(f.key == "MP4:telemetry-track" for f in service.inspect(p).findings)
    clean(p)
    assert media_hash(p, "-map", "0:v") == video
    assert p.read_bytes()[mdat:].count(0) > zeros + 2000


def test_truncated_video_is_an_error(tmp_path):
    p = tmp_path / "v.mp4"
    p.write_bytes(b"\0\0\0\x10ftypisom\0\0\0\0" + b"\0\0\xff\xffmoov" + b"x" * 20)
    assert service.sanitize(p).error
    assert not leaks(p)
