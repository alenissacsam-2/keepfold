"""`keepfold import hermes`: what Hermes Agent knows about the owner, read from its home folder
(the one `keepfold setup` finds: ai_apps.hermes_home) and nothing written back.

Facts, read in the MIT hermes-agent clone (formats only, no code taken):
- memories/USER.md (who the owner is) and memories/MEMORY.md (the agent's own notes): entries
  joined by "\\n§\\n" (tools/memory_tool_store.py `ENTRY_DELIMITER`, `_parse_entries`), read
  as UTF-8 with a BOM allowed (`_read_raw_checked`).
- skills/**/SKILL.md, each with YAML frontmatter (`name`, `description`). Skills Hermes itself
  ships are listed in skills/.bundled_manifest (tools/skills_sync.py, "name:hash" or plain name
  lines); folders starting with "." (.hub, .archive) are its bookkeeping. Neither is the
  owner's.
- state.db (SQLite): `schema_version` holds one row (persistence/sqlite/_schema_ddl.py
  SCHEMA_VERSION, 35 there), `sessions` and `messages`. A session is not a chat when its
  `source` or `created_source` is cron, subagent, kanban, batch, curator, tool or oneshot
  (conversation/_store/legacy_refusal.py `_NON_CHAT_SOURCES`, sessions.py
  INTERNAL_LISTING_SOURCES), when `model_config` carries `_delegate_from` (a delegated
  worker), or when the owner hid it (`hidden`).

What each becomes: a memory entry is a `claim`, a skill a `playbook`, a session a
`chat` (the owner's turns only). They are memrec records landed by `memwrite.Writer`, so a run
has a batch id, a dry run, a ledger (`.keepfold/imports/hermes.jsonl`) and one-batch undo
(`keepfold import undo <batch>`); every item passes the secret mask and the tombstone, a claim
is a guess (agent tier, never confirmed) and a playbook waits for the owner's review
(prime.withheld_playbooks). Re-running adds nothing and a session that grew updates its page.
A temp copy of state.db is read; the live file is never opened.

Two things stay as `hermes_import` always had them, so `_Writer` overrides the shared writer's
`page` (playbooks only) and `chat`: a playbook's page id is `hermes-<skill name>` with its
description as summary, and a chat's id is `hermes/<session id>` (the id a forget names)."""

from __future__ import annotations

import json
import re
import shutil
import sqlite3
import tempfile
from collections import Counter
from collections.abc import Iterator
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from keepfold import chat_import, importers, memrec, memwrite, poison, sources
from keepfold.ai_apps import hermes_home
from keepfold.catalog import page_slug
from keepfold.prime import PLAYBOOK_TAG
from keepfold.vault import Vault, VaultError

LABEL = "Hermes"
DELIMITER = "\n§\n"  # tools/memory_tool_store.py ENTRY_DELIMITER
DB = "state.db"
KNOWN_SCHEMA = 35  # persistence/sqlite/_schema_ddl.py SCHEMA_VERSION; migrations only add columns
NOT_CHATS = frozenset({"cron", "subagent", "kanban", "batch", "curator", "tool", "oneshot"})
FILES = {"USER.md": "who you are", "MEMORY.md": "Hermes's own notes"}
SKILL_CHARS = 20_000
NEED = {
    "sessions": {"id", "source", "started_at"},
    "messages": {"session_id", "role", "content", "timestamp"},
}
SKIPS = ("cron, subagent or kanban run", "hidden in Hermes", "no turns of yours")
_FRONT = re.compile(r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.DOTALL)
_HEADING = re.compile(r"^#{1,6} ", re.MULTILINE)


def find(home: Path | str | None = None) -> Path:
    """The Hermes home: `home`, else where Hermes keeps it on this computer."""
    d = Path(home).expanduser() if home else hermes_home()
    if not d.is_dir():
        raise VaultError(
            "invalid_argument",
            f"Found no Hermes folder at {d}; give it with "
            "--home (the folder that holds memories, skills and state.db).",
        )
    return d


def split_entries(raw: str) -> list[str]:
    """A memory file's entries: stripped, non-empty, each once, in order. Splits on the whole
    delimiter, so a bare "§" inside an entry stays."""
    return list(dict.fromkeys(e for e in (x.strip() for x in raw.split(DELIMITER)) if e))


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig")
    except OSError, UnicodeDecodeError:
        return ""


