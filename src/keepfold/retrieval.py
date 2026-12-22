"""What each answer showed and what was used after it: the `retrieval` and `cited` rows of the
local research log, `.keepfold/research/retrieval-YYYY-MM.jsonl` (one file a month).

The server writes them, never a tool caller (`keepfold_log` refuses both kinds); they are no
event, so no fold or cache keyed on the event log sees them. A `retrieval` row
`{ts, kind, client, tool, rid, ids, mode?}` follows each keepfold_prime, keepfold_recall,
keepfold_context(topic) and keepfold_find answer: `ids` are the pages shown, in the order shown
(at most KEEP). A `cited` row `{ts, kind, client, rid, id, how}` follows when a shown page is read
soon after (`read`), or is named as [[id]] in a logged chat gist (`link`) or a taught summary
(`taught`). Ids only, never the query or any text; a later study of which pages help can weigh
each read by the rank it was shown at. Only `keepfold.xray.read_after_prime` reads the files.

The last KEEP answers also go to `.keepfold/retrievals.jsonl`, so a read in another process (the
prime hook, the CLI) still finds the answer it follows. Rows go through keepfold.logwriter, after
the answer. Every write is best effort: a log that cannot be written never fails the tool."""

from __future__ import annotations

import collections
import contextlib
import contextvars
import json
import logging
import re
import secrets
import time
from collections.abc import Iterator
from datetime import UTC, datetime

from keepfold import atomic, flags, logwriter, seams
from keepfold.vault import Vault

log = logging.getLogger(__name__)

FILE = ".keepfold/retrievals.jsonl"
RESEARCH = ".keepfold/research"
MONTH_CAP = 50_000  # rows a month file keeps
READ_WINDOW_S = 600  # a read this soon after an answer cites it (recall_log.WINDOW_S)
KEEP = 20  # answers kept in FILE, and ids kept per answer
LINK_WINDOW_S = 6 * 3600  # a gist or taught summary names a page this long after it was shown
# the X-ray's served-id blocks of each tool that answers with pages, in the order they show
SERVED = {
    "keepfold_prime": ("hub", "playbooks", "related", "lately"),
    "prime-hook": ("hub", "playbooks", "related", "lately"),
    "keepfold_recall": ("recalled",),
    "keepfold_find": ("found",),
    "keepfold_context": ("topic", "related"),
}
_LINK = re.compile(r"\[\[([^\]|#^]+)")
_ROLE: contextvars.ContextVar[str] = contextvars.ContextVar("keepfold_role", default="owner")
_MEM: collections.deque = collections.deque(maxlen=KEEP)  # (vault root, row) of this process
_CITED: set[tuple] = set()  # (vault, rid, id, how) written by this process: a read repeats


@contextlib.contextmanager
def as_role(role: str) -> Iterator[None]:
    """Inside a call of a server with `role`: only the owner's calls write these rows."""
    token = _ROLE.set(role)
    try:
        yield
    finally:
        _ROLE.reset(token)


def _write(vault: Vault, client: str | None, row: dict) -> None:
    """Queue `row` for this month's research file; keepfold.logwriter writes it after the answer."""
    now = datetime.now(UTC)
    line = {"ts": now.strftime("%Y-%m-%dT%H:%M:%SZ"), **row, "client": client or "unknown"}
    logwriter.put(
        vault,
        f"{RESEARCH}/retrieval-{now:%Y-%m}.jsonl",
        json.dumps(line, separators=(",", ":")),
        lambda lines: lines[-MONTH_CAP:],
    )


def research_rows(vault: Vault) -> list[dict]:
    """Every research row, oldest month first; [] when the vault's read gate refuses."""
    if not seams.allowed(vault.root, "read"):
        return []
    logwriter.flush(vault)  # this process's queued rows first
    out = []
    for path in sorted((vault.root / RESEARCH).glob("retrieval-*.jsonl")):
        for line in atomic.read_text(path).splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
    return out


def record_served(vault: Vault, tool: str, client: str | None, served: dict) -> None:
    """One `retrieval` row for the pages `served` (the X-ray's blocks of ids) names, when
    `tool` answers with pages and some were shown."""
    if _ROLE.get() != "owner" or tool not in SERVED:
        return
    ids = [i for k in SERVED[tool] for i in served.get(k, ())]
    record(vault, tool, client, ids, "hook" if tool == "prime-hook" else None)


def record(
    vault: Vault, tool: str, client: str | None, ids: list[str], mode: str | None = None
) -> None:
    ids = [i for i in dict.fromkeys(ids) if isinstance(i, str)][:KEEP]
    if not ids or not flags.research_log():  # research.log: false turns the rows off
        return
    rid = secrets.token_hex(8)  # not a ULID: its import would slow the prime hook
    body = {"kind": "retrieval", "tool": tool, "rid": rid, "ids": ids}
    _write(vault, client, body | ({"mode": mode} if mode else {}))
    row = {"t": time.time(), "rid": rid, "ids": ids}
    _MEM.append((str(vault.root), row))  # this process's own, before the file has them
    logwriter.put(vault, FILE, json.dumps(row, separators=(",", ":")), lambda lines: lines[-KEEP:])


def _recent(vault: Vault, window_s: float) -> list[dict]:
    """The answers of the last `window_s` seconds, oldest first, from any process."""
    if not seams.allowed(vault.root, "read"):
        return []
    rows = [r for root, r in _MEM if root == str(vault.root)]
    for line in atomic.read_text(vault.root / FILE).splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    now, seen, out = time.time(), set(), []
    for row in sorted((r for r in rows if isinstance(r, dict)), key=lambda r: r.get("t", 0)):
        if now - row.get("t", 0) <= window_s and row.get("rid") not in seen:
            seen.add(row.get("rid"))
            out.append(row)
    return out


def cite(vault: Vault, client: str | None, id: str, how: str, window_s: float) -> None:
    """A `cited` row for page `id` against the latest answer in the window that showed it;
    nothing when none did. Once per (answer, page, how) in a process."""
    if _ROLE.get() != "owner" or not flags.research_log():
        return
    try:
        rid = next((r["rid"] for r in reversed(_recent(vault, window_s)) if id in r["ids"]), None)
    except Exception as e:  # noqa: BLE001
        log.warning("cited row skipped: %s", type(e).__name__)
        return
    seen = (str(vault.root), rid, id, how)
    if rid and seen not in _CITED:  # a read repeats
        if len(_CITED) > 2000:
            _CITED.clear()
        _CITED.add(seen)
        _write(vault, client, {"kind": "cited", "rid": rid, "id": id, "how": how})


def cite_read(vault: Vault, client: str | None, id: str) -> None:
    """A page was read: cited when an answer showed it within READ_WINDOW_S."""
    cite(vault, client, id, "read", READ_WINDOW_S)


def cite_links(vault: Vault, client: str | None, text: str, how: str) -> None:
    """Each shown page `text` (a chat gist or taught summary) names as [[id]]."""
    for id in list(dict.fromkeys(_LINK.findall(text or "")))[:5]:
        cite(vault, client, id, how, LINK_WINDOW_S)
