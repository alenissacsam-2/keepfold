"""`keepfold verify-forgotten`: after a forget, check that no copy of a string is left in the
vault folder and the app home (~/.keepfold). Strictly read-only and offline.

- Every file is opened 'rb' only, and read in 1 MiB chunks that overlap by the longest pattern
  minus one byte. A .zip is read member by member and a .gz decompressed, both streaming. No live
  SQLite file is opened: FTS5 terms are prefix-compressed, so for each database that has an FTS5
  table the db and its -wal are copied into a temp folder, queried there (`mode=ro`), and the copy
  is deleted in `finally`.
- Forms searched: UTF-8, UTF-16LE, UTF-16BE and JSON-escaped (`\\uXXXX`, escaped quote and
  backslash), each for the NFC and the NFD spelling; ASCII letters match in either case. A
  phrase of two words or more is also searched in slug form (`ramesh-bhaiya`: how a page id and
  a file name carry it).
- The string is never put in a report, a message or an error: a report names the file, the form,
  the count and the byte offsets, never the bytes around a match. A file name that holds it is
  shown with the match replaced by `[match]`. Nothing here may print an exception's text (a
  SQLite error can quote a query).
- Not scanned, and said so in every report: see NOT_SCANNED.

The temp copy is the module's only write (outside the vault, deleted after); it has its line in
tests/test_vault_writes.py's ALLOWED, like the zotero, anki and hermes importers."""

from __future__ import annotations

import gzip
import io
import json
import os
import re
import shutil
import sqlite3
import tempfile
import unicodedata
import zipfile
import zlib
from pathlib import Path

from keepfold.textnorm import WORD_RE  # stdlib only: a Hindi word is one token

CHUNK = 1 << 20
MIN_LEN = 4
MAX_OFFSETS = 20
SKIP_HOME = {
    "models": "downloaded embedding models hold no user text",
    "gpu": "the GPU runtime pack holds no user text",
}
ENCRYPTED = b"age-encryption.org/v1"  # seal.INTRO, spelled out (no app import)
SQLITE = b"SQLite format 3\x00"
NOT_SCANNED = (
    "Git history of the vault: a forget does not rewrite it (the .git folder is left out).",
    "OS backups: File History, Time Machine, shadow copies and restore points.",
    "Cloud-sync version history and recycle bins (OneDrive, Dropbox, iCloud, Syncthing).",
    "Other apps' own copies: AI apps' chat histories, editors' caches and recent-file lists.",
    "The swap file, the pagefile and the hibernation file.",
    "Freed disk sectors: deleted files stay on the disk until they are overwritten.",
    "Archives inside archives, and the FTS5 index terms of a database inside an archive "
    "(its bytes are searched, its index is not queried).",
)


def _rx(text: str, codec: str) -> bytes:
    """`text` in `codec` as a regex: each ASCII letter matches in either case, nothing else."""
    parts = []
    for c in text:
        encs = sorted(
            {a.encode(codec) for a in {c.lower(), c.upper()} if c.isascii()} or {c.encode(codec)}
        )
        if len(encs) == 1:
            parts.append(re.escape(encs[0]))
            continue
        pairs = enumerate(zip(*encs, strict=True))
        i = next(k for k, (a, b) in pairs if a != b)  # the one byte that differs
        parts.append(
            re.escape(encs[0][:i])
            + b"["
            + re.escape(encs[0][i : i + 1])
            + re.escape(encs[1][i : i + 1])
            + b"]"
            + re.escape(encs[0][i + 1 :])
        )
    return b"".join(parts)


def _slug(text: str) -> str:
    """`text` as a page id carries it: ASCII, lower case, runs of other characters one `-`
    (`catalog.slugify` without its length cut; no app import here)."""
    t = text.replace("+", " plus ").replace("#", " sharp ").replace("&", " and ")
    t = unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", t).strip("-")


def forms(text: str) -> list[tuple[re.Pattern, str, int]]:
    """(regex, form label, match length) for each distinct way `text` can sit in a file."""
    seen: dict[bytes, tuple[str, int]] = {}
    spellings = {
        "": text,
        "NFC": unicodedata.normalize("NFC", text),
        "NFD": unicodedata.normalize("NFD", text),
    }
    for tag, t in spellings.items():
        for form, body, codec in (
            ("utf-8", t, "utf-8"),
            ("utf-16le", t, "utf-16-le"),
            ("utf-16be", t, "utf-16-be"),
            ("json", json.dumps(t)[1:-1], "ascii"),
            ("json", json.dumps(t, ensure_ascii=False)[1:-1], "utf-8"),
        ):
            seen.setdefault(_rx(body, codec), (f"{form} {tag}".strip(), len(body.encode(codec))))
    if "-" in (slug := _slug(text)):  # one word is no id of its own: its plain form covers it
        seen.setdefault(_rx(slug, "ascii"), ("slug", len(slug)))
    return [(re.compile(rx), label, n) for rx, (label, n) in seen.items()]


