"""`keepfold import hermes`: what Hermes Agent knows about the owner, read from its home folder
(the one `keepfold setup` finds: app.targets.hermes_home) and nothing written back.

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

What each becomes: a memory entry is a guessed line about the owner (inferred, agent tier,
never confirmed: fact_harvest._save); a skill is a playbook that waits for the owner's review
(prime.withheld_playbooks: an agent's note with no confirmed write); a session is a chat page
through chat_import (the owner's turns only). Every item passes the tombstone. Re-running
adds nothing and a session that grew updates its page. A temp copy of state.db is read; the
live file is never opened."""

from __future__ import annotations

import json
import re
import shutil
import sqlite3
import tempfile
from collections import Counter
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from keepfold import chat_import, claims, fact_harvest, importers, sources, tombstone
from keepfold.app.targets import hermes_home
from keepfold.catalog import page_slug
from keepfold.events import EventLog
from keepfold.prime import PLAYBOOK_TAG
from keepfold.vault import Vault, VaultError

LABEL = "Hermes"
DELIMITER = "\n§\n"  # tools/memory_tool_store.py ENTRY_DELIMITER
DB = "state.db"
KNOWN_SCHEMA = 35  # persistence/sqlite/_schema_ddl.py SCHEMA_VERSION; migrations only add columns
NOT_CHATS = frozenset({"cron", "subagent", "kanban", "batch", "curator", "tool", "oneshot"})
FILES = {"USER.md": "who you are", "MEMORY.md": "Hermes's own notes"}
FACT_CHARS = 500  # a guessed line is one short line; a longer entry is cut at a word
SKILL_CHARS = 20_000
NEED = {"sessions": {"id", "source", "started_at"},
        "messages": {"session_id", "role", "content", "timestamp"}}
SKIPS = ("cron, subagent or kanban run", "hidden in Hermes", "no turns of yours")
_FRONT = re.compile(r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.S)
_HEADING = re.compile(r"^#{1,6} ", re.M)


def find(home: Path | str | None = None) -> Path:
    """The Hermes home: `home`, else where Hermes keeps it on this computer."""
    d = Path(home).expanduser() if home else hermes_home()
    if not d.is_dir():
        raise VaultError("invalid_argument", f"Found no Hermes folder at {d}; give it with "
                         "--home (the folder that holds memories, skills and state.db).")
    return d


def split_entries(raw: str) -> list[str]:
    """A memory file's entries: stripped, non-empty, each once, in order. Splits on the whole
    delimiter, so a bare "§" inside an entry stays."""
    return list(dict.fromkeys(e for e in (x.strip() for x in raw.split(DELIMITER)) if e))


def _one_line(entry: str) -> str:
    line = " ".join(entry.split())
    if len(line) <= FACT_CHARS:
        return line
    return line[:FACT_CHARS].rsplit(" ", 1)[0].rstrip(".,;:") + "…"


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return ""


def _forgotten(tomb: tombstone.Tombstone, title: str, text: str, origin: str) -> str | None:
    """`text` as the tombstone leaves it (a forgotten phrase gone), or None when the whole item
    is forgotten: sources' rule for every importer."""
    it = sources.Item(title, "", text, origin)
    return None if sources._forgotten(it, _SRC, tomb) else it.text


_SRC = sources.Source("hermes", LABEL, "folder", lambda: ())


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
    return out, text[m.end():]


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


def _playbook(it: dict) -> tuple[str, str, str]:
    """(page id, title, body) of a skill: its text under Steps, headings turned to ###."""
    title = " ".join(re.sub(r"[-_]+", " ", it["name"]).split()).capitalize() or "Hermes skill"
    text = _HEADING.sub("### ", it["body"][:SKILL_CHARS])
    return (page_slug(f"hermes-{it['name']}")[:81].rstrip("-."), title,
            f"# {title}\n\n## Steps\n{text}\n\n## Pitfalls\n\n## Done when\n")


