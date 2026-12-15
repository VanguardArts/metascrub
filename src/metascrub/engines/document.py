r"""Document engine — OOXML / ODF / EPUB / HTML / RTF / SVG.

Files are edited at byte level: only metadata is touched and everything else,
including text encoding and line endings, is preserved verbatim. Pictures
embedded in any of these containers are scrubbed as well, since a photo pasted
into a report keeps its GPS position.
"""
from __future__ import annotations

import base64
import binascii
import posixpath
import re
import secrets
import zipfile
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from ..core.dispatch import HTML_EXTS, ODF_EXTS, OOXML_EXTS
from ..core.model import Finding
from . import _finding, preview
from .image import scrub_bytes

_MAX_UNPACKED = 4 << 30          # refuse decompression bombs
_ZIP_EPOCH = (1980, 1, 1, 0, 0, 0)


class _Report:
    def __init__(self, prefix: str):
        self.prefix, self.found = prefix, []     # type: str, List[Finding]

    def strip(self, key, value, kind="personal", severity="warning"):
        self.found.append(_finding(f"{self.prefix}:{key}", preview(value), "strip", kind, severity))

    def review(self, key, value, kind="personal"):
        self.found.append(_finding(f"{self.prefix}:{key}", preview(value), "review", kind, "warning"))

    def picture(self, name: str, data: bytes) -> Optional[bytes]:
        """Scrubbed bytes when ``data`` is an image carrying metadata."""
        try:
            result = scrub_bytes(data)
        except ValueError:
            self.review(f"image:{name}", "embedded image is damaged and was not scrubbed")
            return None
        if not result:
            return None
        hits = [f for f in result[1] if f.action == "strip"]
        if not hits:
            return None
        worst = next((f for f in hits if f.severity == "critical"), hits[0])
        self.strip(f"image:{name}", f"{len(hits)} item(s), e.g. {worst.key} = {worst.value}",
                   worst.kind, worst.severity)
        return result[0]


def _elements(xml: str):
    """(tag, text) for every leaf element that has text."""
    for m in re.finditer(r"<([\w:.-]+)(?:\s[^<>]*)?>([^<>]+)</\1\s*>", xml):
        if m.group(2).strip():
            yield m.group(1), m.group(2).strip()


def _data_uris(text: str, rep: _Report) -> str:
    def fix(m):
        try:
            raw = base64.b64decode(re.sub(r"\s|%0A|&#10;", "", m.group(2)), validate=True)
        except (binascii.Error, ValueError):
            return m.group(0)
        clean = rep.picture("inline", raw)
        return m.group(0) if clean is None else m.group(1) + base64.b64encode(clean).decode()
    return re.sub(r"(data:image/[\w.+-]+;base64,)([A-Za-z0-9+/=\s%&#;]+)", fix, text)


# --- zip containers ----------------------------------------------------------

Members = Dict[str, bytes]


def _process_zip(path: Path, write: bool, rep: _Report,
                 edit: Callable[[Members, _Report], None]) -> None:
    try:
        with zipfile.ZipFile(path) as zf:
            infos = zf.infolist()
            if sum(i.file_size for i in infos) > _MAX_UNPACKED:
                raise ValueError("archive unpacks to more than 4 GB")
            if any(i.flag_bits & 1 for i in infos):
                raise ValueError("archive is password-protected")
            members = {i.filename: zf.read(i) for i in infos}
            comment = zf.comment
    except (zipfile.BadZipFile, NotImplementedError, EOFError) as exc:
        raise ValueError("not a valid document archive (damaged or password-protected)") from exc

    edit(members, rep)
    for name in list(members):
        if name.lower().endswith(".svg"):
            members[name] = _scrub_svg(members[name], rep)
        elif not name.lower().endswith((".xml", ".rels", ".xhtml", ".html", ".css", "/")):
            clean = rep.picture(posixpath.basename(name), members[name])
            if clean is not None:
                members[name] = clean
    if comment:
        rep.strip("zip-comment", comment)
    stamped = [i for i in infos if i.date_time != _ZIP_EPOCH]
    if stamped:
        y, mo, d, h, mi, s = max(i.date_time for i in stamped)
        rep.strip("zip-timestamps", f"save time {y}-{mo:02}-{d:02} {h:02}:{mi:02}:{s:02}", "tag", "info")
    if any(i.extra for i in infos):
        rep.strip("zip-extra", "archive fields (may hold user ids and times)", "tag", "info")

    if write:
        with zipfile.ZipFile(path, "w") as out:
            for old in infos:
                if old.filename not in members:
                    continue
                new = zipfile.ZipInfo(old.filename, _ZIP_EPOCH)
                new.compress_type = (zipfile.ZIP_STORED if old.compress_type == zipfile.ZIP_STORED
                                     else zipfile.ZIP_DEFLATED)
                new.external_attr = old.external_attr & 0x10
                out.writestr(new, members.pop(old.filename))


