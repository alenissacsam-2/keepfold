"""The memory-import writer: the records a `mem_<tool>` adapter reads, landed in a vault.

`keepfold import --source <tool> <file>` is a dry run (it writes nothing); `--yes` is the real
run. `keepfold import undo <batch>` takes one run back. The adapters are pure (memrec); this is
the one module that writes.

What a record becomes (every item passes `sources.scrub` for secrets and the tombstone, and is
AI origin, never confirmed):
- `claim`: one guessed line about you on a me/ page (`fact_harvest._save`, agent tier); `held`,
  `inference` and a private `tier_hint` wait in Review (`core._propose`); `past` lands live and
  then moves to `## Past` through `claims.move_to_past` with its `valid_to` day; `deleted` is
  never imported. `time_source` world or created stamps `(since DAY)`.
- `page`: one new `resource` page (the `sources` header, so its sha dedupes like any import).
- `playbook`: one new `note` page tagged playbook, which waits in Review until you confirm it.
- `chat`: your own turns, through `chat_import.one_chat` (its ledger, its tombstone, its rules).
- `person` and `link` are counted and skipped: a personal vault has no place for them yet.

The batch: a ULID the writer mints. Every event it logs holds it (`change.batch`; a chat's
`chat_saved` is `chat_import`'s own event, so its id is in the ledger row instead), and the ledger
rows hold the event ids, which are the undo set (`undo.undo_receipt(..., claims_as="drop")`: the
batch's lines go outright and no `## Not me` line is written).

The ledger, `.keepfold/imports/<tool>.jsonl`, written through `vault.write_text`, is the cursor:
one row per (source id, sha of the masked text) with `landed`, `skipped`, `failed` or `undone`.
A row says `landed` only after the vault write returned; a crash between the write and the row is
repaired by the next run, which finds the item's events (`change.chat` is a key of the item) and
writes the row then, so nothing lands twice. Only `landed` and `undone` rows keep an item out of
the next run. A source id with a new sha lands again as a new line or page and the old one stays
(counted `updated`). The ledger holds source ids and hashes, never text.

Nothing here starts a thread, a process or a hook: the command is the only writer."""

from __future__ import annotations

import importlib
import json
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ulid import ULID

from keepfold import chat_import, claims, fact_harvest, memrec, sources, tombstone, undo
from keepfold.catalog import page_slug
from keepfold.events import EventLog, live, local_day
from keepfold.prime import PLAYBOOK_TAG
from keepfold.unconfirmed import UNCONFIRMED
from keepfold.vault import Vault, VaultError

LEDGER_DIR = ".keepfold/imports"
LOCK = ".keepfold/import.lock"
BUSY = "An import is already running."
CHUNK = 200  # claim lines per `_save` call: one session and one git commit each
FACT_CHARS = 500  # a guessed line is one short line; a longer one is cut at a word
PAGE_CHARS = 200_000
MINE = ("user", "human", "me", "owner")  # a turn's role that is the owner's
MAX_LISTED = 20  # failures and reader skips printed with their number
SUMMARY_CHARS = 160
_SRC = sources.Source("memory", "Memory import", "file", lambda: ())
_ESCAPE = re.compile(
    r"^(?=Timeline: |Topics: |Source: )", re.MULTILINE
)  # no fake page or header lines
ALREADY = "already landed"
UNDONE = "you undid this import"
NOT_SAVED = "not saved (the line is already there, or was refused)"
CHAT_WHY = {  # why `chat_import.one_chat` left a chat out
    "forgotten": sources.FORGOTTEN,
    "undone": UNDONE,
    "empty": "no turns of yours",
    "off_chat": "you turned it off (//off)",
    "skipped_category": "its topic is set to skip",
}
WHY = {
    "secret_detected": "has a secret in it",
    "vault_locked": "the vault was busy",
    "busy": "a chat import was running",
}


# ---- the ledger -------------------------------------------------------------------------------


