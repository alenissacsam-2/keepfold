"""Federated reads over a member's spaces (design §3, §8 B6): the one place that searches and
reads more than one vault for a request.

`idx` is the server's `spaces.Indexes`. Every function asks it for the spaces of the caller's
`View` only (`view.read`, and `view.personal` unless `personal=False`), never for a space id
taken from input, and every store use under it is gated again by the core (`seams.check`). A read
here writes nothing: no session, X-ray, recall-log or event row, and the indexes never save.

Ids: a shared page is `@<space>/<page-id>`, a personal one keeps its bare id. Each hit carries its
text (title, summary, snippet, passage) already wrapped in `<untrusted_note id="<ref>">`, so the
caller adds it to a tool result as it is. `find` and `recall` put the personal space in the fusion
(`personal=True`); a caller that already has the personal answer from the core passes
`personal=False` and gets the shared hits alone. The personal index is the core's in-process owner
view (private me/ pages withheld, no per-client profile, no harvested-chat weights): the core
server stays the authority on bare ids."""

from __future__ import annotations

import datetime as dt
import json

from keepfold import planner, seams, semantic
from keepfold.events import local_day
from keepfold.index import MAX_HITS, STATE_KINDS, _one_line, _wrap
from keepfold.mcp_tools.read import build_keep
from keepfold.render import plain
from keepfold.vault import VaultError
from keepfold_business import spaces
from keepfold_business.spaces import PERSONAL

RRF_K = 60  # find: reciprocal rank fusion, as `semantic.recall(fuse="rrf")`
EVIDENCE = 3  # recall: the top hits that carry their best passage (mcp_server.EVIDENCE)
PRIME_HITS, PRIME_CAP = 3, 600


def _limit(n, top: int) -> int:
    try:
        return max(1, min(top, int(n)))
    except (TypeError, ValueError):
        return top


def _ref(sid: str | None, id: str) -> str:
    return id if sid is PERSONAL else f"@{sid}/{id}"


def _sources(view, personal: bool, shared: bool = True) -> list[str | None]:
    """The spaces to search, in a fixed order: personal first, then the readable ones."""
    here = personal and view.personal.is_dir() and seams.business_mode(view.personal)
    out: list[str | None] = [PERSONAL] if here else []
    return out + (sorted(view.read) if shared else [])


def _line(ref: str, h: dict) -> str:
    return f"- [[{ref}]] {h['title']}" + (f" — {h['summary']}" if h.get("summary") else "")


# ---- find ----------------------------------------------------------------------------------------

