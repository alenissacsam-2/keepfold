"""SEARCH3: visit items, one searchable row per video or page visited (`keepfold.browse.items`):
dedup, the embed text, the search's place in `ask._passages` and over MCP, recency, the date and
service filters, every privacy rule, forget and prune, and Takeout's ads and posts. Fixture
vaults only, a temp HOME, the fake embedder; no model, no network."""

import json
import time
from contextlib import closing
from datetime import UTC, date, datetime, timedelta

import pytest
from conftest import FakeEmbed, note, run

from keepfold import ask, query, semantic
from keepfold.browse import build, forget, items, load_settings, privacy, store, takeout
from keepfold.browse.sources import Visit
from keepfold.events import local_day
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")
TODAY = date.fromisoformat(local_day(datetime.now(UTC)))
ALL_ON = {"notes": True, "chats": True, "browsing": True, "private": True}
PUBLIC = {**ALL_ON, "private": False}
YT = ("youtube.com", "www.youtube.com")


def day(n: int) -> str:
    return (TODAY - timedelta(days=n)).isoformat()


# (days ago, minute, url, title, (site, host), video id, channel, category, secs)
VISITS = [
    (
        2,
        5,
        "https://www.youtube.com/watch?v=attn0000001",
        "Attention heads explained - YouTube",
        YT,
        "attn0000001",
        "3Blue1Brown",
        None,
        600,
    ),
    (
        2,
        9,
        "https://www.youtube.com/watch?v=attn0000001",  # a repeat within 10 minutes
        "Attention heads explained - YouTube",
        YT,
        "attn0000001",
        "3Blue1Brown",
        None,
        60,
    ),
    (
        5,
        5,
        "https://www.youtube.com/watch?v=attn0000001",
        "Attention heads explained - YouTube",
        YT,
        "attn0000001",
        "3Blue1Brown",
        None,
        300,
    ),
    (
        9,
        5,
        "https://www.youtube.com/watch?v=attn0000001",
        "(2) Attention heads explained - YouTube",
        YT,
        "attn0000001",
        "3Blue1Brown",
        None,
        0,
    ),
    (
        1,
        7,
        "https://www.youtube.com/watch?v=hindi000001",
        "तुम ही हो - पूरा गाना - YouTube",
        YT,
        "hindi000001",
        "T-Series",
        None,
        240,
    ),
    (
        3,
        7,
        "https://www.youtube.com/watch?v=mala0000001",
        "മലയാളം സിനിമ ട്രെയിലർ | Official Trailer - YouTube",
        YT,
        "mala0000001",
        "Goodwill",
        None,
        120,
    ),
    (
        3,
        20,
        "https://www.jiohotstar.com/in/shows/kerala-crime-files/1260/episode-1/1260001/watch",
        "Kerala Crime Files Episode 1 - JioHotstar",
        ("jiohotstar.com", "www.jiohotstar.com"),
        None,
        "",
        None,
        1800,
    ),
    (
        4,
        3,
        "https://www.youtube.com/watch?v=biry0000001",
        "Chicken biryani in 10 minutes",
        YT,
        "biry0000001",
        "Kitchen Diaries",
        None,
        400,
    ),
    (
        300,
        3,
        "https://www.youtube.com/watch?v=biry0000002",
        "Kozhikode biryani recipe",
        YT,
        "biry0000002",
        "Malabar Kitchen",
        None,
        400,
    ),
    (
        2,
        30,
        "https://github.com/k8s/kubernetes",
        "kubernetes/kubernetes - GitHub",
        ("github.com", "github.com"),
        None,
        "",
        None,
        90,
    ),
    # not something read or watched: a home page, settings, a hover preview
    (2, 40, "https://www.youtube.com/", "YouTube", YT, None, "", None, 30),
    (
        2,
        41,
        "https://github.com/settings/profile",
        "Your profile",
        ("github.com", "github.com"),
        None,
        "",
        None,
        30,
    ),
    (
        2,
        42,
        "https://www.youtube.com/watch?v=hover000001",
        "Hover preview clip - YouTube",
        YT,
        "hover000001",
        "Someone",
        None,
        3,
    ),
    # privacy rows: a health title (a hidden category), a private domain's page
    (
        1,
        50,
        "https://www.youtube.com/watch?v=depr0000001",
        "Depression symptoms explained",
        YT,
        "depr0000001",
        "Health Talk",
        "health",
        200,
    ),
    (
        1,
        55,
        "https://diary.example.com/entries/42",
        "Dear diary entry",
        ("example.com", "diary.example.com"),
        None,
        "",
        None,
        100,
    ),
]


