"""R47 F2: conn_text.office over Office files built in memory (no real document anywhere)."""

import io
import zipfile
from xml.sax.saxutils import escape

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from keepfold_business import conn_text as ct

W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
S = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
A = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'


def build(members, method=zipfile.ZIP_DEFLATED):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", method) as z:
        for name, body in members.items():
            z.writestr(name, body)
    return buf.getvalue()


def docx_xml(lines):
    ps = "".join(f"<w:p><w:r><w:t>{escape(x)}</w:t></w:r></w:p>" for x in lines)
    return f"{HEAD}<w:document {W}><w:body>{ps}</w:body></w:document>"


def docx(lines):
    return build({"word/document.xml": docx_xml(lines)})


def test_docx_paragraphs_and_tables_in_order():
    body = (
        "<w:p><w:r><w:t>Intro</w:t></w:r></w:p>"
        "<w:tbl><w:tr><w:tc><w:p><w:r><w:t>a</w:t></w:r></w:p></w:tc>"
        "<w:tc><w:p><w:r><w:t>b</w:t></w:r></w:p></w:tc></w:tr></w:tbl>"
        "<w:p><w:r><w:t>Out</w:t><w:tab/><w:t>ro</w:t></w:r></w:p>"
    )
    xml = f"{HEAD}<w:document {W}><w:body>{body}</w:body></w:document>"
    assert ct.office("x.DOCX", build({"word/document.xml": xml})) == "Intro\na\tb\nOut\tro"


def test_xlsx_shared_inline_numbers_by_sheet_no_formula():
    sst = (
        f"{HEAD}<sst {S}><si><t>alpha</t></si><si><r><t>be</t></r><r><t>ta</t></r>"
        "<rPh><t>PHON</t></rPh></si></sst>"
    )
    s1 = (
        f"{HEAD}<worksheet {S}><sheetData><row>"
        '<c t="s"><v>0</v></c><c t="s"><v>1</v></c><c><v>42</v></c><c t="s"><v>99</v></c>'
        "<c><f>SUM(A1:B1)</f><v>7</v></c></row></sheetData></worksheet>"
    )
    s2 = (
        f"{HEAD}<worksheet {S}><sheetData><row>"
        '<c t="inlineStr"><is><t>inline</t></is></c></row></sheetData></worksheet>'
    )
    data = build(
        {
            "xl/sharedStrings.xml": sst,
            "xl/worksheets/sheet10.xml": s2,
            "xl/worksheets/sheet2.xml": s1,
        }
    )
    assert ct.office("b.xlsx", data) == "alpha\tbeta\t42\t7\ninline"


def test_pptx_slides_in_numeric_order_notes_ignored():
    def slide(t):
        return f"{HEAD}<p:sld {A} xmlns:p='urn:p'><a:p><a:r><a:t>{t}</a:t></a:r></a:p></p:sld>"

    data = build(
        {
            "ppt/slides/slide10.xml": slide("ten"),
            "ppt/slides/slide2.xml": slide("two"),
            "ppt/notesSlides/notesSlide2.xml": slide("SECRET NOTE"),
        }
    )
    assert ct.office("d.pptx", data) == "two\nten"


def test_unknown_type_and_missing_part():
    assert ct.why("a.txt", b"hi") == "type"
    assert ct.why("a.pdf", b"%PDF") == "type"
    assert ct.why("a.docx", build({"other.xml": "<a/>"})) == "shape"