class Ledger:
    """`.keepfold/imports/<tool>.jsonl`: rows keyed by (source id, sha), in the order they came."""

    def __init__(self, vault: Vault, tool: str):
        self.vault, self.path = vault, vault.root / LEDGER_DIR / f"{tool}.jsonl"
        self.rows: dict[tuple[str, str], dict[str, Any]] = {}
        self.dirty = False
        try:
            text = self.path.read_text("utf-8")
        except OSError, UnicodeDecodeError:
            text = ""
        for line in text.splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue  # a torn line: that item is looked at again
            if (
                isinstance(row, dict)
                and isinstance(row.get("source_id"), str)
                and isinstance(row.get("sha"), str)
            ):
                self.rows[(row["source_id"], row["sha"])] = row

    def get(self, sid: str, sha: str) -> dict[str, Any] | None:
        return self.rows.get((sid, sha))

    def changed_from(self, sid: str, sha: str) -> bool:
        """Did this source id land earlier with other text?"""
        return any(
            k[0] == sid and k[1] != sha and r.get("status") == "landed"
            for k, r in self.rows.items()
        )

    def put(self, row: dict[str, Any]) -> None:
        """Store `row`; a skipped or failed row that says what the stored one says is left as it
        is (its batch too), so a second run changes nothing."""
        key = (row["source_id"], row["sha"])
        old = self.rows.get(key)
        if (
            old is not None
            and old.get("status") == row["status"]
            and row["status"] in ("skipped", "failed")
            and old.get("reason") == row.get("reason")
        ):
            return
        if old != row:
            self.rows[key] = row
            self.dirty = True

    def flush(self) -> None:
        if self.dirty:
            self.vault.write_text(
                self.path,
                "".join(
                    json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n"
                    for r in self.rows.values()
                ),
            )
            self.dirty = False


def _ledgers(vault: Vault) -> list[tuple[str, Ledger]]:
    root = vault.root / LEDGER_DIR
    return (
        [(p.stem, Ledger(vault, p.stem)) for p in sorted(root.glob("*.jsonl"))]
        if root.is_dir()
        else []
    )


# ---- one run ----------------------------------------------------------------------------------


@dataclass
class Result:
    """What one import run read, landed, skipped and failed."""

    tool: str
    batch: str
    dry: bool
    read: int = 0
    landed: int = 0  # new lines and pages (a chat saved or updated counts here too)
    updated: int = 0  # of those, the ones whose source id came in earlier with other text
    held: int = 0  # of those, the lines waiting in Review
    past: int = 0  # of those, the lines in `## Past`
    already: int = 0  # in the ledger as landed, or found in the vault by their events
    duplicate: int = 0  # the vault already has it (a line, a page's sha, a chat's page)
    skipped: Counter = field(default_factory=Counter)
    failed: list[tuple[int, str]] = field(default_factory=list)  # (position in the file, why)
    reader: memrec.Report = field(default_factory=memrec.Report)

    @property
    def exit_code(self) -> int:
        """1 when something was read, nothing landed and not everything was already there: an
        item skipped or failed, or (when no item was already there to show the file is read
        right) a line the reader skipped. A re-run of a good file whose fences and notes the
        reader skips again is "nothing new", exit 0. Also 1 when the reader stopped at its size
        limits (truncated) and nothing landed, even if nothing was read at all."""
        if self.reader.truncated and self.landed == 0:
            return 1
        left = sum(self.skipped.values()) + len(self.failed)
        proof = self.already + self.duplicate
        return int(
            self.read > 0
            and self.landed == 0
            and (left > 0 or (self.reader.skipped > 0 and not proof))
        )


def mint_batch(now: datetime | None = None) -> str:
    """A new batch id (a ULID) for one run."""
    return str(ULID.from_datetime(now or datetime.now(UTC)))


def _one_line(text: str) -> str:
    line = " ".join(text.split())
    if len(line) <= FACT_CHARS:
        return line
    return line[:FACT_CHARS].rsplit(" ", 1)[0].rstrip(".,;:") + "…"


def _forgotten(tomb: tombstone.Tombstone, title: str, text: str, origin: str) -> str | None:
    """`text` as the tombstone leaves it, or None when the whole item is forgotten (sources'
    rule for every importer)."""
    it = sources.Item(title, "", text, origin)
    return None if sources._forgotten(it, _SRC, tomb) else it.text