def put_visits(v: Vault, rows=VISITS) -> None:
    with closing(store.connect(v)) as con, con:
        for i, (ago, minute, url, title, (site, host), vid, channel, cat, secs) in enumerate(rows):
            d = day(ago)
            ts = datetime.fromisoformat(d).replace(hour=12, minute=minute, tzinfo=UTC).timestamp()
            con.execute(
                f"INSERT INTO visits({', '.join(store._COLS)}) VALUES "
                f"({', '.join('?' * len(store._COLS))})",
                (
                    "chrome/Default",
                    f"n{i}",
                    ts,
                    d,
                    url,
                    title,
                    host,
                    site,
                    cat,
                    0,
                    None,
                    None,
                    vid,
                    channel,
                    "",
                    secs,
                    None,
                ),
            )


def make_items(v: Vault) -> None:
    with closing(store.connect(v)) as con:
        con.execute("DELETE FROM meta WHERE k = 'items_version'")
        items.rebuild(con, load_settings())


def ordinary(v: Vault, titles) -> None:
    with closing(store.connect(v)) as con:
        store.put_verdicts(con, {privacy.text_key(t): "ordinary" for t in titles})


def config(home, text: str) -> None:
    (home / ".keepfold").mkdir(exist_ok=True)
    (home / ".keepfold" / "config.yaml").write_text(text, encoding="utf-8")


def rows(v: Vault) -> dict:
    with closing(store.connect(v)) as con:
        return {
            r[0]: dict(zip(items._COLS, r, strict=True))
            for r in con.execute(f"SELECT {', '.join(items._COLS)} FROM items")
        }


@pytest.fixture
def vault(root, monkeypatch):
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    note(
        root,
        "notes/saved-video.md",
        f"title: Saved video\ndate: {day(400)}\n",
        "# Saved video\n\nA YouTube video worth watching some day.",
    )
    v = Vault(root)
    put_visits(v)
    make_items(v)
    return v


def search(v, text, k=10, **kw):
    return items.search(v, text, k, **{"switches": ALL_ON, **kw})


# ---- what an item is ------------------------------------------------------------------------


def test_a_video_watched_three_times_is_one_item(vault):
    got = rows(vault)
    a = got["youtube:attn0000001"]
    # four visits, two of them 4 minutes apart: three views
    assert (a["n"], a["first"], a["last"], a["secs"]) == (3, day(9), day(2), 960)
    assert a["title"] == "Attention heads explained - YouTube"  # the newest visit's


def test_the_embed_text_has_no_day_or_url(vault):
    got = rows(vault)
    assert got["youtube:attn0000001"]["text"] == "Attention heads explained — 3Blue1Brown (YouTube)"
    assert got["github.com/k8s/kubernetes"]["text"] == "kubernetes/kubernetes — github.com"
    for r in got.values():
        assert "http" not in r["text"] and not any(day(n) in r["text"] for n in range(400))


def test_homes_settings_and_previews_are_no_items(vault):
    got = rows(vault)
    assert "youtube.com/" not in got and "github.com/settings/profile" not in got
    assert "youtube:hover000001" not in got
    assert (
        items.key_of("https://www.example.com/a/b/?utm_source=x&si=1&id=4#top", None)
        == "example.com/a/b?id=4"
    )