def _edit_xml(members: Members, name: str, fn: Callable[[str], str]) -> None:
    raw = members[name]
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError(f"{name} is not UTF-8 encoded") from None
    new = fn(text)
    if new != text:
        members[name] = new.encode("utf-8")


class _Pseudonyms:
    """Stable 'Author 1', 'Author 2' … so threads stay readable."""

    def __init__(self):
        self.names: Dict[str, str] = {}

    def __call__(self, name: str) -> str:
        if not name.strip() or re.fullmatch(r"Author \d+", name):
            return name
        return self.names.setdefault(name, f"Author {len(self.names) + 1}")


# --- OOXML ---------------------------------------------------------------------

_DROP_OOXML = re.compile(r"docProps/(?!core\.xml$|app\.xml$).+|docMetadata/.+", re.I)


def _edit_ooxml(members: Members, rep: _Report) -> None:
    if "[Content_Types].xml" not in members:
        raise ValueError("not an Office document")

    for name, root in (("docProps/core.xml", "coreProperties"), ("docProps/app.xml", "Properties")):
        if name not in members:
            continue

        def empty(text, root=root, name=name):
            label = posixpath.basename(name)[:-4]
            for tag, value in _elements(text):
                tag = tag.split(":")[-1]
                minor = tag in ("Pages", "Words", "Characters", "Lines", "Paragraphs", "Slides",
                                "Notes", "ScaleCrop", "DocSecurity", "SharedDoc", "LinksUpToDate",
                                "CharactersWithSpaces", "HyperlinksChanged", "HiddenSlides",
                                "i4", "lpstr", "revision", "MMClips")
                rep.strip(f"{label}:{tag}", value, "document" if minor else "personal",
                          "info" if minor else "warning")
            m = re.search(rf"<((?:\w+:)?{root})\b([^>]*?)/?>", text)
            if not m:
                raise ValueError(f"{name} is damaged")
            return f"{text[:m.start()]}<{m.group(1)}{m.group(2)}></{m.group(1)}>"
        _edit_xml(members, name, empty)

    dropped = [n for n in members if _DROP_OOXML.fullmatch(n) and not n.endswith(".rels")]
    for name in dropped:
        base = posixpath.basename(name)
        if "thumbnail" in base.lower():
            rep.strip("thumbnail", "preview image of the first page", severity="critical")
        else:
            values = [v for _, v in _elements(members[name].decode("utf-8", "replace"))]
            rep.strip(base, "; ".join(values) or "custom properties / sensitivity labels",
                      severity="critical")
        del members[name]
    if dropped:
        _edit_xml(members, "[Content_Types].xml", lambda t: re.sub(
            r'<Override\b[^>]*PartName="/([^"]+)"[^>]*/>',
            lambda m: "" if m.group(1) in dropped else m.group(0), t))
        _edit_xml(members, "_rels/.rels", lambda t: re.sub(
            r'<Relationship\b[^>]*\bTarget="/?([^"]+)"[^>]*/>',
            lambda m: "" if m.group(1) in dropped else m.group(0), t))

    alias, dates, rsids = _Pseudonyms(), 0, 0

    def swap(pattern, text):
        return re.sub(pattern, lambda m: m.group(1) + alias(m.group(2)) + m.group(3), text)

    for name in [n for n in members if n.endswith(".xml")]:
        def clean(text, name=name):
            nonlocal dates, rsids
            if name.startswith("word/"):
                text = swap(r'(\bw(?:15)?:author=")([^"]*)(")', text)
                text = re.sub(r'(\bw:initials=")[^"]*(")', r"\1A\2", text)
                if name == "word/people.xml":
                    text = re.sub(r'(\bw15:userId=")[^"]*(")', r"\1\2", text)
                text, n = re.subn(r'\sw(?:16du)?:date(?:Utc)?="[^"]*"', "", text)
                dates += n
                text, a = re.subn(r'\sw:rsid\w*="[^"]*"', "", text)
                text, b = re.subn(r"<w:rsids>.*?</w:rsids>", "", text, flags=re.S)
                rsids += a + b
                if name == "word/settings.xml":
                    text = re.sub(r"<w:attachedTemplate\b[^>]*/>", "", text)
            elif name.startswith("xl/"):
                if re.match(r"xl/comments", name):
                    text = swap(r"(<(?:\w+:)?author>)([^<]*)(</)", text)
                elif name.startswith("xl/persons/"):
                    text = swap(r'(\bdisplayName=")([^"]*)(")', text)
                    text = re.sub(r'(\b(?:userId|providerId)=")[^"]*(")', r"\1None\2", text)
                elif name == "xl/workbook.xml":
                    def path_gone(m):
                        rep.strip("workbook:path", m.group(2), severity="critical")
                        return m.group(1) + m.group(3)
                    text = re.sub(r'(<x15ac:absPath\b[^>]*\burl=")([^"]+)(")', path_gone, text)
                    text = swap(r'(<fileSharing\b[^>]*\buserName=")([^"]*)(")', text)
            elif re.match(r"ppt/(commentAuthors|authors)", name):
                text = swap(r'(\bname=")([^"]*)(")', text)
                text = re.sub(r'(\binitials=")[^"]*(")', r"\1A\2", text)
                text = re.sub(r'(\b(?:userId|providerId)=")[^"]*(")', r"\1None\2", text)
            return text
        _edit_xml(members, name, clean)

    rels = "word/_rels/settings.xml.rels"
    if rels in members:
        def template(text):
            def gone(m):
                target = re.search(r'Target="([^"]*)"', m.group(0))
                rep.strip("template", target.group(1) if target else "", severity="critical")
                return ""
            return re.sub(r'<Relationship\b[^>]*/attachedTemplate"[^>]*/>', gone, text)
        _edit_xml(members, rels, template)

    if alias.names:
        rep.strip("authors", "comment / tracked-change authors: " + ", ".join(alias.names),
                  severity="critical")
    if dates:
        rep.strip("revision-dates", f"{dates} comment / tracked-change timestamp(s)")
    if rsids:
        rep.strip("rsid", f"{rsids} editing-session fingerprint(s)", "provenance", "info")
    embedded = [n for n in members if "/embeddings/" in n]
    if embedded:
        rep.review("embedded", f"{len(embedded)} embedded document(s) kept; they carry their own metadata")
    if any(n.startswith("_xmlsignatures/") and n.endswith(".xml") for n in members):
        rep.review("signature", "digital signature names its signer and is invalidated by cleaning")


