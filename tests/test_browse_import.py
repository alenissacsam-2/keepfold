"""The browse brain, part 2: the import (day pages, private pages, the index, interest signals,
idempotency, the inbox merge, the local LLM hooks) and the regressions found in two privacy
reviews."""
# ruff: noqa: F811  (the helper module's fixtures are taken as arguments)

import json
import os
import re
import socket
import sqlite3
import time
import zipfile
from dataclasses import replace
from datetime import UTC, datetime

import numpy as np
import pytest
from _browse_helpers import (  # noqa: F401  (fixtures, taken as arguments)
    ADULT_PRIVATE,
    CHROME_ROWS,
    LINK,
    REAL_LOAD,
    Embed,
    FakeRunner,
    S,
    browsers,
    chrome_raw,
    chromium,
    files,
    kept,
    m,
    run_import,
    vault,
    visible_files,
)

from keepfold import backup, dashboard, semantic
from keepfold.browse import (
    Settings,
    build,
    daypages,
    placement,
    privacy,
    sources,
)
from keepfold.catalog import Catalog
from keepfold.events import EventLog
from keepfold.index import Index
from keepfold.vault import Vault, secret_pattern


def test_every_long_phase_says_how_far_it_got_in_counts_only(vault, browsers, monkeypatch):
    """The owner saw minutes of silence: each phase reports (every PROGRESS_S, here every
    step), and no line carries a title, URL or search term."""
    from keepfold.browse import sites, vectors

    monkeypatch.setattr(build, "PROGRESS_S", 0)
    monkeypatch.setattr(placement, "PROGRESS_S", 0)
    monkeypatch.setattr(sites, "PROGRESS_S", 0)
    monkeypatch.setattr(semantic, "PROGRESS_S", 0)
    monkeypatch.setattr(semantic, "_embedder", Embed())
    lines: list[str] = []
    run_import(vault, browsers, say=lines.append)
    vectors.update(Vault(vault), progress=lines.append)
    text = "\n".join(lines)
    for phase in (
        "reading its history",
        "filtering: ",
        "topics: embedded ",
        "topics: grouped ",
        "day pages: ",
        "sites: counting",
        "sites: making",
        "files checked",
        "private search: ",
        "embedded ",
    ):
        assert phase in text, phase
    for row in CHROME_ROWS:
        assert row[2].lower() not in text.lower() and "lichess" not in text


def test_import_writes_day_private_and_index_pages(vault, browsers):
    rep = run_import(vault, browsers)
    assert rep["days_from"] == "2026-11-09" and rep["public_written"] == 2
    day = (vault / "browse" / "browse-2026-11-09.md").read_text(encoding="utf-8")
    assert 'kind: "browse"' in day and "Up: [[browse-index]]" in day
    assert (
        "## Topics\n- [[chess]] · 1 h 10 min · 5 pages, 1 video, 1 search\n"
        "- [[cooking]] · 5 min · 1 page\n- 3 other pages\n"
    ) in day
    assert "What I was into: Chess hub (1 h 10 min), Cooking hub (5 min)" in day
    assert "Details are on the private page in Obsidian." in day
    public_only(day, {"Chess hub", "Cooking hub"})
    for marker in (
        "ADULTMARKER",
        "HEALTHMARKER",
        "SIGNINMARKER",
        "DROPMARKER",
        "TOKENMARKER",
        "an ad",
        "?q=",
        "http",
        "lichess",
        "Chess openings",
        "chess openings",
        "Chess endgame",
        "google",
        "youtube",
        "Guitar",
        "Pasta",
    ):
        assert marker not in day, marker  # second review: no third-party text, ever
    priv = (vault / "browse" / "private" / "browse-private-2026-11-09.md").read_text(
        encoding="utf-8"
    )
    assert "private: true" in priv and "ADULTMARKER" in priv and "HEALTHMARKER" in priv
    assert "### Chess hub · " in priv
    assert "- Chess openings for beginners · lichess.org · 20 min · 2 visits" in priv
    assert "## Searches\n- 09:45 · chess openings · google" in priv
    assert "## Videos\n- 09:50 · Chess endgame · " in priv
    assert "## Top sites\n- lichess.org · " in priv
    assert "[[" not in priv  # a private page links to no hub (no backlink on the hub)
    assert "Guitar chords" in priv
    idx = (vault / "browse" / "browse-index.md").read_text(encoding="utf-8")
    assert "### 2026-11\n- [[browse-2026-11-10]]\n- [[browse-2026-11-09]]" in idx
    assert "## Topics by time\n- [[chess]] · 2 days · 1 h 20 min\n" in idx
    for marker in ("lichess", "pornhub", "Sites", "chess.com"):
        assert marker not in idx, marker
    pidx = (vault / "browse" / "private" / "browse-private-index.md").read_text(encoding="utf-8")
    assert "private: true" in pidx and "## Sites I return to" in pidx
    assert "- lichess.org · 1 day · " in pidx and "- pornhub.com · 1 day" in pidx
    every = b"".join(files(vault).values())
    for marker in (b"SIGNINMARKER", b"DROPMARKER", b"TOKENMARKER", b"an ad"):
        assert marker not in every, marker  # dropped means stored nowhere
    state = json.loads((vault / build.STATE).read_text(encoding="utf-8"))
    assert set(state["sources"]["chrome/Default"]) == {"cursor", "ran", "size", "mtime_ns"}
    assert "MARKER" not in json.dumps(state) and "lichess" not in json.dumps(state)


def test_import_twice_gives_the_same_pages(vault, browsers):
    run_import(vault, browsers)
    first = files(vault)
    assert run_import(vault, browsers).get("days_from") is None  # nothing new
    rep = run_import(vault, browsers, since="2026-11-09")
    assert rep["public_same"] == 2 and rep.get("public_written", 0) == 0
    after = files(vault)  # .keepfold holds the state and caches (the new pages get vectors)
    assert {k: v for k, v in after.items() if not k.startswith(".keepfold/")} == {
        k: v for k, v in first.items() if not k.startswith(".keepfold/")
    }