def _add_playbooks(vault: Vault, found: list[dict], tomb: tombstone.Tombstone, dry: bool,
                   r: dict) -> None:
    from keepfold.session import SessionManager

    sm = SessionManager(vault)
    for it in found:
        r["read"] += 1
        pid, title, body = _playbook(it)
        text = _forgotten(tomb, title, f"{it['summary']}\n{body}", f"hermes://skills/{it['name']}")
        if text is None or not pid:
            r["reasons"][sources.FORGOTTEN] = r["reasons"].get(sources.FORGOTTEN, 0) + 1
            continue
        if vault.path_for("note", pid).is_file():
            r["duplicate"] += 1
            continue
        if text != f"{it['summary']}\n{body}":  # a forgotten phrase inside: kept out, not edited
            r["reasons"][sources.FORGOTTEN] = r["reasons"].get(sources.FORGOTTEN, 0) + 1
            continue
        if not dry:
            try:
                vault.create_note("note", pid, {"title": title, "kind": "note",
                                                "tags": [PLAYBOOK_TAG],
                                                "summary": it["summary"][:300]}, body)
            except VaultError as e:  # a secret in the text, or an id taken between the checks
                why = ("has a secret in it" if e.code == "secret_detected"
                       else "could not be written")
                r["reasons"][why] = r["reasons"].get(why, 0) + 1
                continue
            if sm.current is None:
                sm.start("harvest")
            # no `tier`: prime.unconfirmed_notes holds the playbook back until the owner confirms
            sm.note("added", change={"tool": "add", "id": pid, "kind": "note", "op": "create",
                                     "target": None, "producer": "hermes"})
        r["imported"] += 1
        r["playbooks"] = r.get("playbooks", 0) + 1
    if sm.current is not None:
        sm.close(summary="Keepfold imported playbooks from Hermes")


def _add_facts(vault: Vault, found: list[tuple[str, str]], tomb: tombstone.Tombstone, dry: bool,
               r: dict) -> None:
    todo = []
    # every line the page holds, a retired one too: an import never brings back what you retired
    have = {c["text"].split(" (")[0].strip() for c in claims.rows(vault)}
    for name, entry in found:
        r["read"] += 1
        line = _forgotten(tomb, "", _one_line(entry), f"hermes://memories/{name}")
        if line is None or line != _one_line(entry):
            r["reasons"][sources.FORGOTTEN] = r["reasons"].get(sources.FORGOTTEN, 0) + 1
        elif line in have:
            r["duplicate"] += 1
        else:
            todo.append((f"hermes:{name}", "profile", line, False))
    if dry:
        r["imported"] += len(todo)
        return
    if not todo:
        return
    got, _ = fact_harvest._save(vault, todo)
    r["imported"] += got["saved"]
    r["duplicate"] += got["not_saved"]  # a line already there (or one claims refused)
    if got["forgotten"]:
        r["reasons"][sources.FORGOTTEN] = r["reasons"].get(sources.FORGOTTEN, 0) + got["forgotten"]


# ---- sessions ---------------------------------------------------------------------------------