# --- OpenDocument ----------------------------------------------------------------

def _edit_odf(members: Members, rep: _Report) -> None:
    if "encryption-data" in members.get("META-INF/manifest.xml", b"").decode("utf-8", "replace"):
        raise ValueError("document is password-protected")
    if "content.xml" not in members:
        raise ValueError("not an OpenDocument file")
    if "meta.xml" in members:
        def empty(text):
            for tag, value in _elements(text):
                rep.strip(f"meta:{tag.split(':')[-1]}", value)
            for m in re.finditer(r"<meta:(template|auto-reload)\b[^>]*>", text):
                rep.strip(f"meta:{m.group(1)}", m.group(0), severity="critical")
            if re.search(r"<meta:document-statistic\b", text):
                rep.strip("meta:statistics", "document statistics", "document", "info")
            return re.sub(r"<office:meta>.*</office:meta>", "<office:meta/>", text, flags=re.S)
        _edit_xml(members, "meta.xml", empty)
    thumbs = [n for n in members if n.startswith("Thumbnails/")]
    if thumbs:
        rep.strip("thumbnail", "preview image of the first page", severity="critical")
        for name in thumbs:
            del members[name]
        _edit_xml(members, "META-INF/manifest.xml", lambda t: re.sub(
            r'<manifest:file-entry\b[^>]*manifest:full-path="Thumbnails/[^"]*"[^>]*/>', "", t))

    alias, dates = _Pseudonyms(), 0

    def people(text):
        nonlocal dates
        text = re.sub(r"(<dc:creator>)([^<]*)(</)",
                      lambda m: m.group(1) + alias(m.group(2)) + m.group(3), text)
        text = re.sub(r"(<(?:meta|loext):(?:creator-initials|sender-initials)>)[^<]*(</)", r"\1\2", text)
        text, n = re.subn(r"<dc:date>(?!1970-01-01T00:00:00<)[^<]*</dc:date>",
                          "<dc:date>1970-01-01T00:00:00</dc:date>", text)
        dates += n
        return text
    for name in ("content.xml", "styles.xml"):
        if name in members:
            _edit_xml(members, name, people)
    if alias.names:
        rep.strip("authors", "comment / tracked-change authors: " + ", ".join(alias.names),
                  severity="critical")
    if dates:
        rep.strip("revision-dates", f"{dates} comment / tracked-change timestamp(s)")
    if "settings.xml" in members:
        def printer(text):
            def gone(m):
                if "PrinterName" in m.group(1):
                    rep.strip("printer", m.group(2))
                return m.group(1) + m.group(3)
            return re.sub(r'(<config:config-item\b[^>]*config:name="(?:PrinterName|PrinterSetup)"[^>]*>)'
                          r"([^<]+)(</)", gone, text)
        _edit_xml(members, "settings.xml", printer)
    if "META-INF/documentsignatures.xml" in members:
        rep.review("signature", "digital signature names its signer and is invalidated by cleaning")