def _day(*times: str | None) -> str | None:
    return next((t[:10] for t in times if t), None)


@dataclass
class _PageSpec:
    """Where one page or playbook goes in the vault."""

    ik: str  # the item key its events carry
    kind: str  # "note" for a playbook, else "resource"
    pid: str
    path: Path
    title: str
    origin: str
    text: str


@dataclass
class _Claim:
    ik: str
    sid: str
    sha: str
    pos: int
    page: str
    fact: str
    held: bool
    since: str | None
    past: bool
    until: str | None
    updated: bool


def _claim_since(rec: memrec.Record) -> str | None:
    """The day a line is stamped `(since DAY)`: a world or created time, never a filed one."""
    if rec.time_source == "world":
        return _day(rec.valid_from, rec.source_time)
    if rec.time_source == "created":
        return _day(rec.source_time, rec.valid_from)
    return None


class Writer:
    """One run of the writer: takes each record, lands or skips it, and keeps the ledger."""

    def __init__(self, vault: Vault, tool: str, batch: str, dry: bool, settings, now: datetime):
        self.vault, self.tool, self.batch, self.dry, self.now = vault, tool, batch, dry, now
        self.settings = settings
        self.today = local_day(now)
        self.res = Result(tool, batch, dry)
        self.ledger = Ledger(vault, tool)
        self.evlog = EventLog(vault)
        self.tomb = tombstone.load(vault)
        self.label = chat_import.LABELS.get(tool, tool)
        self.pending: list[_Claim] = []
        self.recs: dict[str, memrec.Record] = {}
        self.seen: set[str] = set()  # texts and ids taken in this run
        events = list(live(self.evlog.iter_events()))
        self.marks = self._marks(events)
        rows = claims.rows(vault)
        self.have = {claims.norm(claims.bare(r["text"])): r["status"] for r in rows}
        for text in self._waiting():  # a line waiting in Review is already there too
            self.have.setdefault(claims.norm(claims.bare(text)), "held")
        self.status = {(r["page"], r["id"]): r["status"] for r in rows}
        self.hashes = sources._known_hashes(vault)
        self.chat_ledger: dict | None = None
        self.ctx: chat_import.Ctx | None = None

    # -- helpers --

    def _waiting(self) -> list[str]:
        """The texts of the lines under `## About me (unconfirmed)` in inbox.md (`_propose` writes
        `- <section>: <text> (proposed DAY, me/page)`)."""
        p, on, out = self.vault.root / "inbox.md", False, []
        for ln in p.read_text("utf-8", errors="replace").splitlines() if p.is_file() else []:
            if ln.startswith("#"):
                on = ln.strip() == UNCONFIRMED
            elif on and ln.startswith("- ") and ": " in ln:
                out.append(ln[2:].split(": ", 1)[1])
        return out

    def _marks(self, events: list[dict]) -> dict[str, dict[str, Any]]:
        """The events earlier runs wrote for each item: {item key: ids, claim id, batch}."""
        out: dict[str, dict[str, Any]] = {}
        prefix = f"import:{self.tool}:"
        for e in events:
            c = (e.get("payload") or {}).get("change") if e.get("kind") == "change" else None
            if (
                isinstance(c, dict)
                and isinstance(c.get("chat"), str)
                and c["chat"].startswith(prefix)
                and isinstance(c.get("batch"), str)
            ):
                m = out.setdefault(c["chat"], {"ids": [], "claim": None, "batch": c["batch"]})
                m["ids"].append(e["id"])
                cl = c.get("claim")
                m["claim"] = (cl[0] if isinstance(cl, list) and cl else cl) or m["claim"]
        return out

    def ik(self, sid: str, sha: str) -> str:
        return f"import:{self.tool}:{sources._sha(sid)}:{sha}"

    def row(
        self,
        rec: memrec.Record,
        sid: str,
        sha: str,
        status: str,
        *,
        reason: str | None = None,
        ids: list[str] | None = None,
        batch: str | None = None,
    ) -> None:
        if self.dry:
            return
        r: dict[str, Any] = {"source_id": sid, "sha": sha, "status": status, "kind": rec.kind}
        if reason:
            r["reason"] = reason
        if ids:
            r["batch"], r["events"] = batch or self.batch, ids
        elif status in ("landed", "undone"):
            r["batch"] = batch or self.batch
        self.ledger.put(r)

    def skip(self, rec, sid, sha, reason: str, *, store: bool = True) -> None:
        self.res.skipped[reason] += 1
        if store:
            self.row(rec, sid, sha, "skipped", reason=reason)

    def fail(
        self, rec, sid, sha, pos: int, err: BaseException, *, ids: list[str] | None = None
    ) -> None:
        code = getattr(err, "code", None)
        why = WHY.get(code) or ("could not be written" if code else type(err).__name__)
        self.res.failed.append((pos, why))
        self.row(rec, sid, sha, "failed", reason=why, ids=ids)

    # -- the run --

    def take(self, rec: memrec.Record, pos: int) -> None:
        res = self.res
        res.read += 1
        sid = sources.scrub(rec.source_id)[: memrec.MAX_FIELD]
        sha, body = self.digest(rec)
        sid = sid or f"text-{sha}"
        if rec.status == "deleted":
            return self.skip(rec, sid, sha, f"deleted in {self.label}")
        if rec.kind in ("person", "link"):
            return self.skip(
                rec, sid, sha, f"a {rec.kind} record (not imported into a personal vault)"
            )
        row = self.ledger.get(sid, sha)
        if row and row.get("status") == "landed":
            res.already += 1
            return None
        if row and row.get("status") == "undone":
            return self.skip(rec, sid, sha, UNDONE, store=False)
        changed = self.ledger.changed_from(sid, sha)
        try:
            if rec.kind == "claim":
                self.claim(rec, pos, sid, sha, body, changed=changed)
            elif rec.kind == "chat":
                self.chat(rec, pos, sid, sha, changed)
            else:
                self.page(rec, pos, sid, sha, body, changed)
        except (VaultError, OSError, ValueError) as e:
            self.fail(rec, sid, sha, pos, e)

    def digest(self, rec: memrec.Record) -> tuple[str, str]:
        """(sha, the masked text) of the item: a chat's text is its turns of yours."""
        if rec.kind == "chat":
            text = "\n".join(f"{t.role}: {t.text}" for t in rec.turns if t.role in MINE)
        else:
            text = rec.text
        text = sources.scrub(text)
        return sources._sha(text), text

    def done(self, rec, sid, sha, ids, batch=None) -> None:
        self.row(rec, sid, sha, "landed", ids=ids, batch=batch)

    # -- claims --

    def claim(self, rec, pos, sid, sha, text, *, changed) -> None:
        ik = self.ik(sid, sha)
        fact = _one_line(text)
        if not fact:
            return self.skip(rec, sid, sha, "no text")
        left = _forgotten(self.tomb, "", fact, f"{self.tool}://{sid}")
        if left is None or left != fact:
            return self.skip(rec, sid, sha, sources.FORGOTTEN)
        past = rec.status == "past"
        c = _Claim(
            ik,
            sid,
            sha,
            pos,
            {"preference": "preferences", "goal": "goals"}.get(rec.kind_hint, "profile"),
            fact,
            rec.status == "held" or rec.inference or rec.tier_hint == "private",
            _claim_since(rec),
            past,
            _day(rec.valid_to) if past else None,
            changed,
        )
        if (mark := self.marks.get(ik)) is not None:  # landed before its row was written
            self.res.already += 1
            if not self.dry:
                self.finish_past(rec, c, mark.get("claim"))
                self.done(rec, sid, sha, mark["ids"], mark["batch"])
            return None
        if self._known(rec, sid, sha, fact):
            return None
        if self.dry:
            self.count(c)
            return None
        self.pending.append(c)
        self.recs[ik] = rec
        if len(self.pending) >= CHUNK:
            self.flush()
        return None

    def _known(self, rec, sid, sha, fact: str) -> bool:
        """True when the line is already in the vault (a duplicate) or was rejected as `## Not
        me` (skipped); otherwise the line is remembered for the rest of this run."""
        key = claims.norm(claims.bare(fact))
        if key in self.seen or (have := self.have.get(key)) is not None and have != "not_me":
            self.res.duplicate += 1
            return True
        if key in self.have:  # a `## Not me` line: you said this is not you
            self.skip(rec, sid, sha, "you rejected it (Not me)")
            return True
        self.seen.add(key)
        return False

    def count(self, c: _Claim) -> None:
        self.res.landed += 1
        self.res.held += c.held
        self.res.past += c.past and not c.held
        self.res.updated += c.updated

    def flush(self) -> None:
        """Save the waiting lines in one session, then read what landed off their events."""
        todo, self.pending = self.pending, []
        if not todo:
            return None
        by_ik = {c.ik: c for c in todo}
        try:
            _, sid = fact_harvest._save(
                self.vault,
                [(c.ik, c.page, c.fact, c.held) for c in todo],
                producer=f"import:{self.tool}",
                stamp={"batch": self.batch},
                since={c.ik: c.since for c in todo if c.since and not c.held},
            )
        except (VaultError, OSError) as e:
            for c in todo:
                self.fail(self.recs[c.ik], c.sid, c.sha, c.pos, e)
            return self.ledger.flush()
        got = self._events(sid, by_ik)
        for c in todo:
            rec = self.recs.pop(c.ik)
            ids, claim = got.get(c.ik, ([], None))
            if not ids:
                self.skip(rec, c.sid, c.sha, NOT_SAVED)
                continue
            try:
                self.finish_past(rec, c, claim)
            except (VaultError, OSError) as e:  # still its own line: undo takes it
                self.fail(rec, c.sid, c.sha, c.pos, e, ids=ids)
                continue
            self.count(c)
            self.done(rec, c.sid, c.sha, ids)
        self.ledger.flush()
        return None

    def _events(self, session: str | None, by_ik: dict) -> dict[str, tuple[list[str], str | None]]:
        out: dict[str, tuple[list[str], str | None]] = {}
        for e in self.evlog.iter_events():
            c = (e.get("payload") or {}).get("change") if e.get("kind") == "change" else None
            if e.get("session") == session and isinstance(c, dict) and c.get("chat") in by_ik:
                ids, claim = out.get(c["chat"], ([], None))
                cl = c.get("claim")
                out[c["chat"]] = (
                    [*ids, e["id"]],
                    (cl[0] if isinstance(cl, list) and cl else cl) or claim,
                )
        return out

    def finish_past(self, rec, c: _Claim, claim: str | None) -> None:
        """A past record's line, written live a moment ago (or by a run that stopped before this),
        moves to `## Past`. The page change is `claims.move_to_past`; nothing formats the line
        here."""
        if not c.past or c.held or not claim or self.status.get((c.page, claim)) == "past":
            return
        until = c.until

        def move(text: str) -> str:
            if not any(
                r["id"] == claim and r["status"] == "live" for r in claims.parse(c.page, text)
            ):
                return text
            return claims.move_to_past(text, c.page, claim, self.today, until=until)[0]

        self.vault.update_text(self.vault.root / "me" / f"{c.page}.md", move)
        self.status[(c.page, claim)] = "past"

    # -- pages and playbooks --

    def page_spec(self, rec, sid: str, sha: str, text: str) -> _PageSpec | str:
        """Where a page or playbook goes, or the reason it is skipped."""
        play = rec.kind == "playbook"
        title = (
            " ".join(sources.scrub(rec.title).split())[:120] or _one_line(text)[:60] or "Untitled"
        )
        origin = f"{self.tool}://{sid}"
        left = _forgotten(self.tomb, title, text, origin)
        if left is None or left != text or not text.strip():
            return sources.FORGOTTEN if text.strip() else "no text"
        kind = "note" if play else "resource"
        pid = (page_slug(f"{self.tool}-{title}")[:70].rstrip("-.") or self.tool) + f"-{sha[:6]}"
        return _PageSpec(
            self.ik(sid, sha), kind, pid, self.vault.path_for(kind, pid), title, origin, text
        )

    def page(self, rec, pos, sid, sha, text, changed) -> None:
        spec = self.page_spec(rec, sid, sha, text)
        if isinstance(spec, str):
            return self.skip(rec, sid, sha, spec)
        mark = self.marks.get(spec.ik)
        if mark is not None and spec.path.is_file():  # landed before its row was written
            self.res.already += 1
            if not self.dry:
                self.done(rec, sid, sha, mark["ids"], mark["batch"])
            return None
        if spec.path.is_file() or (rec.kind != "playbook" and sha in self.hashes):
            return self.existing_page(rec, sid, sha, spec, mark)
        if self.dry:
            self.res.landed += 1
            self.res.updated += changed
            return None
        self.create_page(rec, sha, spec)
        ev = self.log_add(spec.kind, spec.pid, spec.ik)
        self.res.landed += 1
        self.res.updated += changed
        self.done(rec, sid, sha, [ev["id"]])
        self.ledger.flush()
        return None

    def existing_page(self, rec, sid, sha, spec: _PageSpec, mark) -> None:
        """The page is already in the vault: ours from an earlier run whose event was lost (its
        event is logged now), or a duplicate."""
        if spec.path.is_file() and mark is None and not self.dry and self.mine(spec.pid):
            ids = [
                self.log_add(spec.kind, spec.pid, spec.ik)["id"]
            ]  # the page landed, its event did not
            self.res.already += 1
            return self.done(rec, sid, sha, ids)
        self.res.duplicate += 1
        return None

    def create_page(self, rec, sha: str, spec: _PageSpec) -> None:
        text = _ESCAPE.sub(lambda m: chr(92), spec.text[:PAGE_CHARS])
        tags = [t for t in (sources.scrub(x) for x in rec.tags) if t][:20]
        summary = _one_line(text)[:SUMMARY_CHARS]
        if rec.kind == "playbook":
            body = f"# {spec.title}\n\n## Steps\n{_demote(text)}\n\n## Pitfalls\n\n## Done when\n"
            fields = {
                "title": spec.title,
                "kind": "note",
                "tags": [PLAYBOOK_TAG, *tags][:21],
                "summary": summary,
            }
            self.vault.create_note("note", spec.pid, fields, body)
            return
        date = _day(rec.valid_from, rec.source_time) or self.today
        fields = {
            "title": spec.title,
            "kind": "resource",
            "resource_type": "other",
            "status": "reference",
            "covers": [],
            "related": [],
            "date": date,
            "summary": summary,
        }
        if tags:
            fields["tags"] = tags
        if rec.tier_hint == "private" or rec.status == "held":
            fields["private"] = True
        head = (
            f"Source: {self.label} · Date: {date} · From: {sources.scrub(spec.origin)} · sha: {sha}"
        )
        body = f"# {spec.title}\n\n{head}\n\n{text}\n"
        self.vault.create_note("resource", spec.pid, fields, body, cap=False)
        self.hashes[sha] = spec.path

    def mine(self, pid: str) -> bool:
        """Is the page one this tool's earlier run made? Its id carries the tool and a sha."""
        return pid.startswith(page_slug(self.tool))

    def log_add(self, kind: str, pid: str, ik: str) -> dict:
        """The `note added` change as `hermes_import._add_playbooks` logs it; the `key` makes
        a retry after a crash the same event. AI origin (`origin.AI_TOOLS`), never a `tier`.
        `hash` is the page's bytes as written, so undo keeps a page edited since by hand."""
        return self.evlog.append(
            session="import",
            kind="change",
            source="imported",
            key=ik,
            fields={
                "payload": {
                    "note": "added",
                    "change": {
                        "tool": "add",
                        "id": pid,
                        "kind": kind,
                        "op": "create",
                        "target": None,
                        "producer": f"import:{self.tool}",
                        "batch": self.batch,
                        "chat": ik,
                        "hash": undo.file_hash(self.vault.path_for(kind, pid)),
                    },
                }
            },
        )

    # -- chats --

    def chat(self, rec, pos, sid, sha, changed) -> None:
        if self.tool not in chat_import.LABELS:
            return self.skip(rec, sid, sha, "no chat label for this tool")
        turns = self._turns_of_yours(rec)
        if not turns:
            return self.skip(rec, sid, sha, "no turns of yours")
        # one chat id per source id (not per text): a chat that grew updates its page, and a
        # forget of the chat reaches every version of it
        path = Path(self.tool) / f"{re.sub(r'[^\w-]', '_', sid)[:60]}-{sources._sha(sid)[:6]}"
        if self.chat_ledger is None:
            self.ctx = chat_import.Ctx(self.vault, self.settings)
            self.chat_ledger = chat_import._ledger(self.evlog.iter_events())
        # the app's own chat import writes the same ledger: one pass at a time, and the event id
        # is read under the same lock so a chat the app saves meanwhile is never taken for ours
        with self.vault.job_lock(chat_import.LOCK, 0, chat_import.BUSY):
            what = chat_import.one_chat(
                self.vault, self.evlog, self.ctx, self.chat_ledger, self.tool, path, turns, self.dry
            )
            ev = (
                self._chat_event(path)
                if not self.dry and what in ("saved", "updated", "unchanged")
                else []
            )
        self._count_chat(rec, sid, sha, what, ev, changed=changed)
        return None

    def _turns_of_yours(self, rec: memrec.Record) -> list[tuple[str, str]]:
        """(time, text) of each turn of yours. An untimed turn takes the time of the turn before
        it (the first, a chat start or the chat's first known time); the import day only when the
        chat has no time at all."""
        last = (
            rec.source_time
            or next((t.time for t in rec.turns if t.time), None)
            or f"{self.today}T00:00:00Z"
        )
        turns = []
        for t in rec.turns:
            last = t.time or last
            if t.role in MINE and t.text.strip():
                turns.append((last, t.text))
        return turns

    def _count_chat(self, rec, sid, sha, what: str, ev: list[str], *, changed) -> None:
        """Count and record what `chat_import.one_chat` did with the chat."""
        if what in ("saved", "updated"):
            self.res.landed += 1
            self.res.updated += changed or what == "updated"
            if not self.dry:
                self.done(rec, sid, sha, ev)
                self.ledger.flush()
        elif what == "unchanged":
            self.res.already += 1
            if not self.dry:
                self.done(rec, sid, sha, ev)
        elif what in ("earlier_import", "saved_by_hand", "edited_by_you", "deleted_by_you"):
            self.res.duplicate += 1
        else:
            why = CHAT_WHY.get(what, what.replace("_", " "))
            self.skip(rec, sid, sha, why, store=what != "undone")

    def _chat_event(self, path: Path) -> list[str]:
        """The id of the latest live `chat_saved` event of this chat."""
        from keepfold import chats

        cid, evs = chats._cid(path), list(self.evlog.iter_events())
        voided = {e.get("ref") for e in evs if e.get("kind") == "void"}
        for e in reversed(evs):
            p = e.get("payload")
            if (
                e.get("kind") == "log"
                and isinstance(p, dict)
                and p.get("kind") == "chat_saved"
                and (p.get("source"), p.get("chat_id")) == (self.tool, cid)
                and e.get("id") not in voided
            ):
                return [e["id"]]
        return []


