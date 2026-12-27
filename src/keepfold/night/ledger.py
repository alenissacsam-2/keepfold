"""The night ledger, `<vault>/.keepfold/night.sqlite`: per (pass, item) what the night passes
did; a `runs` log of each pass run (ints-only counts, the newest RUNS_MAX kept); `meta` for a
few stamps. The night passes read and write it through `Ledger`; backup copies the file and
forget deletes rows from it.

It opens like `chat_import.State`: WAL with synchronous=NORMAL (a lost commit only redoes an
item, and its keyed event makes that a no-op), `quarantine.check` at the first open in a
process, and a damaged file moved aside (`quarantine.heal`) and started again. A new ledger
(the first open, or after a heal) is rebuilt from the event log: a live `night:` keyed event of
source `night` and a live `chat_saved` mark their items done; a voided one, or a hand or undo
entry of a `filed` or `linked` event, marks them `owner` (Keepfold leaves it alone for good).

No text ever reaches the ledger: a page id is kept as is, any other item (a transcript key,
which names a folder) as a hash of it; pass, ext, why, outcome, device and count names are
type-name tokens; sig and hash have their fixed shapes; everything else is a number. Anything
else is refused (ValueError), and an exception given as `why` is kept as its type name."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from pathlib import Path

from keepfold import localstate, quarantine
from keepfold.events import EventLog, parse_ts
from keepfold.vault import ID_RE, Vault

PATH = ".keepfold/night.sqlite"
SCHEMA = 1
STATES = ("todo", "done", "skip", "failed", "quarantined", "owner")
RUNS_MAX = 5_000
IMPORT = "import"  # the pass a chat_saved event marks done (the chat's transcript key)
KIND_PASS = {"filed": "file", "linked": "extract"}  # a hand or undo entry outside a night: key
TIER_R = -1  # the safety net's rules-only tier as an `items.tier`: below tier 0
LEGACY_TO = "night_facts"  # the producer meta.legacy_rr10's counts carry over to
COLS = {
    "meta": ["k", "v"],
    "runs": ["id", "pass", "day", "started", "ended", "outcome", "counts", "device"],
    "items": [
        "pass",
        "item",
        "sig",
        "hash",
        "tier",
        "ext",
        "state",
        "why",
        "tries",
        "retry_at",
        "at",
    ],
}
_TABLES = (
    "CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT)",
    "CREATE TABLE IF NOT EXISTS runs (id INTEGER PRIMARY KEY, pass TEXT, day TEXT, started "
    "REAL, ended REAL, outcome TEXT, counts TEXT, device TEXT)",
    "CREATE TABLE IF NOT EXISTS items (pass TEXT NOT NULL, item TEXT NOT NULL, sig TEXT, "
    "hash TEXT, tier INTEGER, ext TEXT, state TEXT NOT NULL, why TEXT, tries INTEGER NOT NULL "
    "DEFAULT 0, retry_at REAL, at REAL, PRIMARY KEY (pass, item))",
    "CREATE INDEX IF NOT EXISTS items_todo ON items (pass, state, retry_at)",
)
TOKEN = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]{0,63}")  # a pass, an extractor version, a type name
SIG = re.compile(r"\d{1,20}:\d{1,20}")  # "mtime_ns:size"
HASH = re.compile(r"[0-9a-f]{8,64}")
DAY = re.compile(r"\d{4}-\d{2}-\d{2}")


def key(item: str) -> str:
    """The ledger's key of `item`: a page id as is, anything else as `k:<sha1[:16]>`."""
    if not isinstance(item, str):
        raise ValueError("an item is a page id or a transcript key")
    return item if ID_RE.fullmatch(item) else "k:" + hashlib.sha1(item.encode()).hexdigest()[:16]


def _token(name: str, v, none: bool = True):
    if v is None and none:
        return None
    if isinstance(v, BaseException):
        v = type(v).__name__
    if not isinstance(v, str) or not TOKEN.fullmatch(v):
        raise ValueError(f"{name} must be a type-name token")
    return v


def _shape(name: str, v, pat: re.Pattern):
    if v is not None and not (isinstance(v, str) and pat.fullmatch(v)):
        raise ValueError(f"{name} has the wrong shape")
    return v