def _scan(fp, pats, longest: int) -> dict[str, list]:
    """{form: [count, [byte offsets]]} for the stream `fp`, a chunk at a time. A match that lies
    wholly in the overlap was already counted with the chunk before."""
    found: dict[str, list] = {}
    carry, base = b"", 0
    while chunk := fp.read(CHUNK):
        buf = carry + chunk
        for rx, label, _ in pats:
            for m in rx.finditer(buf):
                if m.end() > len(carry):
                    f = found.setdefault(label, [0, []])
                    f[0] += 1
                    if len(f[1]) < MAX_OFFSETS:
                        f[1].append(base + m.start())
        carry = buf[-(longest - 1) :] if longest > 1 else b""
        base += len(buf) - len(carry)
    return found


class _Run:
    """One scan: the patterns, what was seen, what was found."""

    def __init__(self, text: str, home: Path | None):
        self.text, self.home = text, home
        self.pats = forms(text)
        self.longest = max(n for _, _, n in self.pats)
        self.utf8 = [rx for rx, label, _ in self.pats if label.startswith(("utf-8", "slug"))]
        tokens = WORD_RE.findall(unicodedata.normalize("NFC", text))
        self.phrase = len(tokens) > 1  # then the index must hold the phrase, not just its words
        self.words = list(dict.fromkeys(tokens))
        self.found: list[dict] = []
        self.index_terms: list[dict] = []
        self.unreadable: list[dict] = []
        self.skipped: list[dict] = []
        self.files = self.size = self.gone = 0
        self.seen: set[str] = set()

    def show(self, rel: str) -> str:
        """`rel` as it may be printed: a match of the string in a name is replaced."""
        b = rel.encode("utf-8", "replace")
        for rx in self.utf8:
            b = rx.sub(b"[match]", b)
        return b.decode("utf-8", "replace")

    def note(self, where: list, place: str, rel: str, reason: str) -> None:
        where.append({"place": place, "path": self.show(rel), "reason": reason})

    def hit(self, place: str, rel: str, got: dict) -> None:
        for form, (count, offsets) in got.items():
            self.found.append(
                {
                    "place": place,
                    "path": self.show(rel),
                    "form": form,
                    "count": count,
                    "offsets": offsets,
                }
            )

    def stream(self, place: str, rel: str, fp) -> None:
        self.hit(place, rel, _scan(fp, self.pats, self.longest))

    def name(self, place: str, rel: str) -> None:
        if got := _scan(io.BytesIO(rel.encode("utf-8", "replace")), self.pats, self.longest):
            self.found.append(
                {
                    "place": place,
                    "path": self.show(rel),
                    "form": "file name",
                    "count": sum(c for c, _ in got.values()),
                    "offsets": [],
                }
            )

    # ---- one file -------------------------------------------------------------------------

    def file(self, place: str, root: str, path: str) -> None:
        rel = os.path.relpath(path, root).replace(os.sep, "/")
        key = os.path.normcase(os.path.abspath(path))
        if key in self.seen:
            return None
        self.seen.add(key)
        if os.path.islink(path):
            return self.note(self.skipped, place, rel, "symbolic link, not followed")
        self.name(place, rel)
        try:
            with open(path, "rb") as fp:
                head = fp.read(len(ENCRYPTED))
                fp.seek(0)
                self.files += 1
                self.size += os.fstat(fp.fileno()).st_size
                if head.startswith(ENCRYPTED):
                    return self.note(self.unreadable, place, rel, "encrypted")
                self._scan_contents(place, rel, path, fp)
            if head.startswith(SQLITE):
                self.fts(place, rel, path)
        except FileNotFoundError:
            self.gone += 1  # a lock or temp file that went away while the scan ran
        except PermissionError:
            self.note(self.unreadable, place, rel, "in use")
        except gzip.BadGzipFile, EOFError, zlib.error, zipfile.BadZipFile:
            self.note(self.unreadable, place, rel, "damaged")
        except OSError as e:
            self.note(
                self.unreadable,
                place,
                rel,
                "in use" if getattr(e, "winerror", 0) in (32, 33) else "unreadable",
            )

    def _scan_contents(self, place: str, rel: str, path: str, fp) -> None:
        """Stream the file by its extension: a zip per member, a gzip inflated, else raw."""
        low = path.lower()
        if low.endswith(".zip"):
            self.zip(place, rel, fp)
        elif low.endswith(".gz"):
            self.stream(place, rel, gzip.GzipFile(fileobj=fp))
        else:
            self.stream(place, rel, fp)

    def zip(self, place: str, rel: str, fp) -> None:
        with zipfile.ZipFile(fp) as z:
            for info in z.infolist():
                if info.is_dir():
                    continue
                member = f"{rel}::{info.filename}"
                self.name(place, member)
                if info.flag_bits & 0x1:
                    self.note(self.unreadable, place, member, "encrypted")
                    continue
                try:
                    with z.open(info) as m:
                        self.stream(place, member, m)
                except zlib.error, zipfile.BadZipFile, EOFError, NotImplementedError:
                    self.note(self.unreadable, place, member, "damaged")
                except RuntimeError:  # the zip module's word for a password-protected member
                    self.note(self.unreadable, place, member, "encrypted")

    # ---- FTS5 ----------------------------------------------------------------------------

    def fts(self, place: str, rel: str, path: str) -> None:
        """The index terms of each FTS5 table, queried in a copy of the database and its WAL."""
        if not self.words or not self._has_fts5(path):
            return
        tmp = tempfile.mkdtemp(prefix="keepfold-verify-")
        try:
            dst = os.path.join(tmp, "db")
            for suffix in ("", "-wal"):
                if os.path.exists(path + suffix):
                    _copy(path + suffix, dst + suffix)
            con = sqlite3.connect(Path(dst).as_uri() + "?mode=ro", uri=True)
            try:
                tables = [
                    n
                    for n, sql in con.execute(
                        "select name, sql from sqlite_master where type = 'table'"
                    )
                    if re.search(r"using\s+fts5\s*\(", sql or "", re.IGNORECASE)
                ]
                for t in tables:
                    if self._in_index(con, t):
                        self._index_term(place, rel, t)
                # the store's hot table is keyed by single words, so it cannot hold a phrase
                if not self.phrase and _hot_key(con, self.words[0]):
                    self._index_term(place, rel, "hot")
            finally:
                con.close()
        except sqlite3.Error:  # never its text: a message can quote a query
            self.note(self.unreadable, place, rel, "index could not be queried")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def _in_index(self, con: sqlite3.Connection, table: str) -> bool:
        """A phrase is checked as a phrase: its words alone are in most indexes, and a stale term
        of a deleted row is not a copy of the string."""
        if self.phrase:
            return _phrase(con, table, self.text)
        return _present(con, table, self.words[0])

    def _index_term(self, place: str, rel: str, table: str) -> None:
        self.index_terms.append(
            {"place": place, "path": self.show(rel), "table": table, "phrase": self.phrase}
        )

    def _has_fts5(self, path: str) -> bool:
        pat = [(re.compile(rb"using\s+fts5\s*\(", re.IGNORECASE), "fts5", 32)]
        for p in (path, path + "-wal"):
            if os.path.exists(p):
                with open(p, "rb") as fp:
                    if _scan(fp, pat, 32):
                        return True
        return False