def _demote(text: str) -> str:
    """A playbook's headings become `###`, so its own `## Steps` structure stays whole."""
    return re.sub(r"^#{1,6} ", "### ", text, flags=re.MULTILINE)


def run(
    vault: Vault,
    tool: str,
    path: Path | str | None = None,
    *,
    yes: bool = False,
    settings=None,
    now: datetime | None = None,
    records=None,
    report: memrec.Report | None = None,
) -> Result:
    """Import what adapter `tool` reads from `path` (or the `records` given, with their
    `report`). Without `yes` nothing is written. Never raises on a bad item: it is counted and
    listed in `Result.failed` with its position in the file."""
    if tool not in memrec.ADAPTERS:
        raise VaultError(
            "invalid_argument",
            f"{tool} is not a memory tool Keepfold reads: {', '.join(memrec.ADAPTERS)}.",
        )
    now = now or datetime.now(UTC)
    rep = report if report is not None else memrec.Report()
    if records is None:
        adapter = importlib.import_module(f"keepfold.mem_{tool}")
        records = adapter.read(Path(path), rep) if path is not None else iter(())
    dry = not yes
    if dry:
        return _go(Writer(vault, tool, mint_batch(now), True, settings, now), records, rep)
    with vault.job_lock(LOCK, 0, BUSY):
        return _go(Writer(vault, tool, mint_batch(now), False, settings, now), records, rep)


