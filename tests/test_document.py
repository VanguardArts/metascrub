import base64
import io
import zipfile

import pytest
from helpers import XMP, clean, jpeg_bytes, leaks

from metascrub.core import service


def make_zip(path, members, stored=()):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in members.items():
            zf.writestr(name, data, zipfile.ZIP_STORED if name in stored else None)


def read(path, name):
    with zipfile.ZipFile(path) as zf:
        assert zf.testzip() is None
        return zf.read(name).decode()


def has(path, key):
    return any(key in f.key for f in service.inspect(path).findings)


# --- PDF ---

def pdf(path, **meta):
    from pypdf import PdfWriter
    from pypdf.generic import (ArrayObject, DecodedStreamObject, DictionaryObject, FloatObject,
                               NameObject, NumberObject, StreamObject, TextStringObject)
    N = NameObject
    w = PdfWriter()
    page = w.add_blank_page(200, 200)
    w.add_metadata({"/Author": "SECRET (JD) Žluť", "/Custom": "SECRET"})
    xmp = DecodedStreamObject()
    xmp.set_data(XMP)
    xmp.update({N("/Type"): N("/Metadata"), N("/Subtype"): N("/XML")})
    w._root_object[N("/Metadata")] = w._add_object(xmp.flate_encode())
    img = StreamObject()
    img._data = jpeg_bytes()
    img.update({N("/Type"): N("/XObject"), N("/Subtype"): N("/Image"), N("/Width"): NumberObject(64),
                N("/Height"): NumberObject(48), N("/ColorSpace"): N("/DeviceRGB"),
                N("/BitsPerComponent"): NumberObject(8), N("/Filter"): N("/DCTDecode")})
    page[N("/Resources")] = DictionaryObject({N("/XObject"): DictionaryObject({N("/Im0"): w._add_object(img)})})
    content = DecodedStreamObject()
    content.set_data(b"q 64 0 0 48 0 0 cm /Im0 Do Q")
    page[N("/Contents")] = w._add_object(content)
    page[N("/PieceInfo")] = DictionaryObject({N("/X"): TextStringObject("SECRET")})
    thumb = DecodedStreamObject()
    thumb.set_data(b"SECRET thumb")
    page[N("/Thumb")] = w._add_object(thumb)
    page[N("/Annots")] = ArrayObject([w._add_object(DictionaryObject({
        N("/Type"): N("/Annot"), N("/Subtype"): N("/Text"), N("/T"): TextStringObject("SECRET reviewer"),
        N("/Contents"): TextStringObject("fix this"),
        N("/Rect"): ArrayObject([FloatObject(x) for x in (0, 0, 9, 9)])}))])
    w.generate_file_identifiers()
    w.write(path)


def test_pdf_everything(tmp_path):
    from pypdf import PdfReader
    p = tmp_path / "a.pdf"
    pdf(p)
    for key in ("/Author", "/Custom", "XMP", "Thumbnail", "PieceInfo", "Annotations", "ImageMetadata"):
        assert has(p, key), key
    clean(p)
    r = PdfReader(p)
    assert not r.metadata and "/ID" not in r.trailer
    page = r.pages[0]
    assert b"/Im0 Do" in page.get_contents().get_data()
    assert page["/Annots"][0].get_object()["/Contents"] == "fix this"
    assert page.images[0].image.size == (64, 48)


def test_pdf_earlier_revisions_are_unrecoverable(tmp_path):
    from pypdf import PdfReader, PdfWriter
    p = tmp_path / "a.pdf"
    pdf(p)
    try:
        w = PdfWriter(str(p), incremental=True)
    except TypeError:
        pytest.skip("pypdf too old to build this fixture")
    w.add_metadata({"/Author": "someone"})
    w.write(p)
    assert b"%%EOF" in p.read_bytes() and has(p, "Revisions")
    clean(p)
    assert len(PdfReader(p).pages) == 1 and not has(p, "Revisions")


def test_pdf_encrypted_is_refused(tmp_path):
    from pypdf import PdfWriter
    w = PdfWriter()
    w.add_blank_page(9, 9)
    w.encrypt("pw", algorithm="RC4-128")
    p = tmp_path / "a.pdf"
    w.write(p)
    before = p.read_bytes()
    assert "encrypted" in service.sanitize(p).error
    assert p.read_bytes() == before


# --- Office ---

CT = ('<Types><Override PartName="/docProps/custom.xml" ContentType="c"/>'
      '<Override PartName="/docProps/core.xml" ContentType="c"/></Types>')
RELS = ('<Relationships><Relationship Id="1" Type="t" Target="docProps/thumbnail.jpeg"/>'
        '<Relationship Id="2" Type="t" Target="docProps/custom.xml"/>'
        '<Relationship Id="3" Type="t" Target="docProps/core.xml"/></Relationships>')
CORE = ('<?xml version="1.0"?><cp:coreProperties xmlns:cp="u:cp" xmlns:dc="u:dc"><dc:creator>SECRET</dc:creator>'
        '<dcterms:created xsi:type="dcterms:W3CDTF">2026-01-01T00:00:00Z</dcterms:created></cp:coreProperties>')