def find(view, idx, query: str, kind: str | None = None, limit: int = MAX_HITS,
         personal: bool = True, since: str | None = None, until: str | None = None,
         source: str | None = None, where: str | None = None,
         only: str | None = None) -> list[dict]:
    """Keyword hits across the personal space and every readable one, fused by reciprocal rank
    (BM25 scores of different indexes do not compare). Each hit: `id`, `kind`, `state`, `glyph`,
    `space` (None: personal) and `text`. With no readable space the personal order is exactly
    `Index.find`'s. A state kind (due, weak, ready) is a concept list: only the personal space
    has concepts. `since`, `until`, `source` and `where` are the core find's filters (one
    `build_keep`, so the same validation and error text), applied inside each space before the
    fusion and the limit. `only` searches that one space alone; a space the View cannot read
    is searched as no space, so it answers as an empty one."""
    limit = _limit(limit, MAX_HITS)
    rows = []
    got = [(sid, *idx.get(view, sid)) for sid in _sources(view, personal, kind not in STATE_KINDS)
           if only is None or sid == only]
    keeps = []
    for _, index, lock in got:  # bad input raises here, once, before any search
        with lock:
            keeps.append(build_keep(index, since, until, source, where))

    # A word list cuts its snippets in SQL for every match, most of the cost of a find, so the
    # spaces rank without them and only the final hits are cut (`Index.snippets_for`).
    # A state list (personal only) comes with its snippets.
    cut = kind not in STATE_KINDS

    def ask(sid, index, lock, keep, n):
        with lock:
            if sid is PERSONAL and kind in STATE_KINDS:
                index.day = local_day(dt.datetime.now(dt.UTC))
                index.states = planner.current_states(index.vault, index.day, index.catalog)[0]
            return index.find(query, kind, n, syntax=True, snippets=not cut, keep=keep)

    # The fusion is by rank, so the best `limit` hits lie in the first ceil(limit / spaces)
    # ranks of each space unless a space has fewer: ask for that many first, and for more
    # only when the spaces returned fewer than `limit` between them and one may have more.
    n = limit if len(got) < 2 else -(-limit // len(got))
    while True:
        found = [ask(*g, k, n) for g, k in zip(got, keeps, strict=True)]
        if n >= limit or sum(map(len, found)) >= limit or all(len(h) < n for h in found):
            break
        n = min(limit, n * 2)
    for order, ((sid, _, _), hits) in enumerate(zip(got, found, strict=True)):
        rows += [(-1 / (RRF_K + rank + 1), order, rank, sid, h) for rank, h in enumerate(hits)]
    rows.sort(key=lambda r: r[:3])
    rows = rows[:limit]
    snips: dict = {}
    if cut:  # one cut per winner, in its own space, under that space's lock
        for sid, index, lock in got:
            ids = [r[4]["id"] for r in rows if r[3] == sid]
            if ids:
                with lock:
                    snips[sid] = index.snippets_for(ids, query, syntax=True)
    out = []
    for *_, sid, h in rows:
        ref = _ref(sid, h["id"])
        snip = snips[sid].get(h["id"], "") if cut else h.get("snippet")
        line = _line(ref, h) + (f"\n  {snip}" if snip else "")
        out.append({"id": ref, **{k: h[k] for k in ("kind", "state", "glyph") if k in h},
                    "space": sid, "text": _wrap(ref, line)})
    return out


# ---- recall --------------------------------------------------------------------------------------

def _recalled(view, idx, query: str, limit: int, personal: bool) -> list[tuple]:
    """(sid, hit, index, lock) of the best `limit` recall hits over the spaces, by fused score
    (the same hybrid score in every space: cosine and scaled BM25), ties by space then rank. The
    vectors are read, never written (`save=False`); a page with none yet ranks by its words."""
    rows = []
    for order, sid in enumerate(_sources(view, personal)):
        index, lock = idx.get(view, sid)
        with lock:
            hits = semantic.search(index, query, limit, 1, near=True, save=False)[0]
        rows += [(-h["score"], order, rank, sid, h, index, lock) for rank, h in enumerate(hits)]
    rows.sort(key=lambda r: r[:3])
    return [r[3:] for r in rows[:limit]]


def recall(view, idx, query: str, limit: int = 8, personal: bool = True) -> list[dict]:
    """Hybrid (meaning + words + one graph hop inside a space) hits across the spaces: `id`,
    `kind`, `score`, `match`, `via` (a link inside the same space), `space` and `text`; the top
    EVIDENCE also `at` and `passage`, the best passage of the page."""
    out = []
    for i, (sid, h, index, lock) in enumerate(
            _recalled(view, idx, query, _limit(limit, semantic.MAX_LIMIT), personal)):
        ref = _ref(sid, h["id"])
        e = {"id": ref, "kind": h["kind"], "score": h["score"], "match": h["match"],
             **({"via": _ref(sid, h["via"])} if h.get("via") else {}),
             "space": sid, "text": _wrap(ref, _line(ref, h))}
        if i < EVIDENCE:
            with lock:
                n = index._notes[h["id"]]
                at, text = semantic.passage(n, h.get("at", 0), query)
            e["at"], e["passage"] = at, _wrap(ref, text)
        out.append(e)
    return out


# ---- read ----------------------------------------------------------------------------------------

def _missing(ref: str) -> VaultError:
    """The one answer for a page that is not there and one the caller may not see: no
    suggestions, so it is no oracle."""
    return VaultError("unknown_id", f"No note '{ref}'; check the id with find.")


def _wrap_fields(ref: str, fields: dict) -> str:
    return _wrap(ref, "\n".join(
        f"{k}: {v if isinstance(v, str) else json.dumps(v, default=str, ensure_ascii=False)}"
        for k, v in fields.items())) if fields else ""


def read(view, idx, ref: str, sections: list[str] | None = None, at: int | str | None = None,
         window: int | None = None) -> dict:
    """`Index.read` of `@space/page-id` (a bare id reads the personal space), the way
    `keepfold_read` returns it: text and fields wrapped, a plain title, and every id it names
    qualified with the space. A page that is missing, a space the View lacks and a ref that does
    not parse all raise the same VaultError unknown_id."""
    ref = str(ref)
    if ref.startswith("@"):
        found = spaces.parse_ref(ref)
        if found is None or found[0] not in view.read:
            raise _missing(ref)
        sid, pid = found
    else:
        sid, pid = PERSONAL, ref
    try:
        index, lock = idx.get(view, sid)
    except VaultError:
        raise _missing(ref) from None
    try:
        with lock:
            out = index.read(pid, sections, at, window)
    except VaultError as e:
        if sid is PERSONAL or e.code != "unknown_id":
            raise
        raise _missing(ref) from None
    if sid is PERSONAL:
        return out
    full = _ref(sid, out["id"])
    out["text"] = out["text"].replace(f'<untrusted_note id="{out["id"]}">',
                                      f'<untrusted_note id="{full}">', 1)
    out["neighbours"] = {k: ([_ref(sid, i) for i in v] if isinstance(v, list)
                             else _ref(sid, v) if v else v) for k, v in out["neighbours"].items()}
    out["fields"] = _wrap_fields(full, out["fields"])
    out["title"] = plain(out["title"], 120)
    out["id"], out["space"] = full, sid
    out["next"] = f"Use it as context; cite it as [[{full}]] where it helps."
    return out


# ---- the blocks a hook adds to the core's context and prime ---------------------------------

def _block(view, idx, query: str, hits: int, cap: int) -> str:
    """A "Shared spaces" block of the best `hits` pages of the readable spaces, as the core's
    Related block, whole lines dropped from the end until it fits in `cap` characters; "" when
    there is no hit or no room."""
    lines = [f"- [[{_ref(sid, h['id'])}]] — {h.get('summary') or _one_line(h['title'])}"
             for sid, h, _, _ in _recalled(view, idx, query, hits, personal=False)]

    def text() -> str:
        return "## Shared spaces\n" + _wrap("spaces", "\n".join(lines))

    while lines and len(text()) > cap:
        lines.pop()
    return text() if lines else ""


def context_block(view, idx, topic: str, cap: int) -> str:
    """What `keepfold_context(topic=...)` adds for the shared spaces: up to 5 related pages."""
    return _block(view, idx, topic, 5, cap)


def prime_block(view, idx, prompt: str, cap: int = PRIME_CAP) -> str:
    """What `keepfold_prime` and the prime hook add for the shared spaces: 3 hits, 600 chars."""
    return _block(view, idx, prompt, PRIME_HITS, cap)
