"""The facts of the shell's Home page, as one dict of plain data: `home(root, now)`.

`keepfold tui-data --json` prints the same dict, so a joined computer gets its Home from the hub
over ssh with one call. Read-only: the store is opened `mode=ro` (keepfold.index_ro), the due
count is a fold over events, nothing is written under the vault. Private pages are not counted or
listed. Titles are note text (untrusted): `render.plain` leaves them one line with links, markup,
control and bidi characters stripped; the canvas filter in the shell's renderer is the second
gate, so this dict never carries an escape sequence."""

from __future__ import annotations

import json
import re
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

RECENT = 4  # pages listed under "recent"
DUE_TITLES = 3  # card titles listed under "due"
TITLE_CHARS = 80
KIND_CHARS = 40
DAY_NS = 24 * 3600 * 10**9


def _recent(root: Path, now_ns: int) -> tuple[list[dict], int]:
    from keepfold import index_ro
    from keepfold.render import plain

    rows = [
        {
            "id": plain(i, 80),
            "kind": plain(k, KIND_CHARS),
            "title": plain(t, TITLE_CHARS),
            "mtime_ns": m,
        }
        for i, k, t, m in index_ro.recent(root, RECENT)
    ]
    return rows, index_ro.changed_since(root, now_ns - DAY_NS)


def _due(root: Path, now: datetime) -> tuple[int | None, list[str]]:
    """(cards the study review has now, the titles of the first DUE_TITLES of them). None for the
    count: the vault or its events cannot be read. Card titles are note text: one plain line."""
    from keepfold import study_review
    from keepfold.render import plain
    from keepfold.vault import Vault, VaultError

    try:
        queue = study_review.queue(Vault(root), now)
    except VaultError, OSError, ValueError:
        return None, []
    titles = [plain(card["title"], TITLE_CHARS) for card in queue["cards"][:DUE_TITLES]]
    return int(queue["due"]), titles


def _status(root: Path) -> dict:
    """The dots under the header: the brain daemon, the search index, the AI-app plugin."""
    from keepfold import brain_proto, index_ro
    from keepfold.doctor import apps

    got = index_ro.summary(root)
    index = {"state": "absent", "pages": None}
    if got is not None:
        index = {"state": "ready" if got[1] else "building", "pages": got[0]}
    return {"brain": brain_proto.state(root), "index": index, "ai_apps": apps.plugin_enabled()}


def home(root: Path, now: datetime) -> dict:
    """{"counts": {kind: n}, "pages": n, "changed_since_yesterday": n,
    "recent": [{"id", "kind", "title", "mtime_ns"}], "due": n | None, "due_titles": [title],
    "status": {"brain": {"running", "pid"}, "index": {"state", "pages"}, "ai_apps": bool}}.
    `now` is an aware time; an absent store gives empty counts and no recent pages."""
    from keepfold import index_ro
    from keepfold.render import plain

    counts = {plain(k, KIND_CHARS): n for k, n in sorted(index_ro.counts(root).items())}
    recent, changed = _recent(root, int(now.timestamp() * 10**9))
    due, due_titles = _due(root, now)
    return {
        "counts": counts,
        "pages": sum(counts.values()),
        "changed_since_yesterday": changed,
        "recent": recent,
        "due": due,
        "due_titles": due_titles,
        "status": _status(root),
    }


# ---------- the Brain page ----------

BLOB = (
    ".keepfold/brain-blob.json"  # brainmap/store.py BLOB, a literal: importing brainmap loads numpy
)
BRAIN_TOP = 6  # topics drawn on the map, largest first
BRAIN_LINKS = 7  # the strongest links drawn between them
BRAIN_DAYS = 30  # days of growth
BRAIN_LEVELS = 3  # strongest and weakest concepts listed
DEFAULT_COLOUR = (0x8A, 0x84, 0x7A)  # a topic without a usable colour
LEVEL_ORDER = {
    "solid": 4,
    "needs_refresh": 3,
    "learning": 2,
    "unverified": 1,
}  # not_started: no level
_HEX = re.compile(r"#[0-9a-fA-F]{6}")


def no_brain() -> dict:
    """The Brain page's facts when there is no map and no vault to read."""
    return {
        "mapped": False,
        "lobes": [],
        "links": [],
        "pages": 0,
        "kinds": [],
        "growth": [0] * BRAIN_DAYS,
        "strong": [],
        "weak": [],
    }


def _blob(root: Path) -> dict | None:
    """The brain map's view cache, read with `json` only; None when it is missing or not a map."""
    from keepfold import cachedir

    try:
        got = json.loads(cachedir.at(root, BLOB).read_text(encoding="utf-8"))
    except OSError, ValueError:
        return None
    return got if isinstance(got, dict) and isinstance(got.get("out"), dict) else None


