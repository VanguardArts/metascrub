import pytest

from metascrub.core import labels
from metascrub.core.model import Finding


@pytest.mark.parametrize("key, group, label", [
    ("EXIF:GPS", "location", "GPS position"),
    ("XMP:exif:GPSLongitude", "location", "GPS longitude"),
    ("EXIF:Artist", "people", "Author"),
    ("PDF:/Author", "people", "Author"),
    ("EXIF:Make", "device", "Made by"),
    ("EXIF:Model", "device", "Model"),
    ("EXIF:BodySerialNumber", "device", "Camera serial number"),
    ("EXIF:DateTimeOriginal", "dates", "Taken"),
    ("PDF:/CreationDate", "dates", "Created"),
    ("PDF:/Producer", "origin", "Made with"),
    ("JPEG:C2PA", "origin", "Content Credentials"),
    ("PNG:tEXt:parameters", "origin", "AI prompt and settings"),
    ("file:xdg.origin.url", "origin", "Downloaded from"),
    ("file:HostUrl", "origin", "Downloaded from"),
    ("EXIF:Thumbnail", "hidden", "Hidden preview image"),
    ("EXIF:FocalLength", "other", "Focal length"),
    ("EXIF:0x9999", "other", "0x9999"),
])
def test_plain_names(key, group, label):
    assert labels.describe(Finding(key, "x", "strip")) == (group, label)


def test_location_kind_always_counts_as_location():
    assert labels.describe(Finding("XYZ:odd", "x", "strip", "location"))[0] == "location"


def test_grouped_keeps_everything_in_order():
    found = [Finding(k, "x", "strip") for k in ("EXIF:Flash", "EXIF:Artist", "EXIF:GPS")]
    assert list(labels.grouped(found)) == ["location", "people", "other"]