def _go(w: Writer, records, rep: memrec.Report) -> Result:
    try:
        for rec in records:
            w.take(rec, rep.lines)
        w.flush()
    finally:
        w.ledger.flush()
    w.res.reader = rep
    w.res.read += rep.skipped
    return w.res


# ---- undo -------------------------------------------------------------------------------------


def undo_batch(vault: Vault, batch: str, *, now: datetime | None = None) -> dict[str, Any]:
    """Take one import run back: its lines go outright (no `## Not me`), its pages go while
    nobody has changed them, its chats are voided and never imported again, and its ledger rows
    turn `undone`, so the same items stay out of the next run. A second undo finds nothing."""
    with vault.job_lock(LOCK, 0, BUSY):
        found = [
            (tool, led, [r for r in led.rows.values() if r.get("batch") == batch])
            for tool, led in _ledgers(vault)
        ]
        found = [f for f in found if f[2]]
        if not found:
            raise VaultError(
                "unknown_id", f"No import batch {batch}; each import run prints its batch id."
            )
        ids = [i for _, _, rows in found for r in rows for i in r.get("events") or ()]
        got = undo.undo_receipt(vault, ids, now=now, claims_as="drop")
        items = 0
        for _, led, rows in found:
            for r in rows:
                if r.get("status") != "undone":
                    items += 1
                    led.put({**r, "status": "undone"})
            led.flush()
    return {"batch": batch, "items": items, **got}


