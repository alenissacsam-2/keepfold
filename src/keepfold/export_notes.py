"""`keepfold export notes DEST` the vault as a folder other tools can read, for
someone leaving Keepfold or opening their notes elsewhere. It writes nothing in the vault.

- Pages: every kind folder plus archive/chats/, copied as they are (still an Obsidian vault).
  A page is checked before it goes: unreadable or unparseable pages are counted, never copied
  unchecked; sync conflict copies stay behind (the original goes).
- me/ pages: a live line an AI app guessed (tier agent or exposed, or a late relay) gets
  " (ask)" before its `^c-` id, the word prime serves it with; the vault itself stores no tier.
- levels.csv: each concept's state as `keepfold replay` computes it; claims.jsonl: one object
  per live me/ line, {page, id, text, status: yours|confirmed|guess, since, until}.
- events/: the event log's .jsonl files, minus events that name a private page.
- README.txt: what each file is, and how many private pages were left out.
- Private pages are left out by default (`backup.private_files`: `private: true`, people
  pages, pages under a private subject and private resources' raw files), as are browse/private/
  and any page whose id `planner.hidden` hides. `include_private` keeps them; the CLI allows
  it only in a real terminal after `hello.verify`.
- Never exported: .git/, .keepfold/ and ~/.keepfold (only the folders above are walked).
- `plain_links`: `[[id]]` and `[[id|label]]` become relative Markdown links to the exported
  page (`[title](../concepts/id.md)`); a link to a page not exported becomes its label only.
- `fmt` okf and mem (for eDiscovery): the same pages and the same rules, laid out as an OKF
  folder (Markdown pages that each carry a `type`, plus index.md with `okf_version`) or a .mem
  bundle (manifest.json, items/keepfold.page.jsonl, items/keepfold.forgotten.jsonl, CHECKSUMS).
  Both are made from the folder export of a staging folder next to DEST, so private pages,
  forgotten text and the never-walked folders are handled once, there. OKF is matched from the
  summary of v0.1 (only `type` required). The .mem bundle follows the Portable Memory 1.2 spec
  (Canonical JSON, the manifest's required fields, CHECKSUMS over the data files only) and
  `mem validate` accepts it; pages and the forgotten-phrase ledger (keyed hashes) are the vendor
  kinds `keepfold.page` and `keepfold.forgotten`, not native resource, chunk or tombstone records.
- `fmt` memrec: the same staging folder, written as memrec records (`memrec.jsonl`, one
  line a record, plus manifest.json), the shape `keepfold import` lands, so memory leaves Keepfold
  as easily as it comes in. Live me/ lines are claims (origin ai for a guess, human for a line
  that is yours or confirmed), notes, concepts and resources are pages (a note tagged playbook is
  a playbook), a saved chat is a chat of your turns. Not exported: structure pages (areas,
  domains, problems, ...), generated pages (sessions, journal, rollups, browse), me/ lines in
  `## Past` or waiting in Review, and Keepfold's own stamps. docs/benchmarks/migration.md has the
  field-loss table.
- `--encrypt` (`export_sealed`): the same export, built in
  `~/.keepfold/tmp/export-<random>/` (never beside DEST; removed in `finally`, on error and
  Ctrl-C too) and streamed into `DEST.zip.age`, a standard age file with a scrypt passphrase
  stanza only (`age -d` opens it).
  It never carries redaction keys. `open_sealed` (`keepfold export open`) is its reader: whole
  file verified first, every member checked with `backup._check`, unpacked into a new or empty
  folder through a `.partial` folder.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import ntpath
import os
import posixpath
import re
import shutil
import tempfile
import unicodedata
import zipfile
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from keepfold import atomic, claims, memrec, origin, sync_copies, tombstone
from keepfold.events import local_day
from keepfold.vault import (
    CHAT_ARCHIVE,
    PRIVATE_BROWSE_DIR,
    Vault,
    VaultError,
    is_private,
    logical,
    read_notes,
)

FORMATS = ("folder", "okf", "mem", "memrec")
OKF_VERSION = "0.1"
MEM_VERSION = "1.2.0"
MEM_SPEC_URL = "https://github.com/MacPaw/portable-memory/blob/main/Spec/portable-memory-spec.md"
FOLDERS = tuple(dict.fromkeys(d for k in Vault.KIND_DIRS for d in Vault.dirs(k)))  # both layouts
ASK = " (ask)"
PEOPLE = Vault.dirs("person")  # its files are private as its pages are
# raw files copied as text, so a forgotten phrase is redacted in them too (a PDF or an image is
# copied as it is)
TEXTY = frozenset(
    {
        ".txt",
        ".json",
        ".jsonl",
        ".csv",
        ".tsv",
        ".yaml",
        ".yml",
        ".xml",
        ".html",
        ".htm",
        ".ics",
        ".org",
        ".rst",
        ".log",
    }
)
_LINK = re.compile(r"\[\[([^\[\]|#^]+)(?:[#^][^\[\]|]*)?(?:\|([^\[\]]*))?\]\]")
_LABEL_DROP = re.compile(r'[\[\]"\\\r\n]')  # a label stays one line, valid inside YAML quotes
_CSV_LEAD = ("=", "+", "-", "@", "\t", "\r")  # a spreadsheet would read these as a formula
REPORT_COUNTS = (  # the counts a folder export reports, in this order
    "pages",
    "files",
    "private",
    "unreadable",
    "copies",
    "asks",
    "claims",
    "concepts",
    "event_files",
    "events_left_out",
    "text_left_out",
)


def check_dest(dest: Path, vault: Vault) -> Path:
    """The resolved DEST: a new or empty folder outside the vault, the Keepfold repo and any
    `exclude:` folder (export_context.check_target)."""
    from keepfold import export_context

    p = Path(dest).expanduser().resolve()
    for base, what in ((vault.root, "the vault"), (export_context.REPO, "the Keepfold repo")):
        if p.is_relative_to(base):
            raise VaultError(
                "invalid_argument",
                f"Refusing to export into {what}; pick a new or empty folder outside it.",
            )
    p = export_context.check_target(p, vault)
    if p.exists() and (not p.is_dir() or any(p.iterdir())):
        raise VaultError("invalid_argument", f"{p} is not empty; pick a new or empty folder.")
    return p


def _private(vault: Vault) -> tuple[set[str], set[str]]:
    """(normcased vault-relative paths, ids) never exported without include_private."""
    from keepfold import backup, planner
    from keepfold.catalog import Catalog

    rels, ids = set(), set(planner.hidden(vault, Catalog.load(vault)))
    for p in backup.private_files(vault.root):
        try:
            rels.add(os.path.normcase(os.path.relpath(p, vault.root)))
        except ValueError:  # a private resource's raw file on another drive: never walked
            continue
        if p.suffix == ".md":
            ids.add(p.stem)
    return rels, ids


def _names(x, ids: set[str]) -> bool:
    """Whether a decoded event names one of `ids`: a string equal to it or to `concept:<id>`
    (any `<kind>:` prefix), a link to it, a path ending in it, or a dict key that does."""
    if isinstance(x, str):
        return (
            x in ids
            or x.rpartition(":")[2] in ids
            or (x.endswith(".md") and posixpath.basename(x)[:-3] in ids)
            or any(m[1].strip() in ids for m in _LINK.finditer(x))
        )
    if isinstance(x, dict):
        return any(_names(k, ids) or _names(v, ids) for k, v in x.items())
    if isinstance(x, list):
        return any(_names(v, ids) for v in x)
    return False


def _events(data: bytes, ids: set[str]) -> tuple[bytes, int]:
    """An event file without the events that name a private id (or cannot be read to tell)."""
    out, dropped = [], 0
    for line in data.splitlines(keepends=True):
        if line.strip():
            try:
                if _names(json.loads(line), ids):
                    dropped += 1
                    continue
            except ValueError:
                dropped += 1
                continue
        out.append(line)
    return b"".join(out), dropped


def _redacted(data: bytes, tomb: tombstone.Tombstone) -> bytes:
    """An event file as `tomb` redacts it (what every read of the log shows): the copy that
    leaves the vault never holds a forgotten phrase, whatever a sync or restore left on disk."""
    out = []
    for line in data.splitlines(keepends=True):
        body = line.rstrip(b"\r\n")
        try:
            ev = json.loads(body)
            red = tomb.event(ev) if isinstance(ev, dict) else tomb.scrub(ev)
            new = (
                line
                if red == ev
                else json.dumps(red, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                + line[len(body) :]
            )
        except ValueError:  # not JSON (or not text): redacted as the text it is
            text = body.decode("utf-8", "replace")
            new = (
                line
                if (red := tomb.redact(text)) == text
                else (red.encode("utf-8") + line[len(body) :])
            )
        out.append(new)
    return b"".join(out)


def _ask(r: dict) -> bool:
    """Served as (ask) by prime.served_claims: a guess, not the user's own line."""
    return claims.late_relay(r) or r["tier"] in ("agent", "exposed")