def _copy(src: str, dst: str) -> None:
    shutil.copyfile(src, dst)  # into a fresh mkdtemp folder (0700), never the vault


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _phrase(con: sqlite3.Connection, table: str, text: str) -> bool:
    """Is `text` in the table's FTS5 index as a phrase: its words next to each other, in order,
    in a live row (the tokenizer applied). The whole text is one quoted phrase, so its own quotes
    and FTS operators are literal."""
    try:
        return bool(
            con.execute(
                f"select 1 from {_q(table)} where {_q(table)} match ? limit 1", (_q(text),)
            ).fetchone()
        )
    except sqlite3.Error:
        return False


def _present(con: sqlite3.Connection, table: str, word: str) -> bool:
    """Is `word` in the table's FTS5 index: as a live match (tokenizer applied), or as a term
    still in the index (a deleted row's term lives on until a merge)."""
    try:
        if con.execute(
            f"select 1 from {_q(table)} where {_q(table)} match ? limit 1", (_q(word),)
        ).fetchone():
            return True
    except sqlite3.Error:
        pass
    try:
        con.execute("drop table if exists temp.kfv")
        con.execute(f"create virtual table temp.kfv using fts5vocab(main, {_q(table)}, 'row')")
        return bool(
            con.execute(
                "select 1 from temp.kfv where term in (?, ?) limit 1", (word, word.casefold())
            ).fetchone()
        )
    except sqlite3.Error:
        return False


