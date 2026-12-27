"""Agent X-ray: what keepfold_prime and keepfold_context served each AI app,
and the owner's Pin and Mute. Also what keepfold_find, keepfold_recall and keepfold_read
returned, a broad-read flag, a pasted reply traced to the served items, two apps compared.

`.keepfold/xray.jsonl` (tool-private, gitignored, never an event): the last CAP calls, and apart
the last READ_CAP find, recall and read calls, one row each `{ts, tool, client, served:
{block: [ids]}, trimmed: {block: [ids]}, chars}` (a prime hook's row adds `rank`, "meaning" or
"words"; `served.always` is the always tier; a prime's `why` is {page id: reason codes}, the
codes of keepfold.why). Ids, codes and counts only, never text, the prompt,
the query or a pasted reply. A page is its bare id (`me/profile` for a me/ page), a me/ claim
is `^c-…`.

`.keepfold/xray.json`: the owner's settings `{"pin": [ids], "mute": [ids], "ack": {client: ts}}`,
same id forms; `ack` holds the end of each app's broad-read window the owner said Got it to.
Only the Keepfold app's own clicks set them (app.server); no MCP tool takes them. Pinned pages
lead prime's Related and pinned claims lead its Preferences; a muted id is never served by
prime or context. Stdlib, keepfold.vault and keepfold.logwriter only at import, so the prime
hook stays light. Rows are written by keepfold.logwriter after the tool answers; `rows` waits
for this process's queued ones first.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import re
from collections import Counter
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import NamedTuple

from keepfold import atomic, logwriter, seams
from keepfold.textnorm import MARKS, normalize_for_search
from keepfold.vault import ID_RE, Vault, VaultError, is_private
from keepfold.why import spoken

log = logging.getLogger(__name__)
_CLAIM = re.compile(r"\^c-[a-z2-7]{5}")

RING = ".keepfold/xray.jsonl"
SETTINGS = ".keepfold/xray.json"
CAP = 500  # calls kept, find, recall and read apart (READ_CAP)
# what an app pulls itself, kept apart up to READ_CAP so a busy agent's searches never
# push the prime, context, chat-turn, hook and resource rows (review's crowded, unused and use
# folds read them) out of the ring
READS = ("keepfold_find", "keepfold_recall", "keepfold_read")
READ_CAP = 1000
_READ_ROW = re.compile(r'\{"ts":"[^"]*","tool":"keepfold_(?:find|recall|read)"')
# the broad-read flag: over WIDE_PAGES distinct pages through READS within WIDE_MINUTES. A
# chat's few finds (8 hits each), a recall and some reads come to 10-30 pages; over 50 in a
# quarter hour is a dump, or an app reading on its own
WIDE_PAGES = 50
WIDE_MINUTES = 15
WIDE_DAYS = 7  # the windows looked at: the last week's
TS = "%Y-%m-%dT%H:%M:%SZ"
_TS_AT = '{"ts":"'  # where a row line's stamp starts


def claim(cid: str) -> str:
    return f"^{cid}"


def record(
    vault: Vault,
    tool: str,
    client: str | None,
    served: dict,
    trimmed: dict,
    chars: int,
    rank: str | None = None,
    extra: dict | None = None,
) -> None:
    """Queue one call row for keepfold.logwriter, which writes it after the tool answers; any
    error is logged and swallowed. `rank`: how prime ranked Preferences, "meaning" or
    "words", kept when given."""
    try:
        row = {
            "ts": datetime.now(UTC).strftime(TS),
            "tool": tool,
            "client": client or "unknown",
            "served": {k: list(v) for k, v in served.items() if v},
            "trimmed": {k: list(v) for k, v in trimmed.items() if v},
            "chars": int(chars),
        }
        if rank:
            row["rank"] = rank
        row.update(extra or {})  # the prime hook's `ms` and `late`
        logwriter.put(vault, RING, json.dumps(row, separators=(",", ":")), _trim)
        from keepfold import retrieval  # here: the prime hook imports this module for its row

        retrieval.record_served(vault, tool, client, served)  # the research row of what was shown
    except Exception as e:  # noqa: BLE001  (a view of the past: never fail the tool over it)
        log.warning("x-ray row not written: %s", type(e).__name__)


def _trim(lines: list[str]) -> list[str]:
    """The last READ_CAP find, recall and read rows and the last CAP others, in order."""
    read = [bool(_READ_ROW.match(x)) for x in lines]
    drop = {True: sum(read) - READ_CAP, False: len(lines) - sum(read) - CAP}
    out = []
    for x, r in zip(lines, read, strict=True):
        if drop[r] > 0:
            drop[r] -= 1
        else:
            out.append(x)
    return out


def rows(vault: Vault, since: str = "") -> list[dict]:
    """The ring's rows, oldest first; `since` (a TS stamp) skips older rows before parsing them."""
    if not seams.allowed(vault.root, "read"):  # the rows quote what was served
        return []
    logwriter.flush(vault)  # this process's queued rows first
    path = vault.root / RING
    out = []
    for line in atomic.read_text(path).splitlines():
        if since and line.startswith(_TS_AT) and line[len(_TS_AT) : len(_TS_AT) + 20] < since:
            continue  # record() writes the stamp first, so a stale row is skipped unparsed
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if isinstance(r, dict):
            out.append(r)
    return out