def _num(name: str, v, kind=float):
    if v is None:
        return None
    if (
        isinstance(v, bool)
        or not isinstance(v, (int, float))
        or (kind is int and not isinstance(v, int))
    ):
        raise ValueError(f"{name} must be a number")
    return kind(v)


def _counts(v) -> str:
    """Ints-only JSON: token names, int values."""
    if not isinstance(v, dict):
        raise ValueError("counts must be a dict of names to ints")
    return json.dumps(
        {_token("a count name", k, False): _num("a count", n, int) for k, n in v.items()},
        sort_keys=True,
        separators=(",", ":"),
    )


class Ledger:
    """The night ledger of one vault (module docstring); `close` it when done."""

    def __init__(self, vault: Vault):
        p = localstate.at(vault.root, PATH)
        try:
            self._open(vault, p)
        except sqlite3.DatabaseError as e:  # a damaged ledger starts over; a locked one waits
            if not quarantine.torn(e) or not quarantine.heal(
                p, e, "the night ledger is rebuilt from the event log", vault
            ):
                raise
            self._open(vault, p)
        if self.meta("schema") is None:  # new, or healed: what the events know comes back
            self._rebuild(vault)

    def _open(self, vault: Vault, p: Path) -> None:
        self.db = localstate.connect(vault.root, PATH, timeout=10, check_same_thread=False)
        try:
            self.db.execute("PRAGMA journal_mode=WAL")
            self.db.execute("PRAGMA synchronous=NORMAL")
            for sql in _TABLES:
                self.db.execute(sql)
            for t in ("meta", "runs"):  # quarantine.check compares one table; these two here
                if (have := [r[1] for r in self.db.execute(f"PRAGMA table_info({t})")]) != COLS[t]:
                    raise quarantine.Damaged(f"table {t} has columns {have}")
            quarantine.check(self.db, p, "items", COLS["items"])
        except BaseException:
            self.db.close()
            raise

    def close(self) -> None:
        """Close the database."""
        self.db.close()

    # ---- meta ---------------------------------------------------------------------------------

    def meta(self, k: str):
        """The stamp `k` (a number, a token or counts), None when unset."""
        row = self.db.execute("SELECT v FROM meta WHERE k = ?", (k,)).fetchone()
        return json.loads(row[0]) if row else None

    def set_meta(self, k: str, v) -> None:
        """`v`: a number, a token, or a dict of token names to ints (legacy_rr10's counts)."""
        if isinstance(v, dict):
            text = _counts(v)
        else:
            text = json.dumps(
                _num("a meta value", v)
                if not isinstance(v, str)
                else _token("a meta value", v, False)
            )
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO meta VALUES (?, ?)", (_token("a meta key", k, False), text)
            )

    # ---- items --------------------------------------------------------------------------------

    def put(
        self,
        pass_: str,
        item: str,
        state: str,
        *,
        sig=None,
        hash=None,
        tier=None,
        ext=None,
        why=None,
        tries: int = 0,
        retry_at=None,
        at=None,
    ) -> None:
        """Set the row of (`pass_`, `item`); every field is checked against its shape."""
        if state not in STATES:
            raise ValueError(f"state must be one of {', '.join(STATES)}")
        row = (
            _token("pass", pass_, False),
            key(item),
            _shape("sig", sig, SIG),
            _shape("hash", hash, HASH),
            _num("tier", tier, int),
            _token("ext", ext),
            state,
            _token("why", why),
            _num("tries", tries, int),
            _num("retry_at", retry_at),
            _num("at", at),
        )
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO items VALUES (?,?,?,?,?,?,?,?,?,?,?)", row)

    def get(self, pass_: str, item: str) -> dict | None:
        """The row of (`pass_`, `item`), None when there is none."""
        cur = self.db.execute("SELECT * FROM items WHERE pass = ? AND item = ?", (pass_, key(item)))
        row = cur.fetchone()
        return dict(zip(COLS["items"], row, strict=True)) if row else None

    def items(self, pass_: str, state: str | None = None) -> list[dict]:
        """The rows of `pass_` (those in `state`, when given), by item."""
        rows = self.db.execute(
            "SELECT * FROM items WHERE pass = ? AND (? IS NULL OR state = ?) ORDER BY item",
            (pass_, state, state),
        )
        return [dict(zip(COLS["items"], r, strict=True)) for r in rows]

    def forget(self, items) -> int:
        """Every pass's rows of `items` (page ids, transcript keys) deleted, their bytes
        overwritten (secure_delete; forget then compacts the file). Rows deleted."""
        self.db.execute("PRAGMA secure_delete=ON")
        with self.db:
            return sum(
                self.db.execute("DELETE FROM items WHERE item = ?", (key(i),)).rowcount
                for i in dict.fromkeys(items)
            )

    # ---- runs ---------------------------------------------------------------------------------

    def run(
        self,
        pass_: str,
        day: str,
        started,
        ended,
        outcome: str,
        counts: dict,
        device: str | None = None,
    ) -> int:
        """Log one pass run; the oldest past RUNS_MAX are dropped. Its id."""
        row = (
            _token("pass", pass_, False),
            _shape("day", day, DAY),
            _num("started", started),
            _num("ended", ended),
            _token("outcome", outcome),
            _counts(counts),
            _token("device", device),
        )
        with self.db:
            rid = self.db.execute(
                "INSERT INTO runs (pass, day, started, ended, outcome, counts,"
                " device) VALUES (?,?,?,?,?,?,?)",
                row,
            ).lastrowid
            self.db.execute("DELETE FROM runs WHERE id <= ?", (rid - RUNS_MAX,))
        return rid

    def runs(self, pass_: str | None = None) -> list[dict]:
        """Newest first."""
        rows = self.db.execute(
            "SELECT * FROM runs WHERE ? IS NULL OR pass = ? ORDER BY id DESC", (pass_, pass_)
        )
        return [
            {**dict(zip(COLS["runs"], r, strict=True)), "counts": json.loads(r[6])} for r in rows
        ]

    # ---- seed ---------------------------------------------------------------------------------

    def seed(self, vault: Vault, pass_: str = "extract") -> int:
        """Once (meta `seeded`), `pass_` rows from the safety net's
        and the fact harvest's JSON stores, which are only read, never rewritten. A page either
        read (`what: done`) gets a `done` row with its sig and body hash: tier TIER_R from the
        safety net alone, tier 0 from the fact harvest (tier 2 when its model read it too), ext
        `legacy`. Rows already there are kept. Also `meta.legacy_rr10`: the fact harvest's
        counts (fact_harvest.ledger, today's rule over its `_passes`), which the night's guesses
        (LEGACY_TO) start from (`legacy`). Rows added."""
        if self.meta("seeded") is not None:
            return 0
        rows = _legacy_rows(vault, pass_)
        self.set_meta("legacy_rr10", _legacy_counts(vault))
        with self.db:
            n = self.db.executemany(
                "INSERT OR IGNORE INTO items (pass, item, sig, hash, tier, "
                "ext, state) VALUES (?,?,?,?,?,?,?)",
                rows.values(),
            ).rowcount
            self.db.execute("INSERT OR REPLACE INTO meta VALUES ('seeded', '1')")
        return n

    # ---- rebuild ------------------------------------------------------------------------------

    def _rebuild(self, vault: Vault) -> None:
        """Items from the event log (module docstring); `owner` wins over `done`."""
        evs = list(EventLog(vault).iter_events())
        voided = {e.get("ref") for e in evs if e.get("kind") == "void"}
        rows: dict[tuple[str, str], list] = {}
        for e in evs:
            for pass_, item, owner, h in _marks(e, e.get("id") in voided):
                _put_mark(rows, pass_, item, owner, e, h=h)
        with self.db:
            self.db.executemany(
                "INSERT OR REPLACE INTO items (pass, item, hash, state, at) VALUES (?,?,?,?,?)",
                [(ps, it, h, st, at) for (ps, it), (h, st, at) in rows.items()],
            )
            self.db.execute("INSERT OR REPLACE INTO meta VALUES ('schema', ?)", (str(SCHEMA),))