# --- EPUB ------------------------------------------------------------------------

_EPUB_DROP = ("iTunesMetadata.plist", "iTunesArtwork", "META-INF/calibre_bookmarks.txt")
_ANON_ID = "urn:uuid:00000000-0000-4000-8000-"


def _edit_epub(members: Members, rep: _Report) -> None:
    container = members.get("META-INF/container.xml", b"").decode("utf-8", "replace")
    m = re.search(r'full-path\s*=\s*["\']([^"\']+)["\']', container)
    if not m or m.group(1) not in members:
        raise ValueError("EPUB package document not found")
    opf = m.group(1)
    for name in _EPUB_DROP:
        if name in members:
            rep.strip(name, "store purchase data / reader bookmarks", severity="critical")
            del members[name]
    # Obfuscated fonts are keyed to the book id; changing it would break them.
    pinned = "META-INF/encryption.xml" in members
    swapped: List[Tuple[str, str]] = []

    def package(text):
        uid = re.search(r'unique-identifier\s*=\s*["\']([^"\']+)', text)
        gone_ids = set()

        def dc(m):
            tag, attrs, value = m.group(1), m.group(2) or "", re.sub(r"<[^>]+>", "", m.group(3)).strip()
            own = re.search(r'\bid\s*=\s*["\']([^"\']+)', attrs)
            if tag == "language":
                return m.group(0)
            if tag == "title":                         # required by the spec
                if value in ("", "Untitled"):
                    return m.group(0)
                rep.strip("title", value, "document")
                return f"<dc:title{attrs}>Untitled</dc:title>"
            if tag == "identifier" and uid and own and own.group(1) == uid.group(1):
                if pinned:
                    rep.review("identifier", f"{value} (kept: embedded fonts depend on it)")
                    return m.group(0)
                if value.startswith(_ANON_ID):
                    return m.group(0)
                new = _ANON_ID + secrets.token_hex(6)
                swapped.append((value, new))
                rep.strip("identifier", value)
                return f"<dc:identifier{attrs}>{new}</dc:identifier>"
            if own:
                gone_ids.add(own.group(1))
            if value:
                rep.strip(tag, value)
            return ""

        text = re.sub(r"<dc:(\w+)(\s[^>]*?)?>(.*?)</dc:\1\s*>", dc, text, flags=re.S)

        def meta(m):
            tag = m.group(0)
            attrs = {k: v for k, _, v in re.findall(r"([\w:-]+)\s*=\s*([\"'])(.*?)\2", tag)}
            if "refines" in attrs:
                return "" if attrs["refines"].lstrip("#") in gone_ids else tag
            name = attrs.get("name") or attrs.get("property") or ""
            if name == "dcterms:modified":             # required by EPUB 3
                fixed = "2000-01-01T00:00:00Z"
                if fixed in tag:
                    return tag
                rep.strip("modified", re.sub(r"<[^>]+>", "", tag))
                return re.sub(r">[^<]*<", f">{fixed}<", tag, count=1)
            if name == "cover" or name.startswith(("rendition:", "media:", "schema:access", "ibooks:")):
                return tag
            rep.strip(f"meta:{name}", attrs.get("content") or re.sub(r"<[^>]+>", "", tag))
            return ""
        return re.sub(r"<meta\b[^>]*/>|<meta\b[^>]*>.*?</meta\s*>", meta, text, flags=re.S)

    _edit_xml(members, opf, package)
    for name in members:
        lower = name.lower()
        if lower.endswith(".ncx"):
            def ncx(text):
                for old, new in swapped:
                    text = text.replace(f'content="{old}"', f'content="{new}"')
                text = re.sub(r'<meta\b[^>]*name="dtb:generator"[^>]*/>', "", text)
                return re.sub(r"<docAuthor\b.*?</docAuthor>", "", text, flags=re.S)
            _edit_xml(members, name, ncx)
        elif lower.endswith((".xhtml", ".html", ".htm")):
            members[name] = _scrub_html(members[name], rep)


