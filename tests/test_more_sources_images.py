"""O7: .pptx slides and images (OCR) as documents. Fixtures are built here: a deck with
zipfile, a JPEG with Pillow; the OCR engine is faked, as the tesseract tests do."""

import io
import zipfile

import pytest

from keepfold import more_sources, sources, watch
from keepfold.vault import Vault

NS = (
    'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
    'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
)


def _sp(kind: str, *lines: str) -> str:
    paras = "".join(f"<a:p><a:r><a:t>{ln}</a:t></a:r></a:p>" for ln in lines)
    return (
        f'<p:sp><p:nvSpPr><p:cNvPr id="1" name="x"/><p:cNvSpPr/><p:nvPr><p:ph type="{kind}"/>'
        f"</p:nvPr></p:nvSpPr><p:txBody>{paras}</p:txBody></p:sp>"
    )


def _pptx() -> bytes:
    """Two slides, stored out of order in the zip; slide 1 has a body and notes, slide 2 a
    title only. The notes also hold a slide-number placeholder that must not be read."""
    out = io.BytesIO()
    rels = (
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="r1" Type="http://x/relationships/notesSlide" '
        'Target="../notesSlides/notesSlide1.xml"/></Relationships>'
    )
    with zipfile.ZipFile(out, "w") as z:
        z.writestr(
            "ppt/slides/slide2.xml",
            f"<p:sld {NS}><p:cSld><p:spTree>{_sp('title', 'Tries')}</p:spTree></p:cSld></p:sld>",
        )
        z.writestr(
            "ppt/slides/slide1.xml",
            f"<p:sld {NS}><p:cSld><p:spTree>{_sp('body', 'Min at the root')}"
            f"{_sp('title', 'Heaps')}</p:spTree></p:cSld></p:sld>",
        )
        z.writestr("ppt/slides/_rels/slide1.xml.rels", rels)
        z.writestr(
            "ppt/notesSlides/notesSlide1.xml",
            f"<p:notes {NS}><p:cSld><p:spTree>{_sp('sldNum', '1')}"
            f"{_sp('body', 'Draw the tree first')}</p:spTree></p:cSld></p:notes>",
        )
        z.writestr(
            "docProps/core.xml",
            '<cp:coreProperties xmlns:cp="x" xmlns:dc="http://purl.org/dc/elements/1.1/">'
            "<dc:title>Data structures</dc:title></cp:coreProperties>",
        )
    return out.getvalue()


def _jpeg(gps: bool = False) -> bytes:
    from PIL import Image

    im, exif = Image.new("RGB", (40, 20), "white"), Image.Exif()
    exif.get_ifd(0x8769)[36867] = "2025:03:04 10:00:00"
    if gps:
        ifd = exif.get_ifd(0x8825)
        ifd.update({1: "S", 2: (12.0, 50.0, 0.0), 3: "W", 4: (77.0, 40.0, 0.0)})
    out = io.BytesIO()
    im.save(out, "JPEG", exif=exif)
    return out.getvalue()


def _items(name: str, data: bytes, **kw):
    src = more_sources.doc_source(
        name,
        len(data),
        0.0,
        lambda *a, **k: data,
        lambda kind, d: {"pptx": more_sources._pptx, "image": more_sources._image}[kind](d),
    )
    return list(src.items())


@pytest.fixture
def fake_ocr(monkeypatch):
    monkeypatch.setattr(more_sources, "_ocr_engine", lambda: ("tesseract", "eng"))
    monkeypatch.setattr(more_sources, "_ocr", lambda engine, page: "Heap sort\nO(n log n)")


def test_pptx_gives_titles_text_and_notes_in_slide_order():
    title, made, text = more_sources._pptx(_pptx())
    assert (title, made) == ("Data structures", "")
    assert text == "Slide 1: Heaps\nMin at the root\nNotes:\nDraw the tree first\nSlide 2: Tries"
    assert more_sources._pptx(b"\xd0\xcf\x11\xe0 locked") == "encrypted"
    assert more_sources._pptx(b"not a zip") == "unreadable"


def test_pptx_in_a_folder_import_is_one_page(root_plain, tmp_path):
    d = tmp_path / "slides"
    d.mkdir()
    (d / "week1.pptx").write_bytes(_pptx())
    r = sources.run(Vault(root_plain), more_sources.docs_source(d), sources.Audience.CLOUD)
    assert r["imported"] == 1
    page = next((root_plain / "resources").glob("docs-*.md")).read_text("utf-8")
    assert "Data structures" in page and page.index("Slide 1") < page.index("Slide 2")


def test_image_with_a_fake_engine_is_one_page_with_the_ocr_mark(fake_ocr):
    (item,) = _items("board.jpg", _jpeg(), images=True)
    assert item.text.startswith("Heap sort\nO(n log n)") and item.date == "2025-03-04"
    assert item.text.endswith(more_sources.ocr_line("tesseract"))


def test_image_exif_gps_is_rounded_and_nothing_else_kept(fake_ocr):
    (item,) = _items("board.jpg", _jpeg(gps=True))
    assert "Taken near -12.8, -77.7." in item.text  # 0.1 degree, never the exact point
    assert "12.83" not in item.text


def test_image_without_an_engine_is_a_skip_not_an_error(monkeypatch):
    monkeypatch.setattr(more_sources, "_ocr_engine", lambda: None)
    assert _items("board.jpg", _jpeg()) == [more_sources.NO_OCR]
    assert more_sources.NO_OCR in more_sources.DOC_SKIPS


def test_image_with_no_text_is_skipped(monkeypatch):
    monkeypatch.setattr(more_sources, "_ocr_engine", lambda: ("tesseract", "eng"))
    monkeypatch.setattr(more_sources, "_ocr", lambda engine, page: "")
    assert _items("photo.png", _jpeg()) == ["scanned or no text"]


def test_images_in_a_folder_need_the_opt_in(root_plain, tmp_path):
    d = tmp_path / "shots"
    d.mkdir()
    (d / "a.png").write_bytes(_jpeg())
    assert list(more_sources.docs_source(d).items()) == ["not a document"]
    # one image given by its path is asked for by name
    assert more_sources._skip_reason("a.png", (), images=True) is None


def test_watch_remembers_the_images_choice(root_plain, tmp_path):
    v, d = Vault(root_plain), tmp_path / "shots"
    d.mkdir()
    assert "images" not in watch.add(v, d)
    assert watch.add(v, d, images=True)["images"] is True
    assert watch.watched(v)[0]["images"] is True
    assert watch.add(v, d)["path"] == str(d.resolve()) and "images" not in watch.watched(v)[0]