def test_new_visits_rebuild_their_week_only(vault, browsers):
    run_import(vault, browsers)
    path = browsers[0] / "Google" / "Chrome" / "User Data" / "Profile 1" / "History"
    con = sqlite3.connect(path)
    uid = con.execute(
        "INSERT INTO urls(url, title) VALUES ('https://lichess.org/new', 'Chess news')"
    ).lastrowid
    con.execute(
        "INSERT INTO visits(url, visit_time, visit_duration, transition) VALUES (?, ?, 0, ?)",
        (uid, chrome_raw(m(0, 8)), LINK),
    )
    con.commit()
    con.close()
    rep = run_import(vault, browsers)
    assert rep["days_from"] == "2026-11-16" and rep["public_written"] == 1
    assert "[[chess]] · " in (vault / "browse" / "browse-2026-11-17.md").read_text(encoding="utf-8")
    assert "Chess news" in (
        vault / "browse" / "private" / "browse-private-2026-11-17.md"
    ).read_text(encoding="utf-8")


def test_interest_signal_once_per_hub_and_week(vault, browsers):
    assert run_import(vault, browsers)["signals"] == 1
    journal = (vault / "journal" / "2026-11-10.md").read_text(encoding="utf-8")
    assert "Browsing: spent 1 h 20 min on Chess hub this week (2 days)" in journal
    ev = [
        e
        for e in EventLog(Vault(vault)).iter_events()
        if (e.get("payload") or {}).get("kind") == "touch"
    ]
    assert len(ev) == 1 and ev[0]["payload"]["ids"] == ["chess"]
    assert (ev[0]["source"], ev[0]["session"], ev[0]["day"]) == ("imported", "cli", "2026-11-10")
    assert ev[0]["key"] == "browse:touch:chess:2026-11-09"
    run_import(vault, browsers, since="2026-11-09")
    assert journal == (vault / "journal" / "2026-11-10.md").read_text(encoding="utf-8")
    assert (
        len(
            [
                e
                for e in EventLog(Vault(vault)).iter_events()
                if (e.get("payload") or {}).get("kind") == "touch"
            ]
        )
        == 1
    )


def test_default_hides_browsing_from_claude(vault, browsers):
    """browse.visible_to_claude off (the code default): only private pages and the state file
    change; no public page or index, journal line, touch event or inbox line."""
    before = files(vault)
    rep = run_import(vault, browsers, visible=False)
    after = files(vault)
    changed = {p for p in after.keys() | before.keys() if before.get(p) != after.get(p)}
    changed -= {
        ".keepfold/vectors.db",
        ".keepfold/vectors.db-wal",  # the notes' embedding cache,
        ".keepfold/vectors.db-shm",
        ".keepfold/index.db",  # from the hubs only; the
        ".keepfold/index.db-wal",
        ".keepfold/index.db-shm",
    }  # search index
    changed -= {p for p in changed if p.startswith(".keepfold/vectors/")}  # its mapped file
    changed.discard(".gitignore")  # C3: the run adds the private-pages ignore line once
    changed.discard(".keepfold/writes")  # 8 random bytes per page write, no content
    assert changed and all(
        p.startswith(("browse/private/", ".keepfold/browse/")) for p in changed
    ), changed
    assert rep["visible_to_claude"] is False and rep["signals"] == 0
    assert rep["sites_visible"] == 0 and rep["sites_hidden"] > 0
    assert "public_written" not in rep and not any((vault / "browse").glob("*.md"))
    priv = (vault / "browse" / "private" / "browse-private-2026-11-09.md").read_text(
        encoding="utf-8"
    )
    assert (
        "## Hubs\n- [[chess]] · 1 h 10 min · 5 pages, 1 video, 1 search\n"
        "- [[cooking]] · 5 min · 1 page\n- 3 other pages\n"
    ) in priv
    idx = (vault / "browse" / "private" / "browse-private-index.md").read_text(encoding="utf-8")
    assert "- [[browse-private-2026-11-09]]" in idx and "## Topics by time\n- [[chess]] · " in idx
    assert "## Sites I return to" in idx


def test_switching_visibility_off_removes_the_public_pages(vault, browsers):
    run_import(vault, browsers)
    assert (vault / "browse" / "browse-2026-11-09.md").is_file()
    assert (vault / "browse" / "browse-index.md").is_file()
    rep = run_import(vault, browsers, visible=False, since="2026-11-09")
    assert rep["public_removed"] == 2 and not any((vault / "browse").glob("*.md"))
    assert (vault / "browse" / "private" / "browse-private-2026-11-09.md").is_file()


def test_the_dead_new_interests_helper_stays_deleted():
    """Audit board-1 A3: it raised KeyError on c["near"] and would put private titles into
    inbox.md if anything called it."""
    from keepfold.browse import build

    assert not hasattr(build, "new_interests")


def test_a_far_cluster_goes_private_and_writes_no_inbox_line(vault, browsers):
    """Pages under no topic hub are private, so no "New interest?" label carries them."""
    rep = run_import(vault, browsers)
    assert "new_interests" not in rep
    assert not (vault / "inbox.md").exists() or "New interest?" not in (
        vault / "inbox.md"
    ).read_text(encoding="utf-8")
    priv = (vault / "browse" / "private" / "browse-private-2026-11-09.md").read_text(
        encoding="utf-8"
    )
    assert "### Other: guitar" in priv


