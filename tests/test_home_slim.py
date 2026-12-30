# ruff: noqa: E501, F811
"""The live home sends no note text: each page row carries a short excerpt, the reader fetches the
page it opens, and the palette's word search runs on the server. The exported snapshot keeps the
bodies (it has no server). Made-up vaults only."""

import json
from pathlib import Path

import pytest
from test_app import _serve, call
from test_home import (
    _cache,
    _note,
    root,  # noqa: F401  (a fixture: vault_mini plus a second domain)
)

from keepfold import home, home_pages
from keepfold.vault import Vault

PAGES = 120
BODY_BYTES = 3000  # a typical note
# the guard: a slim live home costs at most this per page beyond its fixed parts. The full rows
# cost body + about 900 B each; the slim ones about 700 B (props, links and a path stay).
SLIM_PER_PAGE = 1500
LINK = "![pic](http://evil.test/x.png) [click](javascript:alert(1)) <script>alert(2)</script>"


def _fill(root, pages: int = PAGES) -> None:
    """`pages` notes of about 3 KB each; each links to the next; the first holds hostile markup
    and the last a word nothing else has."""
    for i in range(pages):
        text = f"# Note {i}\n\n" + ("Paging swaps frames between memory and disk. " * 70)
        text += f"\nSee [[note-{(i + 1) % pages}]] for more.\n"
        if i == 0:
            text = f"# Note 0\n\n{LINK} opening words.\n" + text
        if i == pages - 1:
            text += "\nThe zyxwvut idea is only here, deep in the text.\n"
        _note(
            root,
            "notes",
            f"note-{i}",
            {"id": f"note-{i}", "title": f"Note {i}", "kind": "note"},
            text,
        )


@pytest.fixture
def big(root):
    _fill(root)
    return root


def _size(x) -> int:
    return len(json.dumps(x, separators=(",", ":")))


def test_the_live_home_rows_carry_an_excerpt_and_no_body_and_stay_small(big):
    srv, app = _serve(big)
    try:
        live = call(app, "GET", "/api/home")[1]
    finally:
        srv.shutdown()
        srv.server_close()
    rows = [p for p in live["pages"] if p["id"].startswith("note-")]
    assert len(rows) == PAGES
    assert all("body" not in p and len(p["excerpt"]) <= home_pages.EXCERPT_MAX for p in rows)
    full = home.blob(Vault(big), stem=False)
    assert all(len(p["body"]) > 2000 for p in full["pages"] if p["id"].startswith("note-"))
    # the bound is per page, so it holds at 5k pages and at 6.6k with the notes' real sizes
    assert _size(live) < 60_000 + SLIM_PER_PAGE * len(live["pages"])
    assert _size(live) < _size(full) / 2  # the text was most of it


def test_the_snapshot_keeps_the_bodies_and_adds_nothing(big):
    snap = home.blob(Vault(big), stem=False)
    row = next(p for p in snap["pages"] if p["id"] == "note-3")
    assert "Paging swaps frames" in row["body"] and "excerpt" not in row and "said" not in row


def test_an_excerpt_is_plain_text_with_no_link_image_or_markup(big):
    srv, app = _serve(big)
    try:
        rows = {p["id"]: p for p in call(app, "GET", "/api/home")[1]["pages"]}
    finally:
        srv.shutdown()
        srv.server_close()
    got = rows["note-0"]["excerpt"]
    assert "opening words" in got
    for bad in ("![", "](", "http", "<script", "javascript", "evil.test"):
        assert bad not in got


def test_a_delta_resends_only_the_changed_row_and_never_its_body(big):
    srv, app = _serve(big)
    try:
        v = call(app, "GET", "/api/home")[1]["v"]
        _note(
            big,
            "notes",
            "note-5",
            {"id": "note-5", "title": "Note 5", "kind": "note"},
            "# New\n\nChanged text " * 50,
        )
        d = call(app, "GET", f"/api/home/delta?since={v}")[1]
        assert d["full"] is False
        up = d["pages"]["upsert"]
        assert [p["id"] for p in up] == ["note-5"] and "body" not in up[0]
        assert up[0]["excerpt"].startswith("Changed text")
        assert _size(d["pages"]) < 1_500 + 40 * len(d["pages"]["order"])  # one row and the id list
        whole = call(app, "GET", "/api/home/delta?since=unknown")[1]
        assert whole["full"] is True and all("body" not in p for p in whole["pages"])
    finally:
        srv.shutdown()
        srv.server_close()