# --- HTML --------------------------------------------------------------------------

_HTML_STRIP = re.compile(
    r"author|generator|creator|publisher|copyright|owner|designer|reply-to|web_author|progid|"
    r"originator|changedby|created|changed|last-modified|revised|date|build|"
    r"(?:article|og|book):(?:author|published_time|modified_time|updated_time|publisher)|"
    r"(?:dc|dcterms)\..+|twitter:creator(?::id)?", re.I)


def _decode(data: bytes) -> Tuple[str, str]:
    """Reversible text view: latin-1 maps every byte to itself."""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        codec = "utf-16-le" if data[:1] == b"\xff" else "utf-16-be"
        return data.decode(codec), codec
    return data.decode("latin-1"), "latin-1"


def _readable(text: str) -> str:
    try:
        return text.encode("latin-1").decode("utf-8")
    except UnicodeError:
        return text


def _scrub_html(data: bytes, rep: _Report) -> bytes:
    text, codec = _decode(data)

    def meta(m):
        attrs = {k.lower(): a or b or c for k, a, b, c in re.findall(
            r"([\w:.-]+)\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s\"'>]+))", m.group(0))}
        name = attrs.get("name") or attrs.get("property") or attrs.get("http-equiv") or ""
        if not _HTML_STRIP.fullmatch(name):
            return m.group(0)
        rep.strip(f"meta:{name}", _readable(attrs.get("content", "")))
        return ""

    text = re.sub(r"<meta\b(?:\"[^\"]*\"|'[^']*'|[^>\"'])*>", meta, text, flags=re.I)

    def office(m):
        for tag, value in _elements(m.group(0)):
            rep.strip(f"office:{tag.split(':')[-1]}", _readable(value))
        return ""
    text = re.sub(r"<o:(DocumentProperties|CustomDocumentProperties)\b.*?</o:\1>", office, text, flags=re.S)

    comments = 0

    def comment(m):
        nonlocal comments
        body = m.group(1)
        if re.search(r"saved from url|generat(?:ed|or)|created (?:by|with|on)|author|exported|mirrored from",
                     body, re.I) and not body.lstrip().startswith("[if"):
            rep.strip("comment", _readable(body), severity="critical" if "url=" in body else "warning")
            return ""
        comments += not body.lstrip().startswith("[")
        return m.group(0)
    text = re.sub(r"<!--(.*?)-->", comment, text, flags=re.S)
    if comments:
        rep.review("comments", f"{comments} source comment(s) kept", "document")
    return _data_uris(text, rep).encode(codec)


# --- SVG -----------------------------------------------------------------------------

def _scrub_svg(data: bytes, rep: _Report) -> bytes:
    text, codec = _decode(data)

    def block(m):
        values = list(_elements(m.group(0)))
        label = m.group(1).split(":")[-1]
        for tag, value in values:
            rep.strip(f"{label}:{tag.split(':')[-1]}", _readable(value))
        if not values:
            rep.strip(label, f"{len(m.group(0))} bytes of editor data", "provenance")
        return ""
    text = re.sub(r"<(metadata|(?:sodipodi|inkscape):[\w-]+|i:(?:ai)?pgf)\b(?:[^>]*/>|[^>]*>.*?</\1\s*>)",
                  block, text, flags=re.S)

    def attr(m):
        rep.strip(m.group(1), _readable(m.group(2)),
                  severity="critical" if "/" in m.group(2) or "\\" in m.group(2) else "warning")
        return ""
    text = re.sub(r'\s((?:inkscape|sodipodi):(?:version|docname|docbase|absref|export-[\w-]+))="([^"]*)"',
                  attr, text)

    def comment(m):
        if m.group(1) is None:               # CDATA, <style>, <script>: leave alone
            return m.group(0)
        rep.strip("comment", _readable(m.group(1)), "tag", "info")
        return ""
    text = re.sub(r"<!\[CDATA\[.*?\]\]>|<(?:style|script)\b.*?</(?:style|script)>|<!--(.*?)-->",
                  comment, text, flags=re.S)
    return _data_uris(text, rep).encode(codec)


