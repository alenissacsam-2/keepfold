# ruff: noqa: E501
"""What the test_web_needs_*.py tests share: stubs, fixtures and helpers.
Nothing here is collected as a test."""

import json
import os
from datetime import datetime
from pathlib import Path

from _web_shell_helpers import STUB, run_page, until
from test_app import (  # noqa: F401  (a fixture)
    fakes,
)
from web_data import _review_view, _tonight

SHOTS = Path(os.environ.get("KEEPFOLD_SHOTS", "D:/tmp/pt/v4f-tmp/shots"))


# ---- helpers ----

SETUP = """
window.__posts = [];
// a recorded POST: its answer (or a promise of one) is `ret`
window.__rec = (p, ret) => { window.__stub[p] = (o) => { window.__posts.push([p, JSON.parse((o && o.body) || 'null')]); return typeof ret === 'function' ? ret() : ret; }; };
window.__stub['/api/app/welcome'] = {vault: true, welcome_done: true};
window.__stub['/api/receipts'] = {receipts: [], undo_for: 3600};
// the queue shows one card; these two walk it the way a person does: a click on the first line of the list brings the next card forward
const key = () => (document.querySelector('.rcard') || {dataset: {}}).dataset.key;
const next = async () => { const k = key(); document.querySelector('.rq-row').click(); for (let i = 0; i < 100 && key() === k; i++) await new Promise((r) => setTimeout(r, 20)); };
// the walk starts wherever the queue stands and comes back there; its answers are in queue order
// the counter counts only the lead's waiting set (then "Can wait"), so the line's length is the card plus its list rows plus "and N more"
const where = () => { const at = Number(document.querySelector('.rq-pos .t-data').textContent.split(' of ')[0]) || 1; const more = document.querySelector('.rq-more'); return [at, 1 + document.querySelectorAll('.rq-row').length + (more ? Number(more.textContent.match(/\\d+/)[0]) : 0)]; };
window.__walk = async (fn) => { const [at, n] = where(); const out = []; for (let i = 0; i < n; i++) { out[(at - 1 + i) % n] = fn(document.querySelector('.rcard')); if (n > 1) await next(); } return out; };
window.__goto = async (sel) => { for (let i = 0; i < 40; i++) { if (document.querySelector(sel)) return true; if (!document.querySelector('.rq-row')) return false; await next(); } return false; };
"""


def N(name: str, js: str) -> dict:
    return {"op": "eval", "js": js, "name": name}


def stub(path: str, view) -> dict:
    return {"op": "eval", "js": f"window.__stub['{path}'] = {json.dumps(view)}; 0", "skip": True}


def rec(path: str, ret) -> dict:
    return {
        "op": "eval",
        "js": f"window.__rec('{path}', {ret if isinstance(ret, str) else json.dumps(ret)}); 0",
        "skip": True,
    }


def play(tmp_path, page_url, steps, *, init=(), **cfg) -> dict:
    """run_page with named results (out["n"][name]). The stubs and recorders before the first real step
    (and the reloads among them) become page-start scripts, since a new document forgets `window.__stub`."""
    pre = []
    while steps and (
        steps[0].get("op") == "reload"
        or (steps[0].get("skip") and steps[0]["js"].startswith(("window.__stub", "window.__rec")))
    ):
        if steps[0].get("op") != "reload":
            pre.append(steps[0]["js"])
        steps = steps[1:]
    out = run_page(tmp_path, page_url, steps, init=[STUB, SETUP, *pre, *init], **cfg)
    out["n"] = {s["name"]: r for s, r in zip(steps, out["results"], strict=True) if "name" in s}
    return out


def clean(out):
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0, (
        out["errors"],
        out["csp"],
        out["styles"],
    )


def view(**more):
    return _review_view(**more)


def walk(js: str) -> str:
    """Run `js` (a function of the card) on every card of the queue, in order."""
    return f"window.__walk((c) => {js})"


def goto(sel: str) -> dict:
    """Bring forward the card that holds `sel`."""
    return N("goto " + sel, f"window.__goto({json.dumps(sel)})")


# one card's words: label, kind line, where line, title, first sub line, button names (the key is a keycap)
CARD = """(c) => [c.getAttribute('aria-label'), (c.querySelector('.rc-kind') || {}).textContent || null,
  (c.querySelector('.rc-where') || {}).textContent || null, c.querySelector('.rc-title').textContent, (c.querySelector('.rc-sub') || {}).textContent || null,
  [...c.querySelectorAll('.rc-acts .k-btn')].map((b) => (b.querySelector('.k-hold-t') || b).childNodes[0].textContent)]"""


CARDS = f"window.__walk({CARD})"


POSTS = "window.__posts"


TOASTS = "[...document.querySelectorAll('.toast:not([data-ending-style])')].map((t) => t.querySelector('.toast-msg').textContent)"


READY_CARDS = until("!!document.querySelector('.rcard, .rq-clear')", 8000)