def _mark(text: str, rows: list[dict]) -> str:
    """me/ page `text` with ASK before the id of each guessed line in `rows` (claims.parse
    line numbers; a line that no longer matches its row is left alone)."""
    lines = text.splitlines(keepends=True)
    for r in rows:
        if r["line_no"] >= len(lines):
            continue
        ln = lines[r["line_no"]]
        body = ln.rstrip("\r\n")
        if claims.strip_id(body)[2:].strip() != r["text"]:
            continue
        m = claims.ID_TAIL.search(body)
        body = body[: m.start()] + ASK + body[m.start() :] if m else body.rstrip() + ASK
        lines[r["line_no"]] = body + ln[len(ln.rstrip("\r\n")) :]
    return "".join(lines)


def _plain(text: str, rel: str, pages: dict[str, tuple[str, str]]) -> str:
    """`text` with wiki links as relative Markdown links (`pages`: id -> (rel, title))."""
    here = posixpath.dirname(rel)

    def link(m: re.Match) -> str:
        target = m[1].strip()
        to = pages.get(target)
        label = _LABEL_DROP.sub("", m[2] if m[2] is not None else to[1] if to else target)
        return f"[{label}]({posixpath.relpath(to[0], here)})" if to else label

    return _LINK.sub(link, text)


def _cell(v) -> str:
    s = "" if v is None else str(v)
    return "'" + s if s.startswith(_CSV_LEAD) else s


def _write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic.replace(path, data, fsync=False)