def _hot_key(con: sqlite3.Connection, word: str) -> bool:
    """Is `word` the key of an entry of the store's `hot` table (a word, or a prefix: `word*`)?"""
    try:
        keys = {k for w in (word, word.casefold()) for k in (w, w + "*")}
        return bool(
            con.execute(
                "select 1 from hot where word in (select value from json_each(?)) limit 1",
                (json.dumps(sorted(keys)),),
            ).fetchone()
        )
    except sqlite3.Error:
        return False


# ---- the walk --------------------------------------------------------------------------------


def _walk(run: _Run, place: str, root: Path, prune) -> None:
    def bad(e: OSError) -> None:
        rel = os.path.relpath(e.filename or str(root), root).replace(os.sep, "/")
        run.note(
            run.unreadable, place, rel, "in use" if isinstance(e, PermissionError) else "unreadable"
        )

    for d, dirs, files in os.walk(root, onerror=bad):
        keep = []
        for x in dirs:
            full = os.path.join(d, x)
            if x == ".git" or os.path.isjunction(full):
                continue
            if why := prune(full):
                run.note(run.skipped, place, os.path.relpath(full, root).replace(os.sep, "/"), why)
                continue
            keep.append(x)
        dirs[:] = keep
        for f in files:
            run.file(place, str(root), os.path.join(d, f))


def verify(root: Path, text: str, home: Path | None = None) -> dict:
    """Scan the vault folder `root` and the app home `home` (the code's own helper when None) for
    `text`, and return the report. Never reads outside them, never writes in them."""
    if home is None:
        from keepfold import brain_proto

        home = brain_proto.home()
    root = Path(root)
    run = _Run(text, home)
    home_key = os.path.normcase(os.path.abspath(home))

    def vault_prune(full: str) -> str | None:  # the app home is scanned (and pruned) on its own
        return (
            "scanned as the app home"
            if os.path.normcase(os.path.abspath(full)) == home_key
            else None
        )

    def home_prune(full: str) -> str | None:
        return SKIP_HOME.get(os.path.relpath(full, home).replace(os.sep, "/"))

    _walk(run, "vault", root, vault_prune)
    if home.is_dir():
        _walk(run, "home", home, home_prune)
    else:
        run.note(run.skipped, "home", ".", "the app home does not exist")
    found = bool(run.found or run.index_terms)
    return {
        "length": len(text),
        "found": run.found,
        "index_terms": run.index_terms,
        "unreadable": run.unreadable,
        "skipped": run.skipped,
        "scanned": {"files": run.files, "bytes": run.size, "vanished": run.gone},
        "not_scanned": list(NOT_SCANNED),
        "exit": 1 if found else 2 if run.unreadable else 0,
    }


def lines(rep: dict) -> list[str]:
    """The report as the CLI prints it. Never the string; never a byte around a match."""
    s = rep["scanned"]
    out = [
        f"Searched for a string of {rep['length']} characters (never shown, stored or logged), "
        f"in the vault folder and the app home.",
        f"Read {s['files']} files, {s['bytes'] / 1048576:.1f} MiB."
        + (f" {s['vanished']} went away while the scan ran." if s["vanished"] else ""),
    ]
    if rep["found"]:
        out += ["", f"Copies found ({len(rep['found'])}):"]
        for h in rep["found"]:
            at = f", at byte {', '.join(map(str, h['offsets']))}" if h["offsets"] else ""
            out.append(
                f"  [{h['place']}] {h['path']}: {h['form']}, "
                f"{h['count']} time{'s' * (h['count'] != 1)}{at}"
            )
    if rep["index_terms"]:
        out += ["", "Index (the full-text index still holds the text):"]
        out += [
            f"  [{t['place']}] {t['path']}: table {t['table']}, "
            + ("the phrase itself" if t["phrase"] else "the word")
            for t in rep["index_terms"]
        ]
    if rep["unreadable"]:
        out += ["", f"Could not read ({len(rep['unreadable'])}):"]
        out += [
            f"  [{u['place']}] {u['path']}: could not read: {u['reason']}"
            for u in rep["unreadable"]
        ]
    if rep["skipped"]:
        out += ["", "Skipped:"] + [
            f"  [{k['place']}] {k['path']}: {k['reason']}" for k in rep["skipped"]
        ]
    out += ["", "Not scanned (this check cannot see these):"] + [
        f"  - {x}" for x in rep["not_scanned"]
    ]
    code = rep["exit"]
    return out + [
        "",
        "Copies of this string remain in the places above."
        if code == 1
        else f"Not a clean result: {len(rep['unreadable'])} place(s) could not be read, and "
        "nothing was found in the rest."
        if code == 2
        else "No copy of this string in these places.",
    ]