def legacy(src) -> dict:
    """`meta.legacy_rr10` as review.ledger's `legacy`: {LEGACY_TO: {accept, reject}}, or {}.
    `src`: a Ledger, or a Vault whose ledger is only read (never created)."""
    if isinstance(src, Ledger):
        v = src.meta("legacy_rr10")
    elif not localstate.at(src.root, PATH).is_file():
        return {}
    else:
        led = Ledger(src)
        try:
            v = led.meta("legacy_rr10")
        finally:
            led.close()
    return {LEGACY_TO: v} if isinstance(v, dict) else {}


def _legacy_row(pass_: str, page: str, r: dict, tier) -> tuple:
    """The `done` row (pass, item, sig, hash, tier, ext, state) seeded from legacy record `r`."""
    sig, h = r.get("sig"), r.get("hash")
    sig = f"{sig[0]}:{sig[1]}" if isinstance(sig, list) and len(sig) == 2 else None
    return (
        _token("pass", pass_, False),
        page,
        sig if sig and SIG.fullmatch(sig) else None,
        h if isinstance(h, str) and HASH.fullmatch(h) else None,
        tier(r),
        "legacy",
        "done",
    )


def _legacy_rows(vault: Vault, pass_: str) -> dict[str, tuple]:
    """The seed rows by page: the fact harvest's store second, so its tier wins over the net's."""
    from keepfold import fact_harvest, safety_net  # heavy imports: once a ledger

    rows: dict[str, tuple] = {}
    for state, tier in (
        (safety_net.STATE, lambda r: TIER_R),
        (fact_harvest.STATE, lambda r: 2 if r.get("l2") else 0),
    ):
        for page, r in safety_net._load(vault, state).items():
            if ID_RE.fullmatch(page) and isinstance(r, dict) and r.get("what") == "done":
                rows[page] = _legacy_row(pass_, page, r, tier)
    return rows