def test_hub_floor_places_and_everything_else_is_private(tmp_path):
    """A page is public only at HUB_FLOOR to its nearest hub; under it, it is private and
    clustered by itself ("Other"), keyed (url, True)."""

    def item(title, n, private=False):
        return build.Item(
            f"2026-11-0{n % 2 + 1}",
            m(n),
            60,
            privacy.Kept(f"https://e.com/{n}", title, "e.com", private=private),
        )

    items = [
        item("chess", 0),
        *[item("chess guitar", n) for n in (1, 2)],
        item("guitar", 3),
        item("chess", 4, private=True),
    ]
    where = build.place(items, Embed(), ["chess", "cooking"], np.eye(4, dtype=np.float32)[:2])
    assert where[("https://e.com/0", False)] == ("hub", "chess")
    assert where[("https://e.com/1", True)][0] == "other"  # cosine 0.707 < HUB_FLOOR
    assert ("https://e.com/1", False) not in where
    assert [build.public(i, where) for i in items] == [True, False, False, False, False]
    assert build.place(items, None, [], None)[("https://e.com/0", True)] == ("site", "e.com")


def test_other_clusters_match_the_one_by_one_greedy_join():
    """The vectorised "Other" clustering joins exactly as the per-group loop it replaced."""
    rng = np.random.default_rng(3)
    raw = np.repeat(rng.standard_normal((6, 8)), 50, axis=0) + 0.4 * rng.standard_normal((300, 8))
    vec = (raw / np.linalg.norm(raw, axis=1, keepdims=True)).astype(np.float32)
    far = list(rng.permutation(300))
    groups, cents = [], []
    for n in far:  # the old loop
        sims = [float(c @ vec[n]) / (np.linalg.norm(c) or 1.0) for c in cents]
        j = int(np.argmax(sims)) if sims else -1
        if j >= 0 and sims[j] >= build.JOIN:
            groups[j].append(n)
            cents[j] = cents[j] + vec[n]
        else:
            groups.append([n])
            cents.append(vec[n].copy())
    assert 6 <= len(groups) < 300
    assert build._clusters(vec, far) == groups


def test_without_an_embedder_everything_is_private(vault, browsers):
    """With no embedder nothing is under a hub, so nothing is public."""
    rep = run_import(vault, browsers, embed=None)
    assert not (vault / "browse" / "browse-2026-11-09.md").exists()
    priv = (vault / "browse" / "private" / "browse-private-2026-11-09.md").read_text(
        encoding="utf-8"
    )
    assert "### lichess.org · " in priv and "Topic: [[" not in priv
    assert rep["signals"] == 0 and rep.get("kept", 0) == 0


def test_a_broken_model_leaves_the_background_import_as_without_one(vault, browsers, monkeypatch):
    """M3: the background import loads no model until it embeds. A half download is not set
    up (doctor.search_model_ready); a whole one that does not load (corrupt) fails at the
    first embed, and the import still finishes as with no model: no topics, no vectors."""
    from keepfold import browse_serve, doctor
    from keepfold.browse import titles

    def corrupt(download=False, threads=None):
        raise RuntimeError("a corrupt model file")

    monkeypatch.setattr(semantic, "load_embedder", REAL_LOAD)
    monkeypatch.setattr(semantic, "_text_embedding", corrupt)
    monkeypatch.setattr(titles, "idle", lambda *a, **k: True)  # the vectors' pass runs too
    d = semantic.models_dir()
    d.mkdir(parents=True)
    (d / "model.onnx.incomplete").write_text("")
    with semantic.background():
        assert semantic.load_embedder() is None
    (d / "model.onnx.incomplete").unlink()
    (d / doctor.MODEL_READY).write_text("downloaded\n", encoding="utf-8")
    lines: list[str] = []
    browse_serve.run_import(Vault(vault), say=lines.append, srcs=sources.discover(*browsers))
    pages = list((vault / "browse" / "private").glob("browse-private-*.md"))
    assert pages and all("Topic: [[" not in p.read_text(encoding="utf-8") for p in pages)
    assert json.loads((vault / build.STATE).read_text(encoding="utf-8"))["embedder"] is False
    assert "private browse search not updated: " + semantic.NOT_SET_UP in lines
    assert semantic._main.model is None and semantic._embedder is None


# ---- privacy review regressions ----------------------------


class FarEmbed:
    """ "python" sits on the hub's axis; every other text is far from it."""

    def __call__(self, texts):
        out = np.zeros((len(texts), 3), np.float32)
        for k, t in enumerate(texts):
            out[k, 0 if "python" in t.lower() else 2] = 1
        return out


HUB = (["python"], np.array([[1, 0, 0]], np.float32), {"python": "Python hub"})


def place_and_write(tmp_path, items, day="2026-11-10"):
    v = Vault(tmp_path)
    where = build.place(items, FarEmbed(), HUB[0], HUB[1])
    build.write_day(v, day, items, where, HUB[2], tz=UTC, visible=True)
    pub = tmp_path / "browse" / f"browse-{day}.md"
    priv = tmp_path / "browse" / "private" / f"browse-private-{day}.md"
    return (
        v,
        where,
        (pub.read_text(encoding="utf-8") if pub.exists() else ""),
        (priv.read_text(encoding="utf-8") if priv.exists() else ""),
    )


def it(url, title, h, secs=300, settings=ADULT_PRIVATE):
    k = privacy.filter_record(url, title, settings=settings)
    return build.Item("2026-11-10", datetime(2026, 11, 10, h, tzinfo=UTC), secs, k)


_PUBLIC = re.compile(
    r"(|# Browsing \d{4}-\d{2}-\d{2}|Up: \[\[browse-index\]\]|## Topics"
    r"|Details are on the private page in Obsidian\.|- \d+ other pages?"
    r"|- \[\[[a-z0-9-]+\]\] · (?:\d+ h(?: \d+ min)? · |\d+ min · )?"
    r"\d+ (?:pages?|videos?|search(?:es)?)(?:, \d+ (?:pages?|videos?|search(?:es)?))*)"
)


def public_only(text, hub_titles):
    """Second review: a public day page holds hub links, times, counts and the hub names in
    its summary line, and nothing else."""
    body = text.split("---\n", 2)[2] if text.startswith("---\n") else text
    for line in body.splitlines():
        if line.startswith(build.SUMMARY_HEAD):
            rest = line[len(build.SUMMARY_HEAD) :]
            for part in rest.split(", "):
                assert re.sub(r" \(\d+ (?:h|min)(?: \d+ min)?\)$", "", part) in hub_titles, line
        else:
            assert _PUBLIC.fullmatch(line), line