def block_ids(blocks) -> set[str]:
    """The ids of a row's `served` or `trimmed` {block: [ids]}, whatever its shape."""
    return {
        i
        for v in (blocks.values() if isinstance(blocks, dict) else ())
        for i in (v if isinstance(v, list) else ())
        if isinstance(i, str)
    }


class Call(NamedTuple):
    """One ring row as `calls` hands it out: read only, the same object for the same line.
    `stamp` the line's leading ts (None when the line does not lead with one), `claims` the
    claim ids (no `^`) its `served` names."""

    stamp: str | None
    row: dict
    claims: tuple[str, ...]


_PARSED: dict[str, dict[str, Call | None]] = {}  # vault root -> {line: its parse, None if no row}
_PARSED_VAULTS = 8


def calls(vault: Vault, since: str = "") -> list[Call]:
    """`rows` for readers that only look: each line is parsed once and kept while it stays in
    the ring (a ring that gains a row per call re-parses only that row), so prime's two reads
    cost a split and a lookup per line. The parse is of the line's text alone (no time zone;
    a caller turns `stamp` into a local day itself); the cache holds this ring's lines only and
    is rebuilt on every call, so a rewritten file can never be answered from the past. Rows are
    shared: do not change them."""
    if not seams.allowed(vault.root, "read"):  # the rows quote what was served
        return []
    logwriter.flush(vault)  # this process's queued rows first
    key, old = str(vault.root), _PARSED.get(str(vault.root), {})
    new: dict[str, Call | None] = {}
    out = []
    for line in atomic.read_text(vault.root / RING).splitlines():
        if line not in new:  # a line twice in the ring is one parse, still two rows
            new[line] = old[line] if line in old else _parse(line)
        if (c := new[line]) is not None and not _older(c, since):
            out.append(c)
    if len(_PARSED) >= _PARSED_VAULTS and key not in _PARSED:
        _PARSED.clear()
    _PARSED[key] = new
    return out


def _parse(line: str) -> Call | None:
    try:
        r = json.loads(line)
    except ValueError:
        return None
    if not isinstance(r, dict):
        return None
    at = len(_TS_AT)
    stamp = line[at : at + 20] if line.startswith(_TS_AT) else None
    claims = tuple(i[1:] for i in block_ids(r.get("served")) if i.startswith("^"))
    return Call(stamp, r, claims)


def _older(c: Call, since: str) -> bool:
    """Is this row's leading stamp before `since`? (a row without one is never skipped)"""
    return bool(since) and c.stamp is not None and c.stamp < since


def _stored(vault: Vault) -> dict:
    """The settings file as stored; {} when it is missing or broken."""
    try:
        d = json.loads((vault.root / SETTINGS).read_text("utf-8"))
    except OSError, ValueError:
        d = {}
    return d if isinstance(d, dict) else {}


def settings(vault: Vault) -> dict[str, set[str]]:
    """{"pin": ids, "mute": ids}; empty sets when the file is missing or broken."""
    d = _stored(vault)
    return {k: {x for x in d.get(k) or () if isinstance(x, str)} for k in ("pin", "mute")}