class _FolderExport:
    """One folder export: scan the page folders for what may leave the vault, copy it, then
    write the events, claims, levels and README. `counts` becomes `export`'s report."""

    def __init__(
        self,
        vault: Vault,
        dest: Path,
        events: list[dict],
        now: datetime,
        *,
        include_private: bool,
        plain_links: bool,
    ) -> None:
        self.vault, self.root, self.dest = vault, vault.root, dest
        self.events, self.now = events, now
        self.include_private, self.plain_links = include_private, plain_links
        self.tomb = tombstone.read(vault)  # what was forgotten stays out of the copy
        self.hide_rels, self.ids = (set(), set()) if include_private else _private(vault)
        self.counts: Counter = Counter()
        self.plan: list[tuple[Path, str, bool]] = []  # (path, rel posix, is a page)
        self.pages: dict[str, tuple[str, str]] = {}  # id -> (rel, title), the plain-links targets
        self.left_out: list[str] = []  # text files a forgotten phrase could not be taken out of

    def run(self) -> dict:
        self._scan()
        out = {logical(rel) for _, rel, _ in self.plan}  # a room folder as its legacy name
        rows = [
            r
            for r in claims.tiers(self.vault, self.events)
            if f"me/{r['page']}.md" in out
            and not (self.tomb and self.tomb.claim(r["page"], r["id"]))
        ]
        asks: dict[str, list[dict]] = {}
        for r in rows:
            if _ask(r):
                asks.setdefault(f"me/{r['page']}.md", []).append(r)
        self._copy_plan(asks)
        self._copy_events()
        _write(self.dest / "claims.jsonl", self._claims_jsonl(rows))
        n = self.counts
        n["claims"] = len(rows)
        text, n["concepts"] = _levels(self.vault, self.events, self.now, out, self.tomb)
        _write(self.dest / "levels.csv", text.encode("utf-8"))
        _write(self.dest / "README.txt", _readme(self.now, n, self.include_private).encode("utf-8"))
        return {
            "dest": str(self.dest),
            "left_out_files": self.left_out,
            **{k: n[k] for k in REPORT_COUNTS},
        }

    def _scan(self) -> None:
        """Fill `plan` and `pages` from the page folders, counting what is left out."""
        hidden_browse = os.path.normcase(self.root / PRIVATE_BROWSE_DIR)
        for folder in FOLDERS:
            for d, dirs, files in os.walk(self.root / folder):
                dirs[:] = sorted(
                    x
                    for x in dirs
                    if not x.startswith(".")
                    and (
                        self.include_private
                        or os.path.normcase(os.path.join(d, x)) != hidden_browse
                    )
                )
                names = set(files)
                for name in sorted(files):
                    self._scan_file(folder, Path(d) / name, names)

    def _scan_file(self, folder: str, p: Path, names: set[str]) -> None:
        name, rel = p.name, p.relative_to(self.root).as_posix()
        if name.startswith(".") or name.endswith(".tmp") or p.is_symlink():
            return  # a link may point out of the vault
        if sync_copies.original(name, names) is not None:
            self.counts["copies"] += 1
            return
        md = name.lower().endswith(".md")
        if self.tomb and md and self.tomb.page(rel):  # forgotten, brought back by a sync or restore
            return
        if self._is_hidden(folder, p, md):
            self.counts["private"] += 1
            return
        if md and not self._admit_page(p, rel):
            return
        self.plan.append((p, rel, md))

    def _is_hidden(self, folder: str, p: Path, md: bool) -> bool:
        """Whether a private path or page keeps the file out (never with include_private)."""
        return not self.include_private and (
            os.path.normcase(str(p.relative_to(self.root))) in self.hide_rels
            or (md and p.stem in self.ids)
            or (not md and folder in PEOPLE)
        )

    def _admit_page(self, p: Path, rel: str) -> bool:
        """Whether a page is checked and may be copied; records it as a plain-links target."""
        try:
            note = self.vault.read_path(p)
        except VaultError:  # unparseable or unreadable: never copied unchecked
            self.counts["unreadable"] += 1
            return False
        if not self.include_private and is_private(note):
            self.counts["private"] += 1
            return False
        self.pages.setdefault(p.stem, (rel, str(note.fields.get("title") or p.stem)))
        return True

    def _copy_plan(self, asks: dict[str, list[dict]]) -> None:
        for p, rel, md in self.plan:
            try:
                data = self._rendered(p, rel, md, asks)
            except OSError, UnicodeDecodeError:
                self.counts["unreadable"] += 1
                continue
            if data is None:  # cannot be redacted safely: named, never copied
                self.counts["text_left_out"] += 1
                self.left_out.append(rel)
                continue
            _write(self.dest / rel, data)
            self.counts["pages" if md else "files"] += 1

    def _rendered(self, p: Path, rel: str, md: bool, asks: dict[str, list[dict]]) -> bytes | None:
        """The bytes of one planned file as they leave: guessed me/ lines marked, links made
        plain, forgotten text redacted. None when a raw text file cannot be redacted safely."""
        data, tomb = p.read_bytes(), self.tomb
        if md and (logical(rel) in asks or self.plain_links or tomb):
            text = data.decode("utf-8")
            if (ask := asks.get(logical(rel))) is not None:
                text = _mark(text, ask)
                self.counts["asks"] += len(ask)
            if self.plain_links:
                text = _plain(text, rel, self.pages)
            return tomb.redact(text, lines=True).encode("utf-8")
        if tomb.entries and p.suffix.lower() in TEXTY:  # a raw text file, by its kind
            return _text_file(data, p.suffix.lower(), tomb)
        return data

    def _copy_events(self) -> None:
        for d, dirs, files in os.walk(self.root / "events"):
            dirs[:] = sorted(x for x in dirs if not x.startswith("."))
            for name in sorted(x for x in files if x.endswith(".jsonl") and not x.startswith(".")):
                self._copy_event_file(Path(d) / name)

    def _copy_event_file(self, p: Path) -> None:
        try:
            data = p.read_bytes()
        except OSError:
            self.counts["unreadable"] += 1
            return
        if self.ids:
            data, dropped = _events(data, self.ids)
            self.counts["events_left_out"] += dropped
        if self.tomb:
            data = _redacted(data, self.tomb)
        _write(self.dest / p.relative_to(self.root), data)
        self.counts["event_files"] += 1

    def _claims_jsonl(self, rows: list[dict]) -> bytes:
        return "".join(_claim_line(r, self.tomb) + "\n" for r in rows).encode("utf-8")