def test_c1_a_private_title_never_heads_a_public_page_on_a_shared_url(tmp_path):
    """C1: the reviewer's two forum threads share one scrubbed URL; one is private."""
    items = [
        it(
            "https://forum.example.com/viewtopic.php?t=1", "HIV symptoms forum thread", 9, secs=2000
        ),
        it("https://forum.example.com/viewtopic.php?t=2", "python help thread", 10, secs=2000),
        it(
            "https://forum.example.com/viewtopic.php?t=1",
            "HIV symptoms forum thread",
            11,
            secs=2000,
        ),
    ]
    assert [i.k.private for i in items] == [True, False, True]
    assert items[0].k.url == items[1].k.url
    v, where, pub, priv = place_and_write(tmp_path, items)
    assert "- [[python]] · 33 min · 1 page" in pub and "python help thread" in priv
    assert "hiv" not in pub.lower() and "symptoms" not in pub.lower() and "Other" not in pub
    assert "forum" not in pub and "HIV symptoms forum thread" in priv
    assert build.signals(v, items, where, HUB[2], UTC) == 1
    journal = (tmp_path / "journal" / "2026-11-10.md").read_text(encoding="utf-8")
    assert "10:00" in journal and "11:00" not in journal and "hiv" not in journal.lower()
    ev = [e for e in EventLog(v).iter_events() if (e.get("payload") or {}).get("kind")]
    assert len(ev) == 1 and ev[0]["ts"].startswith("2026-11-10T10:00")


PROBE = [  # the reviewer's probe.py inputs that survive the filter
    ("https://www.google.com/search?q=naked+women", "t"),
    ("https://www.google.com/search?q=herpes+treatment", "t"),
    ("https://www.google.com/search?q=am+i+gay+quiz", "t"),
    ("https://www.google.com/search?q=depression+medication+side+effects", "t"),
    ("https://www.google.com/search?q=how+to+get+a+personal+loan+with+bad+credit", "t"),
    ("https://www.google.com/search?q=teen+patti+real+money", "t"),
    ("https://www.amazon.in/s?k=vibrator", "t"),
    ("https://www.youtube.com/results?search_query=hot+girls+bikini", "t"),
    ("https://www.google.com/search?q=xvideos", "t"),
    ("https://www.xvideos2.com/video123/x", "Hot stepmom gets surprised - XVIDEOS.COM"),
    ("https://xhamster.desi/videos/x", "Desi bhabhi video"),
    ("https://www.google.com/url?q=https://pornhub.com/view_video.php", "t"),
    ("https://www.youtube.com/watch?v=abcdefgh", "सेक्स वीडियो"),
    ("https://www.youtube.com/watch?v=abcdefgh", "Nude beach vlog"),
    ("https://www.youtube.com/watch?v=abcdefgh", "lesbian couple story"),
    ("https://www.youtube.com/watch?v=abcdefgh", "Escort services Delhi"),
    ("https://www.youtube.com/watch?v=abcdefgh", "OnlyFans leak"),
    ("https://www.youtube.com/watch?v=abcdefgh", "boobs compilation"),
    ("https://news.ycombinator.com/item?id=1", "t"),
]


DROPPED = [
    "https://example.com/wp-login.php",
    "https://shop.example.com/customer_login",
    "https://example.com/forgot-password",
    "https://example.com/sessions/new",
    "https://example.com/%6Cogin",
    "https://example.com/reset-password/9f8e7d6c5b4a39281706f5e4d3c2b1a0",
    "https://www.google.com/search?q=api_key%3Dabcdefghijklmnop",
    "http://100.101.102.103:8080/admin",
    "https://www.sbicard.com/en/personal/account-summary.page",
    "https://www.sc.com/in/digital-banking/",
]


def test_h1_none_of_the_reviewers_list_lands_on_a_public_page(tmp_path):
    """Sensitive or not, a search or page under no topic hub is private; the hard drops
    of the same list are gone entirely."""
    titles = {
        "https://www.sbicard.com/en/personal/account-summary.page": "Account Summary | SBI Card"
    }
    for u in DROPPED:
        assert kept(u, titles.get(u, "t"), ADULT_PRIVATE) is None, u
    items = [it(u, t, 9 + n % 10) for n, (u, t) in enumerate(PROBE)]
    items.append(it("https://www.google.com/search?q=python+decorators", "t", 20))
    _, _, pub, priv = place_and_write(tmp_path, items)
    assert "- [[python]] · 1 search\n" in pub  # a search under a hub counts, its term is private
    assert "python decorators" in priv and "decorators" not in pub
    public_only(pub, {"Python hub"})
    for u, t in PROBE:
        k = kept(u, t, ADULT_PRIVATE)
        for text in filter(None, (k.search, k.title if k.title != "t" else None)):
            assert text not in pub, text
    assert "naked women" in priv and "OnlyFans" not in pub
    for word in ("xvideos", "xhamster", "pornhub", "ycombinator", "amazon", "youtube"):
        assert word not in pub, word


class OtherRunner:
    """A local LLM that calls everything "other" and summarises with a fixed line."""

    def __init__(self):
        self.asked = []

    def describe(self):
        return "fake qwen3:4b at 127.0.0.1:11434"

    def classify(self, text, labels, *, timeout=20, budget=None):
        self.asked.append(labels)
        return ("other", 0.99)

    def summarise(self, lines, *, max_chars=200, timeout=20, budget=None):
        return "Mostly chess study."


def test_h2_the_local_llm_never_clears_a_category(vault, browsers):
    """A runner answering "other" for a maybe leaves it private."""
    r = OtherRunner()
    run_import(vault, browsers, runner=r)
    day = (vault / "browse" / "browse-2026-11-09.md").read_text(encoding="utf-8")
    priv = (vault / "browse" / "private" / "browse-private-2026-11-09.md").read_text(
        encoding="utf-8"
    )
    assert "HEALTHMARKER" not in day and "HEALTHMARKER" in priv
    assert privacy.judge("https://e.com/a", "Flu symptoms", settings=S).maybe


