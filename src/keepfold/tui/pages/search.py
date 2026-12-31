"""Search: the input box is the query; the matches update as it is typed, with a preview pane.

Everything that reads the vault runs in a worker (`find`, started by `tick` after the typing has
paused for DEBOUNCE seconds); the draw only reads the `State` the worker's result landed in. Each
request carries a number and a result that is not the latest is dropped. The matches are the ones
`keepfold recall` ranks (never logged); a page that the read-only store does not show (private,
hidden) is dropped, so note text of a private page is never on screen. Page text is untrusted:
`render.plain` leaves it one line without links or markup and `Canvas.put` strips the rest.

Joined to a hub the page does not search on every key (each call would be an ssh handshake):
Enter asks the hub (`tui.hubcall.recall`, the query as JSON on stdin) and the matches are drawn
as a list without the preview pane, which needs page text the hub does not send.
"""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import NamedTuple

from keepfold.tui import jobs
from keepfold.tui.canvas import CREASE, DIM, GHOST, PAPER, SEL, VERM, Canvas
from keepfold.tui.cells import text_width, truncate
from keepfold.tui.messages import say
from keepfold.tui.pages.base import Page
from keepfold.tui.pages.home import ago
from keepfold.tui.widgets import meter, spinner

DEBOUNCE = 0.12  # seconds of no typing before the quick (words only) search starts
FULL_PAUSE = 0.45  # seconds of no typing before the full (words + meaning) search starts
RESULTS = 20
RECENT = 8  # the pages listed when the box is empty
PREVIEW_CHARS = 4000
PREVIEW_LINES = 12  # a long note shows its first lines and an ellipsis, not a wall
SNIPPET_CHARS = 200
ROW_H = 3  # one match: title line, snippet line, blank
PREVIEW_W, PREVIEW_MIN_W = 46, 100
SENTENCE = re.compile(r"(?<=[.!?])\s+")
_LOCK = threading.Lock()  # one search at a time: they share the index store


class Hit(NamedTuple):
    id: str
    title: str
    score: float | None  # None: a recent page, not a match
    kind: str
    mtime_ns: int
    links: int
    text: str  # the page's body, one clean line
    snippet: str


class Found(NamedTuple):
    hits: list[Hit]
    ms: int
    problem: str = ""  # "no_index" when there is no store to search


@dataclass
class State:
    """What the page shows, and the debounce's memory. Lives in `shell.page_state["search"]`."""

    text: str = ""  # the box as the last tick saw it
    typed_at: float = 0.0
    asked: str | None = None  # the text of the latest request
    generation: int = 0  # the number of the latest request
    results: list[Hit] = field(default_factory=list)
    shown_for: str = ""  # the text the results answer
    sel: int = 0
    ms: int = 0
    problem: str = ""
    busy: bool = False
    quick: bool = False  # the results are the words-only ones of `shown_for`
    full_asked: bool = False  # the full search of `asked` was started
    cache: dict = field(default_factory=dict)  # the Index of this visit (built by the first search)


def state(shell) -> State:
    return shell.page_state.setdefault("search", State())


# ---------- the worker: reads the vault ----------


def _snippet(text: str, words: list[str]) -> str:
    """The first sentence with a query word in it, else the first sentence."""
    sentences = SENTENCE.split(text)
    pick = next((s for s in sentences if any(w in s.lower() for w in words)), sentences[0])
    return truncate(pick.strip(), SNIPPET_CHARS)


def _body_snippet(body: str, words: list[str]) -> str:
    """The snippet from the first body line with a query word in it (a long journal page holds
    one line per capture, so the page start says nothing); the whole body when no line has one."""
    from keepfold.render import plain

    line = next((x for x in body.splitlines() if any(w in x.lower() for w in words)), "")
    return _snippet(
        plain(line.lstrip("-*+ #>"), PREVIEW_CHARS) if line else plain(body, PREVIEW_CHARS), words
    )


def _hit(root: Path, page_id: str, score: float | None, words: list[str]) -> Hit | None:
    """One result with its page read from the store; None for a page the store does not show
    (private, hidden or not stored): it is never listed."""
    from keepfold import index_ro
    from keepfold.render import plain

    row = index_ro.page(root, page_id)
    if row is None:
        return None
    text = plain(row["body"], PREVIEW_CHARS)
    title = plain(row["title"], 80) or plain(page_id, 80)
    return Hit(
        plain(page_id, 80),
        title,
        score,
        plain(row["kind"], 40),
        row["mtime_ns"],
        row["links"],
        text,
        _body_snippet(row["body"], words),
    )