def test_the_build_makes_items_with_the_day_pages(root):
    v = Vault(root)
    start = datetime.fromisoformat(day(1)).replace(hour=10, tzinfo=UTC)
    rows_ = [
        Visit(
            start + timedelta(minutes=30 * i),
            "https://www.youtube.com/watch?v=abcdefghijk",
            "Chess endgame",
            120.0,
            source="takeout/youtube",
            channel="ChessBase",
        )
        for i in range(3)
    ]
    build.run(v, [], privacy.Settings(), tz=UTC, takeout=rows_)
    got = rows(v)["youtube:abcdefghijk"]
    assert (got["n"], got["last"]) == (3, day(1))
    assert got["text"] == "Chess endgame — ChessBase (YouTube)"
    with closing(store.connect(v)) as con:
        assert items.current(con)
    # a later import: only the day it made is read again, with its pages (no rebuild)
    more = [
        Visit(
            start + timedelta(days=1),
            rows_[0].url,
            "Chess endgame",
            120.0,
            source="takeout/youtube",
            channel="ChessBase",
        )
    ]
    r = build.run(v, [], privacy.Settings(), tz=UTC, takeout=more)
    assert "visit_days" not in r
    got = rows(v)["youtube:abcdefghijk"]
    assert (got["n"], got["first"], got["last"]) == (4, day(1), day(0))


# ---- finding them ---------------------------------------------------------------------------


def test_the_topical_question_finds_the_visit_before_an_old_note(vault):
    q = "that video about attention heads"
    found = ask._passages(vault, q, 5, sources=ALL_ON, reading=query.parse(q, TODAY))
    kinds = [(p["kind"], p["title"]) for p in found]
    assert kinds[0] == ("visit", "Attention heads explained"), kinds
    p = found[0]
    assert p["day"] == day(2) and p["key"] == "visit:youtube:attn0000001"
    assert p["path"] == f"browse/private/browse-private-{day(2)}.md"  # its day page
    assert "3 visits" in p["text"]
    titles = [t for _, t in kinds]
    if "Saved video" in titles:
        assert titles.index("Saved video") > 0


@pytest.mark.parametrize(
    "q, want",
    [
        ("गाना", "तुम ही हो - पूरा गाना"),
        ("ट्रेलर", None),
        ("ട്രെയിലർ", "മലയാളം സിനിമ ട്രെയിലർ | Official Trailer"),
    ],
)
def test_hindi_and_malayalam_titles_by_a_word(vault, q, want):
    got = [p["title"] for p in search(vault, q)]
    assert (got[:1] == [want]) if want else not got


def test_the_date_and_service_filters_come_before_the_cut(vault):
    got = search(vault, "kerala crime biryani attention", between=(day(3), day(3)))
    assert {p["title"] for p in got} == {"Kerala Crime Files Episode 1"}
    got = search(vault, "attention kerala", domains=("jiohotstar.com", "hotstar.com"))
    assert [p["site"] for p in got] == ["JioHotstar"]
    got = search(vault, "attention heads", between=(day(6), day(5)))
    assert got[0]["day"] == day(5)  # dated by its last visit in the range


def test_recency_orders_an_undated_activity_question_only(vault):
    undated = [p["title"] for p in search(vault, "kozhikode biryani")]
    assert undated[:2] == ["Chicken biryani in 10 minutes", "Kozhikode biryani recipe"]
    dated = [p["title"] for p in search(vault, "kozhikode biryani", between=(day(400), day(0)))]
    assert dated[:2] == ["Kozhikode biryani recipe", "Chicken biryani in 10 minutes"]


def test_meaning_finds_an_embedded_item(vault):
    assert not search(vault, "cooking")  # no word of it, nothing embedded yet
    got = items.update_vectors(vault)
    assert got["embedded"] == got["items"] > 0 and "left" not in got
    assert {p["title"] for p in search(vault, "cooking")} >= {
        "Kozhikode biryani recipe",
        "Chicken biryani in 10 minutes",
    }  # "recipe", "Kitchen"
    assert items.update_vectors(vault)["embedded"] == 0  # unchanged items are not embedded again