def _claim_line(r: dict, tomb: tombstone.Tombstone) -> str:
    """One claims.jsonl line: a live me/ line and whose it is (yours, confirmed or a guess)."""
    status = "guess" if _ask(r) else "confirmed" if r["tier"] == "confirmed" else "yours"
    return json.dumps(
        {
            "page": r["page"],
            "id": r["id"],
            "text": tomb.redact(claims.bare(r["text"])),
            "status": status,
            "since": claims.since(r["text"]),
            "until": m[1] if (m := claims._UNTIL.search(r["text"])) else None,
        },
        ensure_ascii=False,
    )


def export(
    vault: Vault,
    dest: Path,
    events: list[dict],
    now: datetime,
    *,
    include_private: bool = False,
    plain_links: bool = False,
    fmt: str = "folder",
    staged: bool = False,
) -> dict:
    """Write the export into `dest` (check_dest); returns its counts: pages, private (pages and
    files left out), unreadable, copies (conflict copies left), asks, claims, concepts,
    event_files and events_left_out. `fmt`: folder (the default), okf, mem or memrec. `staged`:
    `dest` is a staging folder this module made itself (the sealed path), so the place check,
    which would refuse a staging folder inside the vault, is skipped."""
    if fmt not in FORMATS:
        raise VaultError("invalid_argument", f"Format must be one of {', '.join(FORMATS)}.")
    dest = Path(dest) if staged else check_dest(dest, vault)
    if fmt != "folder":
        return _bundle(
            vault, dest, events, now, fmt, include_private=include_private, plain_links=plain_links
        )
    return _FolderExport(
        vault, dest, events, now, include_private=include_private, plain_links=plain_links
    ).run()


def _scrub_all(tomb: tombstone.Tombstone, v):
    """JSON `v` with every string, a key too, redacted (no field is kept as written: this is a
    file, not an event); an entry whose key holds a forgotten phrase is dropped."""
    if isinstance(v, str):
        return tomb.redact(v)
    if isinstance(v, list):
        return [_scrub_all(tomb, x) for x in v]
    if isinstance(v, dict):
        return {k: _scrub_all(tomb, x) for k, x in v.items() if tomb.redact(k) == k}
    return v


def _scrub_json(text: str, suffix: str, tomb: tombstone.Tombstone) -> bytes:
    """JSON (one value) or JSON lines with every string redacted; a line left alone stays as
    written, and a changed one keeps its line ending."""
    rows = text.splitlines(keepends=True) if suffix == ".jsonl" else [text]
    out = []
    for row in rows:
        if not row.strip():
            out.append(row)
            continue
        got = json.loads(row)
        new = _scrub_all(tomb, got)
        out.append(
            row
            if new == got
            else json.dumps(new, ensure_ascii=False)
            + (row[len(row.rstrip("\r\n")) :] if suffix == ".jsonl" else "")
        )
    return "".join(out).encode("utf-8")


def _scrub_csv(data: bytes, text: str, suffix: str, tomb: tombstone.Tombstone) -> bytes:
    """CSV or TSV redacted cell by cell in the same dialect; unchanged data is returned as is."""
    delim = "\t" if suffix == ".tsv" else ","
    rows = list(csv.reader(io.StringIO(text, newline=""), delimiter=delim))
    new = [[tomb.redact(c) for c in r] for r in rows]
    if new == rows:
        return data
    buf = io.StringIO(newline="")
    csv.writer(buf, delimiter=delim, lineterminator="\r\n" if "\r\n" in text else "\n").writerows(
        new
    )
    return buf.getvalue().encode("utf-8")


def _text_file(data: bytes, suffix: str, tomb: tombstone.Tombstone) -> bytes | None:
    """A text file's bytes with each forgotten phrase taken out by its structure: JSON and
    JSON lines parsed and every string redacted, CSV and TSV cell by cell (the same dialect),
    any other text as lines. A file unchanged is returned as it is. None when it cannot be
    done safely: not UTF-8, or JSON that does not parse."""
    try:
        text = data.decode("utf-8")
        if suffix in (".json", ".jsonl"):
            return _scrub_json(text, suffix, tomb)
        if suffix in (".csv", ".tsv"):
            return _scrub_csv(data, text, suffix, tomb)
        return tomb.redact(text, lines=True).encode("utf-8")
    except UnicodeDecodeError, ValueError, RecursionError, csv.Error:
        return None


def _levels(
    vault: Vault, events: list[dict], now: datetime, out: set[str], tomb: tombstone.Tombstone
) -> tuple[str, int]:
    """(levels.csv, its rows): the exported concepts' states, as `keepfold replay` computes;
    a title is redacted by `tomb` like any text."""
    from keepfold import planner

    states, _ = planner.current_states(vault, local_day(now), events=events)
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["concept", "title", "status", "next_review", "last_seen", "graded_answers"])
    rows = 0
    for note in read_notes(vault, "concept"):
        if f"concepts/{note.path.name}" not in out:
            continue
        st = states.get(note.id)
        w.writerow(
            [
                _cell(x)
                for x in (
                    note.id,
                    tomb.redact(str(note.fields.get("title") or note.id)),
                    st.state if st else "not_started",
                    st.next_due if st else None,
                    st.last_seen if st else None,
                    st.attempts if st else 0,
                )
            ]
        )
        rows += 1
    return buf.getvalue(), rows


def _readme(now: datetime, n: Counter, include_private: bool) -> str:
    private = (
        "Private pages are included: keep this folder as private as your vault."
        if include_private
        else f"Private pages were left out: {n['private']}, and "
        f"{n['events_left_out']} events that name them."
    )
    return "\n".join(
        [
            f"Keepfold export, made {local_day(now)}.",
            "The folders (concepts/, me/, notes/, ...) are your pages as Markdown; open this "
            "folder in Obsidian.",
            "(ask) on a me/ line means an AI app guessed it and you never confirmed it.",
            "claims.jsonl: one line per live me/ line, with status yours, confirmed or guess.",
            "levels.csv: each concept's status, next review, last seen day and graded answers.",
            "events/: the log Keepfold computes levels and history from, one JSON object a line.",
            private,
            f"Pages that could not be read, left out: {n['unreadable']}. Sync conflict copies left "
            f"out: {n['copies']}. Text files a forgotten phrase could not be taken out of safely, "
            f"left out: {n['text_left_out']}.",
            "Not here: .git, .keepfold (Keepfold's own stores) and ~/.keepfold (settings and chat "
            "copies).",
            "Browsing history stays in Keepfold for now.",
            "",
        ]
    )