# --- RTF -----------------------------------------------------------------------------

_RTF_GROUPS = re.compile(
    r"\{\s*(?:\\\*\s*)?\\(info|generator|userprops|template|company|rsidtbl|xmlnstbl|revtbl)(?![a-z])")


def _rtf_group_end(text: str, start: int) -> int:
    depth = 0
    for m in re.compile(r"\\bin(\d+) ?|\\.|[{}]", re.S).finditer(text, start):
        if m.group(1):
            raise ValueError("RTF with raw binary data in its header is not supported")
        if m.group(0) == "{":
            depth += 1
        elif m.group(0) == "}":
            depth -= 1
            if depth == 0:
                return m.end()
    raise ValueError("RTF braces are unbalanced")


def _scrub_rtf(data: bytes, rep: _Report) -> bytes:
    if not data.lstrip().startswith(b"{\\rtf"):
        raise ValueError("not an RTF file")
    text = data.decode("latin-1")
    pos = 0
    while True:
        m = _RTF_GROUPS.search(text, pos)
        if not m:
            break
        end = _rtf_group_end(text, m.start())
        group, kind = text[m.start():end], m.group(1)
        if kind == "revtbl":                 # indexed by position: keep the slots
            names = [n for n in re.findall(r"\{([^{}\\]+);\}", group)
                     if not re.fullmatch(r"Unknown|Author \d+", n)]
            alias = _Pseudonyms()
            if names:
                rep.strip("authors", "tracked-change authors: " + ", ".join(names), severity="critical")
                group = re.sub(r"\{([^{}\\]+);\}", lambda g: "{%s;}" % (
                    g.group(1) if g.group(1) == "Unknown" else alias(g.group(1))), group)
                text = text[:m.start()] + group + text[end:]
            pos = m.start() + len(group)
            continue
        if kind == "info":
            for field, value in re.findall(r"\{(?:\\\*)?\\([a-z]+)\s*((?:[^{}\\]|\\'[0-9a-f]{2}|\\[a-z]+-?\d* ?)+)\}", group):
                parts = re.findall(r"\\(?:yr|mo|dy|hr|min)(\d+)", value)
                rep.strip(field, "-".join(parts) if parts else value)
        elif kind not in ("rsidtbl", "xmlnstbl"):
            rep.strip(kind, re.sub(r"[{}]|\\\*|\\[a-z]+\d* ?", "", group), "provenance")
        if kind == "info" and not any(f.key.startswith(rep.prefix) for f in rep.found):
            rep.strip("info", "document information group")
        text = text[:m.start()] + text[end:]
        pos = m.start()
    # Zeroed rather than removed, so neighbouring control words cannot merge.
    text, n = re.subn(r"(\\(?:ins|char|para|sect|del|sty|tbl)?rsid)(?!0\b)\d+", r"\g<1>0", text)
    if n:
        rep.strip("rsid", f"{n} editing-session fingerprint(s)", "provenance", "info")

    def photo(m):                            # pictures are stored as hex text
        digits = re.sub(r"\s", "", m.group(0))
        clean = rep.picture("picture", bytes.fromhex(digits[:len(digits) & ~1]))
        return m.group(0) if clean is None else "\n".join(re.findall(".{1,128}", clean.hex()))
    text = re.sub(r"(?:ffd8ff|89504e47)[0-9a-f\s]{64,}", photo, text, flags=re.I)
    if re.search(r"\\pict\b[^{}]*\\bin\d", text):
        rep.review("picture", "binary-encoded picture was not checked")
    return text.encode("latin-1")


# --- entry point ----------------------------------------------------------------------

def process(path: str | Path, write: bool = False) -> List[Finding]:
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        from . import pdf
        return pdf.process(path, write)
    for exts, prefix, edit in ((OOXML_EXTS, "OOXML", _edit_ooxml), (ODF_EXTS, "ODF", _edit_odf),
                               ({".epub"}, "EPUB", _edit_epub)):
        if suffix in exts:
            rep = _Report(prefix)
            _process_zip(path, write, rep, edit)
            return rep.found
    scrub, prefix = {".rtf": (_scrub_rtf, "RTF"), ".svg": (_scrub_svg, "SVG"),
                     **{e: (_scrub_html, "HTML") for e in HTML_EXTS}}[suffix]
    rep = _Report(prefix)
    clean = scrub(path.read_bytes(), rep)
    if write:
        path.write_bytes(clean)
    return rep.found