def _acks(d: dict) -> dict[str, str]:
    """The stored Got it window ends by client (the ring's `client`)."""
    a = d.get("ack")
    return {k: v for k, v in a.items() if isinstance(v, str)} if isinstance(a, dict) else {}


def token(id: str) -> str:
    """An opaque handle for an id the view must not show (a private page), to undo its flag."""
    return hashlib.sha256(id.encode()).hexdigest()[:16]


def set_flag(vault: Vault, which: str, id: str, on: bool) -> dict[str, set[str]]:
    """Pin or mute `id` (on) or undo it; pinning unmutes and muting unpins. The app's own
    click path calls this; nothing over MCP does. ValueError for anything but a page or
    `^c-…` claim id."""
    if (
        which not in ("pin", "mute")
        or not isinstance(id, str)
        or not (ID_RE.fullmatch(id) or _CLAIM.fullmatch(id))
    ):
        raise ValueError("Pin or mute takes one page or claim id.")
    with vault.lock():
        s = settings(vault)
        s[which].discard(id)
        if on:
            s[which].add(id)
            s["mute" if which == "pin" else "pin"].discard(id)
        vault.write_text(
            vault.root / SETTINGS,
            json.dumps(  # the Got it ends kept
                {**_stored(vault), **{k: sorted(v) for k, v in s.items()}}, indent=1
            )
            + "\n",
        )
    return s


def resolve_token(vault: Vault, tok: str) -> str | None:
    """The pinned or muted id whose `token` is `tok`, else None."""
    s = settings(vault)
    return next((i for i in sorted(s["pin"] | s["mute"]) if token(i) == tok), None)


CLIENTS = {"claude-ai": "Claude Desktop", "claude-code": "Claude Code", "cursor": "Cursor"}
ME_TITLES = {
    "me/profile": "Profile",
    "me/core": "Core lines",
    "me/teaching-contract": "Teaching contract",
    # LETTERP, HANDOFF: prime.LETTER_ID and HANDOFF_ID, not pages
    "me/letter": "Morning letter",
    "me/handoff": "Note from another app",
}
PER_CLIENT = 20  # calls shown per AI app; the ring keeps CAP in all
PRIVATE = "a private page"
OFTEN = 5  # "served most often" rows per AI app


def _blocks(item, d, why: dict | None) -> list[dict]:
    """`d`'s {block: ids} as items (`item(id)`), each with its `why` in words when the row's
    stored `why` (page id: reason codes, keepfold.why) has one."""
    why = why if isinstance(why, dict) else {}
    return [
        {
            "block": b,
            "items": [
                {**item(i), **({"why": w} if (w := spoken(str(why.get(i) or ""))) else {})}
                for i in ids
                if isinstance(i, str)
            ],
        }
        for b, ids in (d if isinstance(d, dict) else {}).items()
        if isinstance(ids, list) and ids
    ]


def _private_me(vault: Vault, page: str) -> bool:
    try:
        return is_private(vault.read("me", page))
    except VaultError:
        return False


def _find_note(vault: Vault, id: str):
    """The note `id` names in the first kind folder that has it, else None."""
    for kind in Vault.KIND_DIRS:
        try:
            return vault.read(kind, id)
        except VaultError:
            continue
    return None


def _show_claim(vault: Vault, id: str, r: dict | None, flags: dict) -> dict:
    if r and _private_me(vault, r["page"]):
        return {"title": PRIVATE, "kind": "claim", "token": token(id), **flags}
    if not r:
        return {"id": id, "kind": "claim", **flags, "title": "a line no longer there", "where": ""}
    return {
        "id": id,
        "kind": "claim",
        **flags,
        "title": r["text"],
        "where": f"{r['page']} · {r['section']}",
    }


def _show_me(vault: Vault, id: str) -> dict:
    if _private_me(vault, id[3:]):
        return {"title": PRIVATE, "kind": "me"}
    return {"id": id, "kind": "me", "title": ME_TITLES.get(id, id)}


def _show_page(vault: Vault, id: str, hide, flags: dict) -> dict:
    note = _find_note(vault, id)
    if note is not None and (is_private(note) or id in hide):
        return {"title": PRIVATE, "kind": "page", "token": token(id), **flags}
    # shortcut: a browse site page (browse/sites/) is not looked up; its id shows
    title = str(note.fields.get("title") or id) if note else f"{id} (not found now)"
    return {"id": id, "kind": "page", **flags, "title": title}