# ---- okf and mem: the folder export, laid out again ------------------------------------------


def _kind(rel: str) -> str:
    """The Keepfold kind of the page at vault-relative `rel` (its folder's kind; a saved chat is
    a resource)."""
    rel = logical(rel)
    if rel.startswith(CHAT_ARCHIVE + "/"):
        return "resource"
    top = rel.split("/", 1)[0]
    return next((k for k, d in Vault.KIND_DIRS.items() if d == top), "note")


def _with_type(text: str, kind: str) -> str:
    """`text` as a page whose frontmatter has a non-empty `type`: added only where it is missing
    or empty, every other key stays as written; a page with no frontmatter gets one."""
    from keepfold.vault import _load_fm, _newline, _split

    nl = _newline(text)
    got = _split(text)
    if got is None:
        return f"---{nl}type: {kind}{nl}---{nl}{text}"
    opened, fm, closed, body = got
    if str(_load_fm(fm).get("type") or "").strip():
        return text
    fm = re.sub(r"^type:.*(\r?\n|\Z)", "", fm, flags=re.MULTILINE)  # an empty one is replaced
    if fm and not fm.endswith("\n"):
        fm += nl
    return f"{opened}type: {kind}{nl}{fm}{closed}{body}"


def _staged_rows(stage: Path, got: dict) -> list[tuple[str, str, str, dict, str]]:
    """(rel, kind, text, fields, id) of every page in the staged folder export; a page whose
    frontmatter will not parse is counted in `got["unreadable"]`."""
    from keepfold.vault import _load_fm, _split

    rows: list[tuple[str, str, str, dict, str]] = []
    for p in sorted(stage.rglob("*.md")):
        rel = p.relative_to(stage).as_posix()
        if not any(rel.startswith(f + "/") for f in FOLDERS):
            continue
        text = p.read_text(encoding="utf-8")
        try:
            fm = _split(text)
            rows.append((rel, _kind(rel), text, _load_fm(fm[1]) if fm else {}, p.stem))
        except ValueError:
            got["unreadable"] += 1
    return rows


def _okf_files(rows: list) -> dict[str, bytes]:
    """An OKF folder: each page with a `type`, and index.md linking them."""
    files = {rel: _with_type(text, kind).encode("utf-8") for rel, kind, text, _, _ in rows}
    index = [f'---\nokf_version: "{OKF_VERSION}"\ntype: index\n---\n# Keepfold export\n']
    index += [
        f"- [{_LABEL_DROP.sub('', str(f.get('title') or i))}]({rel})\n" for rel, _, _, f, i in rows
    ]
    files["index.md"] = "".join(index).encode("utf-8")
    return files


def _memrec_files(records: list[memrec.Record], now: datetime) -> dict[str, bytes]:
    """memrec.jsonl, one line a record, and the manifest that counts them."""
    from importlib.metadata import version

    return {
        "memrec.jsonl": "".join(memrec.dumps(r) + "\n" for r in records).encode(),
        "manifest.json": json.dumps(
            memrec.Manifest(
                source_tool="keepfold",
                tool_version=version("keepfold"),
                adapter_version="1",
                exported_at=now.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                counts=dict(sorted(Counter(r.kind for r in records).items())),
            ).to_dict(),
            indent=2,
        ).encode(),
    }


def _canon(value) -> bytes:
    """Canonical JSON (Portable Memory 1.2 spec section 1.1): keys sorted by code point, no
    whitespace, raw UTF-8, a whole float written as an int. Absent optionals are left out by the
    caller, never null. shortcut: a float whose repr has an exponent (1e-07) differs from
    ECMAScript's text; the spec says to avoid those, and frontmatter rarely holds one."""

    def norm(v):
        if isinstance(v, float):
            if v != v or v in (float("inf"), float("-inf")):  # JSON has no NaN or infinity
                return str(v)
            return int(v) if v.is_integer() else v
        if isinstance(v, dict):
            return {str(k): norm(x) for k, x in v.items()}
        if isinstance(v, list | tuple):
            return [norm(x) for x in v]
        return v

    return json.dumps(
        norm(value), sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str
    ).encode("utf-8")


def _mem_item(vault: Vault, row: tuple[str, str, str, dict, str]) -> dict:
    """One record of items/keepfold.page.jsonl, from a (rel, kind, text, fields, id) row."""
    rel, kind, text, f, i = row
    try:  # the vault's own file: its time holds while the page does
        day = datetime.fromtimestamp((vault.root / rel).stat().st_mtime, tz=UTC).date().isoformat()
    except OSError:
        day = None
    dates = {k: str(f.get(k) or day) for k in ("created", "updated") if f.get(k) or day}
    return {
        "id": i,
        "kind": kind,
        "title": str(f.get("title") or i),
        "text": text,
        **dates,
        "ext": {k: v for k, v in f.items() if k not in ("id", "title", "created", "updated")},
    }


def _forgotten(vault: Vault) -> list[tuple[str, str]]:
    """(day, keyed hash) of each forgotten phrase in the vault's tombstone ledger, sorted."""
    return sorted(
        (str(e.get("day") or ""), fp)
        for e in tombstone.ledger(vault)
        if isinstance(e.get("payload"), dict)
        for fp in e["payload"].get("fp", ())
        if isinstance(fp, str)
    )