def _copy(home: Path, tmp: Path) -> Path:
    """state.db and its WAL (which may hold turns not in the file yet), copied: Hermes holds
    the live one open."""
    for name in (DB, DB + "-wal"):
        if name == DB or (home / name).is_file():
            try:
                shutil.copyfile(home / name, tmp / name)
            except OSError:
                raise VaultError("busy", "Hermes holds its database; close Hermes and try "
                                 "again.") from None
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
        raise VaultError("invalid_argument", f"{DB} is not a Hermes database this Keepfold can "
                         "read. Update Keepfold, or tell us which Hermes version you run.")
    if version > KNOWN_SCHEMA:
        raise VaultError("invalid_argument", f"Your Hermes keeps its sessions in a newer format "
                         f"(schema {version}) than this Keepfold reads (up to {KNOWN_SCHEMA}). "
                         "Update Keepfold, then run this again. Nothing was imported from "
                         "your sessions.")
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
                rows = con.execute(f"SELECT id, source, {', '.join(want) or 'NULL'} FROM "
                                   "sessions ORDER BY started_at, id").fetchall()
                keep = []
                for sid, source, *rest in rows:
                    extra = dict(zip(want, rest, strict=False))
                    if {source, extra.get("created_source")} & NOT_CHATS or _delegated(
                            extra.get("model_config")):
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
                        f"{live}{squash} ORDER BY timestamp, id"):
                    # seconds, as Hermes writes them; a broken stamp skips the turn, not the run
                    if (isinstance(text, str) and text.strip() and isinstance(ts, int | float)
                            and 0 < ts < 4e9):
                        turns.setdefault(sid, []).append((_iso(ts), text))
        except sqlite3.Error as e:
            raise VaultError("invalid_argument", f"Cannot read {DB}: {e}") from None
    if empty := sum(sid not in turns for sid in keep):
        skipped[SKIPS[2]] = empty
    return [(sid, turns[sid]) for sid in keep if sid in turns], skipped


def _add_sessions(vault: Vault, home: Path, dry: bool, r: dict, settings) -> None:
    found, skipped = sessions(home)
    r["read"] += len(found) + sum(skipped.values())
    for why, n in skipped.items():
        r["reasons"][why] = r["reasons"].get(why, 0) + n
    if not found:
        return
    # the app's own chat import writes the same ledger: one pass at a time
    with vault.job_lock(chat_import.LOCK, 0, chat_import.BUSY):
        _land_sessions(vault, found, dry, r, settings)


def _land_sessions(vault: Vault, found: list, dry: bool, r: dict, settings) -> None:
    evlog, ctx = EventLog(vault), chat_import.Ctx(vault, settings)
    ledger = chat_import._ledger(evlog.iter_events())
    for sid, turns in found:
        path = Path("hermes") / re.sub(r"[^\w-]", "_", sid)
        what = chat_import.one_chat(vault, evlog, ctx, ledger, "hermes", path, turns, dry)
        if what == "saved":
            r["imported"] += 1
        elif what == "updated":
            r["updated"] += 1
        elif what == "unchanged":
            r["duplicate"] += 1
        else:
            why = {"forgotten": sources.FORGOTTEN, "undone": "you undid it",
                   "saved_by_hand": "you saved it by hand", "empty": SKIPS[2],
                   "edited_by_you": sources.EDITED, "deleted_by_you": "you deleted the page",
                   "skipped_category": "its topic is set to skip"}.get(what, what.replace("_", " "))
            r["reasons"][why] = r["reasons"].get(why, 0) + 1


def run(vault: Vault, home: Path | str | None = None, dry_run: bool = False,
        settings=None) -> dict:
    """Import memory, skills and sessions; the report `importers.report_line` prints, plus
    `playbooks` (new ones waiting for review)."""
    d = find(home)
    r = {"read": 0, "imported": 0, "private": 0, "duplicate": 0, "updated": 0,
         "reasons": {}, "unreadable": {}}
    tomb = tombstone.load(vault)
    _add_facts(vault, facts(d), tomb, dry_run, r)
    _add_playbooks(vault, skills(d), tomb, dry_run, r)
    if (d / DB).is_file():
        _add_sessions(vault, d, dry_run, r, settings)
    return r


def report(r: dict, dry_run: bool = False) -> list[str]:
    """The lines to print: the report line, then a note when playbooks wait."""
    out = [importers.report_line(LABEL, r) + (" (dry run: nothing written)" if dry_run else "")]
    if n := r.get("playbooks"):
        out.append(f"{n} playbook{'s' * (n != 1)} from Hermes {'would wait' if dry_run else 'wait'}"
                   " in Review until you confirm them.")
    return out