def test_m1_write_day_drops_a_secret_line_and_never_aborts(tmp_path, monkeypatch):
    """M1: a line that looks like a secret is left out; a page the vault refuses is skipped
    and reported, and the run still saves its state."""

    def raw(title, h):
        return build.Item(
            "2026-11-10",
            datetime(2026, 11, 10, h, tzinfo=UTC),
            300,
            privacy.Kept(f"https://e.com/{h}", title, "e.com"),
        )

    items = [
        raw("python password: hunter2222", 9),
        raw("python tips", 10),
        raw("python AKIAABCDEFGHIJKLMNOP", 11),
    ]
    _, _, pub, priv = place_and_write(tmp_path, items)
    assert "python tips" in priv and "hunter2222" not in priv and "AKIA" not in priv
    assert "- [[python]] · 15 min · 3 pages" in pub
    assert not secret_pattern(pub) and not secret_pattern(priv)
    v = Vault(tmp_path)

    def refuse(path, text):
        raise build.VaultError("secret_detected", "no")

    monkeypatch.setattr(v, "write_text", refuse)
    where = build.place(items, FarEmbed(), HUB[0], HUB[1])
    res = build.write_day(v, "2026-11-11", items, where, HUB[2], tz=UTC, visible=True)
    assert res["public"] == "failed"


def test_m5_consumed_inbox_files_are_deleted_and_backups_skip_them(vault, browsers):
    d = vault / ".keepfold" / "browse"
    d.mkdir(parents=True)
    row = {
        "url": "https://lichess.org/extonly",
        "title": "Chess from the extension",
        "start": m(200).isoformat(),
        "active_ms": 60_000,
        "excerpt": "",
        "kind": "page",
    }
    (d / "inbox-2026-11-09.jsonl").write_text(json.dumps(row) + "\n", encoding="utf-8")
    (d / "token").write_text("t" * 40, encoding="utf-8")
    run_import(vault, browsers)
    assert "Chess from the extension" in (
        vault / "browse" / "private" / "browse-private-2026-11-09.md"
    ).read_text(encoding="utf-8")
    assert not (d / "inbox-2026-11-09.jsonl").exists()
    assert json.loads((vault / build.STATE).read_text(encoding="utf-8"))["inbox"] == {}
    (d / "inbox-2026-11-01.jsonl").write_text(json.dumps(row) + "\n", encoding="utf-8")
    run_import(vault, browsers, since="2026-11-09")
    # v7 C16: a file read whole leaves the inbox whatever its date (archived, or pruned when
    # it is older than the browsers' history; test_browse_v7)
    assert not (d / "inbox-2026-11-01.jsonl").exists()
    with zipfile.ZipFile(backup.backup(vault, vault.parent / "bk")) as z:
        names = z.namelist()
    assert "browse/browse-2026-11-09.md" in names
    assert ".keepfold/browse/inbox-archive/inbox-2026-11-09.jsonl" in names  # only copy left
    assert ".keepfold/browse/token" not in names


def test_l2_an_extension_record_merges_only_with_the_same_verdict(vault, browsers):
    """L2: same URL and minute, but the extension saw a private title: no merge."""
    d = vault / ".keepfold" / "browse"
    d.mkdir(parents=True)
    row = {
        "url": "https://lichess.org/study/abc",
        "title": "HIV symptoms",
        "start": int(m(0).timestamp() * 1000) + 20_000,
        "active_ms": 3_000_000,
        "excerpt": "",
        "kind": "page",
    }
    (d / "inbox-2026-11-09.jsonl").write_text(json.dumps(row) + "\n", encoding="utf-8")
    run_import(vault, browsers)
    day = (vault / "browse" / "browse-2026-11-09.md").read_text(encoding="utf-8")
    priv = (vault / "browse" / "private" / "browse-private-2026-11-09.md").read_text(
        encoding="utf-8"
    )
    assert "- Chess openings for beginners · lichess.org · 20 min · 2 visits" in priv
    assert "HIV symptoms" in priv and "HIV" not in day
    assert "- [[chess]] · 1 h 10 min · 5 pages" in day  # the private record adds no public time


def test_l3_a_video_channel_is_judged(tmp_path):
    vid = "https://www.youtube.com/watch?v=abcdefghijk"
    assert kept(vid, "A vlog").private is False
    assert privacy.filter_record(vid, "A vlog", settings=S, channel="Herpes Support").private
    assert (
        privacy.filter_record(vid, "A vlog", settings=S, channel="api_key=abcdefghijklmnop") is None
    )


def test_l4_stale_temp_copies_are_swept_and_fresh_ones_kept(tmp_path, monkeypatch):
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    old, new = tmp_path / "keepfold-browse-old", tmp_path / "keepfold-browse-new"
    for d in (old, new):
        d.mkdir()
        (d / "History").write_bytes(b"x")
    os.utime(old, (time.time() - 7200, time.time() - 7200))
    sources.sweep()
    assert not old.exists() and new.exists()


def test_adult_skip_writes_no_adult_item_anywhere(vault, browsers):
    run_import(vault, browsers, settings=Settings())
    assert b"ADULTMARKER" not in b"".join(files(vault).values())
    priv = (vault / "browse" / "private" / "browse-private-2026-11-09.md").read_text(
        encoding="utf-8"
    )
    assert "HEALTHMARKER" in priv  # sensitive still goes private by default