def _ranked(
    root: Path, text: str, *, lexical: bool, cache: dict
) -> tuple[list[tuple[str, float | None]], list[str]]:
    """([(page id, score)] best first, the query's words): what `keepfold recall` ranks.
    `lexical`: no query embedding. `cache` keeps the Index between searches of one visit."""
    from keepfold import query as query_mod
    from keepfold.catalog import Catalog
    from keepfold.cli.search import search_hits
    from keepfold.events import local_day
    from keepfold.index import Index
    from keepfold.vault import Vault

    vault = Vault(root)
    if "index" not in cache:  # built once per visit: a new visit scans the files afresh
        cache["index"] = Index(vault, Catalog.load(vault))
    today = date.fromisoformat(local_day(datetime.now(UTC)))
    query = query_mod.parse(text, today)
    hits, _notice, _keep = search_hits(
        vault, cache["index"], query, limit=RESULTS, hops=0, ex=None, lexical=lexical
    )
    return [(h["id"], h.get("score")) for h in hits], query.topic.lower().split()


def find(root: Path, text: str, *, lexical: bool = False, cache: dict | None = None) -> Found:
    """The matches for `text`, or the recent pages when it has no words. Never logs, never
    writes; runs in a worker. `lexical`: words only, no query embedding."""
    from keepfold import index_ro

    started = time.perf_counter()
    if index_ro.summary(root) is None:
        return Found([], 0, "no_index")
    if text.split():
        with _LOCK:
            rows, words = _ranked(
                root, text, lexical=lexical, cache=cache if cache is not None else {}
            )
    else:
        rows, words = [(i, None) for i, *_ in index_ro.recent(root, RECENT)], []
    hits = [h for i, score in rows if (h := _hit(root, i, score, words))]
    return Found(hits, round((time.perf_counter() - started) * 1000))


# ---------- the loop side: debounce, generations, keys ----------


def forget_index(shell) -> None:
    """Drop the visit's Index (the page was left, or `/add` changed the vault)."""
    state(shell).cache = {}


def launch(shell, text: str, *, lexical: bool = False) -> None:
    """Start a search for `text`; the answer of an earlier one that is still out is dropped.
    Joined, the hub is asked instead of the local store."""
    st = state(shell)
    st.generation += 1
    generation, st.asked, st.busy = st.generation, text, True
    st.full_asked = not lexical
    root, cache, joined = shell.root, st.cache, shell.joined

    def done(result: object) -> None:
        if generation != st.generation:
            return  # a newer request was made meanwhile
        st.busy = False
        if isinstance(result, Found):
            st.results, st.ms, st.problem = result.hits, result.ms, result.problem
            st.shown_for, st.sel, st.quick = text, 0, lexical
        else:
            st.results, st.shown_for = [], text
            st.problem = type(result).__name__

    shell.spawner.spawn(
        lambda: find_on_hub(text) if joined else find(root, text, lexical=lexical, cache=cache),
        done,
    )


def find_on_hub(text: str) -> Found:
    """The hub's matches for `text` (`remote-hook recall`); runs in a worker."""
    from keepfold.remote import config
    from keepfold.tui import hubcall

    started = time.perf_counter()
    try:
        cfg = config.load()
    except config.RemoteConfigError:
        return Found([], 0, "config")
    if cfg is None:
        return Found([], 0, "not_joined")
    got = hubcall.recall(cfg, text)
    if got.problem:
        return Found([], 0, got.problem)
    hits = [_hub_hit(h) for h in got.data]
    return Found(hits, round((time.perf_counter() - started) * 1000))


def _hub_hit(row: dict) -> Hit:
    """A match as the hub sends it: no page text, kind or date, so the row shows how it matched."""
    note = say("search.hub.via", via=row["via"]) if row["via"] else row["match"]
    return Hit(row["id"], row["title"] or row["id"], row["score"], "", 0, 0, "", note)


