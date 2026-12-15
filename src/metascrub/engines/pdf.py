"""PDF engine.

The document is rewritten from its object graph rather than patched in place.
That reaches metadata inside compressed object streams, and drops objects left
behind by earlier saves, which an in-place edit leaves fully recoverable.
"""
from __future__ import annotations

import hashlib
import logging
import re
from pathlib import Path
from typing import List

from ..core.model import Finding
from . import _finding, preview
from .image import scrub_bytes

_PERSONAL = {"/Author", "/Creator", "/Producer", "/Company", "/Manager",
             "/CreationDate", "/ModDate", "/LastModifiedBy", "/SourceModified"}
_ANNOT_KEYS = ("/T", "/M", "/CreationDate", "/NM")


def _walk(root):
    """Yield every container reachable from ``root`` exactly once."""
    from pypdf.generic import ArrayObject, DictionaryObject, IndirectObject

    stack, seen_refs, seen_objs = [root], set(), set()
    while stack:
        obj = stack.pop()
        if isinstance(obj, IndirectObject):
            if (obj.idnum, obj.generation) in seen_refs:
                continue
            seen_refs.add((obj.idnum, obj.generation))
            obj = obj.get_object()
        if not isinstance(obj, (DictionaryObject, ArrayObject)) or id(obj) in seen_objs:
            continue
        seen_objs.add(id(obj))
        yield obj
        stack.extend(list.__iter__(obj) if isinstance(obj, ArrayObject) else dict.values(obj))


def _page_hashes(reader) -> List[str]:
    """Fingerprint of what each page draws, to prove a rewrite lost nothing."""
    out = []
    for page in reader.pages:
        content = page.get_contents()
        out.append(hashlib.sha256(content.get_data() if content is not None else b"").hexdigest())
    return out


def process(path: str | Path, write: bool = False) -> List[Finding]:
    from pypdf import PdfReader, PdfWriter
    from pypdf.errors import PyPdfError
    from pypdf.generic import DictionaryObject, StreamObject

    logging.getLogger("pypdf").setLevel(logging.ERROR)
    path = Path(path)
    data = path.read_bytes()
    found: List[Finding] = []

    def add(key, value, kind="personal", severity="warning", action="strip"):
        found.append(_finding(f"PDF:{key}", preview(value), action, kind, severity))

    try:
        reader = PdfReader(str(path), strict=False)
        if reader.is_encrypted:
            raise ValueError("PDF is encrypted; remove the password first")
        pages = _page_hashes(reader) if write else None

        info = reader.trailer.get("/Info")
        info = info.get_object() if info is not None else None
        if isinstance(info, DictionaryObject):
            for key, value in info.items():
                value = value.get_object()
                if str(value).strip():
                    add(key, value, "personal" if key in _PERSONAL else "document")

        counts = {"/Metadata": 0, "/Thumb": 0, "/PieceInfo": 0}
        authors, images, signatures, attachments = set(), 0, 0, 0
        for obj in _walk(reader.trailer["/Root"]):
            if not isinstance(obj, DictionaryObject):
                continue
            for key in counts:
                if key in obj:
                    counts[key] += 1
                    del obj[key]
            obj.pop("/LastModified", None)
            subtype = obj.get("/Subtype")
            if "/Rect" in obj and subtype not in (None, "/Widget", "/Link"):
                for key in _ANNOT_KEYS:
                    if key in obj:
                        authors.add(str(obj[key]) if key == "/T" else "")
                        del obj[key]
            if obj.get("/Type") == "/Filespec" and "/EF" in obj:
                attachments += 1
            if obj.get("/FT") == "/Sig" and "/V" in obj:
                signatures += 1
            if isinstance(obj, StreamObject) and obj.get("/Filter") in ("/DCTDecode", ["/DCTDecode"]):
                try:
                    result = scrub_bytes(obj._data)
                except ValueError:
                    result = None
                if result and any(f.action == "strip" for f in result[1]):
                    images += 1
                    obj._data = result[0]

        if counts["/Metadata"]:
            add("XMP", f"{counts['/Metadata']} XMP metadata stream(s)", "provenance", "critical")
        if counts["/Thumb"]:
            add("Thumbnail", f"{counts['/Thumb']} embedded page thumbnail(s)", severity="critical")
        if counts["/PieceInfo"]:
            add("PieceInfo", "private application data", "provenance")
        if authors:
            names = ", ".join(sorted(a for a in authors if a))
            add("Annotations", f"comment authors/dates{': ' + names if names else ''}")
        if images:
            add("ImageMetadata", f"{images} embedded photo(s) carrying their own metadata",
                severity="critical")
        if b"/Linearized" not in data[:2048] and len(re.findall(rb"startxref", data)) > 1:
            add("Revisions", "earlier versions of the document are recoverable", severity="critical")
        if "/ID" in reader.trailer:
            add("ID", "document fingerprint", "provenance", "info")
        if attachments:
            add("Attachments", f"{attachments} embedded file(s) kept; review them separately",
                action="review")
        if signatures:
            add("Signature", "digital signature names its signer and is invalidated by cleaning",
                severity="critical", action="review")

        if write:
            reader.trailer.pop("/ID", None)
            writer = PdfWriter(clone_from=reader)
            writer.metadata = None               # drops /Info, and pypdf's own Producer stamp
            with open(path, "wb") as fh:
                writer.write(fh)
            if _page_hashes(PdfReader(str(path))) != pages:
                raise ValueError("page content changed (safety check)")
    except (PyPdfError, KeyError, TypeError, AttributeError, RecursionError) as exc:
        raise ValueError(f"PDF could not be parsed: {exc}") from exc
    return found