FOCUSED_KEY = (
    "(document.activeElement.closest('.rcard') || document.activeElement).getAttribute('data-key')"
)


POSITION = "document.querySelector('.rq-pos .t-data').textContent"


NEXT_UP = "[...document.querySelectorAll('.rq-row .rq-row-t')].map((r) => r.textContent)"


SCHEMES = [("light", {}), ("dark", {"scheme": "dark"})]


def pending(n, **kw):
    return {
        "key": f"p{n}",
        "page": "preferences",
        "section": "Personal",
        "text": f"Line {n}",
        "since": "2026-11-20",
        "single": False,
        **kw,
    }


def today(*keys, type="pending"):
    return [{"type": type, "key": k} for k in keys]


ALL_KINDS = {
    "pending": [pending(1)],
    "expired": [{"page": "goals", "id": "e1", "text": "Old goal", "until": "2026-11-01"}],
    "stale": [{"page": "profile", "id": "s1", "text": "Studies CS", "since": "2025-10-01"}],
    "conflicts": [
        {
            "key": "k1",
            "why": "x",
            "left": {"page": "core", "id": "a", "text": "Left"},
            "right": {"page": "preferences", "id": "b", "text": "Right"},
        }
    ],
    "contra": [
        {
            "key": "c1",
            "by": "a check",
            "a": {"text": "A", "title": "T1", "path": "a.md"},
            "b": {"text": "B", "title": "T2", "path": "b.md"},
        }
    ],
    "rules": [
        {"key": "r1", "chats": 3, "text": "Be brief", "page": "preferences"},
        {"key": "r2", "chats": 2, "text": "Use SI", "page": "core"},
    ],
    "unsafe": [{"key": "u1", "id": "u-id", "page": "core", "what": "x", "text": "Unsafe text"}],
    "outside": [{"key": "o1", "page": "core", "text": "Outside line"}],
    "crowded": [
        {"id": "w1", "text": "Crowded line", "page": "core", "cut": 4, "seen": 5, "window": 10}
    ],
    "unhealthy": [
        {"id": "h1", "title": "Bad playbook", "reason": "r", "path": "p.md", "keepable": True}
    ],
    "unused": [
        {"id": "u1", "title": "Idle playbook", "calls": 8, "changed": "2026-09-01", "path": "i.md"}
    ],
    "promote": [{"id": "m1", "text": "Keeps coming back", "page": "preferences"}],
    "decisions": [
        {"key": "d1", "subject": "Use SQLite", "project": "kf", "date": "2026-12-01", "word": "w"}
    ],
    "forget": [
        {
            "key": "f1",
            "text": "tabs",
            "candidates": [{"page": "preferences", "id": "c-e", "text": "Uses tabs"}],
        }
    ],
    "imports": [{"key": "i1", "title": "Imported", "page": "p1", "new": "p1-2"}],
}


# ---- Today's wrap-up ----


def pulse(**levels):
    cells = [
        {"from": f"{i:02d}:00", "to": f"{i + 1:02d}:00", "n": 0, "level": 0} for i in range(24)
    ]
    for k, (n, lv) in levels.items():  # h9=(40, 4): the cell for 09:00 holds 40 events at level 4
        cells[int(k[1:])].update(n=n, level=lv)
    return cells


def tonight(**more):
    base = _tonight([])
    base.update(
        pulse=pulse(h1=(3, 1), h9=(40, 4), h10=(12, 2)),
        hour=9,
        counts={"added": 26, "changed": 1, "chat_turns": 7, "recorded": 3},
        sources=[{"source": "claude", "n": 5}, {"source": "chatgpt", "n": 2}],
        studies=True,
        tomorrow=[{"title": "Heaps", "subject": "DSA"}],
        tomorrow_day="2026-12-07",
    )
    base.update(more)
    return base


QUIET = [
    stub("/api/night", {"passes": []}),
    stub("/api/night/letter", {"lines": [], "morning": False, "week": None}),
]


NIGHT_PASSES = datetime(2026, 12, 6, 3, 58).timestamp()


def night_passes():
    t = NIGHT_PASSES
    return [
        {
            "name": "file",
            "label": "File into topics",
            "last_ok": t,
            "fails": 0,
            "first_fail": None,
            "last_error": None,
            "waiting": None,
            "state": "ok",
        },
        {
            "name": "extract",
            "label": "Read chats",
            "last_ok": None,
            "fails": 3,
            "first_fail": t,
            "last_error": "PermissionError",
            "waiting": None,
            "state": "warn",
        },
        {
            "name": "live_import",
            "label": "Live import",
            "last_ok": None,
            "fails": 0,
            "first_fail": None,
            "last_error": None,
            "waiting": "wait_idle",
            "state": "ok",
        },
        {
            "name": "updates",
            "label": "Update check",
            "last_ok": None,
            "fails": 0,
            "first_fail": None,
            "last_error": None,
            "waiting": None,
            "state": "ok",
        },
    ]
