import io
import struct

import PIL
import pytest
from helpers import ICC, XMP, clean, exif, gradient, jpeg_bytes, leaks, pixels
from PIL import Image, PngImagePlugin

from metascrub.core import service


def keys(path):
    return {f.key: f for f in service.inspect(path).findings}


@pytest.mark.parametrize("progressive", [False, True])
def test_jpeg_written_lossless_with_colour_and_rotation(tmp_path, progressive):
    p = tmp_path / "a.jpg"
    p.write_bytes(jpeg_bytes(orientation=6, progressive=progressive))
    before = pixels(p)
    if int(PIL.__version__.split(".")[0]) >= 11:      # older Pillow cannot write the fixture's GPS
        assert keys(p)["EXIF:GPS"].value == "44.425000, 26.100000"
    clean(p)
    assert pixels(p) == before
    with Image.open(p) as im:
        assert im.info["icc_profile"] == ICC
        assert dict(im.getexif()) == {0x0112: 6}


def test_plain_jpeg_verifies_clean(tmp_path):
    p = tmp_path / "a.jpg"
    gradient().save(p)
    assert service.verify(p).findings == []


def test_jpeg_segments_and_trailing_video(tmp_path):
    data = jpeg_bytes()
    def seg(marker, body):
        return bytes([0xFF, marker]) + struct.pack(">H", len(body) + 2) + body
    extra = (seg(0xE1, b"http://ns.adobe.com/xap/1.0/\0" + XMP) + seg(0xEB, b"JP\0\0c2pa SECRET")
             + seg(0xED, b"Photoshop 3.0\0SECRET") + seg(0xE2, b"MPF\0SECRET"))
    p = tmp_path / "a.jpg"
    p.write_bytes(data[:2] + extra + data[2:] + b"\0\0\0\x18ftypmp42SECRET")
    found = keys(p)
    assert {"JPEG:APP11", "JPEG:IPTC", "JPEG:APP2", "XMP:xmp:CreatorTool"} <= set(found)
    assert "motion photo" in found["JPEG:trailing"].value
    before = pixels(data)
    clean(p)
    assert pixels(p) == before


def test_jpeg_exif_thumbnail_reported(tmp_path):
    thumb = io.BytesIO()
    gradient((16, 16)).save(thumb, "JPEG")
    t = thumb.getvalue()
    ifd0 = struct.pack(">HHHI4sI", 1, 0x0110, 2, 4, b"abc\0", 26)
    ifd1 = struct.pack(">HHHIIHHIII", 2, 0x0201, 4, 1, 56, 0x0202, 4, 1, len(t), 0)
    body = b"Exif\0\0MM\0*\0\0\0\x08" + ifd0 + ifd1 + t
    raw = io.BytesIO()
    gradient().save(raw, "JPEG")
    p = tmp_path / "a.jpg"
    p.write_bytes(raw.getvalue()[:2] + b"\xff\xe1" + struct.pack(">H", len(body) + 2) + body
                  + raw.getvalue()[2:])
    assert "EXIF:Thumbnail" in keys(p)
    service.sanitize(p)
    assert service.verify(p).findings == []


def test_png_text_exif_and_orientation(tmp_path):
    info = PngImagePlugin.PngInfo()
    info.add_text("parameters", "SECRET prompt")
    info.add_text("Author", "SECRET", zip=True)
    info.add_itxt("XML:com.adobe.xmp", XMP.decode())
    p = tmp_path / "a.png"
    gradient(mode="RGBA").save(p, pnginfo=info, exif=exif(8), icc_profile=ICC)
    before = pixels(p)
    found = keys(p)
    assert found["PNG:tEXt:parameters"].kind == "provenance"
    assert found["PNG:zTXt:Author"].value == "SECRET"
    clean(p)
    assert pixels(p) == before
    with Image.open(p) as im:
        assert im.getexif()[0x0112] == 8 and im.info["icc_profile"]


def test_animations_survive(tmp_path):
    frames = [Image.new("RGB", (16, 16), (i * 60, 9, 99)) for i in range(4)]
    for ext, kw in ((".png", {"exif": exif()}), (".webp", {"exif": exif(), "lossless": True}),
                    (".gif", {"comment": b"SECRET", "loop": 0})):
        p = tmp_path / f"a{ext}"
        frames[0].save(p, save_all=True, append_images=frames[1:], duration=50, **kw)
        before = pixels(p)
        assert len(before) == 4
        clean(p)
        assert pixels(p) == before
        # a lossy level must not flatten the animation either
        assert service.sanitize(p, level=2).error is None
        assert len(pixels(p)) == 4