def test_corrupt_zip():
    assert ct.why("a.docx", b"PK\x03\x04 not a zip") == "corrupt"
    good = docx(["hello"])
    assert ct.office("a.docx", good[: len(good) // 2]) is None
    assert ct.office("a.docx", b"") is None


def test_corrupt_member_data():
    good = bytearray(docx(["hello world " * 50]))
    i = good.index(b"PK\x03\x04")
    for k in range(i + 40, i + 70):  # flip deflate bytes of the first member
        good[k] ^= 0xFF
    assert ct.office("a.docx", bytes(good)) is None


def test_member_count_cap():
    members = {f"f{i}.txt": "" for i in range(ct.MAX_MEMBERS + 1)}
    members["word/document.xml"] = docx_xml(["x"])
    assert ct.why("a.docx", build(members)) == "members"


def test_member_size_cap():
    members = {"word/document.xml": docx_xml(["x"]), "big.bin": b"\0" * (ct.MAX_TOTAL + 1)}
    assert ct.why("a.docx", build(members)) == "size"


def test_total_size_cap():
    half = ct.MAX_TOTAL // 2 + 1
    members = {"word/document.xml": docx_xml(["x"]), "a.bin": b"\0" * half, "b.bin": b"\0" * half}
    assert ct.why("a.docx", build(members)) == "size"


def test_ratio_cap_zip_bomb():
    members = {"word/document.xml": docx_xml(["x"]), "z.bin": b"\0" * (ct.MAX_TOTAL - 1000)}
    data = build(members)
    assert len(data) * ct.MAX_RATIO < ct.MAX_TOTAL  # really a ratio bomb, under every size cap
    assert ct.why("a.docx", data) == "ratio"


def test_encrypted_member_refused():
    data = bytearray(docx(["x"]))
    data[data.index(b"PK\x01\x02") + 8] |= 0x1  # the central directory's general-purpose flag
    assert ct.why("a.docx", bytes(data)) == "encrypted"


def test_odd_compression_method_refused():
    data = build({"word/document.xml": docx_xml(["x"])}, zipfile.ZIP_BZIP2)
    assert ct.why("a.docx", data) == "method"


@pytest.mark.parametrize(
    "dtd",
    [
        '<!DOCTYPE d [<!ENTITY a "x">]>',
        "<!doctype d>",
        "<!DOCTYPE lolz ["
        + '<!ENTITY lol "lol">'
        + '<!ENTITY lol2 "&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;">'
        + "]>",
        '<!ENTITY a "x">',
    ],
)
def test_doctype_and_entity_refused(dtd):
    body = "<w:p><w:r><w:t>&lol2;</w:t></w:r></w:p>"
    xml = f"{HEAD}{dtd}<w:document {W}><w:body>{body}</w:body></w:document>"
    assert ct.why("a.docx", build({"word/document.xml": xml})) == "dtd"


def test_dtd_in_a_sheet_refused_for_xlsx():
    ok = f"{HEAD}<worksheet {S}><sheetData/></worksheet>"
    bad = f'{HEAD}<!DOCTYPE a [<!ENTITY x "y">]><worksheet {S}><sheetData/></worksheet>'
    assert ct.office("a.xlsx", build({"xl/worksheets/sheet1.xml": ok})) == ""
    assert ct.why("a.xlsx", build({"xl/worksheets/sheet1.xml": bad})) == "dtd"


def test_non_utf8_part_refused():
    xml = docx_xml(["x"]).replace("UTF-8", "UTF-16").encode("utf-16")
    assert ct.why("a.docx", build({"word/document.xml": xml})) == "encoding"
    assert ct.why("a.docx", build({"word/document.xml": b"<a>\xff\xfe</a>"})) == "encoding"


def test_malformed_xml_refused():
    assert ct.why("a.docx", build({"word/document.xml": "<w:document"})) == "xml"


def test_external_relationship_ignored():
    rels = (
        f'{HEAD}<Relationships xmlns="urn:rels">'
        '<Relationship Id="r1" Type="x/hyperlink" Target="http://evil.test/x"'
        ' TargetMode="External"/>'
        '<Relationship Id="r2" Type="x/oleObject" Target="file:///C:/s.txt"'
        ' TargetMode="External"/>'
        "</Relationships>"
    )
    data = build({"word/document.xml": docx_xml(["plain"]), "word/_rels/document.xml.rels": rels})
    assert ct.office("a.docx", data) == "plain"


def test_output_capped(monkeypatch):
    monkeypatch.setattr(ct, "TEXT_MAX", 10)
    assert ct.office("a.docx", docx(["a" * 50])) == "a" * 10


def test_refusal_carries_no_content():
    xml = f"{HEAD}<!DOCTYPE SECRETWORD []><w:document {W}/>"
    assert ct.why("a.docx", build({"word/document.xml": xml})) == "dtd"


@settings(max_examples=60, deadline=None)
@given(
    st.lists(
        st.text(st.characters(categories=["L", "N"]), min_size=1, max_size=40),
        min_size=1,
        max_size=8,
    )
)
def test_docx_round_trip(lines):
    assert ct.office("r.docx", docx(lines)) == "\n".join(lines).strip()