def _show_item(vault: Vault, id: str, s: dict, lines: dict, hide) -> dict:
    """One id as the app shows it (see `_items`); not memoised here."""
    flags = {"pinned": id in s["pin"], "muted": id in s["mute"]}
    if id.startswith("^"):
        return _show_claim(vault, id, lines.get(id), flags)
    if id.startswith("me/"):
        return _show_me(vault, id)
    return _show_page(vault, id, hide, flags)


def _items(vault: Vault, index=None):
    """(item(id), blocks({block: ids}), settings) as the app shows ids: resolved to titles
    now. A private or hidden page (planner.hidden) or a line of a private me/ page shows as
    "a private page", without its id; its pin or mute keeps only a `token` to undo it.
    `index`: an Index just refreshed, whose private flags planner.hidden reads instead of
    walking the vault again (as the Index's own refresh does)."""
    from keepfold import claims, planner
    from keepfold.catalog import Catalog

    hide = (
        planner.hidden(vault, Catalog.load(vault))
        if index is None
        else planner.hidden(vault, index.catalog, index._flagged)
    )
    s = settings(vault)
    lines = {claim(r["id"]): r for r in claims.rows(vault)}
    seen: dict[str, dict] = {}

    def item(id: str) -> dict:
        if id not in seen:
            seen[id] = _show_item(vault, id, s, lines, hide)
        return seen[id]

    def blocks(d, why: dict | None = None) -> list[dict]:
        return _blocks(item, d, why)

    return item, blocks, s


def present(vault: Vault, served: dict, trimmed: dict, chars: int, why: dict | None = None) -> dict:
    """One call (the app's dry run) as `view` shows a call: titles, never text; `why`, the call's
    reason codes by page id (keepfold.why), is said in words on each item."""
    _, blocks, _ = _items(vault)
    return {"served": blocks(served, why), "trimmed": blocks(trimmed), "chars": chars}


def recent_reads(vault: Vault, now: datetime, window: int = 90, cap: int = 50) -> list[dict]:
    """The pages an AI app pulled lately, newest first: [{id, app, ts}], one per id (its newest
    row), at most `cap`, from rows within `window` seconds of `now`. Muted ids are left out;
    the caller drops any id the viewer may not see. Ids only, as the ring holds them."""
    logwriter.flush(vault)
    try:  # a ring untouched for the whole window holds no recent row: the idle home skips it
        if now.timestamp() - (vault.root / RING).stat().st_mtime > window:
            return []
    except OSError:
        return []
    mute = settings(vault)["mute"]
    cut = (now - timedelta(seconds=window)).strftime(TS)
    out: dict[str, dict] = {}
    for r in reversed(rows(vault, cut)):
        served = r.get("served")
        # TS stamps sort as text, so no per-row date parse (this runs on every live home)
        if not isinstance(r.get("ts"), str) or r["ts"] < cut or not isinstance(served, dict):
            continue
        app = CLIENTS.get(c := str(r.get("client") or "unknown"), c)
        for i in _served_ids(served, mute):
            out.setdefault(i, {"id": i, "app": app, "ts": r["ts"]})
    return sorted(out.values(), key=lambda x: x["ts"], reverse=True)[:cap]


def _served_ids(served: dict, mute) -> Iterator[str]:
    """The page ids one ring row served, without muted ids and the ^-marked ones."""
    for ids in served.values():
        for i in ids if isinstance(ids, list) else ():
            if isinstance(i, str) and i not in mute and not i.startswith("^"):
                yield i


PRIMES = ("keepfold_prime", "prime-hook")  # the tools whose `retrieval` rows count as a prime


def read_after_prime(vault: Vault) -> dict[str, dict]:
    """Per AI app (the raw name, "unknown" when none), how many of its prime retrievals got at
    least one `cited` row, as `{primes, cited, rate}`: a pure fold over the local research log
    (`.keepfold/research/`, keepfold.retrieval), ids only. {} without any."""
    from keepfold import retrieval

    evs = retrieval.research_rows(vault)
    cited = {e.get("rid") for e in evs if e.get("kind") == "cited"}
    out: dict[str, dict] = {}
    for e in evs:
        if e.get("kind") != "retrieval" or e.get("tool") not in PRIMES:
            continue
        c = out.setdefault(str(e.get("client") or "unknown"), {"primes": 0, "cited": 0})
        c["primes"] += 1
        c["cited"] += e.get("rid") in cited
    return {k: {**v, "rate": round(v["cited"] / v["primes"], 3)} for k, v in out.items()}