def _colour(value: object) -> tuple[int, int, int]:
    if isinstance(value, str) and _HEX.fullmatch(value):
        return int(value[1:3], 16), int(value[3:5], 16), int(value[5:7], 16)
    return DEFAULT_COLOUR


def _count(lobe: dict) -> int:
    value = lobe.get("count")
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _topics(out: dict) -> tuple[list[dict], list[tuple[int, int]]]:
    """The largest BRAIN_TOP lobes that are not archive ones, and the strongest links among them
    as (position, position) pairs into that list. Lobe indices are the blob's own."""
    from keepfold.render import plain

    lobes = out.get("lobes")
    if not isinstance(lobes, list):
        return [], []
    live = [(k, c) for k, c in enumerate(lobes) if isinstance(c, dict) and not c.get("archive")]
    live.sort(key=lambda kc: -_count(kc[1]))
    chosen = live[:BRAIN_TOP]
    topics = [
        {
            "title": plain(str(c.get("title", "")), TITLE_CHARS),
            "kind": plain(str(c.get("kind", "")), KIND_CHARS),
            "count": _count(c),
            "colour": _colour(c.get("color")),
        }
        for _, c in chosen
    ]
    pos = {k: i for i, (k, _) in enumerate(chosen)}
    links = [(pos[a], pos[b]) for a, b in _tract_pairs(out) if a in pos and b in pos]
    return topics, links[:BRAIN_LINKS]


def _tract_pairs(out: dict) -> list[tuple[int, int]]:
    """The blob's tracts (strongest first) as (lobe, lobe) index pairs; malformed rows dropped."""
    tracts = out.get("tracts")
    if not isinstance(tracts, list):
        return []
    pairs = [(t.get("a"), t.get("b")) for t in tracts if isinstance(t, dict)]
    return [(a, b) for a, b in pairs if isinstance(a, int) and isinstance(b, int)]


def _growth(added: object, now: datetime) -> list[int]:
    """Pages added on each of the last BRAIN_DAYS days, oldest first. `added` maps a page id to
    the stamp it entered the map, a timestamp whose first ten characters are its day."""
    days = Counter(str(v)[:10] for v in added.values()) if isinstance(added, dict) else Counter()
    today = now.date()
    return [
        days.get((today - timedelta(days=back)).isoformat(), 0)
        for back in range(BRAIN_DAYS - 1, -1, -1)
    ]


def _levels(root: Path, now: datetime) -> tuple[list[dict], list[dict]]:
    """(strongest, weakest) concepts by level, each {title, glyph, label}; empty when the vault
    cannot be folded. The fold is the planner's, the same one Today uses."""
    from keepfold import planner
    from keepfold.catalog import Catalog
    from keepfold.events import local_day
    from keepfold.levels.states import GLYPH, LABEL
    from keepfold.render import plain
    from keepfold.vault import Vault, VaultError

    try:
        v = Vault(root)
        cat = Catalog.load(v)
        states, _ = planner.current_states(v, local_day(now), cat)
    except VaultError, OSError, ValueError:
        return [], []
    ranked = []
    for cid, state in states.items():
        if state.state in LEVEL_ORDER:
            entry = cat.entries.get(cid)
            title = plain(str(getattr(entry, "title", cid)), TITLE_CHARS)
            ranked.append((LEVEL_ORDER[state.state], title, state.state))
    strong = sorted(ranked, key=lambda r: (-r[0], r[1]))[:BRAIN_LEVELS]
    weak = sorted(ranked, key=lambda r: (r[0], r[1]))[:BRAIN_LEVELS]
    return [_level_row(r[1], r[2], GLYPH, LABEL) for r in strong], [
        _level_row(r[1], r[2], GLYPH, LABEL) for r in weak
    ]


def _level_row(title: str, state: str, glyph: dict, label: dict) -> dict:
    return {"title": title, "glyph": glyph[state], "label": label[state]}


def brain(root: Path, now: datetime) -> dict:
    """The Brain page's facts: {"mapped", "lobes": [{"title", "kind", "count", "colour"}] (largest
    first, archive lobes left out), "links": [(i, j)], "pages", "kinds": [(kind, n)] (largest
    first), "growth": BRAIN_DAYS ints oldest first, "strong": [...], "weak": [...]}. The map is a
    view cache: a stale one is shown as it is; no blob means not mapped. Read-only."""
    from keepfold import index_ro
    from keepfold.render import plain

    got = _blob(root)
    counts = index_ro.counts(root)
    kinds = sorted(((plain(k, KIND_CHARS), n) for k, n in counts.items()), key=lambda kn: -kn[1])
    strong, weak = _levels(root, now)
    topics, links = _topics(got["out"]) if got else ([], [])
    growth = _growth(got.get("added"), now) if got else [0] * BRAIN_DAYS
    return {
        "mapped": got is not None,
        "lobes": topics,
        "links": links,
        "pages": sum(counts.values()),
        "kinds": kinds,
        "growth": growth,
        "strong": strong,
        "weak": weak,
    }