def test_the_page_route_gives_one_pages_text_and_the_lines_that_link_to_it(big):
    srv, app = _serve(big)
    try:
        code, got, _, _ = call(app, "GET", "/api/home/page?id=note-4")
        assert code == 200 and got["id"] == "note-4"
        assert got["body"].startswith("# Note 4") and len(got["body"]) > 2000
        assert got["back"] == {"note-3": "See [[note-4]] for more."}
        assert call(app, "GET", "/api/home/page?id=nope")[0] == 404
        assert call(app, "GET", "/api/home/page")[0] == 404
        assert call(app, "GET", "/api/home/page?id=note-4", token=False)[0] == 401
    finally:
        srv.shutdown()
        srv.server_close()


def test_the_page_route_never_gives_a_private_page(big):
    _note(
        big,
        "notes",
        "secret-one",
        {"id": "secret-one", "title": "S", "kind": "note", "private": True},
        "hidden words\n",
    )
    srv, app = _serve(big)
    try:
        assert call(app, "GET", "/api/home/page?id=secret-one")[0] == 404
        assert call(app, "GET", "/api/home/page?id=secret-one&private=1")[0] == 404
    finally:
        srv.shutdown()
        srv.server_close()


def test_the_find_route_finds_a_word_only_the_text_holds_as_plain_text(big):
    srv, app = _serve(big)
    try:
        code, got, _, _ = call(app, "POST", "/api/home/find", {"q": "zyxwvut"})
        assert code == 200 and [h["id"] for h in got["hits"]] == [f"note-{PAGES - 1}"]
        assert "zyxwvut" in got["hits"][0]["snippet"]
        hostile = call(app, "POST", "/api/home/find", {"q": "opening words"})[1]["hits"]
        assert hostile and not any(
            b in hostile[0]["snippet"] for b in ("![", "](", "<script", "http")
        )
        assert call(app, "POST", "/api/home/find", {"q": ""})[1] == {"hits": []}
        assert call(app, "POST", "/api/home/find", {"q": 3})[0] == 400
        assert call(app, "POST", "/api/home/find", {"q": "x" * 1001})[0] == 400
        assert call(app, "POST", "/api/home/find", {"q": "paging"}, token=False)[0] == 401
    finally:
        srv.shutdown()
        srv.server_close()


def test_an_unchanged_page_is_never_worked_twice(big):
    cache = _cache(big)
    first = cache.slim(cache.get())
    kept = dict(cache.views._derived)
    cache.get()  # no file changed: the same rows
    again = cache.slim(cache.get())
    assert again == first
    assert all(cache.views._derived[i] is d for i, d in kept.items())


# ---- home_pages: the Python side of web/src/title.ts and dash/search.ts ----

CHAT = (
    "# What is a heap?\n\nTimeline: · Source: Perplexity · Date: 2026-09-02 · My turns only · AI answers\n\n"
    "When: 2026-09-02\nWho: me and Perplexity\n\n### 2026-09-02 13:30\n**Me:** What is a heap?\n\n### AI answers\n\n**AI:** Heap"
)


def test_search_text_and_sentence_around_agree_with_the_pages_helpers():
    text = home_pages.search_text(CHAT)
    assert not any(w in text for w in ("Timeline", "Source", "Perplexity", "**"))
    assert home_pages.sentence_around(text, ["heap"]) == "What is a heap?"
    assert (
        home_pages.search_text("- 2026-09-02 chat-2026-09-02-what-is-a-heap-bd0efe What is a heap?")
        == "What is a heap?"
    )
    assert home_pages.sentence_around("One. Two three four. Five.", ["three"]) == "Two three four."
    assert home_pages.sentence_around("nothing here", ["zzz"]) == ""
    long = home_pages.sentence_around("alpha " * 40 + "needle " + "omega " * 40, ["needle"], 60)
    assert "needle" in long and len(long) <= 64 and long.startswith("…") and long.endswith("…")


def test_a_chat_named_only_by_its_app_gets_the_first_words_the_learner_said():
    body = "Timeline: · Source: Gemini CLI · Date: 2026-12-21\n\nWho: me and Gemini CLI\n\n**Me:**\n```\n\nFix the [login](http://x.test) bug on https://x.test/a\nmore\n\n**Me:** later"
    assert home_pages.first_said(body) == "Fix the login bug on"
    assert home_pages.first_said("no turns here") == ""
    views = home_pages.PageViews()
    row = {"id": "c", "title": "Gemini CLI chat 2026-12-21", "body": body}
    assert views.row(row)["said"] == "Fix the login bug on"
    assert "said" not in views.row({**row, "id": "d", "title": "Keepfold architecture"})


def test_seek_ranks_a_title_word_over_an_alias_over_the_summary_over_the_text():
    rows = [
        {"id": "t", "title": "other", "body": "heap in the text"},
        {"id": "s", "title": "x", "summary": "a heap summary", "body": ""},
        {"id": "a", "title": "y", "props": {"aliases": ["heap"]}, "body": ""},
        {"id": "h", "title": "Heap", "body": ""},
        {"id": "n", "title": "none", "body": "tree"},
    ]
    hits = home_pages.PageViews().seek(rows, "heap")
    assert [h["id"] for h in hits] == ["h", "a", "s", "t"]
    assert hits[3]["snippet"] == "heap in the text"
    assert home_pages.PageViews().seek(rows, "heap tree") == []  # every word must be somewhere
    assert home_pages.PageViews().seek(rows, "  ") == []