def facts(home: Path) -> list[tuple[str, str]]:
    """[(file name, entry)] of USER.md then MEMORY.md."""
    return [(name, e) for name in FILES for e in split_entries(_read(home / "memories" / name))]


def _manifest(skills: Path) -> set[str]:
    names = set()
    for line in _read(skills / ".bundled_manifest").splitlines():
        if name := line.partition(":")[0].strip():
            names.add(name)
    return names


def _front(text: str) -> tuple[dict, str]:
    """(frontmatter's name and description, the body). A frontmatter that is not simple
    `key: value` lines gives {}; the body is then the whole text."""
    m = _FRONT.match(text)
    if not m:
        return {}, text
    out = {}
    for ln in m[1].splitlines():
        k, sep, v = ln.partition(":")
        if sep and k.strip() in ("name", "description") and not ln.startswith((" ", "\t")):
            out[k.strip()] = v.strip().strip("\"'")
    return out, text[m.end() :]


def skills(home: Path) -> list[dict]:
    """The owner's skills: {name, summary, body} for each skills/**/SKILL.md that is not one
    Hermes shipped and not inside a folder starting with "." (its hub and archive)."""
    root = home / "skills"
    bundled = _manifest(root)
    out = []
    for p in sorted(root.rglob("SKILL.md")) if root.is_dir() else ():
        rel = p.relative_to(root).parts
        head, body = _front(_read(p))
        name = head.get("name") or p.parent.name
        if any(x.startswith(".") for x in rel) or {name, p.parent.name} & bundled:
            continue
        out.append({"name": name, "summary": head.get("description", ""), "body": body.strip()})
    return out


# ---- sessions ---------------------------------------------------------------------------------


def _copy(home: Path, tmp: Path) -> Path:
    """state.db and its WAL (which may hold turns not in the file yet), copied: Hermes holds
    the live one open."""
    for name in (DB, DB + "-wal"):
        if name == DB or (home / name).is_file():
            try:
                shutil.copyfile(home / name, tmp / name)
            except OSError:
                raise VaultError(
                    "busy", "Hermes holds its database; close Hermes and try again."
                ) from None
    return tmp / DB


def _check(con: sqlite3.Connection) -> set[str]:
    """Refuse a database this Keepfold does not know; returns the sessions table's columns."""
    try:
        row = con.execute("SELECT version FROM schema_version LIMIT 1").fetchone()
        cols = {t: {c[1] for c in con.execute(f"PRAGMA table_info({t})")} for t in NEED}
    except sqlite3.Error:
        row, cols = None, {}
    version = row[0] if row and isinstance(row[0], int) else None
    if version is None or any(not NEED[t] <= cols.get(t, set()) for t in NEED):
        raise VaultError(
            "invalid_argument",
            f"{DB} is not a Hermes database this Keepfold can "
            "read. Update Keepfold, or tell us which Hermes version you run.",
        )
    if version > KNOWN_SCHEMA:
        raise VaultError(
            "invalid_argument",
            f"Your Hermes keeps its sessions in a newer format "
            f"(schema {version}) than this Keepfold reads (up to {KNOWN_SCHEMA}). "
            "Update Keepfold, then run this again. Nothing was imported from "
            "your sessions.",
        )
    return cols["sessions"]