def _mem_files(
    vault: Vault, rows: list, now: datetime
) -> tuple[dict[str, bytes], list[tuple[str, str]]]:
    """A Portable Memory 1.2 bundle's files, and the forgotten-phrase ledger it carries. Pages and
    the ledger (keyed hashes, never text) are vendor kinds, which every reader keeps as they are;
    only non-empty streams are written. CHECKSUMS lists the data files only (spec section 1.2)."""
    from importlib.metadata import version

    tombs = _forgotten(vault)
    streams = {
        "items/keepfold.page.jsonl": [_mem_item(vault, row) for row in rows],
        "items/keepfold.forgotten.jsonl": [
            {"id": fp, "kind": fp.partition(":")[0], **({"forgotten_on": day} if day else {})}
            for day, fp in tombs
        ],
    }
    files = {k: b"".join(_canon(r) + b"\n" for r in v) for k, v in streams.items() if v}
    sha = {k: hashlib.sha256(b).hexdigest() for k, b in files.items()}
    checksums = "".join(f"{sha[k]}  {k}\n" for k in sorted(files)).encode("utf-8")
    manifest = {
        "format": MEM_VERSION,
        "specURL": MEM_SPEC_URL,
        "generator": f"keepfold/{version('keepfold')}",
        "conformanceLevel": "L0",
        "createdAt": now.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "exportMode": "full",
        "schemaVersion": 1,
        "embeddingModel": "",
        "embeddingDim": 0,
        "embeddingsIncluded": False,
        "capabilities": [],
        "counts": {k.removeprefix("items/").removesuffix(".jsonl"): len(streams[k]) for k in files},
        "files": [{"path": k, "sha256": sha[k], "bytes": len(files[k])} for k in sorted(files)],
        "bundleDigest": hashlib.sha256(checksums).hexdigest(),
    }
    return {**files, "CHECKSUMS": checksums, "manifest.json": _canon(manifest) + b"\n"}, tombs


def _bundle(
    vault: Vault,
    dest: Path,
    events: list[dict],
    now: datetime,
    fmt: str,
    *,
    include_private: bool,
    plain_links: bool,
) -> dict:
    """An okf, mem or memrec export: the folder export of a staging folder next to `dest`, laid
    out again in `fmt`, then written into `dest`."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=f".{dest.name}-stage-", dir=dest.parent))
    tombs: list = []
    records: list[memrec.Record] = []
    try:
        got = export(
            vault,
            stage,
            events,
            now,
            include_private=include_private,
            plain_links=plain_links,
            staged=True,
        )  # beside the DEST just checked
        rows = _staged_rows(stage, got)
        if fmt == "okf":
            files = _okf_files(rows)
        elif fmt == "memrec":
            records = _memrec(stage, rows)
            files = _memrec_files(records, now)
        else:
            files, tombs = _mem_files(vault, rows, now)
        for rel, data in files.items():
            _write(dest / rel, data)
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    return {
        "dest": str(dest),
        "format": fmt,
        "pages": len(rows),
        "private": got["private"],
        "unreadable": got["unreadable"],
        "tombstones": len(tombs) if fmt == "mem" else 0,
        **({"records": len(records)} if fmt == "memrec" else {}),
    }


# ---- memrec: the staging folder as interchange records ---------------------------------------

_SOURCE_HEAD = re.compile(r"Source: .* · sha: [0-9a-f]+")  # memwrite's header on a landed page
_UNESCAPE_PAGE = re.compile(r"^\\(?=Timeline: |Topics: |Source: )", re.MULTILINE)
_UNESCAPE_CHAT = re.compile(r"^\\(?=#|Timeline: |Topics: |\*\*Me:\*\*)", re.MULTILINE)
_TURN_AT = re.compile(r"### (\d{4}-\d\d-\d\d \d\d:\d\d)")
_ME = "**Me:** "
MEMREC_KINDS = ("note", "concept", "resource")  # the page kinds a memrec export carries


def _day(x) -> str | None:
    """A frontmatter or claims.jsonl date (a string or a date object) as YYYY-MM-DD, else None."""
    try:
        return datetime.fromisoformat(str(x)[:10]).date().isoformat()
    except ValueError:
        return None


def _clip(x, n: int = memrec.MAX_FIELD) -> str:
    return str(x).strip()[:n]


def _chat_turns(body: str) -> tuple[memrec.Turn, ...]:
    """The turns chat_import wrote (`### YYYY-MM-DD HH:MM` in local time, then `**Me:** text`) as
    user turns with a UTC time, up to its `### AI answers` block; empty when the page holds none."""
    turns: list[tuple[str | None, list[str]]] = []
    when = None
    for line in body.splitlines():
        if m := _TURN_AT.fullmatch(line):
            when = (
                datetime.strptime(m[1], "%Y-%m-%d %H:%M")
                .astimezone(UTC)
                .strftime("%Y-%m-%dT%H:%M:%SZ")
            )
        elif line.startswith(_ME):
            turns.append((when, [line[len(_ME) :]]))
            when = None
        elif line.rstrip() == origin.AI_HEAD:
            break  # the AI's sentences after the turns are no part of a user turn
        elif turns:
            turns[-1][1].append(line)
    texts = [(w, "\n".join(t).rstrip("\n")) for w, t in turns]
    return tuple(memrec.Turn("user", _UNESCAPE_CHAT.sub("", t), w) for w, t in texts if t.strip())


def _page_text(body: str, title: str) -> str:
    """The page's words: the `# title` line and the Source header memwrite wrote are its own and
    go (with the escape in front of a header-like line); any other body stays whole."""
    text = body.removeprefix(f"# {title}\n\n") if body.startswith(f"# {title}\n") else body
    head, sep, rest = text.partition("\n\n")
    if sep and _SOURCE_HEAD.fullmatch(head):
        return _UNESCAPE_PAGE.sub("", rest.removesuffix("\n"))
    return text


def _claim_records(stage: Path) -> list[memrec.Record]:
    """The claims of the staged export's claims.jsonl, in its order."""
    cj = stage / "claims.jsonl"
    out = []
    for line in cj.read_text("utf-8").splitlines() if cj.is_file() else ():
        c = json.loads(line)
        since = _day(c.get("since"))
        out.append(
            memrec.Record(
                kind="claim",
                source_tool="keepfold",
                source_id=_clip(c["id"]),
                text=c["text"],
                kind_hint={"preferences": "preference", "goals": "goal", "profile": "profile"}.get(
                    c["page"], "other"
                ),
                origin="ai" if c["status"] == "guess" else "human",
                valid_from=since,
                time_source="world" if since else "none",
                expires=_day(c["until"]) if c.get("until") else None,
            )
        )
    return out