def test_gif_keeps_loop(tmp_path):
    p = tmp_path / "a.gif"
    Image.new("P", (8, 8)).save(p, comment=b"SECRET", loop=0, save_all=True,
                                append_images=[Image.new("P", (8, 8), 1)])
    clean(p)
    assert Image.open(p).info["loop"] == 0


def test_webp_container_is_consistent(tmp_path):
    p = tmp_path / "a.webp"
    gradient().save(p, exif=exif(3), xmp=XMP, icc_profile=ICC)
    before = pixels(p)
    clean(p)
    data = p.read_bytes()
    assert struct.unpack("<I", data[4:8])[0] == len(data) - 8
    assert data[20] & 0x04 == 0                # XMP flag cleared
    assert pixels(p) == before
    assert Image.open(p).getexif()[0x0112] == 3


@pytest.mark.parametrize("mode,compression", [("RGB", "tiff_lzw"), ("I;16", None), ("1", "group4"),
                                              ("RGB", "jpeg"), ("CMYK", "tiff_adobe_deflate")])
def test_tiff_pages_and_depth_survive(tmp_path, mode, compression):
    ims = [Image.new(mode, (40, 30), 1 if mode in ("1", "I;16") else None) for _ in range(3)]
    p = tmp_path / "a.tif"
    ims[0].save(p, save_all=True, append_images=ims[1:], compression=compression,
                exif=exif(), software="SECRET software", icc_profile=ICC)
    before = pixels(p)
    assert len(before) == 3 and "TIFF:Artist" in keys(p)
    clean(p)
    assert pixels(p) == before
    assert p.read_bytes()[:2] in (b"II", b"MM")


def test_bmp_trailing(tmp_path):
    p = tmp_path / "a.bmp"
    gradient().save(p)
    before = pixels(p)
    p.write_bytes(p.read_bytes() + b"SECRET")
    clean(p)
    assert pixels(p) == before


def test_avif(tmp_path):
    from PIL import features
    if not features.check("avif"):
        pytest.skip("no AVIF")
    p = tmp_path / "a.avif"
    gradient().save(p, exif=exif(), xmp=XMP)
    before = pixels(p)
    assert "EXIF:GPS" in keys(p)
    clean(p)
    assert pixels(p) == before


def test_heic_even_when_named_jpg(tmp_path):
    heif = pytest.importorskip("pillow_heif")
    heif.register_heif_opener()
    p = tmp_path / "a.heic"
    gradient().save(p, exif=exif(), xmp=XMP)
    before = pixels(p)
    assert keys(p)["EXIF:GPS"].kind == "location"
    jpg = tmp_path / "IMG_1.jpg"
    jpg.write_bytes(p.read_bytes())
    for f in (p, jpg):
        clean(f)
        assert pixels(f) == before


@pytest.mark.parametrize("ext,mode", [(".jpg", "RGB"), (".jpg", "L"), (".png", "RGBA"), (".webp", "RGBA")])
@pytest.mark.parametrize("level", [1, 2, 3])
def test_levels_keep_format_alpha_and_brightness(tmp_path, ext, mode, level):
    from PIL import ImageStat
    p = tmp_path / f"a{ext}"
    im = gradient((128, 96), mode)
    if mode == "RGBA":
        im.putalpha(Image.linear_gradient("L").resize(im.size))
    im.save(p, exif=exif(6))
    fmt = Image.open(p).format
    rep = service.sanitize(p, level=level)
    assert rep.error is None and not leaks(p)
    out = Image.open(p)
    assert out.format == fmt and out.size == (96, 128)        # rotation baked in
    assert ("A" in out.mode) == (mode == "RGBA")
    a, b = (ImageStat.Stat(i.convert("L")).mean[0] for i in (im, out))
    assert abs(a - b) < 6
    assert service.verify(p).findings == []


def test_damaged_images_error_and_stay_untouched(tmp_path):
    good = jpeg_bytes()
    for name, data in {"trunc.jpg": good[:300], "junk.png": b"hello", "empty.gif": b"",
                       "t.png": b"\x89PNG\r\n\x1a\n\0\0\xff\xffIHDR"}.items():
        p = tmp_path / name
        p.write_bytes(data)
        rep = service.sanitize(p)
        assert rep.error and not rep.sanitized
        assert p.read_bytes() == data