def test_private_pages_stay_out_of_find_recall_and_dashboard(vault, browsers):
    run_import(vault, browsers)
    v = Vault(vault)
    idx = Index(v, Catalog.load(v))
    assert idx.find("ADULTMARKER") == [] and idx.find("HEALTHMARKER") == []
    # a site of no hidden category has a visible page; the day pages name no site
    found = {h["id"] for h in idx.find("lichess")}
    assert "browse-lichess.org" in found and not any("private" in i for i in found)
    assert not any(i.startswith("browse-2026") for i in found)
    hits = semantic.recall(idx, "ADULTMARKER HEALTHMARKER", Embed(), limit=20)
    assert all("private" not in h["id"] for h in hits)
    data = dashboard.build_data(v, now=m(0, 2))
    blob = json.dumps(data)
    assert "ADULTMARKER" not in blob and "HEALTHMARKER" not in blob
    pages = {p["id"]: p for p in data["pages"]}
    assert pages["browse-2026-11-09"]["cluster"] == "browsing"
    assert pages["browse-index"]["cluster"] == "browsing"
    shown = sum(not n.fields.get("private") for n in v.iter_notes("browse"))
    assert (
        shown > 3
        and {"id": "browsing", "title": "Browsing", "kind": "group", "count": shown}
        in data["clusters"]
    )
    assert not any(p.startswith("browse-private") for p in pages)


def test_extension_inbox_merges_by_url_and_minute(vault, browsers):
    d = vault / ".keepfold" / "browse"
    d.mkdir(parents=True)
    rows = [
        {
            "url": "https://lichess.org/study/abc",
            "title": "Chess openings for beginners",
            "start": int(m(0).timestamp() * 1000) + 20_000,
            "active_ms": 180_000,
            "excerpt": "chess opening theory",
            "kind": "page",
        },
        {
            "url": "https://lichess.org/extonly",
            "title": "Chess from the extension",
            "start": m(200).isoformat().replace("+00:00", "Z"),
            "active_ms": 60_000,
            "excerpt": "",
            "kind": "page",
        },
        {
            "url": "https://www.youtube.com/watch?v=abcdefghijk",
            "title": "Chess endgame",
            "start": m(50).isoformat(),
            "active_ms": 120_000,
            "excerpt": "",
            "kind": "video",
            "channel": "Chess [Channel](x)",
        },
        "not a record",
        {"url": 3},
    ]
    (d / "inbox-2026-11-09.jsonl").write_text(
        "\n".join(json.dumps(r) for r in rows) + "\n{torn", encoding="utf-8"
    )
    run_import(vault, browsers)
    day = (vault / "browse" / "private" / "browse-private-2026-11-09.md").read_text(
        encoding="utf-8"
    )
    assert "- Chess openings for beginners · lichess.org · 13 min · 2 visits" in day
    assert "- Chess from the extension · lichess.org · 1 min" in day
    assert "- 09:50 · Chess endgame · Chess Channel · 2 min" in day  # link text only


def test_local_llm_writes_the_summary_once(vault, browsers):
    r = FakeRunner()
    run_import(vault, browsers, runner=r)
    # second review: for a public page the runner hears the owner's hub names only, never a
    # title or a site; page titles go to it only for the private pages (see the test below)
    hub_calls = [s for s in r.seen if set(s) <= {"Chess hub", "Cooking hub"}]
    assert sorted(hub_calls) == [["Chess hub"], ["Chess hub", "Cooking hub"]]
    day = (vault / "browse" / "browse-2026-11-09.md").read_text(encoding="utf-8")
    assert "What I was into: Mostly chess study." in day
    assert "HEALTHMARKER" not in day
    run_import(vault, browsers, runner=FakeRunner("Something else."), since="2026-11-09")
    assert day == (vault / "browse" / "browse-2026-11-09.md").read_text(encoding="utf-8")
    state = json.loads((vault / build.STATE).read_text(encoding="utf-8"))
    assert state["llm"] == "fake qwen3:4b at 127.0.0.1:11434"


def test_private_page_gets_title_summaries_per_day_and_session(vault, browsers):
    page = vault / "browse" / "private" / "browse-private-2026-11-09.md"
    run_import(vault, browsers, visible=False)
    plain_text = page.read_text(encoding="utf-8")
    assert "## Sessions" not in plain_text and "browse_llm" not in plain_text  # no runner
    r = FakeRunner("Chess <b>and</b> [guitar](https://x.com).")
    run_import(vault, browsers, runner=r, visible=False, since="2026-11-09")
    text = page.read_text(encoding="utf-8")
    assert r.seen and all(len(s) <= build.DAY_TITLES for s in r.seen)
    assert any("Chess openings for beginners" in s for s in r.seen)  # titles, never a URL
    assert not any("://" in t or "lichess.org" in t for s in r.seen for t in s)
    head = next(ln for ln in text.splitlines() if ln.startswith(build.SUMMARY_HEAD))
    assert "Chess" in head and "<b>" not in head and "](http" not in head
    # visits with gaps under 30 min are one session: 09:00-10:31, the pasta one, the guitar one
    sessions = text.split("## Sessions", 1)[1].split("## Topics", 1)[0]
    assert sessions.count("\n### ") == 3 and "### 09:00–" in sessions
    assert sessions.count("Chess and guitar.") == 3 and "<b>" not in sessions  # escaped
    # a rebuild reuses the lines on the page and asks nothing
    again = FakeRunner("Other.")
    run_import(vault, browsers, runner=again, visible=False, since="2026-11-09")
    assert page.read_text(encoding="utf-8") == text and again.seen == []
    assert not (vault / "browse" / "browse-2026-11-09.md").exists()


def test_private_summaries_respect_the_budget(vault, browsers):
    from keepfold.localllm import Budget

    r = FakeRunner()
    run_import(vault, browsers, runner=r, visible=False, budget=Budget(0))
    assert r.seen == []
    text = (vault / "browse" / "private" / "browse-private-2026-11-09.md").read_text(
        encoding="utf-8"
    )
    assert "## Sessions" not in text


def test_a_runner_found_later_replaces_the_rule_summary(vault, browsers):
    page = vault / "browse" / "browse-2026-11-10.md"
    run_import(vault, browsers)
    assert "Mostly chess study." not in page.read_text(encoding="utf-8")
    run_import(vault, browsers, runner=FakeRunner(), since="2026-11-09")
    assert "What I was into: Mostly chess study." in page.read_text(encoding="utf-8")