def view(vault: Vault) -> dict:
    """The app's X-ray: recent calls grouped by AI app, newest first (`_items` shows the ids).
    Per app also its raw `name` ("" when it sent none), the `scopes` its profile gives it
    (keepfold.profiles), that profile's `match` as `rule` (None: it gets `unknown`), the other
    apps here the same rule covers (`shared`), and the OFTEN pages and lines served to it most
    often (`often`, with a `count`; me/ pages, which no one pins or mutes, and READS rows'
    hits left out). Also the
    owner's `profiles`, their cap and `all_scopes` (access.SCOPES), for the scope bar's own
    save through /api/profiles. `wide`, the app's broad-read window (`wide`) not yet
    said Got it to, else None. Per app too `prime_read`, the share of its primes a page was read
    after (`read_after_prime`; None before any prime), and `ack`, {primes, acked}: the app's
    primes that owed a log and the ones it then logged after (keepfold.ack_rate), else None.
    """
    from keepfold import ack_rate, profiles
    from keepfold.access import SCOPES

    item, blocks, s = _items(vault)
    acks = _acks(_stored(vault))
    reads = read_after_prime(vault)
    groups: dict[str, list] = {}
    for r in reversed(rows(vault)):
        groups.setdefault(str(r.get("client") or "unknown"), []).append(r)
    data = profiles.load(vault)
    names = {c: "" if c == "unknown" else c for c in groups}  # record() had no name
    rule = {c: profiles.match(data, n) for c, n in names.items()}

    def often(rs: list[dict]) -> list[dict]:
        # what prime and context served, which Pin and Mute act on; never a search's hits
        n = Counter(
            i
            for r in rs
            if r.get("tool") not in READS and isinstance(r.get("served"), dict)
            for ids in r["served"].values()
            if isinstance(ids, list)
            for i in ids
            if isinstance(i, str) and not i.startswith("me/")
        )
        return [{**item(i), "count": k} for i, k in n.most_common(OFTEN)]

    return {
        "clients": [
            {
                "client": CLIENTS.get(c, c),
                "name": names[c],
                "total": len(rs),
                "scopes": profiles.scopes_of(data, names[c]),
                "rule": None if rule[c] is None else data["profiles"][rule[c]]["match"],
                "shared": [
                    CLIENTS.get(o, o)
                    for o in groups
                    if o != c and rule[c] is not None and rule[o] == rule[c]
                ],
                "often": often(rs),
                "wide": wide(rs, acks.get(c, "")),
                "prime_read": reads.get(c),
                "ack": ack_rate.of_app(vault, rs),
                "calls": [
                    {
                        "ts": r.get("ts"),
                        "tool": r.get("tool"),
                        "chars": r.get("chars"),
                        "served": blocks(r.get("served"), r.get("why")),
                        "trimmed": blocks(r.get("trimmed")),
                    }
                    for r in rs[:PER_CLIENT]
                ],
            }
            for c, rs in groups.items()
        ],
        "pinned": [item(i) for i in sorted(s["pin"])],
        "muted": [item(i) for i in sorted(s["mute"])],
        "profiles": data,
        "profiles_max": profiles.MAX_PROFILES,
        "all_scopes": list(SCOPES),
    }


# ---- the broad-read flag --------------------------------------------------------
def _when(r: dict) -> datetime | None:
    try:
        return datetime.strptime(str(r.get("ts")), TS).replace(tzinfo=UTC)
    except ValueError:
        return None