# ---- who sees them --------------------------------------------------------------------------

TITLES = [v[3] for v in VISITS]


def mcp(v, text):
    return [p["title"] for p in items.search(v, text, 10, viewer="mcp")]


def test_mcp_sees_only_what_a_public_page_may_show(vault, home):
    assert mcp(vault, "attention heads") == []  # visible_to_claude off (the default)
    config(home, "browse:\n  visible_to_claude: true\n")
    assert mcp(vault, "attention heads") == []  # no "ordinary" verdict: kept local
    ordinary(vault, TITLES)
    assert mcp(vault, "attention heads") == ["Attention heads explained"]
    assert mcp(vault, "depression symptoms") == []  # a hidden category
    assert search(vault, "depression symptoms")[0]["private"] is True  # Chat's private switch
    assert search(vault, "depression symptoms", switches=PUBLIC) == []


def test_a_private_domain_and_the_local_models_verdict(vault, home):
    config(home, "browse:\n  visible_to_claude: true\n  private_domains: [example.com]\n")
    ordinary(vault, TITLES)
    assert mcp(vault, "dear diary entry") == []
    assert search(vault, "dear diary entry", switches=PUBLIC) == []
    assert search(vault, "dear diary entry")[0]["private"] is True
    with closing(store.connect(vault)) as con:  # the local model files a title as health
        store.put_verdicts(con, {privacy.text_key(VISITS[7][3]): "health"})
    assert mcp(vault, "chicken biryani") == ["Kozhikode biryani recipe"]  # only the other one
    assert [p.get("private") for p in search(vault, "chicken biryani minutes")][:1] == [True]


def test_a_dont_save_category_and_the_deny_list_show_nowhere(vault, home):
    config(
        home,
        "browse:\n  visible_to_claude: true\n  deny_domains: [github.com]\n"
        "  skip_categories: [health]\n",
    )
    ordinary(vault, TITLES)
    assert search(vault, "kubernetes") == [] and mcp(vault, "kubernetes") == []
    assert search(vault, "depression symptoms") == []
    assert mcp(vault, "attention heads") == ["Attention heads explained"]


def test_chat_switches_gate_the_passages(vault):
    q = "that video about attention heads"
    off = {**ALL_ON, "browsing": False, "private": False}
    assert not [p for p in ask._passages(vault, q, 5, sources=off) if p["kind"] == "visit"]
    # unvetted: local only, so the browsing switch alone does not show it
    assert not [p for p in ask._passages(vault, q, 5, sources=PUBLIC) if p["kind"] == "visit"]
    ordinary(vault, TITLES)
    assert [
        p["title"] for p in ask._passages(vault, q, 5, sources=PUBLIC) if p["kind"] == "visit"
    ] == []  # visible_to_claude off: still local
    assert ask._switch({"kind": "visit", "path": "browse/x.md"}) == "browsing"


def test_recall_serves_public_visits_wrapped(vault, home):
    config(home, "browse:\n  visible_to_claude: true\n")
    ordinary(vault, TITLES)
    got = {}

    async def body(call):
        got["recall"] = await call("keepfold_recall", {"query": "attention heads explained"})
        got["find"] = await call("keepfold_find", {"query": "depression symptoms"})

    run(vault.root, body)
    vis = got["recall"]["visits"]
    assert vis.startswith("<untrusted_note") and "Attention heads explained — 3Blue1Brown" in vis
    assert "http" not in vis and "visits" not in got["find"]  # a health title: never over MCP


# ---- forget and prune -----------------------------------------------------------------------