def test_seek_reads_only_the_first_words_of_a_long_query():
    rows = [{"id": "p", "title": "x", "body": " ".join(f"w{i}" for i in range(30))}]
    words = " ".join(f"w{i}" for i in range(home_pages.SEEK_WORDS))
    views = home_pages.PageViews()
    assert [h["id"] for h in views.seek(rows, words + " absent")] == ["p"]  # the 13th is not read
    assert [h["id"] for h in views.seek(rows, "absent " + words)] == []  # the 1st is


def test_a_page_gives_at_most_back_max_backlink_lines_in_page_order(root):
    n = home_pages.BACK_MAX + 20
    _note(root, "notes", "hub", {"id": "hub", "title": "Hub", "kind": "note"}, "# Hub\n")
    for i in range(n):
        _note(
            root,
            "notes",
            f"zl{i:03d}",
            {"id": f"zl{i:03d}", "title": f"L{i}", "kind": "note"},
            "see [[hub]]\n",
        )
    cache = _cache(root)
    back = cache.page("hub")["back"]
    pages = [p["id"] for p in cache.get()["pages"] if p["id"].startswith("zl")]
    assert len(back) == home_pages.BACK_MAX and list(back) == pages[: home_pages.BACK_MAX]


def test_the_backlink_line_is_the_first_line_naming_the_page():
    body = "Intro\n- see [[t]] for more\n[[t|again]]"
    assert home_pages.back_line(body, "t") == "see [[t]] for more"
    assert home_pages.back_line(body, "u") == ""


# ---- the People tile's mentions (web/src/dash/home/peopleRank.ts) ----

FIXTURE = json.loads(
    (Path(__file__).parent / "fixtures" / "people_mentions.json").read_text("utf-8")
)


def test_mentioned_agrees_with_the_pages_names_matcher_on_the_shared_cases():
    """The same cases web/scripts/home.test.mjs runs through `namedIn`."""
    pages = [{**p, "kind": "person"} for p in FIXTURE["people"]]
    names = home_pages.person_names(pages)
    pattern = home_pages._name_pattern(names)
    for case in FIXTURE["cases"]:
        got = home_pages.mentioned(
            {"title": "", "summary": "", "body": case["text"]}, pattern, names
        )
        assert got == case["ids"], case["text"]


def test_the_live_home_counts_a_person_named_deep_in_a_recent_note(root):
    from datetime import UTC, datetime

    today = datetime.now(UTC).strftime("%Y-%m-%d")
    _note(
        root,
        "people",
        "rohan",
        {"id": "rohan", "title": "Rohan Pillai", "kind": "person", "private": False},
        "# Rohan\n",
    )
    deep = "Filler sentence about paging. " * 80 + "Then Rohan Pillai explained it.\n"
    _note(
        root, "notes", "deep", {"id": "deep", "title": "Deep", "kind": "note", "date": today}, deep
    )
    _note(
        root,
        "notes",
        "old",
        {"id": "old", "title": "Old", "kind": "note", "date": "2020-01-01"},
        deep,
    )
    cache = _cache(root)
    cache._clock = lambda: datetime.now(UTC)
    slim = cache.slim(cache.get())
    assert slim["mentions"] == {"deep": ["rohan"]}  # not the old note, whatever it names
    again = cache.slim(cache.get())
    assert again["mentions"] == slim["mentions"]
    # a delta carries them in its sections
    delta = cache.slim(
        {
            "v": "x",
            "full": False,
            "sections": {},
            "pages": {"upsert": [], "removed": [], "order": []},
        }
    )
    assert delta["sections"]["mentions"] == {"deep": ["rohan"]}


def test_seek_snippet_keeps_the_pages_own_case_and_ranking_stays_case_blind():
    rows = [
        {"id": "c", "title": "Gas", "body": "Plants take in CO2 and make sugar. F = ma is a law."},
        {"id": "z", "title": "Zed", "body": "co2 in lower case"},
    ]
    hits = home_pages.PageViews().seek(rows, "CO2")
    assert [h["id"] for h in hits] == ["c", "z"]  # same order as with a lower-case query
    assert hits[0]["snippet"] == "Plants take in CO2 and make sugar."
    assert hits[1]["snippet"] == "co2 in lower case"
    law = [{"id": "l", "title": "Law", "body": "Motion obeys F = ma, always."}]
    assert (
        home_pages.PageViews().seek(law, "F = ma")[0]["snippet"] == "Motion obeys F = ma, always."
    )