APP = '<Properties xmlns="u:p"><Company>SECRET</Company><TitlesOfParts><vt:lpstr>SECRET</vt:lpstr></TitlesOfParts></Properties>'


def office(path, **extra):
    make_zip(path, {"[Content_Types].xml": CT, "_rels/.rels": RELS, "docProps/core.xml": CORE,
                    "docProps/app.xml": APP, "docProps/custom.xml": "<P><v>SECRET client</v></P>",
                    "docProps/thumbnail.jpeg": jpeg_bytes(), **extra})


def test_docx(tmp_path):
    p = tmp_path / "a.docx"
    office(p, **{
        "word/document.xml": '<w:p w:rsidR="00AB12"><w:ins w:id="1" w:author="SECRET A" w:date="2026-01-01T00:00:00Z">'
                             '<w:t>Keep me — ž</w:t></w:ins><w:del w:author="SECRET B"/></w:p>',
        "word/comments.xml": '<w:comment w:id="0" w:author="SECRET A" w:initials="SECRET"/>',
        "word/people.xml": '<w15:person w15:author="SECRET A"><w15:presenceInfo w15:providerId="AD" w15:userId="SECRET"/></w15:person>',
        "word/settings.xml": '<w:settings><w:attachedTemplate r:id="rId1"/><w:rsids><w:rsid w:val="1"/></w:rsids></w:settings>',
        "word/_rels/settings.xml.rels": '<Relationships><Relationship Id="rId1" Type="http://x/attachedTemplate" '
                                        'Target="file:///C:\\Users\\SECRET\\a.dotx" TargetMode="External"/></Relationships>',
        "word/media/image1.jpeg": jpeg_bytes()})
    clean(p)
    doc = read(p, "word/document.xml")
    assert "Keep me — ž" in doc and "Author 1" in doc and "Author 2" in doc and "rsid" not in doc
    assert 'w15:author="Author 1"' in read(p, "word/people.xml") or 'w15:author="Author 2"' in read(p, "word/people.xml")
    assert "thumbnail" not in read(p, "_rels/.rels") and "core.xml" in read(p, "_rels/.rels")
    assert "custom" not in read(p, "[Content_Types].xml")
    assert "created" not in read(p, "docProps/core.xml")       # an empty date would be invalid


def test_xlsx_and_pptx(tmp_path):
    x = tmp_path / "a.xlsx"
    office(x, **{"xl/workbook.xml": '<workbook><x15ac:absPath url="C:\\Users\\SECRET\\" xmlns:x15ac="u"/></workbook>',
                 "xl/comments1.xml": "<comments><authors><author>SECRET</author></authors></comments>",
                 "xl/persons/person.xml": '<person displayName="SECRET" id="{1}" userId="SECRET" providerId="AD"/>'})
    clean(x)
    assert '<author>Author 1</author>' in read(x, "xl/comments1.xml")
    t = tmp_path / "a.pptx"
    office(t, **{"ppt/commentAuthors.xml": '<p:cmAuthor id="0" name="SECRET" initials="SECRET"/>'})
    clean(t)


@pytest.mark.parametrize("ext", ["docx", "xlsx", "pptx"])
def test_real_office_files_still_open(tmp_path, ext):
    p = tmp_path / f"a.{ext}"
    if ext == "docx":
        lib = pytest.importorskip("docx")
        d = lib.Document()
        d.add_paragraph("hello")
        d.add_picture(io.BytesIO(jpeg_bytes()))
        load = lambda: lib.Document(str(p)).paragraphs[0].text
    elif ext == "xlsx":
        lib = pytest.importorskip("openpyxl")
        d = lib.Workbook()
        d.active["A1"] = "hello"
        load = lambda: lib.load_workbook(p).active["A1"].value
    else:
        lib = pytest.importorskip("pptx")
        d = lib.Presentation()
        d.slides.add_slide(d.slide_layouts[0]).shapes.title.text = "hello"
        load = lambda: lib.Presentation(str(p)).slides[0].shapes.title.text
    if ext == "xlsx":
        d.properties.creator = "SECRET"
    else:
        d.core_properties.author = "SECRET"
    d.save(p)
    clean(p)
    assert load() == "hello"


def test_odt(tmp_path):
    p = tmp_path / "a.odt"
    make_zip(p, {"mimetype": "application/vnd.oasis.opendocument.text",
                 "content.xml": "<c><office:annotation><dc:creator>SECRET</dc:creator><dc:date>2026-01-01T00:00:00</dc:date>"
                                "</office:annotation><text:p>Keep</text:p></c>",
                 "meta.xml": '<office:document-meta><office:meta><meta:initial-creator>SECRET</meta:initial-creator>'
                             '<meta:user-defined meta:name="x">SECRET</meta:user-defined></office:meta></office:document-meta>',
                 "settings.xml": '<config:config-item config:name="PrinterName" config:type="string">SECRET</config:config-item>',
                 "Thumbnails/thumbnail.png": "SECRET", "Pictures/1.jpg": jpeg_bytes(),
                 "META-INF/manifest.xml": '<m><manifest:file-entry manifest:full-path="Thumbnails/thumbnail.png" '
                                          'manifest:media-type="image/png"/></m>'}, stored={"mimetype"})
    clean(p)
    assert "Keep" in read(p, "content.xml") and "Thumb" not in read(p, "META-INF/manifest.xml")
    first = zipfile.ZipFile(p).infolist()[0]
    assert first.filename == "mimetype" and first.compress_type == zipfile.ZIP_STORED


