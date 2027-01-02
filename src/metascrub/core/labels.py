"""Plain-language names for findings: what a tag means to the person in the file.

Engines report technical keys such as ``EXIF:BodySerialNumber``. The GUI shows
these groups and labels instead, with the technical key one click away.
"""
from __future__ import annotations

import re
from typing import Dict, Iterable, List, Tuple

from .model import Finding

# Display order. Key -> heading.
GROUPS = {"location": "Location", "people": "People", "device": "Device",
          "dates": "Dates and times", "origin": "Origin and software",
          "hidden": "Hidden content", "other": "Other details"}

# (pattern on the lower-case key, group, label); the first match wins.
_RULES = [(re.compile(p), g, label) for p, g, label in (
    (r"gps|iso6709|location|telemetry", "location", ""),
    (r"text-track", "location", "Subtitle track"),
    (r"exif:thumbnail|jfif-thumbnail|thumbnail", "hidden", "Hidden preview image"),
    (r"trailing", "hidden", "Data after the image"),
    (r"incremental|revision|prior|earlier", "hidden", "Earlier versions"),
    (r"attachment|embedded", "hidden", "Embedded file"),
    (r"c2pa", "origin", "Content Credentials"),
    (r"bodyserial|cameraserial|aux:serialnumber", "device", "Camera serial number"),
    (r"lensserial", "device", "Lens serial number"),
    (r"lensmodel|lensmake|lensspec", "device", "Lens"),
    (r"(exif|tiff|mp4):.*\bmake$|©mak", "device", "Made by"),
    (r"(exif|tiff|mp4):.*\bmodel$|©mod", "device", "Model"),
    (r"hostcomputer|printer", "device", "Computer or printer"),
    (r"makernote", "device", "Private camera data"),
    (r"lastmodifiedby|last-saved-by|lastauthor", "people", "Last edited by"),
    (r"cameraownername|owner", "people", "Owner"),
    (r"company|organi[sz]ation", "people", "Company"),
    (r"manager", "people", "Manager"),
    (r"artist|author|creator$|initial-creator|xpauthor|©art|tpe1|iart", "people", "Author"),
    (r"copyright|rights|cprt|tcop|icop", "people", "Copyright"),
    (r"printdate|lastprinted", "dates", "Last printed"),
    (r"datetimeoriginal|datetimedigitized", "dates", "Taken"),
    (r"created|creationdate|creation-date|createdate|creatim", "dates", "Created"),
    (r"modified|moddate|modifydate|dc:date|exif:datetime$|revtim", "dates", "Last changed"),
    (r"offsettime", "dates", "Time zone"),
    (r"date|time$|subsec", "dates", ""),
    (r"parameters|prompt|workflow", "origin", "AI prompt and settings"),
    (r"software|creatortool|producer|generator|encoder|encoded|application|appversion|"
     r"handler-name|tsse|isft|©too|©swr", "origin", "Made with"),
    (r"^file:", "origin", "Downloaded from"),
    (r"rsid", "origin", "Editing sessions"),
    (r"template", "origin", "Template"),
    (r"xmp$|:xmp\b", "origin", "Editing information (XMP)"),
    (r"iptc", "origin", "Photo agency data (IPTC)"),
    (r"documentid|imageuniqueid|pdf:id$|identifier", "origin", "Unique ID"),
    (r"comment|comm\b|description|icmt", "other", "Comment or description"),
    (r"lyrics|uslt", "other", "Lyrics"),
    (r"picture|apic|covr", "other", "Cover art"),
    (r"orientation", "other", "Rotation"),
    (r"icc", "other", "Colour profile"),
    (r"title|tit2|inam|©nam", "other", "Title"),
    (r"subject", "other", "Subject"),
    (r"keyword", "other", "Keywords"),
    (r"image:level", "other", "Re-encoding"),
)]


def describe(finding: Finding) -> Tuple[str, str]:
    """(group, label) for a finding."""
    key = finding.key.lower()
    for pattern, group, label in _RULES:
        if pattern.search(key):
            return group, label or _words(finding.key)
    if finding.kind == "location":
        return "location", _words(finding.key)
    return "other", _words(finding.key)


def _words(key: str) -> str:
    """``EXIF:FocalLength`` -> ``Focal length``; codes and acronyms stay as they are."""
    low = key.lower()
    if low.endswith("longitude"):
        return "GPS longitude"
    if low.endswith("latitude"):
        return "GPS latitude"
    if "gps" in low or "iso6709" in low:
        return "GPS position"
    last = key.rsplit(":", 1)[-1].strip("/ ") or key
    spaced = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", last.replace("-", " ").replace("_", " "))
    words = [w if w.isupper() else w.lower() for w in spaced.split()]
    text = " ".join(words) or key
    return text[:1].upper() + text[1:]


def grouped(findings: Iterable[Finding]) -> Dict[str, List[Tuple[str, Finding]]]:
    """{group: [(label, finding), …]} in display order, without empty groups."""
    out: Dict[str, List[Tuple[str, Finding]]] = {g: [] for g in GROUPS}
    for finding in findings:
        group, label = describe(finding)
        out[group].append((label, finding))
    return {g: rows for g, rows in out.items() if rows}