def _legacy_counts(vault: Vault) -> dict[str, int]:
    """The fact harvest's accept and reject counts, for `meta.legacy_rr10`."""
    from keepfold import fact_harvest

    old = fact_harvest.ledger(vault)
    return {k: int(old[k]) for k in ("accept", "reject")}


def _put_mark(rows: dict, pass_: str, item: str, owner: bool, e: dict, *, h) -> None:
    """Record one row for `_rebuild`: `owner` is sticky, the day is the event's own."""
    try:
        at = parse_ts(e["ts"]).timestamp()
    except KeyError, TypeError, ValueError:
        at = None
    k = (pass_, key(item))
    old = rows.get(k)
    state = "owner" if owner or (old and old[1] == "owner") else "done"
    rows[k] = [h if isinstance(h, str) and HASH.fullmatch(h) else None, state, at]


def _marks(e: dict, gone: bool):
    """(pass, item, owner, hash) of each ledger row event `e` implies; `gone`: it is voided."""
    p = e.get("payload")
    if e.get("kind") != "log" or not isinstance(p, dict):
        return
    if p.get("kind") == "chat_saved":
        src, cid = p.get("source"), p.get("chat_id")
        if isinstance(src, str) and isinstance(cid, str):
            yield IMPORT, f"{src}:{cid}", gone, p.get("hash")
        return
    ek = e.get("key")
    night = isinstance(ek, str) and ek.startswith("night:")
    pass_ = ek.split(":")[1] if night else KIND_PASS.get(p.get("kind"))
    if isinstance(pass_, str) and TOKEN.fullmatch(pass_):
        yield from _item_marks(e, p.get("items"), pass_, night, gone=gone)


def _item_marks(e: dict, items, pass_: str, night: bool, *, gone: bool):
    """The marks of the `filed` or `linked` items of event `e`: `owner` for a voided event or a
    hand or undo entry, `done` for Keepfold's own night event."""
    for it in items or ():
        if not isinstance(it, dict) or not isinstance(it.get("page"), str):
            continue
        hand = it.get("how") in ("hand", "undo") or it.get("op") == "undo"
        if gone or hand:
            yield pass_, it["page"], True, None
        elif night and e.get("source") == "night":  # only Keepfold's night marks done
            yield pass_, it["page"], False, None