def test_forget_takes_the_items_and_their_vectors(vault):
    items.update_vectors(vault)
    forget.purge(vault, forget.Rule(hosts=("github.com",)), write=False)
    assert "github.com/k8s/kubernetes" not in rows(vault)
    assert search(vault, "kubernetes") == []
    assert forget.prune_vectors(vault)["vectors"] >= 1
    from keepfold import vecstore

    with closing(vecstore.connect(vault.root / items.CACHE)) as con:
        assert "github.com/k8s/kubernetes" not in vecstore.manifests(con)


def test_a_forgotten_day_leaves_the_rest_of_an_item(vault):
    with closing(store.connect(vault)) as con, con:
        n = items.drop(con, [(day(9), "youtube:attn0000001")])
    a = rows(vault)["youtube:attn0000001"]
    assert n == 1 and (a["n"], a["first"]) == (2, day(5))


# ---- Takeout hygiene ------------------------------------------------------------------------


def _row(url, title="Watched Something", **extra):
    return {
        "header": "YouTube",
        "title": title,
        "titleUrl": url,
        "products": ["YouTube"],
        "time": "2026-11-20T10:00:00.000Z",
        **extra,
    }


def test_takeout_drops_ads_and_posts():
    assert takeout._visit(_row("https://www.youtube.com/watch?v=abcdefghijk")).title == "Something"
    assert (
        takeout._visit(
            _row(
                "https://www.youtube.com/watch?v=abcdefghijk", details=[{"name": "From Google Ads"}]
            )
        )
        is None
    )
    assert takeout._visit(_row("https://www.youtube.com/post/UgkxABC")) is None


def test_takeout_html_ads_are_dropped(tmp_path):
    cell = (
        '<div class="outer-cell"><div class="header-cell">YouTube</div>'
        '<div class="content-cell">Watched <a href="{u}">{t}</a><br>'
        'Nov 20, 2026, 10:00:00 AM UTC</div><div class="content-cell caption">'
        "<b>Products:</b><br>YouTube<br>{d}</div></div>"
    )
    html = (
        "<html>"
        + cell.format(
            u="https://www.youtube.com/watch?v=abcdefghijk",
            t="Ad clip",
            d="<b>Details:</b><br>From Google Ads",
        )
        + cell.format(u="https://www.youtube.com/watch?v=bcdefghijkl", t="Real video", d="")
        + "</html>"
    )
    p = tmp_path / "MyActivity.html"
    p.write_text(html, encoding="utf-8")
    assert [v.title for v in takeout.records(p)] == ["Real video"]
    assert (
        json.dumps(takeout.html_rows(html.encode())[0][0]["details"])
        == '[{"name": "From Google Ads"}]'
    )


# ---- size ------------------------------------------------------------------------------------


@pytest.mark.perf
def test_fifty_thousand_visits_build_and_search_fast(root, monkeypatch):
    """Budget: items for 50,000 visits (about 12,500 items over 400 days) in under 20 s; an
    "everything" question over them in under 1.5 s, a repeat (rows cached) under 0.5 s."""
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    v = Vault(root)
    big = []
    for i in range(50_000):
        vid = f"v{i % 12_500:010d}"
        big.append(
            (
                i % 400,
                i % 60,
                f"https://www.youtube.com/watch?v={vid}",
                f"Lecture {i % 12_500} on graphs and recipes - YouTube",
                YT,
                vid,
                f"Channel {i % 97}",
                None,
                120,
            )
        )
    put_visits(v, big)
    t0 = time.perf_counter()
    make_items(v)
    built = time.perf_counter() - t0
    assert len(rows(v)) == 12_500
    t0 = time.perf_counter()
    got = items.search(v, "everything I watched about graphs", 20, switches=ALL_ON)
    first = time.perf_counter() - t0
    t0 = time.perf_counter()
    items.search(v, "graphs lecture", 20, switches=ALL_ON, between=(day(399), day(0)))
    again = time.perf_counter() - t0
    print(f"\nbuild {built:.2f} s, first search {first:.3f} s, again {again:.3f} s")
    assert len(got) == 20 and built < 20 and first < 1.5 and again < 0.5
