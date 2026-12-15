"""What one pass looks up at most once (`Ctx`), and the live-log and export pairing."""

from __future__ import annotations

import re
from collections.abc import Callable
from contextlib import closing
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path

from keepfold import (
    chat_archive,
    chats,
    prime_hook,
    taint,
    topics,
)
from keepfold.browse import privacy
from keepfold.catalog import slugify
from keepfold.chat_import.ledger import _ledger
from keepfold.chat_import.page import _DATE, _ME, _SOURCE, LABELS, MINE
from keepfold.chat_import.readers import read
from keepfold.chat_import.summary import Chat, _when
from keepfold.events import EventLog
from keepfold.vault import (
    Vault,
    is_private,
)

EXPORT = chats.EXPORT_DIRS["claude"]  # (folder, source) of claude.ai export conversations


# the live log starts at keepfold_prime, seconds after the first message; 15 minutes allows a slow
# first call or a skewed clock, while two chats opening alike that close are rare (and ambiguous)
SAME_CHAT = timedelta(minutes=15)


OPENING = 200  # characters of the first message compared


class Ctx:
    """What one pass looks up at most once: settings, the project pages and (for exports) the
    chat pages an earlier import wrote."""

    def __init__(self, vault: Vault, settings: privacy.Settings | None = None):
        self.vault = vault
        # an imported AI chat is global unless its category says otherwise
        self.settings = replace(settings or privacy.load_settings(), visible_to_claude=True)
        self.folder = chat_archive.folder()  # where a new page goes (C5: the archive)
        self._projects: dict[str, str] | None = None
        self._pages: dict | None = None
        self._excluded: dict[str, bool] = {}
        self._off: set[str] | None = None  # A24: the session ids marked off
        self._off_pages: set[str] | None = None
        self._heads: dict | None = None  # path -> (source, opening, start)
        self._openings: dict = {}  # opening -> [(source, start, path)]

    def audience(self, text: str) -> str:
        return self.judge(text)[1]

    def judge(self, text: str) -> tuple[str | None, str]:
        """(the sensitive category `text` falls in or None, that category's audience)."""
        cat = privacy.category("", "/", text)[0]
        return cat, privacy.audience(cat, self.settings)

    def excluded(self, cwd: str) -> bool:
        if cwd not in self._excluded:
            self._excluded[cwd] = bool(cwd) and taint.excluded(cwd) is not None
        return self._excluded[cwd]

    def marked_off(self, name: str) -> bool:
        """A24: did the prime hook mark this session off (prime_hook.OFF)? `name`: a
        transcript's file stem, the session id itself or ending in `-<id>` (Codex)."""
        if self._off is None:
            try:
                self._off = {p.name for p in (self.vault.root / prime_hook.OFF).iterdir()}
            except OSError:
                self._off = set()
        return name in self._off or any(name.endswith("-" + i) for i in self._off)

    def off_pages(self) -> set[str]:
        """A24: the chat pages written for a session before it was marked off (`marked_off`),
        by the chat_saved ledger; the event log is read only when a session is marked."""
        if self._off_pages is None:
            self._off_pages = set()
            # marked_off("") only loads the marks
            ledger = (
                _ledger(EventLog(self.vault).iter_events())
                if (self.marked_off("") or self._off)
                else {}
            )
            for (_, cid), p in ledger.items():
                if isinstance(cid, str) and self.marked_off(cid.rpartition("/")[2]):
                    self._off_pages.update(i for i in p.get("pages") or () if isinstance(i, str))
        return self._off_pages

    def project(self, name: str) -> str | None:
        """A non-private project page whose id or title is `name` (as slugs)."""
        if self._projects is None:
            self._projects = {}
            for n in self.vault.iter_notes("project"):
                if not is_private(n):
                    for k in (n.id, str(n.fields.get("title") or "")):
                        if s := slugify(k):
                            self._projects.setdefault(s, n.id)
        return self._projects.get(slugify(name))

    def duplicate(self, source: str, c: Chat, day: str) -> str | None:
        """A chat page from before (the 15 Nov import, not this module's) of the same app whose
        first `**Me:**` line matches `c`'s first turn, dated within a day of it."""
        if self._pages is None:
            self._pages = {}
            for p in self.vault.note_paths("resource"):  # resources/ and archive/chats/
                try:
                    with p.open("rb") as f:
                        head = f.read(4096).decode("utf-8", "replace")
                except OSError:
                    continue
                tl = topics.TL_RE.search(head)
                src = _SOURCE.search(tl[0]) if tl and MINE not in tl[0] else None
                me = _ME.search(head)
                if src and me and (k := _match(me[1])):
                    d = _DATE.search(tl[0])
                    self._pages.setdefault((src[1].casefold(), k), []).append(
                        (d[1] if d else "", p.stem)
                    )
        k = _match(c.head)
        for d, pid in self._pages.get((LABELS[source].casefold(), k), []) if k else []:
            try:
                near = abs((date.fromisoformat(d) - date.fromisoformat(day)).days) <= 1
            except ValueError:  # no date, or not a real one
                near = True
            if near:
                return pid
        return None

    def partner(self, path: Path) -> Path | None:
        """For a claude.ai export conversation its live Chat-tab log, for a live log its export
        conversation: the one other-kind chat with the same opening started within SAME_CHAT,
        and `path` the only such chat for it; None when none or several match."""
        if self._heads is None:
            self._heads = {}
            for folder, s in (EXPORT, (chats.LIVE, chats.LIVE)):
                for p in (chats.export_root() / folder).glob("*.jsonl"):
                    if h := _opening(p):
                        self._heads[p] = (s, *h)
                        self._openings.setdefault(h[0], []).append((s, h[1], p))

        def near(p: Path) -> list:
            s, k, t = self._heads[p]
            return [q for s2, t2, q in self._openings[k] if s2 != s and abs(t2 - t) <= SAME_CHAT]

        m = near(path) if path in self._heads else []
        return m[0] if len(m) == 1 and near(m[0]) == [path] else None


def _said(text: str) -> str:
    return " ".join(chats.redact(text).split())[:OPENING]


def _opening(p: Path) -> tuple[str, datetime] | None:
    """A chat's first message as compared (_said) and its time; None without one."""
    try:
        with closing(chats._turns(p)) as ts:
            first = next(((t0, t) for r, t0, t in ts if r == "user"), None)
    except OSError:
        return None
    w = _when(first[0]) if first else None
    return (_said(first[1]), w) if w else None


def _merged(export: Path, live: Path, pace: Callable[[], None]) -> Chat:
    """One chat from both: the export's turns, then the live log's turns after the export's
    last message that follow the last live turn the export holds (each turn once)."""
    c, _ = read(export, None, pace)
    ex = chats.turns(export)
    said = [_said(t) for r, _, t in ex if r == "user"]
    end = max((w for _, ts, _ in ex if (w := _when(ts))), default=None)
    j, new = 0, []
    for r, ts, t in chats.turns(live):
        if r != "user":  # the model's gist: the answer to a new turn just before it (the export
            if new and new[-1][0] == "user":  # holds its own answers, whole)
                new.append((r, ts, t))
            continue
        if (k := _said(t)) in said[j:]:  # in order, so a repeated "go on" later is still new
            j += said[j:].index(k) + 1
            new.clear()
        elif end is not None and (w := _when(ts)) is not None and w > end:
            new.append((r, ts, t))
    for r, ts, t in new:
        if r == "user":
            c.turn(ts, t)
            c.last = ts
        else:
            c.reply(ts, t)
    return c


def _match(line: str) -> str:
    return re.sub(r"\W+", "", chats.redact(line).casefold())[:60]