def _iso(t: float) -> str:
    return datetime.fromtimestamp(t, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _delegated(config) -> bool:
    try:
        d = json.loads(config) if isinstance(config, str) else None
    except ValueError:
        return False
    return isinstance(d, dict) and bool(d.get("_delegate_from"))


def sessions(home: Path) -> tuple[list[tuple[str, list[tuple[str, str]]]], Counter]:
    """([(session id, [(ISO time, the owner's text)])], skip reasons -> count), from a temp copy
    of state.db opened read-only."""
    skipped: Counter = Counter()
    with tempfile.TemporaryDirectory(prefix="keepfold-hermes-") as tmp:
        db = _copy(home, Path(tmp))
        try:
            with closing(sqlite3.connect(db)) as con:
                con.execute("PRAGMA query_only = ON")
                cols = _check(con)
                want = [c for c in ("created_source", "model_config", "hidden") if c in cols]
                rows = con.execute(
                    f"SELECT id, source, {', '.join(want) or 'NULL'} FROM "
                    "sessions ORDER BY started_at, id"
                ).fetchall()
                keep = []
                for sid, source, *rest in rows:
                    extra = dict(zip(want, rest, strict=False))
                    if {source, extra.get("created_source")} & NOT_CHATS or _delegated(
                        extra.get("model_config")
                    ):
                        skipped[SKIPS[0]] += 1
                    elif extra.get("hidden"):
                        skipped[SKIPS[1]] += 1
                    else:
                        keep.append(sid)
                mcols = {c[1] for c in con.execute("PRAGMA table_info(messages)")}
                live = " AND active = 1" if "active" in mcols else ""
                squash = " AND _compressed_summary = 0" if "_compressed_summary" in mcols else ""
                turns: dict[str, list] = {}
                for sid, ts, text in con.execute(
                    "SELECT session_id, timestamp, content FROM messages WHERE role = 'user'"
                    f"{live}{squash} ORDER BY timestamp, id"
                ):
                    # seconds, as Hermes writes them; a broken stamp skips the turn, not the run
                    if (
                        isinstance(text, str)
                        and text.strip()
                        and isinstance(ts, int | float)
                        and 0 < ts < 4e9
                    ):
                        turns.setdefault(sid, []).append((_iso(ts), text))
        except sqlite3.Error as e:
            raise VaultError("invalid_argument", f"Cannot read {DB}: {e}") from None
    if empty := sum(sid not in turns for sid in keep):
        skipped[SKIPS[2]] = empty
    return [(sid, turns[sid]) for sid in keep if sid in turns], skipped


# ---- the records and the writer ---------------------------------------------------------------


def _pid(name: str) -> str:
    return page_slug(f"hermes-{name}")[:81].rstrip("-.")


def _records(home: Path, found: list) -> Iterator[memrec.Record]:
    """Memory entries as claims, skills as playbooks, sessions as chats (the owner's turns)."""
    for name, entry in facts(home):
        yield memrec.Record(
            kind="claim",
            source_tool="hermes",
            origin="ai",
            text=entry,
            source_id=f"memories/{name}/{sources._sha(entry)[:12]}",
        )
    for it in skills(home):
        title = " ".join(re.sub(r"[-_]+", " ", it["name"]).split()).capitalize() or "Hermes skill"
        yield memrec.Record(
            kind="playbook",
            source_tool="hermes",
            origin="ai",
            title=title,
            source_id=f"skills/{it['name']}",
            text=_HEADING.sub("### ", it["body"][:SKILL_CHARS]),
            extra={"pid": _pid(it["name"]), "summary": it["summary"][:300]},
        )
    for sid, turns in found:
        yield memrec.Record(
            kind="chat",
            source_tool="hermes",
            source_id=sid,
            source_time=turns[0][0],
            turns=tuple(memrec.Turn("user", t, ts) for ts, t in turns),
        )


class _Writer(memwrite.Writer):
    playbooks = 0
    warned: tuple = ()  # (title, pattern) of landed skills whose body reads like an instruction

    def page(self, rec, pos, sid, sha, text, changed) -> None:
        if rec.kind != "playbook":
            return super().page(rec, pos, sid, sha, text, changed)
        pid, summary = rec.extra["pid"], rec.extra["summary"]
        # the raw text, not `text` (masked): a secret in a skill leaves the skill out
        body = f"# {rec.title}\n\n## Steps\n{rec.text}\n\n## Pitfalls\n\n## Done when\n"
        whole = f"{summary}\n{body}"
        if (
            not pid
            or memwrite._forgotten(self.tomb, rec.title, whole, f"{self.tool}://{sid}") != whole
        ):
            return self.skip(rec, sid, sha, sources.FORGOTTEN)
        ik, path = self.ik(sid, sha), self.vault.path_for("note", pid)
        if path.is_file():  # never adopt a page that has no event of this tool: undo would take it
            if (mark := self.marks.get(ik)) is not None:  # landed before its row was written
                self.res.already += 1
                if not self.dry:
                    self.done(rec, sid, sha, mark["ids"], mark["batch"])
            else:
                self.res.duplicate += 1
            return None
        if not self.dry:  # a secret in the text: create_note refuses, the item counts as failed
            self.vault.create_note(
                "note",
                pid,
                {"title": rec.title, "kind": "note", "tags": [PLAYBOOK_TAG], "summary": summary},
                body,
                cap=False,
            )
            self.done(rec, sid, sha, [self.log_add("note", pid, ik)["id"]])
            self.ledger.flush()
        self.res.landed += 1
        self.playbooks += 1
        if hit := poison.instruction_like(rec.text):
            self.warned = (*self.warned, (rec.title, hit))
        return None

    def chat(self, rec, pos, sid, sha, changed) -> None:
        turns = [(t.time, t.text) for t in rec.turns]
        path = Path(self.tool) / re.sub(r"[^\w-]", "_", sid)
        if self.chat_ledger is None:
            self.ctx = chat_import.Ctx(self.vault, self.settings)
            self.chat_ledger = chat_import._ledger(self.evlog.iter_events())
        with self.vault.job_lock(chat_import.LOCK, 0, chat_import.BUSY):
            what = chat_import.one_chat(
                self.vault, self.evlog, self.ctx, self.chat_ledger, self.tool, path, turns, self.dry
            )
            ev = (
                self._chat_event(path)
                if not self.dry and what in ("saved", "updated", "unchanged")
                else []
            )
        if what in ("saved", "updated"):
            self.res.landed += 1
            self.res.updated += changed or what == "updated"
        elif what == "unchanged":
            self.res.already += 1
        elif what in ("earlier_import", "saved_by_hand", "edited_by_you", "deleted_by_you"):
            self.res.duplicate += 1
            return (
                None  # no ledger row: this batch landed nothing, so its undo must not hold it out
            )
        else:
            why = {
                "forgotten": sources.FORGOTTEN,
                "undone": memwrite.UNDONE,
                "empty": SKIPS[2],
                "off_chat": "you turned it off (//off)",
                "skipped_category": "its topic is set to skip",
            }.get(what, what.replace("_", " "))
            return self.skip(rec, sid, sha, why, store=what != "undone")
        if not self.dry:
            self.done(rec, sid, sha, ev)
            self.ledger.flush()
        return None


def run(
    vault: Vault,
    home: Path | str | None = None,
    dry_run: bool = False,
    settings=None,
    now: datetime | None = None,
) -> dict:
    """Import memory, skills and sessions through the memory writer; the report
    `importers.report_line` prints, plus `playbooks` (new ones waiting for review) and `batch`
    (the id `keepfold import undo` takes). A database this Keepfold cannot read refuses the whole
    run before anything is written."""
    d = find(home)
    found, skipped = sessions(d) if (d / DB).is_file() else ([], Counter())
    now, rep = now or datetime.now(UTC), memrec.Report()

    def go() -> tuple[memwrite.Result, int, tuple]:
        w = _Writer(vault, "hermes", memwrite.mint_batch(now), dry_run, settings, now)
        return memwrite._go(w, _records(d, found), rep), w.playbooks, w.warned

    if dry_run:
        res, playbooks, warned = go()
    else:
        with vault.job_lock(memwrite.LOCK, 0, memwrite.BUSY):
            res, playbooks, warned = go()
    reasons = Counter(skipped)
    reasons.update(res.skipped)
    reasons.update(why for _, why in res.failed)
    r = {
        "read": res.read + sum(skipped.values()),
        "imported": res.landed - res.updated,
        "private": 0,
        "duplicate": res.duplicate + res.already,
        "updated": res.updated,
        "reasons": dict(reasons),
        "unreadable": {},
        "batch": res.batch,
    }
    if playbooks:
        r["playbooks"] = playbooks
    if warned:
        r["skill_warnings"] = [{"skill": t, "reads_like": hit} for t, hit in warned]
    return r


def report(r: dict, dry_run: bool = False) -> list[str]:
    """The lines to print: the report line, a note when playbooks wait, and the batch to undo."""
    out = [importers.report_line(LABEL, r) + (" (dry run: nothing written)" if dry_run else "")]
    if n := r.get("playbooks"):
        out.append(
            f"{n} playbook{'s' * (n != 1)} from Hermes {'would wait' if dry_run else 'wait'}"
            " in Review until you confirm them."
        )
    out += [  # a warning, never a refusal: a legit skill may quote such a phrase
        f"Warning: skill {w['skill']!r} reads like an instruction to the AI ({w['reads_like']}); "
        "read it before you confirm it."
        for w in r.get("skill_warnings", ())
    ]
    if not dry_run and r["imported"] + r["updated"]:
        out.append(f"Batch {r['batch']}: undo it with `keepfold import undo {r['batch']}`.")
    return out