# ---- what the command prints --------------------------------------------------------------------


def report_lines(res: Result) -> list[str]:
    """The lines `keepfold import` prints."""
    from keepfold import importers

    label = chat_import.LABELS.get(res.tool, res.tool)
    r = {
        "read": res.read,
        "imported": res.landed,
        "private": 0,
        "duplicate": res.duplicate + res.already,
        "updated": res.updated,
        "reasons": {
            **res.skipped,
            **({"not read": res.reader.skipped} if res.reader.skipped else {}),
        },
    }
    head = importers.report_line(label, r)
    out = [head + (" (dry run: nothing written; add --yes to import)" if res.dry else "")]
    extra = [
        f"{n} {what}" for n, what in ((res.held, "waiting in Review"), (res.past, "in Past")) if n
    ]
    if extra:
        out.append(f"Of the imported lines, {' and '.join(extra)}.")
    if res.landed == 0 and res.read and res.exit_code == 0:
        out.append("Nothing new.")
    for n, why in res.reader.skips[:MAX_LISTED]:
        out.append(f"Skipped line {n}: {why}.")
    if len(res.reader.skips) > MAX_LISTED:
        out.append(f"... and {res.reader.skipped - MAX_LISTED} more skipped lines.")
    if res.failed:
        out.append(
            f"Warning: {len(res.failed)} item{'s' * (len(res.failed) != 1)} failed (run "
            "again to retry them): "
            + ", ".join(f"#{n} {why}" for n, why in res.failed[:MAX_LISTED])
            + "."
        )
    if res.reader.truncated:
        out.append(
            "Warning: truncated: the export is over one of Keepfold's read limits (its "
            "size, or how many files or rows it has), so part of it, or all of it, was "
            "not read."
        )
    if not res.dry and res.landed:
        out.append(f"Batch {res.batch}: undo it with `keepfold import undo {res.batch}`.")
    return out