def wide(rs: list[dict], after: str = "", now: datetime | None = None) -> dict | None:
    """The most distinct pages one app's rows `rs` got through READS (resource reads serve
    packs, not pages) within any WIDE_MINUTES of the last WIDE_DAYS, counting only calls after
    `after` (the end of the window it said Got it to), as {n, day (local), end (that window's
    last call)} when over WIDE_PAGES, else None. A private page counts, by its id only."""
    from keepfold.events import local_day

    since = (now or datetime.now(UTC)) - timedelta(days=WIDE_DAYS)
    calls = sorted(
        (
            (
                t,
                {
                    i
                    for ids in r["served"].values()
                    if isinstance(ids, list)
                    for i in ids
                    if isinstance(i, str)
                },
            )
            for r in rs
            if r.get("tool") in READS
            and isinstance(r.get("served"), dict)
            and str(r.get("ts")) > after
            and (t := _when(r))
            and t >= since
        ),
        key=lambda c: c[0],
    )
    have: Counter = Counter()
    lo, best, end = 0, 0, None
    for t, ids in calls:
        have.update(ids)
        while calls[lo][0] < t - timedelta(minutes=WIDE_MINUTES):
            have.subtract(calls[lo][1])
            have += Counter()  # drops the pages no call left in the window got
            lo += 1
        if len(have) > best:
            best, end = len(have), t
    if best <= WIDE_PAGES:
        return None
    return {"n": best, "day": local_day(end), "end": end.strftime(TS)}


PRIMES = ("keepfold_prime", "prime-hook")
MISS_MINUTES = 10  # as recall_log.WINDOW_S: a read this soon after a prime is the chat's


def slice_misses(rs: list[dict]) -> dict[str, int]:
    """How often prime's slice left out a page the chat then read, from the ring's ids:
    {primes: prime and prime-hook rows, reads: keepfold_read rows of a page within
    MISS_MINUTES after a prime of the same app, missed: those reading a page none of that app's
    primes in the window served}.
    shortcut: an app's rows stand for one chat, so two chats of one app inside the window share
    their primes; split by chat if the ring ever records one."""
    window = timedelta(minutes=MISS_MINUTES)
    seen: dict[str, list[tuple[datetime, set[str]]]] = {}
    out = {"primes": 0, "reads": 0, "missed": 0}
    for t, r in sorted(
        ((t, r) for r in rs if isinstance(r.get("served"), dict) and (t := _when(r))),
        key=lambda x: x[0],
    ):
        ids = {
            i for v in r["served"].values() if isinstance(v, list) for i in v if isinstance(i, str)
        }
        app = str(r.get("client"))
        primes = [p for p in seen.get(app, []) if t - p[0] <= window]
        if r.get("tool") in PRIMES:
            out["primes"] += 1
            seen[app] = [*primes, (t, ids)]
        elif r.get("tool") == "keepfold_read" and ids and primes:
            out["reads"] += 1
            out["missed"] += not ids <= set().union(*(s for _, s in primes))
    return out


def ack(vault: Vault, client: str, end: str) -> None:
    """Got it on an app's broad-read warning (the app's own click only; `client` as the view's
    `name`): `end`, the shown window's, is kept as its `ack`, so only later calls raise it
    again. ValueError when that app shows no such warning."""
    key = client or "unknown"
    with vault.lock():
        d = _stored(vault)
        acks = _acks(d)
        w = wide(
            [r for r in rows(vault) if str(r.get("client") or "unknown") == key], acks.get(key, "")
        )
        if w is None or w["end"] != end:
            raise ValueError("That warning is no longer shown.")
        vault.write_text(
            vault.root / SETTINGS, json.dumps({**d, "ack": {**acks, key: end}}, indent=1) + "\n"
        )


# ---- trace a reply -----------------------------------------------------------------
TRACE_CALLS = 10  # an app's latest calls a pasted reply is matched against
TRACE_HITS = 5
TRACE_WORDS = 8  # shared words shown per item
TRACE_BODY = 1500  # characters of a page's body matched, after its title and summary
TRACE_MAX = 4000  # characters of a pasted reply
_WORD = re.compile(rf"(?:[^\W_]|[{MARKS}])+")  # the index's words


def _fold(w: str) -> str:
    """A light plural fold: policies -> policy, tools -> tool, class stays."""
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    return w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w


def _words(text: str) -> list[str]:
    """Content words in order: lowercase, 3 or more characters, not an index.STOPWORDS one."""
    from keepfold.index import STOPWORDS

    return [
        w
        for w in _WORD.findall(normalize_for_search(text.lower()))
        if len(w) >= 3 and w not in STOPWORDS
    ]