def _page_tags(f: dict) -> list[str]:
    tags = f.get("tags")
    return [t for t in tags if isinstance(t, str) and t.strip()] if isinstance(tags, list) else []


def _page_links(body: str) -> tuple[memrec.Link, ...]:
    return tuple(
        dict.fromkeys(memrec.Link(_clip(m[1])) for m in _LINK.finditer(body) if m[1].strip())
    )[: memrec.MAX_LINKS]


def _common_fields(f: dict, page_id: str, title: str, tags: list[str]) -> dict:
    """The record fields every kind of page shares."""
    return {
        "source_tool": "keepfold",
        "source_id": _clip(page_id),
        "title": title,
        "tags": tuple(dict.fromkeys(_clip(t, 128) for t in tags))[: memrec.MAX_TAGS],
        "tier_hint": "private" if f.get("private") is True else "normal",
    }


def _page_record(
    rel: str, kind: str, text: str, f: dict, page_id: str
) -> tuple[str, memrec.Record] | None:
    """(bucket, record) for one staged page, or None when memrec carries no such page. The
    bucket is "chat", "playbook" or "page"."""
    from keepfold.prime import PLAYBOOK_TAG
    from keepfold.vault import _split

    rel = logical(rel)
    chat = rel.startswith(CHAT_ARCHIVE + "/")
    if kind not in MEMREC_KINDS or not (chat or rel.startswith(Vault.KIND_DIRS[kind] + "/")):
        return None
    fm = _split(text)
    body = fm[3] if fm else text
    title = _clip(f.get("title") or page_id)
    day = _day(f.get("date")) if f.get("date") else None
    tags = _page_tags(f)
    common = _common_fields(f, page_id, title, tags)
    if chat and (turns := _chat_turns(body)):
        return "chat", memrec.Record(
            kind="chat",
            turns=turns,
            source_time=day,
            time_source="created" if day else "none",
            **common,
        )
    links = _page_links(body)
    steps = re.search(r"^## Steps\n(.*?)\n*^## ", body, re.MULTILINE | re.DOTALL)
    if kind == "note" and PLAYBOOK_TAG in tags and steps:
        common["tags"] = tuple(t for t in common["tags"] if t != PLAYBOOK_TAG)
        return "playbook", memrec.Record(kind="playbook", text=steps[1], links=links, **common)
    if (words := _page_text(body, title)).strip():
        return "page", memrec.Record(
            kind="page",
            text=words,
            links=links,
            valid_from=day,
            time_source="world" if day else "none",
            **common,
        )
    return None


def _chat_order(r: memrec.Record) -> tuple[str, str, str]:
    return (r.source_time or "", r.title, r.turns[0].text)


def _memrec(stage: Path, rows: list[tuple[str, str, str, dict, str]]) -> list[memrec.Record]:
    """The records of the staged export `stage`: claims (claims.jsonl, in its order), then pages,
    playbooks and chats, sorted by content so that no id Keepfold stamps decides the order."""
    buckets: dict[str, list[memrec.Record]] = {"page": [], "playbook": [], "chat": []}
    for row in rows:
        if got := _page_record(*row):
            buckets[got[0]].append(got[1])
    return [
        *_claim_records(stage),
        *sorted(buckets["page"], key=lambda r: r.source_id),
        *sorted(buckets["playbook"], key=lambda r: r.source_id),
        *sorted(buckets["chat"], key=_chat_order),
    ]


# ---- sealed exports -----------------------------------------------------------------

SEALED_SUFFIX = ".zip.age"


def check_sealed_dest(dest: Path, vault: Vault) -> Path:
    """The file a sealed export writes: DEST with `.zip.age` added (unless it already ends so),
    outside the vault, the Keepfold repo and any `exclude:` folder. A file already there is
    refused, never overwritten."""
    from keepfold import export_context

    p = Path(dest).expanduser()
    if not p.name.endswith(SEALED_SUFFIX):
        p = p.with_name(p.name + SEALED_SUFFIX)
    p = export_context.check_target(p, vault)
    if p.exists() or p.is_symlink():
        raise VaultError(
            "invalid_argument",
            f"{p} already exists; Keepfold never overwrites an "
            "export. Pick another name, or move that file away.",
        )
    return p


