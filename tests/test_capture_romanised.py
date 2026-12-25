"""The quick search (`?` in the capture box, POST /api/capture/recall) meets a romanised word with a
page in script, through the phonetic arm of recall: "padhai" finds "पढ़ाई". Made-up pages in a copy
of tests/fixtures/vault_mini and a temp home only."""

import statistics
import time

import pytest
from _app_helpers import _serve
from conftest import note

from keepfold.mcp_server import Keepfold
from keepfold.vault import Vault

PAGES = {  # id: title (each page's body repeats it)
    "hi": "पढ़ाई की योजना",
    "ml": "എന്റെ കുറിപ്പുകൾ",
    "ur": "میری کتابیں",
    "study-plan": "Study plan",
    "padhai-log": "Padhai log",
    "roman-ur": "chemistry ka imtihan",
    "roman-sabaq": "meray sabaq ke notes",
    "roman-qanoon": "qanoon ka mazmoon",
    "roman-hindi": "mera exam kab hai",  # Roman Hindi: no word of Urdu's own, so no key
}


@pytest.fixture
def app(root_committed, home):
    (root_committed / ".keepfold").mkdir(exist_ok=True)
    for pid, title in PAGES.items():
        note(root_committed, f"notes/{pid}.md", f'title: "{title}"\n', f"# {title}\n\n{title}.")
    srv, a = _serve(root_committed)
    yield a
    srv.shutdown()
    srv.server_close()


def ids(app, q):
    return [h["id"] for h in app.capture_recall({"q": q})["hits"]]


def find_ids(app, q):
    hits = Keepfold(Vault(app.root))._find(q, None, 5, None, None, None).get("hits") or []
    return [h["id"] for h in hits]


@pytest.mark.parametrize(
    ("q", "want"),
    [
        ("padhai plan", "hi"),  # Hindi
        ("padhai", "hi"),
        ("ente kurippukal", "ml"),  # Malayalam
        ("meri kitabein", "ur"),  # Roman Urdu: one function word and a key of the page's word
    ],
)
def test_a_romanised_query_finds_the_page_in_script(app, q, want):
    got = ids(app, q)
    assert want in got and got[0] in (want, "padhai-log")  # "Padhai log" is the exact word's page


@pytest.mark.parametrize(
    ("q", "want"),
    [("امتحان", "roman-ur"), ("سبق", "roman-sabaq"), ("قانون کا مضمون", "roman-qanoon")],
)
def test_an_urdu_script_query_finds_the_roman_urdu_page(app, q, want):
    got = ids(app, q)
    assert want in got and "roman-hindi" not in got


def test_the_exact_word_ranks_before_the_sound_alike(app):
    assert ids(app, "padhai") == ["padhai-log", "hi"]  # find's own hit first, then the script page


def test_a_romanised_query_that_matches_nothing_shows_nothing(app):
    for q in ("khelna", "zzzqqq", "gaadi nahi", "kheti baadh"):
        assert ids(app, q) == [], q


@pytest.mark.parametrize("q", ["study plan", "plan", "log", "study", "kitchen"])
def test_an_english_query_is_find_unchanged(app, q):
    assert ids(app, q) == find_ids(app, q)


def test_a_date_phrase_still_filters_and_still_sounds_out_the_rest(app):
    # every page was written today: "today" keeps the Hindi page, "yesterday" drops it
    assert ids(app, "padhai today") == ["padhai-log", "hi"]
    assert ids(app, "padhai yesterday") == []
    for q in ("yesterday", "pichle hafte", "last week"):  # only a date: nothing to sound out
        assert ids(app, q) == find_ids(app, q), q


def test_private_pages_stay_hidden(app):
    note(app.root, "notes/gupt.md", 'title: "गुप्त पढ़ाई"\nprivate: true\n', "# गुप्त पढ़ाई\n\nगुप्त।")
    assert "gupt" not in ids(app, "padhai")


@pytest.mark.perf
def test_the_quick_search_stays_fast_with_a_romanised_word(app):
    for k in range(300):
        note(app.root, f"notes/n{k}.md", f'title: "Page {k}"\n', f"# Page {k}\n\nplan {k} reading.")
    ids(app, "plan")  # the index and the memos warm
    core, took = Keepfold(Vault(app.root)), {}
    for q in ("plan", "padhai plan", "ente kurippukal", "meri kitabein"):
        runs, finds = [], []
        for _ in range(20):
            t = time.perf_counter()
            ids(app, q)
            runs.append((time.perf_counter() - t) * 1000)
            t = time.perf_counter()
            core._find(q, None, 5, None, None, None)
            finds.append((time.perf_counter() - t) * 1000)
        took[q] = sorted(runs)[-2]  # p95 of 20
        extra = statistics.median(runs) - statistics.median(finds)
        print(f"{q!r}: median {statistics.median(runs):.1f} ms, p95 {took[q]:.1f} ms, +{extra:.1f}")
        assert extra < 15, (q, extra)  # what the phonetic arm adds to find's own cost
    assert max(took.values()) < 400, took