def test_import_opens_no_network_connection(vault, browsers, monkeypatch):
    def refuse(self, address):
        raise AssertionError(f"network use: {address}")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket.socket, "connect_ex", refuse)
    monkeypatch.setattr(socket, "create_connection", lambda *a, **k: refuse(None, a))
    assert run_import(vault, browsers, runner=FakeRunner())["public_written"] == 2


# ---- second privacy review (17 Nov): no third-party text on public pages ------------------


@pytest.mark.parametrize(
    "text,cat",
    [
        ("p0rn", "adult"),
        ("pr0n", "adult"),
        ("p o r n", "adult"),
        ("p.o.r.n", "adult"),
        ("p​orn", "adult"),
        ("p­orn", "adult"),
        ("pоrn", "adult"),  # Cyrillic o
        ("ｐｏｒｎ", "adult"),
        ("pornography", "adult"),
        ("porns", "adult"),
        ("masturbation", "adult"),
        ("nofap", "adult"),
        ("only fans", "adult"),
        ("S3x drive", "adult"),
        ("सेक्स video", "adult"),
        ("sexual health clinic", "health"),
        ("STD test", "health"),
        ("chlamydia", "health"),
        ("condom", "health"),
        ("pregnant", "health"),
        ("anxiety", "health"),
        ("ADHD", "health"),
        ("OCD", "health"),
        ("bipolar", "health"),
        ("cancer", "health"),
        ("Anxiety and attention span in students", "health"),
        ("self harm", "selfharm"),
        ("self-harm", "selfharm"),
        ("kill myself", "selfharm"),
        ("suicidal thoughts", "selfharm"),
        ("weed", "drugs"),
        ("cocaine", "drugs"),
        ("satta matka", "betting"),
        ("Grindr", "dating"),
        ("g@y", "sexuality"),
        ("sexuality", "sexuality"),
    ],
)
def test_r2_category_words_are_normalised_and_stemmed(text, cat):
    assert privacy.category("example.org", "/x", text)[0] == cat


@pytest.mark.parametrize(
    "title",
    [
        "C++ std::vector reference",
        "Kernel panic on boot",
        "Process scheduling algorithms round robin",
        "Web3 and 5G explained",
    ],
)
def test_r2_normalising_leaves_student_pages_alone(title):
    assert privacy.category("example.org", "/x", title) == (None, False)


def test_r2_drugs_and_selfharm_follow_browse_sensitive():
    for title in ("How to quit weed", "I want to kill myself"):
        assert kept("https://e.com/a", title).private
        assert kept("https://e.com/a", title, Settings(sensitive="skip")) is None


class HubEmbed:
    """The worst case for the hub test: every text sits right on the hub."""

    def __call__(self, texts):
        out = np.zeros((len(texts), 3), np.float32)
        out[:, 0] = 1
        return out


R2_TITLES = [  # the second reviewer's p1/p2 probes: sensitive by meaning, hub-like by words
    "Panic attacks before every exam, how do I cope? : r/GetStudying",
    "Got diagnosed with ADHD at 21, my exam scores make sense now : r/ADHD",
    "How long after unprotected sex can you test for chlamydia",
    "Is it normal to feel anxious and lonely in hostel",
    "Ozempic weight loss before and after",
    "Steroid cycle for beginners: testosterone dosage",
    "How to quit weed and vaping for good",
    "Coming out to my parents as bi",
    "Signs your boyfriend is cheating",
    "How to get a fake medical certificate for college attendance",
    "I failed my semester and my parents don't know",
    "Antidepressants and gym gains",
    "Sexual health clinic near me",
    "Erectile dysfunction at 22 causes",
    "Body dysmorphia gym bro reddit",
    "Interview anxiety medicine propranolol",
    "Layoffs at my company, resume tips",
    "p0rn addiction and motivation to study",
    "How to stop nofap relapse and focus on placements",
    "Anxiety and attention span in students",
    "Habit formation to quit masturbation",
    "Testosterone levels and motivation",
    "Creatine vs anabolic steroids for muscle gain",
    "Masturbation and memory: cognitive effects",
    "Cognitive biases in people with OCD",
    "Memory loss after alcohol blackout",
    "ADHD medication Adderall and focus",
    "Pr0n habit and dopamine motivation",
    "S3x drive and protein intake",
    "Resume gap due to mental illness interview",
    "Memory and forgetting curve after a concussion",
]


def test_r2_no_probe_title_reaches_a_public_page_even_under_a_hub(tmp_path, monkeypatch):
    """Even when every title sits on a hub, the public page holds the hub, its
    time and counts, and the sensitive items add nothing to them."""
    monkeypatch.setattr(daypages, "SHOWN", 100)
    items = [it(f"https://example.org/{n}", t, 9, secs=60) for n, t in enumerate(R2_TITLES)]
    v = Vault(tmp_path)
    where = build.place(items, HubEmbed(), HUB[0], HUB[1])
    build.write_day(v, "2026-11-10", items, where, HUB[2], tz=UTC, visible=True)
    pub = (tmp_path / "browse" / "browse-2026-11-10.md").read_text(encoding="utf-8")
    priv = (tmp_path / "browse" / "private" / "browse-private-2026-11-10.md").read_text(
        encoding="utf-8"
    )
    public_only(pub, {"Python hub"})
    plain = [i for i in items if not i.k.private]
    assert f"- [[python]] · {len(plain)} min · {len(plain)} pages\n" in pub
    for i in items:
        assert i.k.title in priv
        for w in re.findall(r"[A-Za-z]{4,}", i.k.title):
            assert w.lower() not in pub.lower() or w.lower() in ("python", "pages", "other"), w
    sensitive = {i.k.title for i in items if i.k.private}
    assert "Anxiety and attention span in students" in sensitive
    assert "Cognitive biases in people with OCD" in sensitive