def _rarity(idx, words: list[str]) -> dict[str, float]:
    """log((N + 1) / (df + 0.5)) per folded word, N and df over the indexed pages of `idx` (a
    throwaway Index that never saves; the FTS table's document counts, private pages not in
    it): a word few pages hold weighs more, one every page holds next to nothing."""
    forms = sorted(set(words) | {_fold(w) for w in words})
    n, df = idx.vocab(forms)
    most: dict[str, int] = {}
    for w in words:
        f = _fold(w)
        most[f] = max(most.get(f, 0), df.get(w, 0), df.get(f, 0))
    return {f: math.log((n + 1) / (d + 0.5)) for f, d in most.items()}


def _note(vault: Vault, id: str):
    """The page a served id names (`me/x`: a me/ page), else None."""
    kinds, id = (("me",), id[3:]) if id.startswith("me/") else (Vault.KIND_DIRS, id)
    for kind in kinds:
        try:
            return vault.read(kind, id)
        except VaultError:
            continue
    return None


def _text(vault: Vault, id: str, lines: dict[str, str]) -> str:
    """What a served id said: a claim's line; a page's title, summary and first TRACE_BODY
    characters of its body; "" once it is gone."""
    if id.startswith("^"):
        return lines.get(id, "")
    note = _note(vault, id)
    if note is None:
        return ""
    f = note.fields
    return f"{f.get('title') or ''}\n{f.get('summary') or ''}\n{note.body[:TRACE_BODY]}"


def trace(vault: Vault, client: str, text: str) -> dict:
    """Which items Keepfold served the app `client` (the view's `name`; "": none named) in its
    last TRACE_CALLS calls (any tool, resource reads included) a pasted AI reply `text` echoes,
    ranked here with no model or network: the summed rarity (`_rarity`) of the distinct content
    words (`_words`, plural-folded) an item's text (`_text`) shares with the reply. Up to
    TRACE_HITS scoring above 0, best first (the newer call first on a tie), each as `_items`
    shows its id plus its newest serving call's `tool` and `ts` and up to TRACE_WORDS shared
    `words` in the reply's order; a private page is matched but shows only as PRIVATE, with
    its call and no words, id or token. `calls`: the rows matched against.
    `text` is never written, logged or kept."""
    from keepfold import claims

    key = client or "unknown"
    rs = [r for r in rows(vault) if str(r.get("client") or "unknown") == key][-TRACE_CALLS:]
    seen: dict[str, tuple[str, str]] = {}  # id -> (tool, ts) of the newest call serving it
    for r in rs:
        got = r.get("served")
        for ids in got.values() if isinstance(got, dict) else ():
            for i in ids if isinstance(ids, list) else ():
                if isinstance(i, str):
                    seen.pop(i, None)  # re-inserted: the newest call's last
                    seen[i] = (str(r.get("tool") or ""), str(r.get("ts") or ""))
    words = _words(text)
    if not seen or not words:
        return {"calls": len(rs), "hits": []}
    from keepfold.catalog import Catalog
    from keepfold.index import Index

    idx = Index(vault, Catalog.load(vault), save=False)
    try:
        rare = _rarity(idx, words)
    finally:
        idx.close()
    order = list(dict.fromkeys(_fold(w) for w in words))
    form: dict[str, str] = {}
    for w in words:
        form.setdefault(_fold(w), w)
    lines = {claim(r["id"]): r["text"] for r in claims.rows(vault)}
    scored = []
    for i in reversed(seen):  # newest first; the stable sort keeps that order on a tie
        have = {_fold(w) for w in _words(_text(vault, i, lines))}
        shared = [f for f in order if f in have]
        if (score := sum(rare[f] for f in shared)) > 0:
            scored.append((score, i, shared))
    scored.sort(key=lambda x: -x[0])
    item, _, _ = _items(vault, idx)
    hits = []
    for _, i, shared in scored[:TRACE_HITS]:
        x, (tool, ts) = item(i), seen[i]
        hits.append(
            {**x, "tool": tool, "ts": ts, "words": [form[f] for f in shared[:TRACE_WORDS]]}
            if "id" in x
            else {"title": PRIVATE, "kind": x["kind"], "tool": tool, "ts": ts}
        )
    return {"calls": len(rs), "hits": hits}