def test_epub_stays_valid(tmp_path):
    p = tmp_path / "a.epub"
    opf = ('<package unique-identifier="uid"><metadata><dc:title>SECRET</dc:title><dc:language>en</dc:language>'
           '<dc:identifier id="uid">SECRET-1</dc:identifier><dc:creator id="c">SECRET</dc:creator>'
           '<meta refines="#c" property="role">aut</meta><meta name="cover" content="img1"/>'
           '<meta property="dcterms:modified">2026-01-01T00:00:00Z</meta><meta name="calibre:x" content="SECRET"/>'
           '</metadata></package>')
    make_zip(p, {"mimetype": "application/epub+zip",
                 "META-INF/container.xml": '<rootfile full-path="O/c.opf"/>', "O/c.opf": opf,
                 "O/toc.ncx": '<meta name="dtb:uid" content="SECRET-1"/>', "O/a.jpg": jpeg_bytes(),
                 "O/a.xhtml": '<html><head><meta name="author" content="SECRET"/></head><body>Keep</body></html>',
                 "iTunesMetadata.plist": "SECRET"}, stored={"mimetype"})
    clean(p)
    out = read(p, "O/c.opf")
    assert '<meta name="cover" content="img1"/>' in out and "<dc:language>en" in out
    assert "dcterms:modified" in out and "refines" not in out
    uid = out.split('id="uid">')[1].split("<")[0]
    assert uid and uid in read(p, "O/toc.ncx")


def test_legacy_or_encrypted_office_is_an_error(tmp_path):
    p = tmp_path / "a.docx"
    p.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 600)
    assert "password" in service.sanitize(p).error


# --- text formats ---

def test_html_bytes_preserved(tmp_path):
    p = tmp_path / "a.html"
    uri = b"data:image/jpeg;base64," + base64.b64encode(jpeg_bytes())
    p.write_bytes(b"<!-- saved from url=(0020)https://SECRET.example/ -->\r\n<meta name=author content='SECRET'>"
                  b"<meta content=\"SECRET > x\" name=\"generator\"><meta name=\"robots\" content=\"noindex\">"
                  b"<meta charset=\"iso-8859-2\"><p>\xe9\xff</p>\r\n<img src=\"" + uri + b"\">")
    assert has(p, "image:inline")
    clean(p)
    out = p.read_bytes()
    assert b"noindex" in out and b"charset" in out and b"<p>\xe9\xff</p>\r\n<img" in out


def test_html_utf16(tmp_path):
    p = tmp_path / "a.html"
    p.write_bytes('\ufeff<meta name="author" content="SECRET"><p>ž</p>'.encode("utf-16-le"))
    clean(p)
    assert p.read_bytes().decode("utf-16") == "<p>ž</p>"


def test_rtf_stays_balanced(tmp_path):
    p = tmp_path / "a.rtf"
    p.write_bytes(rb"{\rtf1\ansi{\info{\author SECRET \{x\}}{\creatim\yr2026\mo1\dy2}{\*\company SECRET}}"
                  rb"{\*\generator SECRET 1.0;}{\*\rsidtbl \rsid123}{\*\revtbl {Unknown;}{SECRET B;}}"
                  rb"\b\insrsid99 Hello \'e9}")
    clean(p)
    out = p.read_text()
    assert out == r"{\rtf1\ansi{\*\revtbl {Unknown;}{Author 1;}}\b\insrsid0 Hello \'e9}"


def test_rtf_hex_photo(tmp_path):
    p = tmp_path / "a.rtf"
    h = jpeg_bytes().hex()
    p.write_text("{\\rtf1 {\\pict\\jpegblip\n" + "\n".join(h[i:i + 78] for i in range(0, len(h), 78)) + "}x}")
    clean(p)
    out = p.read_text()
    assert out.startswith("{\\rtf1 {\\pict\\jpegblip\nffd8") and out.endswith("ffd9}x}")


def test_svg(tmp_path):
    p = tmp_path / "a.svg"
    p.write_text('<?xml version="1.0"?><!-- SECRET --><svg inkscape:export-filename="/home/SECRET/a.png" '
                 'sodipodi:docname="SECRET.svg" width="9"><title>Logo</title><metadata><dc:creator>SECRET</dc:creator>'
                 '</metadata><sodipodi:namedview id="x"/><style>/* <!-- keep --> */</style><path d="M0 0"/></svg>')
    clean(p)
    assert p.read_text() == ('<?xml version="1.0"?><svg width="9"><title>Logo</title>'
                             '<style>/* <!-- keep --> */</style><path d="M0 0"/></svg>')
    assert not leaks(p)