def export_sealed(
    vault: Vault,
    dest: Path,
    events: list[dict],
    now: datetime,
    passphrase: str,
    *,
    include_private: bool = False,
    plain_links: bool = False,
    fmt: str = "folder",
) -> dict:
    """`export` into one encrypted file (`check_sealed_dest`): a standard age file with a single
    scrypt passphrase stanza (`passphrase` passes `backupkeys.validate_passphrase`), holding a zip
    of the export. The plain export is built in a private folder under ~/.keepfold/tmp and
    removed in `finally`; the zip streams into the sealed file, which is renamed into place only
    when complete. No redaction key goes in. Returns `export`'s counts plus `dest`."""
    from keepfold import backup, seal
    from keepfold import backupkeys as bk

    out = check_sealed_dest(dest, vault)
    if fmt not in FORMATS:
        raise VaultError("invalid_argument", f"Format must be one of {', '.join(FORMATS)}.")
    pw = bk.validate_passphrase(passphrase)
    out.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix="export-", dir=backup.tmp_dir()))
    try:
        plain = stage / "out"
        got = export(
            vault,
            plain,
            events,
            now,
            include_private=include_private,
            plain_links=plain_links,
            fmt=fmt,
            staged=True,
        )
        with (
            seal.SealedWriter(out, [seal.ScryptRecipient(pw, seal.SCRYPT_LOG2N)]) as w,
            zipfile.ZipFile(w, "w", zipfile.ZIP_DEFLATED) as z,
        ):
            for p in sorted(plain.rglob("*")):
                if p.is_file():
                    z.write(p, p.relative_to(plain).as_posix())
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    return {**got, "dest": str(out)}


def _require_empty(dest: Path) -> None:
    if dest.exists() and (not dest.is_dir() or any(dest.iterdir())):
        raise VaultError(
            "invalid_argument",
            f"{dest} is not an empty folder. Open an export only into a new or empty folder.",
        )


def _require_sealed(src: Path) -> None:
    """Refuse a file that does not start with an age header."""
    from keepfold import seal

    try:
        with open(src, "rb") as f:
            head = f.read(len(seal.INTRO))
    except OSError as e:
        raise VaultError("invalid_argument", f"{src} cannot be read: {e}") from None
    if head != seal.INTRO:
        raise VaultError("invalid_argument", "This file is not an encrypted Keepfold export.")


def _vetted_members(z: zipfile.ZipFile, dest: Path) -> list[zipfile.ZipInfo]:
    """The members of a sealed export's zip, once every one passed `backup._check`, no name
    repeats, none is a backup's own and the total fits `backup.MAX_TOTAL` and the free disk."""
    from keepfold import backup

    infos = z.infolist()
    for i in infos:
        backup._check(i)
    names = [i.filename.rstrip("/").casefold() for i in infos]
    if len(set(names)) != len(names):
        raise backup._refuse("This export names one file twice, which Keepfold never unpacks.")
    if any(posixpath.normpath(n).startswith(backup.SEALED_DIR) for n in names):
        raise backup._refuse(
            "This export holds a Keepfold backup's own member, which "
            "an export never carries: it looks crafted."
        )
    total = sum(i.file_size for i in infos)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if total > backup.MAX_TOTAL or total >= shutil.disk_usage(dest.parent).free:
        raise backup._refuse(
            f"This export unpacks to {total >> 20:,} MB: more than "
            f"{dest.parent} has free or than Keepfold unpacks."
        )
    return infos


def _extract_member(z: zipfile.ZipFile, info: zipfile.ZipInfo, partial: Path) -> None:
    """Write one member under `partial`, refusing a path out of it or a Windows device name."""
    from keepfold import backup

    out = partial / info.filename
    if not out.resolve().is_relative_to(partial.resolve()) or any(
        ntpath.isreserved(x) for x in Path(info.filename).parts
    ):
        # CON, NUL.txt: a Windows device; refused on every OS so an export
        # that opens on Linux also opens on Windows
        raise backup._refuse(f"{info.filename[:200]!r} in this export is not a plain file name.")
    if info.is_dir():
        out.mkdir(parents=True, exist_ok=True)
        return
    out.parent.mkdir(parents=True, exist_ok=True)
    with z.open(info) as s, open(out, "xb") as d:
        shutil.copyfileobj(s, d)


def _unpack(z: zipfile.ZipFile, infos: list[zipfile.ZipInfo], dest: Path) -> None:
    """Unpack into a .partial folder beside `dest`, renamed when whole; removed on any failure."""
    partial = Path(tempfile.mkdtemp(prefix=f"{dest.name}.partial-", dir=dest.parent))
    try:
        for info in infos:
            _extract_member(z, info, partial)
        if dest.exists():
            dest.rmdir()
        os.replace(partial, dest)
    except BaseException:
        shutil.rmtree(partial, ignore_errors=True)
        raise


def open_sealed(src: Path, dest: Path, passphrase: str) -> Path:
    """Unpack the sealed export `src` into `dest`, a new or empty folder. The first bytes must be
    an age header; the whole file is verified (every chunk's tag) before a member is read, so a
    wrong passphrase gives `sealed_wrong_key` and a damaged or truncated file `sealed_damaged`,
    and nothing is written. Members go through `backup._check` (no absolute path, drive letter,
    `..`, symlink, oversize member or zip bomb), a name twice, and a `.keepfold-sealed/` member
    (a backup's own, never in an export) is refused. Unpacked into a .partial folder beside
    `dest`, renamed when whole; removed on any failure. No decrypted zip is written to disk."""
    from keepfold import seal

    src, dest = Path(src).expanduser().resolve(), Path(dest).expanduser().resolve()
    _require_empty(dest)
    _require_sealed(src)
    ident = [seal.ScryptIdentity(unicodedata.normalize("NFC", passphrase))]
    with seal.SealedReader(src, ident) as reader:
        while reader.read(1 << 22):  # every chunk's tag, before one byte is used
            pass
        reader.seek(0)
        try:
            z = zipfile.ZipFile(reader)
        except OSError, zipfile.BadZipFile:
            raise seal.damaged() from None
        with z:
            _unpack(z, _vetted_members(z, dest), dest)
    return dest