def open_in_app(shell, now: float, page_id: str = "") -> None:
    """Enter on a match: a running app opens that page (`#read=<id>`, by id only, no note text);
    the browser app opens it in the browser; else the app is started on it, with no window of
    ours."""
    shell.toast_at("\u2197 " + say("app.opening"), now)

    def work() -> bool:
        from keepfold import app_running
        from keepfold.app.server import lifecycle

        url = app_running.running_url()
        if url:
            # no window (the browser app): it opens its own page, on this one
            return lifecycle.show_window(url, page_id) or lifecycle.open_browser(url, page_id)
        return jobs.detach(["app", "--read", page_id] if page_id else ["app"])

    def done(result: object) -> None:
        ok = result is True
        shell.toast_at("\u2197 " + say("search.opened") if ok else say("app.failed"), now)

    shell.spawner.spawn(work, done)


class Search(Page):
    name, label, fkey = "search", "Search", "F3"

    def head(self, shell, now: float) -> tuple[str, str]:
        st = state(shell)
        if st.quick and st.results and not st.problem:  # shown while the full search runs
            return self.title(), say("search.head.quick", n=len(st.results), ms=st.ms)
        if st.busy:
            return self.title(), f"{spinner(now)} {say('search.head.busy')}"
        if shell.joined:
            if not st.results or st.problem:
                return self.title(), say("scope.hub")
            one = len(st.results) == 1
            key = "search.hub.head.one" if one else "search.hub.head.many"
            return self.title(), say(key, n=len(st.results), ms=st.ms, scope=say("scope.hub"))
        if not st.shown_for.split() or st.problem:
            return self.title(), say("search.head.recent")
        how = say("status.search.both" if shell.model_ready else "status.search.words")
        key = "search.head.one" if len(st.results) == 1 else "search.head.many"
        return self.title(), say(
            key, n=len(st.results), ms=st.ms, how=how, scope=say("scope.local")
        )

    def hints(self, shell) -> list[tuple[str, str]]:
        if shell.joined:
            return [("enter", say("search.hint.ask_hub"))]
        return [
            ("\u2191\u2193", say("search.hint.select")),
            ("enter", say("search.hint.open")),
            ("esc", say("search.hint.clear")),
        ]

    def placeholder(self, shell) -> str:
        return say("search.placeholder")

    def tick(self, shell, now: float) -> None:
        if shell.joined or shell.root is None or shell.text.startswith("/"):
            return
        st = state(shell)
        if shell.text != st.text:
            st.text, st.typed_at = shell.text, now
        if st.asked != st.text and now - st.typed_at >= DEBOUNCE:
            # words only first; with no model (or no words) that is already the whole search
            launch(shell, st.text, lexical=shell.model_ready and bool(st.text.split()))
        elif st.quick and not st.full_asked and now - st.typed_at >= FULL_PAUSE:
            launch(shell, st.text)

    def keys(self, shell, key: str, now: float) -> bool:
        st = state(shell)
        if key in ("UP", "DOWN") and st.results:
            st.sel = max(0, min(len(st.results) - 1, st.sel + (1 if key == "DOWN" else -1)))
            return True
        if key != "ENTER":
            return False
        if shell.joined:
            if shell.text.split() and (not st.busy or st.asked != shell.text):
                launch(shell, shell.text)
        elif st.results:
            open_in_app(shell, now, st.results[min(st.sel, len(st.results) - 1)].id)
        return True

    def draw(self, canvas: Canvas, shell, grid, now: float) -> None:
        if shell.root is None and not shell.joined:
            canvas.put(grid.x, grid.top, say("home.no_vault"), fg=PAPER, bold=True)
            return
        st = state(shell)
        if not st.results:
            _nothing(canvas, grid, st, joined=shell.joined)
            return
        words = [w for w in st.shown_for.lower().split() if len(w) > 1]
        wide = grid.w >= PREVIEW_MIN_W and not shell.joined
        list_w = grid.w - (PREVIEW_W + 3 if wide else 0)
        rows = max(1, (grid.bot - grid.top + 1) // ROW_H)
        count = len(st.results)
        first = max(0, min(st.sel - rows + 1, count - rows)) if count > rows else 0
        for i, hit in enumerate(st.results[first : first + rows]):
            box = (grid.x, grid.top + ROW_H * i, list_w, first + i == st.sel)
            _item(canvas, box, first + i + 1, hit, words)
        if wide:
            x = grid.x + list_w + 4
            _preview(canvas, (x, grid.top, PREVIEW_W - 1, grid.bot), st.results[st.sel], words, now)


# ---------- drawing ----------


def _nothing(canvas: Canvas, grid, st: State, *, joined: bool = False) -> None:
    """No rows: nothing built yet, nothing found, or an empty vault. Joined: the hub's answer."""
    if joined and not st.asked:
        lines = [say("search.hub")]
    elif st.problem == "old_hub":
        lines = [say("search.hub.old")]
    elif st.problem == "no_index":
        lines = [say("search.noindex"), say("search.noindex.hint")]
    elif st.problem:
        lines = [say("search.error", problem=st.problem)]
    elif st.busy or st.asked is None:
        return
    elif st.shown_for.split():
        lines = [say("search.none", q=st.shown_for), say("search.none.hint")]
    else:
        lines = [say("search.empty"), say("search.empty.hint")]
    canvas.put(grid.x, grid.top, lines[0], fg=CREASE)
    if len(lines) > 1:
        canvas.put(grid.x, grid.top + 1, lines[1], fg=DIM)


def wrap(text: str, width: int) -> list[str]:
    """`text` in lines of at most `width` cells, broken between words (a word wider than the
    line is cut)."""
    lines: list[str] = []
    line = ""
    for word in text.split():
        word = truncate(word, width)
        joined = f"{line} {word}" if line else word
        if text_width(joined) <= width:
            line = joined
        else:
            lines.append(line)
            line = word
    return [*lines, line] if line else lines


def hot(text: str, words: list[str], base) -> list[tuple]:
    """`text` as coloured segments: the query words in vermilion, the rest in `base`."""
    found = [re.escape(w) for w in words if w]
    if not found:
        return [(text, base)]
    out, pos = [], 0
    for m in re.finditer("|".join(found), text, re.IGNORECASE):
        if m.start() > pos:
            out.append((text[pos : m.start()], base))
        out.append((m.group(), VERM, True))
        pos = m.end()
    return [*out, (text[pos:], base)] if pos < len(text) else out


def _item(canvas: Canvas, box: tuple, rank: int, hit: Hit, words: list[str]) -> None:
    x, y, width, on = box
    bg = SEL if on else None
    canvas.put(x, y, " " * width, bg=bg)
    canvas.put(x, y + 1, " " * width, bg=bg)
    if on:
        canvas.put(x, y, "\u258c", fg=VERM, bg=bg)
        canvas.put(x, y + 1, "\u258c", fg=VERM, bg=bg)
    label = f"[[{hit.id}]]"
    canvas.put(x + 2, y, f"{rank:>2}", fg=VERM if on else DIM, bg=bg, bold=on)
    room = max(0, width - 10 - text_width(label))
    canvas.put(x + 6, y, truncate(hit.title, room), fg=PAPER if on else CREASE, bg=bg, bold=on)
    right = x + width - text_width(label) - 1
    canvas.put(right, y, truncate(label, width - 8), fg=CREASE if on else DIM, bg=bg)
    sx = x + 6
    if hit.score is not None:
        sx = canvas.put(sx, y + 1, meter(hit.score, 6), fg=VERM if on else DIM, bg=bg)
        sx = canvas.put(sx, y + 1, f" {hit.score:.2f}  ", fg=DIM, bg=bg)
    text = truncate(hit.snippet, max(0, x + width - sx - 2))
    canvas.segs(sx, y + 1, hot(text, words, CREASE if on else DIM), bg=bg)


def _preview(canvas: Canvas, rect: tuple, hit: Hit, words: list[str], now: float) -> None:
    x, y, width, bottom = rect
    for yy in range(y, bottom + 1):
        canvas.put(x - 2, yy, "\u2502", fg=GHOST)
    title = wrap(hit.title, width)[:2] or [""]
    for i, line in enumerate(title):
        canvas.put(x, y + i, line, fg=PAPER, bold=True)
    links = say("search.links.one" if hit.links == 1 else "search.links.many", n=hit.links)
    when = ago(now, hit.mtime_ns)
    canvas.put(x, y + len(title), say("search.meta", kind=hit.kind, when=when, links=links), fg=DIM)
    lines = wrap(hit.text, width)
    for i, line in enumerate(lines[:PREVIEW_LINES]):
        if y + len(title) + 2 + i > bottom:
            return
        if i == PREVIEW_LINES - 1 and len(lines) > PREVIEW_LINES:
            line = truncate(line, width - 1) + "\u2026"
        canvas.segs(x, y + len(title) + 2 + i, hot(line, words, CREASE))