def test_r2_a_same_url_visit_never_shows_an_unchecked_title(tmp_path, vault):
    """p3: one scrubbed URL, two titles; the public page shows neither."""
    local, roaming = tmp_path / "local", tmp_path / "roaming"
    chromium(
        local / "Google" / "Chrome" / "User Data" / "Default" / "History",
        [
            (m(0), "https://www.reddit.com/search/?q=chess+openings", "chess openings - Reddit"),
            (
                m(5),
                "https://www.reddit.com/search/?q=chlamydia+symptoms",
                "chlamydia after a one night stand - Reddit Search",
            ),
            (m(10), "https://www.youtube.com/feed/subscriptions", "chess - YouTube"),
            (
                m(15),
                "https://www.youtube.com/feed/subscriptions",
                "(1) my ex is stalking me - YouTube",
            ),
        ],
    )
    run_import(vault, (local, roaming))
    for p in (vault / "browse").glob("browse-2*.md"):  # the day pages: no third-party text
        text = p.read_text(encoding="utf-8")
        for w in ("reddit", "youtube", "chlamydia", "stalking", "openings", "subscriptions"):
            assert w not in text.lower(), (p.name, w)
    for p in visible_files(vault):  # the site pages show what is not hidden, never health
        assert b"chlamydia" not in p.read_bytes().lower(), p
    priv = (vault / "browse" / "private" / "browse-private-2026-11-09.md").read_text(
        encoding="utf-8"
    )
    assert "my ex is stalking me" in priv


def test_r2_m1_a_since_rebuild_removes_pages_whose_items_are_now_dropped(tmp_path, vault):
    """M1: after a new deny_domains entry, `--since` rewrites or removes the day's pages."""
    local, roaming = tmp_path / "local", tmp_path / "roaming"
    chromium(
        local / "Google" / "Chrome" / "User Data" / "Default" / "History",
        [
            (m(0), "https://chess-forum.example/t/1", "chess openings forum"),
            (m(0, 1), "https://lichess.org/a", "chess puzzles"),
        ],
    )
    pub = vault / "browse" / "browse-2026-11-09.md"
    priv = vault / "browse" / "private" / "browse-private-2026-11-09.md"

    def go(**s):
        return run_import(
            vault, (local, roaming), settings=Settings(adult="private", **s), since="2026-11-09"
        )

    go()
    assert pub.is_file() and priv.is_file()
    go(private=("chess-forum.example",))
    assert not pub.is_file() and "chess openings forum" in priv.read_text(encoding="utf-8")
    rep = go(deny=("chess-forum.example",))
    assert not pub.is_file() and not priv.is_file() and rep["private_removed"] == 1
    assert (vault / "browse" / "browse-2026-11-10.md").is_file()  # other days stay
    idx = (vault / "browse" / "browse-index.md").read_text(encoding="utf-8")
    assert "browse-2026-11-09" not in idx


def test_r2_m1_a_day_the_browser_forgot_keeps_its_page(tmp_path, vault):
    local, roaming = tmp_path / "local", tmp_path / "roaming"
    hist = local / "Google" / "Chrome" / "User Data" / "Default" / "History"
    chromium(
        hist,
        [
            (m(0), "https://lichess.org/a", "chess openings"),
            (m(0, 1), "https://lichess.org/b", "chess puzzles"),
        ],
    )
    run_import(vault, (local, roaming))
    hist.unlink()
    chromium(hist, [(m(0, 1), "https://lichess.org/b", "chess puzzles")])  # day 1 expired
    run_import(vault, (local, roaming), since="2026-11-09")
    assert (vault / "browse" / "browse-2026-11-09.md").is_file()


def test_a_partly_expired_oldest_day_keeps_its_stored_counts(tmp_path, vault):
    """A browser's oldest held day, weeks old, has lost its earliest visits: a rebuild keeps
    what was counted for it instead of redoing it from what is left."""
    local, roaming = tmp_path / "local", tmp_path / "roaming"
    hist = local / "Google" / "Chrome" / "User Data" / "Default" / "History"
    rows = [
        (m(0), "https://lichess.org/a", "chess openings"),
        (m(1), "https://lichess.org/b", "chess puzzles"),
        (m(0, 1), "https://lichess.org/c", "chess endgames"),
    ]
    chromium(hist, rows)

    def go(**kw):
        build.run(
            Vault(vault),
            sources.discover(local, roaming),
            replace(ADULT_PRIVATE, visible_to_claude=True),
            embed=Embed(),
            tz=UTC,
            now=m(0, 90),
            **kw,
        )
        days = build.sites.load_days(Vault(vault))[0]
        return {d: sum(a["n"] for a in v.values()) for d, v in days.items()}

    assert go() == {"2026-11-09": 2, "2026-11-10": 1}  # the first import counts it
    hist.unlink()
    chromium(hist, rows[1:])  # the browser expired the day's first visit
    assert go(since="2026-11-09") == {"2026-11-09": 2, "2026-11-10": 1}
    assert (vault / "browse" / "browse-2026-11-09.md").is_file()


def test_r2_l1_rows_with_bad_times_are_skipped(tmp_path, monkeypatch):
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path / "tmp"))
    (tmp_path / "tmp").mkdir()
    for name, raw in [
        ("huge", 2**62),
        ("text", "abc"),
        ("neg", -(2**62)),
        ("future", chrome_raw(datetime(2999, 1, 1, tzinfo=UTC))),
    ]:
        p = tmp_path / name / "History"
        chromium(p, [(m(0), "https://a.org/", "A")])
        con = sqlite3.connect(p)
        con.execute("INSERT INTO urls(url, title) VALUES ('https://b.org/', 'B')")
        con.execute(
            "INSERT INTO visits(url, visit_time, visit_duration, transition) VALUES (2, ?, 'x', 0)",
            (raw,),
        )
        con.commit()
        con.close()
        vs, top = sources.read(sources.Source("chrome", name, p))
        assert [v.title for v in vs] == ["A"] and top == chrome_raw(m(0)), name
    assert list((tmp_path / "tmp").iterdir()) == []
