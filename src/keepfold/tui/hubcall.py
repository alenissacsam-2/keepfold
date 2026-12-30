"""The shell's calls to the joined hub: Home facts and search hits, over `remote.transport.run`.

Each call is `keepfold remote-hook home|recall --remote-protocol N` on the hub with a JSON payload
on stdin. A search query is one string inside that JSON: it never becomes an ssh token, so the
transport's token rule (no space, quote or shell character) stays as strict as it is, and the hub
reads the query as data (remote/serve.py). What comes back is parsed as JSON only, known keys
only, every value coerced to its type and every string made one plain line: a hub (or anything in
between) cannot send the shell an escape sequence or a shape it does not draw. Nothing here
raises for a failed link: a `Reply` carries the problem as a short class name."""

from __future__ import annotations

import json
import math
from typing import Any, NamedTuple

HOME_CAP_S = 8.0  # wall clock of the Home call (boot's hub step uses 8 s as well)
RECALL_CAP_S = 10.0
LIMIT = 20  # hits asked for
TEXT_CHARS = 80
OLD_HUB = "old_hub"  # a hub that does not know the call yet: update keepfold there
_REFUSED = (2, 126)  # remote-hook's "unknown KIND" and the gate's "not allowed"
_HOME_INTS = ("pages", "changed_since_yesterday")


class Reply(NamedTuple):
    """`data` is the parsed answer (None on a problem); `problem` is "" or a short class name:
    a `transport.classify` class, OLD_HUB, or "bad_reply"."""

    data: Any  # the cleaned answer (a dict for home, a list of dicts for recall), or None
    problem: str


def call(cfg, kind: str, payload: dict, cap_s: float) -> Reply:
    """One `remote-hook KIND` on the hub; its stdout parsed as JSON."""
    from keepfold.remote import label, transport

    tokens = [cfg.keepfold_path, "remote-hook", kind, *label.RemoteArgs(None).to_args()]
    body = json.dumps(payload).encode("utf-8")
    res = transport.run(cfg, tokens, body, cap_s)
    cls = transport.classify(res.code, res.stderr_tail, res.stdout[:200])
    if res.code in _REFUSED:
        return Reply(None, OLD_HUB)
    if cls != "ok":
        return Reply(None, cls)
    try:
        return Reply(json.loads(res.stdout.decode("utf-8")), "")
    except ValueError:
        return Reply(None, "bad_reply")


def _text(value: object, width: int = TEXT_CHARS) -> str:
    from keepfold.render import plain

    return plain(value, width) if isinstance(value, str) else ""


def _int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _dict(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def _list(value: object) -> list:
    return value if isinstance(value, list) else []


def clean_home(raw: object) -> dict | None:
    """The Home dict from the hub's answer, shaped as `tui.data.home` makes it; None when `raw`
    is not an object."""
    if not isinstance(raw, dict):
        return None
    counts, status = _dict(raw.get("counts")), _dict(raw.get("status"))
    recent, titles = _list(raw.get("recent")), _list(raw.get("due_titles"))
    index, brain = _dict(status.get("index")), _dict(status.get("brain"))
    return {
        "counts": {_text(k, 40): n for k, v in counts.items() if (n := _int(v)) is not None},
        **{k: _int(raw.get(k)) or 0 for k in _HOME_INTS},
        "recent": [
            {
                "id": _text(r.get("id")),
                "kind": _text(r.get("kind"), 40),
                "title": _text(r.get("title")),
                "mtime_ns": _int(r.get("mtime_ns")) or 0,
            }
            for r in recent[:4]
            if isinstance(r, dict)
        ],
        "due": _int(raw.get("due")),
        "due_titles": [_text(t) for t in titles[:3]],
        "status": {
            "brain": {"running": brain.get("running") is True, "pid": _int(brain.get("pid"))},
            "index": {
                "state": _text(index.get("state"), 20) or "absent",
                "pages": _int(index.get("pages")),
            },
            "ai_apps": status.get("ai_apps") is True,
        },
    }


def home(cfg) -> Reply:
    """The hub's Home facts (cleaned), or the problem."""
    got = call(cfg, "home", {}, HOME_CAP_S)
    if got.problem:
        return got
    facts = clean_home(got.data)
    return Reply(facts, "" if facts is not None else "bad_reply")


def clean_hits(raw: object) -> list[dict] | None:
    """The hits of `{"hits": [...]}`, each {id, title, score, match, via}; None otherwise."""
    rows = raw.get("hits") if isinstance(raw, dict) else None
    if not isinstance(rows, list):
        return None
    hits = []
    for h in rows[:LIMIT]:
        if not isinstance(h, dict) or not _text(h.get("id")):
            continue
        score = h.get("score")
        hits.append(
            {
                "id": _text(h.get("id")),
                "title": _text(h.get("title")),
                "score": float(score) if _number(score) else None,
                "match": _text(h.get("match"), 20),
                "via": _text(h.get("via")),
            }
        )
    return hits


def recall(cfg, query: str) -> Reply:
    """The hub's matches for `query` (cleaned), or the problem. The query travels as data in the
    JSON on stdin; one the hub would refuse as too long is cut to what it takes."""
    from keepfold.remote.serve import QUERY_MAX

    got = call(cfg, "recall", {"query": query[:QUERY_MAX], "limit": LIMIT}, RECALL_CAP_S)
    if got.problem:
        return got
    hits = clean_hits(got.data)
    return Reply(hits, "" if hits is not None else "bad_reply")
