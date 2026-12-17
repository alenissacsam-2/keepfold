"""Shared fakes for the test_browse_* parts: synthetic Chromium and Firefox History files, the
hub embedder, the vault fixture and the import driver."""

import hashlib
import sqlite3
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import numpy as np
import pytest
from conftest import git, note

from keepfold import semantic
from keepfold.browse import (
    Settings,
    build,
    filter_record,
    sources,
)
from keepfold.vault import Vault

S = Settings()


REAL_LOAD = semantic.load_embedder  # before conftest's _no_real_embedder wraps it


def kept(url, title="A page", settings=S):
    return filter_record(url, title, settings=settings)


# ---- synthetic History files --------------------------------------------------------------

T0 = datetime(2026, 11, 9, 9, 0, tzinfo=UTC)  # a Monday, mid-morning in UTC


LINK, NEG_LINK, SUBFRAME = 0x30000000, -0x60000000, 3


def chrome_raw(t):
    return (
        int((t - datetime(1970, 1, 1, tzinfo=UTC)).total_seconds() * 1e6) + sources.CHROME_OFFSET_US
    )


def chromium(path, rows, wal_rows=()):
    """A Chromium History file; `wal_rows` stay in the -wal (the writer is returned open)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.executescript(
        "CREATE TABLE urls(id INTEGER PRIMARY KEY, url TEXT, title TEXT);"
        "CREATE TABLE visits(id INTEGER PRIMARY KEY, url INTEGER, visit_time INTEGER, "
        "visit_duration INTEGER, transition INTEGER);"
        "CREATE TABLE keyword_search_terms(keyword_id INTEGER, url_id INTEGER, term TEXT, "
        "normalized_term TEXT);"
    )

    def add(rows):
        for t, url, title, *rest in rows:
            dur, tr, term = [*rest, 0, LINK, None][:3] if rest else (0, LINK, None)
            uid = con.execute("INSERT INTO urls(url, title) VALUES (?, ?)", (url, title)).lastrowid
            con.execute(
                "INSERT INTO visits(url, visit_time, visit_duration, transition) "
                "VALUES (?, ?, ?, ?)",
                (uid, chrome_raw(t), int(dur * 1e6), tr),
            )
            if term:
                con.execute(
                    "INSERT INTO keyword_search_terms VALUES (1, ?, ?, ?)", (uid, term, term)
                )

    add(rows)
    con.commit()
    if not wal_rows:
        con.close()
        return None
    con.execute("PRAGMA journal_mode=WAL")
    add(wal_rows)
    con.commit()
    return con


def firefox(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.executescript(
        "CREATE TABLE moz_places(id INTEGER PRIMARY KEY, url TEXT, title TEXT);"
        "CREATE TABLE moz_historyvisits(id INTEGER PRIMARY KEY, place_id INTEGER, "
        "visit_date INTEGER, visit_type INTEGER);"
    )
    for t, url, title, vtype in rows:
        pid = con.execute(
            "INSERT INTO moz_places(url, title) VALUES (?, ?)", (url, title)
        ).lastrowid
        con.execute(
            "INSERT INTO moz_historyvisits(place_id, visit_date, visit_type) VALUES (?, ?, ?)",
            (pid, int(t.timestamp() * 1e6), vtype),
        )
    con.commit()
    con.close()


def m(minutes, day=0):
    return T0 + timedelta(days=day, minutes=minutes)


CHROME_ROWS = [
    (m(0), "https://lichess.org/study/abc", "Chess openings for beginners"),
    (m(10), "https://lichess.org/study/def", "Chess middlegame plans"),
    (m(20), "https://www.chess.com/lessons/1", "Chess tactics lesson"),
    (m(30), "https://lichess.org/study/abc", "Chess openings for beginners"),
    (m(40), "https://ads.example.com/frame", "an ad", 0, SUBFRAME),
    (
        m(45),
        "https://www.google.com/search?q=chess+openings&oq=c",
        "chess openings - Google",
        0,
        LINK,
        "chess openings",
    ),
    (m(50), "https://www.youtube.com/watch?v=abcdefghijk&t=3", "Chess endgame - YouTube"),
    (m(60), "https://www.pornhub.com/view_video.php?viewkey=zz", "ADULTMARKER video"),
    (m(70), "https://accounts.google.com/signin", "SIGNINMARKER"),
    (m(80), "https://example.com/cb?token=TOKENMARKER", "Callback DROPMARKER"),
    (m(90), "https://health.example.org/flu", "Flu symptoms HEALTHMARKER"),
    (m(180), "https://food.example.com/pasta", "Pasta recipe cooking", 300, NEG_LINK),
    (m(300), "https://music.example.com/g1", "Guitar chords"),
    (m(310), "https://music.example.com/g2", "Guitar strumming"),
    (m(320), "https://music.example.com/g3", "Guitar scales"),
    (m(300, 1), "https://music.example.com/g1", "Guitar chords"),
    (m(310, 1), "https://music.example.com/g4", "Guitar songs"),
]


@pytest.fixture
def browsers(tmp_path):
    local, roaming = tmp_path / "local", tmp_path / "roaming"
    ud = local / "Google" / "Chrome" / "User Data"
    chromium(ud / "Default" / "History", CHROME_ROWS)
    chromium(
        ud / "Profile 1" / "History", [(m(0, 1), "https://chess.com/puzzles", "Chess puzzles")]
    )
    (ud / "System Profile").mkdir()  # no History file: not a source
    chromium(
        local / "Microsoft" / "Edge" / "User Data" / "Default" / "History",
        [(m(120), "https://lichess.org/learn", "Chess basics")],
    )
    firefox(
        roaming / "Mozilla" / "Firefox" / "Profiles" / "ab12.default-release" / "places.sqlite",
        [
            (m(130), "https://lichess.org/practice", "Chess practice", 1),
            (m(131), "https://embed.example.com/x", "embedded", 4),
        ],
    )
    return local, roaming


def _digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns


# ---- the import ---------------------------------------------------------------------------

AXES = {"chess": 0, "cooking": 1, "recipe": 1, "pasta": 1, "guitar": 2}


class Embed:
    def __call__(self, texts):
        out = np.zeros((len(texts), 4), dtype=np.float32)
        for k, t in enumerate(texts):
            for w in t.lower().split():
                if w in AXES:
                    out[k, AXES[w]] += 1
        return out


def hubbed(r):
    for hub, word in (("chess", "chess"), ("cooking", "cooking recipe")):
        note(
            r,
            f"notes/{hub}.md",
            f'title: "{hub.title()} hub"\nkind: note\n'
            'note_type: structure\ntags: ["topic"]\nrelated: []\n',
            f"# {hub.title()}\n",
        )
        for k in range(3):
            note(
                r,
                f"resources/{hub}-{k}.md",
                f'title: "{hub} page {k}"\nkind: resource\nrelated: ["[[{hub}]]"]\n',
                f"# {hub} page\n\n{word} {word}\n",
            )
    git(r, "add", "-A")
    git(r, "commit", "-q", "-m", "hubs")
    return r


@pytest.fixture
def vault(root):
    return hubbed(root)


ADULT_PRIVATE = Settings(adult="private")


def run_import(r, browsers, settings=ADULT_PRIVATE, visible=True, **kw):
    """The tests below check the public pages, so browse.visible_to_claude is on unless
    `visible=False` (the code default)."""
    kw.setdefault("embed", Embed())
    settings = replace(settings, visible_to_claude=visible)
    return build.run(Vault(r), sources.discover(*browsers), settings, tz=UTC, now=m(0, 2), **kw)


def visible_files(r):
    """Every file Claude may see under browse/: all but browse/private/."""
    return [
        p
        for p in (r / "browse").rglob("*")
        if p.is_file() and not p.is_relative_to(r / "browse" / "private")
    ]


def files(r):
    return {
        p.relative_to(r).as_posix(): p.read_bytes()
        for p in r.rglob("*")
        if p.is_file() and ".git" not in p.parts
    }


class FakeRunner:
    kind = "ollama"  # a real Runner always has one; localllm.status reads it

    def __init__(self, summary="Mostly chess study."):
        self.summary = summary
        self.seen = []

    def describe(self):
        return "fake qwen3:4b at 127.0.0.1:11434"

    def summarise(self, lines, *, max_chars=200, timeout=20, budget=None):
        self.seen.append(list(lines))
        return self.summary