# ---- compare two apps -----------------------------------------------------------
def _gives(vault: Vault, scopes, id: str, lines: dict[str, dict]) -> bool:
    """May an MCP client with `scopes` be served `id`, by the rules the tools use: a claim by its
    section (access.scope_section), a me/ page whole (scope_page), a vault page by its kind
    (scope_kind) and a playbook by its own scope (scope_own), as the index's withhold applies
    them; no vault page for a core-only client (tools.keepfold.Keepfold._core_only, asked)."""
    from types import SimpleNamespace

    from keepfold import access
    from keepfold.review import PLAYBOOK_TAG
    from keepfold.tools.keepfold import Keepfold

    if id.startswith("^"):
        r = lines.get(id)
        return r is not None and access.scope_section(scopes, r["page"], r["section"])
    if id.startswith("me/"):
        return access.scope_page(scopes, id[3:])
    note = _note(vault, id)
    if note is None or Keepfold._core_only(SimpleNamespace(_scopes=lambda: scopes)):
        return False
    tags = note.fields.get("tags")
    book = note.kind == "note" and PLAYBOOK_TAG in (tags if isinstance(tags, list) else [tags])
    return access.scope_kind(scopes, note.kind) and (
        not book or access.scope_own(scopes, note.fields.get("scope"))
    )


def _not_given(
    vault: Vault, scopes, full: dict | None, run: dict, lines: dict[str, dict]
) -> list[str]:
    """The scopes (access.SCOPES order) a client with `scopes` lacks that would give it an item
    the run with every scope (`full`) serves and its own `run` does not: each scope that alone
    gives one back, or "all" when every one it lacks would (a core-only app's pages)."""
    from keepfold.access import SCOPES

    if scopes is None or full is None:
        return []
    got = {i for d in (run["served"], run["trimmed"]) for ids in d.values() for i in ids}
    lacks = [s for s in SCOPES[1:] if s not in scopes]  # SCOPES[0] is "all"
    names: set[str] = set()
    for i in {i for ids in full["served"].values() for i in ids} - got:
        if _gives(vault, scopes, i, lines):
            continue  # its profile allows it: cut for space, or held for another reason
        back = [s for s in lacks if _gives(vault, scopes | {s}, i, lines)]
        names |= {"all"} if len(back) > 1 and len(back) == len(lacks) else set(back)
    return [s for s in SCOPES if s in names]


def compare(vault: Vault, prompt: str, a: str, b: str, index=None) -> dict:
    """What a new chat's keepfold_prime would serve the apps named `a` and `b` (the view's
    `name`s) for `prompt` (tools.keepfold.dry_prime), each as `present` shows a call plus its
    `withheld` scopes (`_not_given`, against a run with every scope: the other app's when its
    profile has them all, else one more run). Nothing is written or logged, the prompt
    included. `index`: the app's shared read-only Index (kept open), else one of its own."""
    from keepfold import claims, profiles
    from keepfold.catalog import Catalog
    from keepfold.index import Index
    from keepfold.tools.keepfold import dry_prime

    data = profiles.load(vault)
    scopes = {n: profiles.scopes_for(data, "" if n == "unknown" else n) for n in (a, b)}

    # one read-only index for the runs, each setting its own withhold; a core-only app's run
    # withholds every page, so it goes last and no run after it adds them all back
    def last(n):
        return scopes[n] is not None and scopes[n] <= {"core"}

    every = [n for n in (a, b) if scopes[n] is None or "all" in scopes[n]]
    own = index is None
    index = Index(vault, Catalog.load(vault), save=False) if own else index
    try:
        full = None if every else dry_prime(vault, "", prompt, every=True, index=index)
        runs = {n: dry_prime(vault, n, prompt, index=index) for n in sorted((a, b), key=last)}
    finally:
        if own:
            index.close()
    full = runs[every[0]] if every else full
    lines = {claim(r["id"]): r for r in claims.rows(vault)}
    _, blocks, _ = _items(vault, index)  # its flags: no second vault walk
    return {
        k: {
            "served": blocks(runs[n]["served"]),
            "trimmed": blocks(runs[n]["trimmed"]),
            "chars": runs[n]["chars"],
            "withheld": _not_given(vault, scopes[n], full, runs[n], lines),
        }
        for k, n in (("a", a), ("b", b))
    }
