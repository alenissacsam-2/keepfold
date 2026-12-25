"""Titles with no ASCII letter (Hindi, Chinese, Malayalam, Cyrillic) become pages: page_slug
gives them a stable id, where slugify alone refused them or kept only their digits. A Brahmic title
reads aloud in it ("ganit-<6 hex>"); one in a script translit has no sound for gets t-<8 hex>, as
every page made before readable names has."""

import itertools
from datetime import UTC, date, datetime, timedelta

import pytest
from conftest import run

from keepfold.catalog import Catalog, legacy_slug, page_slug, slugify
from keepfold.events import local_day
from keepfold.vault import ID_RE, Vault

pytestmark = pytest.mark.usefixtures("home")

TITLES = ["गणित", "线性代数", "ഗണിതം", "Линейная алгебра"]


@pytest.mark.parametrize(
    "title",
    ["Binary search", "C++ & C#", "Two Sum II", "Café crème", "1984", "2024-11-01", "Kafka 3"],
)
def test_a_title_that_works_today_keeps_its_id(title):
    assert page_slug(title) == slugify(title) != ""


def test_non_latin_ids_are_valid_stable_and_distinct():
    ids = [page_slug(t) for t in [*TITLES, "Лекция 3", "Тема 3"]]
    assert all(ID_RE.fullmatch(i) for i in ids)
    assert len(set(ids)) == len(ids)  # 'Лекция 3' and 'Тема 3' no longer both become '3'
    assert page_slug("  गणित ") == page_slug("गणित")
    assert page_slug("ЛЕКЦИЯ 3") == page_slug("лекция   3")
    assert page_slug("!!! ---") == page_slug("") == ""


# pinned: a change to translit that moves one of these ids strands the pages made under it
READ_ALOUD = {
    "गणित": "ganit-5c9636",
    "ഗണിതം": "ganitham-855911",
    "भारत का संविधान": "bhaarat-kaa-sanvidhaan-7d11ab",
    "പഠന പദ്ധതി": "pathana-paddhathi-9edc45",
    "ਪੰਜਾਬੀ ਗਣਿਤ": "panjaabii-ganit-cc9b4b",
    "गणित 3": "ganit-3-3038cb",
    "ᱥᱟᱱᱛᱟᱲᱤ": "santari-142ee7",
}


@pytest.mark.parametrize(("title", "want"), READ_ALOUD.items())
def test_a_brahmic_title_reads_aloud_in_its_id(title, want):
    assert page_slug(title) == want and ID_RE.fullmatch(want)


def test_a_script_with_no_reading_keeps_the_legacy_id():
    for title in ("线性代数", "日本語", "Линейная алгебра", "Лекция 3", "میری کتابیں"):
        assert page_slug(title) == legacy_slug(title) and page_slug(title).startswith("t-")
    assert legacy_slug("Binary search") == legacy_slug("1984") == legacy_slug("!!!") == ""
    # a page made before readable names: its hash is still the tail of the new id
    assert page_slug("गणित").endswith(legacy_slug("गणित")[2:8])


def test_a_thousand_hindi_titles_make_a_thousand_valid_stable_ids():
    syllables = [c + v for c in "कखगचजतदनपमरल" for v in ("", "ा", "ि", "ु", "े")][:10]
    titles = ["".join(t) for t in itertools.product(syllables, repeat=3)]
    assert len(set(titles)) == 1000
    ids = [page_slug(t) for t in titles]
    assert all(ID_RE.fullmatch(i) and len(i) <= 81 for i in ids)
    assert len(set(ids)) == 1000 and ids == [page_slug(t) for t in titles]


def test_a_long_title_gets_a_short_id():
    title = " ".join(["विश्वविद्यालय"] * 12)
    got = page_slug(title)
    assert len(got) <= 55 and ID_RE.fullmatch(got) and got.endswith(legacy_slug(title)[2:8])


def test_keepfold_add_takes_non_latin_titles(root):
    async def body(call):
        await call("keepfold_start")
        for t in TITLES:
            out = await call("keepfold_add", {"kind": "note", "title": t})
            assert out["id"] == page_slug(t) and ID_RE.fullmatch(out["id"]), out
            c = await call(
                "keepfold_add", {"kind": "concept", "title": t + " 2", "parent": "dsa.arrays"}
            )
            assert c["id"] == page_slug(t + " 2"), c
        dup = await call("keepfold_add", {"kind": "note", "title": "गणित"})
        assert dup["error"] == "duplicate_suggested" and page_slug("गणित") in dup["did_you_mean"]
        cdup = await call(
            "keepfold_add", {"kind": "concept", "title": "गणित 2", "parent": "dsa.arrays"}
        )
        assert cdup["error"] == "duplicate_suggested"
        other = await call("keepfold_add", {"kind": "note", "title": "भौतिकी"})
        assert other["id"] == page_slug("भौतिकी") != page_slug("गणित")
        a = await call("keepfold_add", {"kind": "note", "title": "Лекция 3"})
        b = await call("keepfold_add", {"kind": "note", "title": "Тема 3"})
        assert a["id"] != b["id"] and "3" not in (a["id"], b["id"]), (a, b)
        ascii_ = await call("keepfold_add", {"kind": "note", "title": "Binary search"})
        assert ascii_["id"] == "binary-search"
        bad = await call("keepfold_add", {"kind": "note", "title": "!!! ---"})
        assert bad["error"] == "invalid_argument" and "letter or digit" in bad["message"]

    run(root, body)
    assert (root / "notes" / f"{page_slug('गणित')}.md").is_file()


def test_add_a_date_takes_a_hindi_name(root_committed, home):
    from test_app import _serve, call

    (root_committed / ".keepfold").mkdir(exist_ok=True)
    srv, app = _serve(root_committed)
    try:
        day = (date.fromisoformat(local_day(datetime.now(UTC))) + timedelta(days=9)).isoformat()
        code, out, _, _ = call(
            app, "POST", "/api/home/date", {"what": "गणित परीक्षा", "when": day, "kind": "exam"}
        )
        assert code == 200 and out["title"] == "गणित परीक्षा", out
        assert out["id"] == page_slug("गणित परीक्षा")
    finally:
        srv.shutdown()
        srv.server_close()


def test_a_lesson_made_before_readable_names_is_found_again_not_made_twice(root, monkeypatch):
    track = {
        "kind": "track",
        "title": "Hindi course",
        "fields": {"subject": "Hindi"},
        "syllabus": [{"unit": "Basics", "lessons": ["गणित", "भौतिकी"]}],
    }
    more = {**track, "syllabus": [{"unit": "Basics", "lessons": ["गणित", "भौतिकी", "रसायन"]}]}

    async def first(call):
        await call("keepfold_add", track)

    async def second(call):
        await call("keepfold_add", more)

    with monkeypatch.context() as old:  # the build before readable names: translit reads nothing
        old.setattr("keepfold.catalog._read_aloud", lambda title: "")
        run(root, first)
    made = {e.id for e in Catalog.load(Vault(root)).entries.values() if e.kind == "concept"}
    assert {legacy_slug("गणित"), legacy_slug("भौतिकी")} <= made
    run(root, second)
    now = {e.id for e in Catalog.load(Vault(root)).entries.values() if e.kind == "concept"}
    assert now - made == {page_slug("रसायन")}  # only the new lesson: the two old ones are reused
