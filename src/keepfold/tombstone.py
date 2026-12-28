"""What a forget leaves behind so nothing brings the text back. Fingerprints only,
never the text: an entry is a prefix and an HMAC-SHA256 (24 hex), under the user's redaction
key, of the sha256 of casefolded, NFKC-normalised word tokens (`_TOK`: punctuation and spacing
ignored). A plain hash of a short phrase, such as a name, could be confirmed by guessing;
without the key it cannot.

- `a<k>:` / `o<k>:` a phrase of k words, swept from any text (`a`: chats too; `o`: not from
  chats, as `forget._texts` keeps short, common phrases out of them), and `w:` each of their
  words, so text without one is passed by unhashed (every event read redacts);
- `l:` a whole line (a forgotten page's month-page lines, a file's origin);
- `s:` the sha an imported page carries in its header (the same item again is skipped);
- `c:` a chat (`<source>:<id>`), `h:` a host (a domain covers its subdomains);
- `p:` a page that went whole (its vault path), `k:` a claim line (`<page>^<id>`): a restore
  takes them out again (`forget.reapply`);
- `i:` a forgotten page's id, which events, pages and caches name it by: redacted whole and in
  its link forms (`[[id]]`, `<folder>/<id>`, `<kind> <id>`). No string is exempt as "an id":
  a slug of forgotten words (`royal-enfield`) is text like any other.

The matching ignores what is no part of a word (ZWNJ, ZWJ, soft hyphen) and reads the old
Malayalam chillu sequences as the atomic letters, for matching only: the stored text keeps its
own characters. Page text (`lines=True`) never matches across a newline. REDACT_LOGIC is bumped
whenever the matching changes, so files recorded clean (`clean`) are looked at again.

This device keeps a record of each vault's ledger under ~/.keepfold/redact-ledger/<vault_id>.jsonl
(`mirror`, `mirrored`: the same events, fingerprints only, one atomic write under the vault
lock), so a backup restored after the vault was lost still gets the ledger applied
(`backup.restore` replays the record of the zip's vault_id).

The ledger is the source of truth: each forget appends `redact` events (session SESSION, so
they sit in events/YYYY/MM/redact.jsonl, read alone and cheaply) holding only the fingerprints,
the key's id and the forget's scope. It syncs and is backed up with the vault. Every event
reader honours it (EventLog.iter_events redacts what it serves); restore copies in the ledger of
the vault it is restored beside and re-applies it, and the app's periodic pass re-applies a
ledger another device wrote (`forget.reapply_due`). An early plain-hash tombstones.json (never
in a release) is not read; the next forget deletes it.

The key (KEY_BYTES random bytes) lives outside the vault, in the OS credential store (`credstore`,
name `redaction-keys`: Windows Credential Manager, the macOS Keychain or the Linux Secret
Service), or in `key_file()` where none is usable (a headless server); one entry may hold
several keys, oldest first: a device that lacked the key mints its own at its first forget, and
a device then needs every key the ledger names. The file is wrapped with DPAPI on Windows
(the user's account); elsewhere it is mode 0o600 in a 0o700 folder. A key file next to an OS
store (from before the store was used, a restore, a second device) is joined into the store,
store first, and renamed `<file>.migrated` once the store holds the union, read back; never
deleted, never renamed on a failure (`_read_keys`). The key reaches the user's other devices only
inside an encrypted backup, export or sync, never in the vault in the clear: `export_keys` and
`import_keys` are their interface.

A device without a key the ledger names refuses every import (`load` raises key_missing): it
cannot tell a forgotten phrase, and an import would bring it back into pages and events, and
from there to every synced copy, where nothing could tell it apart later. Waiting for the key
costs only time. Reads still work: events it cannot check are served as stored, with a warning.
A key that is gone for good (a dead laptop, a Windows reinstall that broke DPAPI) must not lock
imports for ever: `retire` (`keepfold retire-key <id>`) appends a ledger event that names it, and
`of` then leaves it out of `missing`. It costs one thing: phrases forgotten under that key can
come back through an import. A restore is never refused for a key the zip's own ledger names:
those forgets were swept before the zip was written (`backup.restore` warns); it is refused only
for a forget newer than the zip, copied in from the vault beside it, that names a key this
device lacks.

Every import path asks first: `chats.import_export` and `chat_import` (turns), `sources.run`
(items), `browse.store.ingest` (visits). `forget` writes it (`add`) from the same sets it sweeps.
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import time
import unicodedata
from collections.abc import Callable, Iterable
from pathlib import Path

from keepfold import atomic, credstore
from keepfold.vault import ID_RE, Vault, VaultError, logical

log = logging.getLogger(__name__)

OLD_FILE = (
    ".keepfold/tombstones.json"  # an early version's plain hashes: deleted by the next forget
)
SESSION = KIND = "redact"
MARK = "[forgotten]"  # forget.MARK
KEY_BYTES = 32
KID = re.compile(r"[0-9a-f]{16}")  # the shape of key_id()
MISSING = (
    "This vault's forget list is locked with a key this device does not have, so "
    "Keepfold will not import here: an import could bring forgotten text back. Import on "
    "the device where you forgot it. If that key is gone for good, run `keepfold "
    "retire-key <id>` (the keys it lacks: {ids}); then phrases forgotten under that key "
    "can come back through an import."
)
# event fields a redaction keeps as written: the ids levels, voids and the review fold over, at
# any depth (a payload's `concept` too) ...
FOLD = frozenset(
    {
        "kind",
        "ref",
        "object",
        "also",
        "problem",
        "mistakes",
        "targets_mistakes",
        "concept",
        "assessment",
        "claim",
    }
)
# ... and at the top the server-stamped fields and the event's place
KEEP = FOLD | {
    "id",
    "ts",
    "day",
    "session",
    "mode",
    "source",
    "actor",
    "schema",
    "predicted_p",
    "grader",
}
# letters, digits, and the combining marks of the scripts Keepfold reads (Indic with Meitei Mayek,
# Arabic, Thai)
_TOK = re.compile(
    r"[\w\u0300-\u036f\u064b-\u065f\u0900-\u0963\u0966-\u0dff"
    r"\uaaeb-\uaaef\uaaf5\uaaf6\uabe3-\uabea\uabec\uabed\u0e00-\u0e7f\u200c\u200d\u00ad]+"
)
_SIZED = re.compile(r"([ao])(\d{1,4}):")
# a page named by id: `[[id]]`, `[[id|label]]`, `[[folder/id#part]]`, `<folder>/<id>(.md)` and
# `<kind> <id>` (as session notes name it); the id is the one group that matched
_PID = r"([a-z0-9][a-z0-9.-]{0,80})"
_ROOM_FOLDERS = (*Vault.ROOM_DIRS.values(), Vault.ROOM_CHATS)  # the rooms layout's folders
LINK = re.compile(
    rf"\[\[(?:[\w-]+/){{0,2}}{_PID}(?:[#|][^\]\n]*)?\]\]"
    rf"|(?<![\w.-])(?:{'|'.join(Vault.KIND_DIRS.values())}|archive/chats|{'|'.join(_ROOM_FOLDERS)})"
    rf"/{_PID}(?:\.md)?(?![\w-])"
    rf"|(?<![\w-])(?:{'|'.join(Vault.KIND_DIRS)}) {_PID}(?![\w-])"
)
# bump when matching changes (the tokenizer, `_norm`, what an entry covers): the files recorded
# clean (`clean`) are then looked at again
REDACT_LOGIC = 4  # 4: a page named by its room folder (4-knowledge/concepts/x)
RESTAT_S = 2.0  # a vault's ledger is trusted this long in a process (events.RESTAT_S)
_LEDGER: dict[Path, tuple[float, list[dict]]] = {}
# ~/.keepfold: {vault folder: [ledger digest, {event file: stat key}]}, the event files this
# device found holding nothing forgotten, so every read need not look again
CLEAN = "redact-clean.json"
_CLEAN: dict[Path, tuple[tuple, dict]] = {}
_KEYS: dict[Path, tuple[tuple, tuple[bytes, ...]]] = {}
_OF: dict[tuple, Tombstone] = {}


# Malayalam: the old way to write a chillu (consonant, virama, ZWJ) is the atomic letter's twin
_CHILLU = {
    chr(c) + chr(0x0D4D) + chr(0x200D): chr(a)
    for c, a in (
        (0x0D23, 0x0D7A),
        (0x0D28, 0x0D7B),
        (0x0D30, 0x0D7C),
        (0x0D32, 0x0D7D),
        (0x0D33, 0x0D7E),
        (0x0D15, 0x0D7F),
    )
}
_NOISE = {0x200C: None, 0x200D: None, 0x00AD: None}  # ZWNJ, ZWJ, soft hyphen: no part of a word


def _norm(t: str) -> str:
    """`t` as it is matched (never as it is stored): NFKC, case folded, the old chillu
    sequences as atomic letters, and no zero-width joiner, non-joiner or soft hyphen."""
    if t.isascii():  # NFKC changes nothing, and no joiner or chillu is in it
        return t.casefold()
    t = unicodedata.normalize("NFKC", t).casefold()
    if chr(0x0D4D) in t:
        for seq, atomic in _CHILLU.items():
            t = t.replace(seq, atomic)
    return t.translate(_NOISE)


def _d(text: str) -> bytes:
    """The unkeyed digest an entry is made from: in memory only, never written."""
    return hashlib.sha256(text.encode("utf-8", "replace")).digest()


def _mac(key: bytes, d: bytes) -> str:
    return hmac.digest(key, d, "sha256").hex()[:24]


def words(text: str) -> list[tuple[str, int, int]]:
    """(normalised word, start, end) of each word of `text`."""
    if text.isascii():  # case folding keeps the length, and nothing else needs normalising
        return [(m[0], m.start(), m.end()) for m in _TOK.finditer(text.lower())]
    return [(w, m.start(), m.end()) for m in _TOK.finditer(text) if (w := _norm(m[0]))]


def _bare_host(host: str) -> str:
    """`host` lower-cased, without a trailing dot or a leading `www.`."""
    return host.lower().rstrip(".").removeprefix("www.")


def _line(text: str) -> bytes:
    return _d(" ".join(w for w, _, _ in words(text)))


# ---- the key ----------------------------------------------------------------------------------

NAME = "redaction-keys"  # the keys' name in `credstore`


def key_file() -> Path:
    """The file the keys lived in before the OS store was used, and live in when none is usable."""
    return credstore.file_path(NAME)


def key_id(key: bytes) -> str:
    """A name for `key` that the ledger may carry: it tells nothing about the key."""
    return hmac.digest(key, b"keepfold redaction key id", "sha256").hex()[:16]


_seal = credstore.seal  # the file's wrapping (DPAPI on Windows), for `_mint`


def _parse(raw: bytes | None, where: str) -> tuple[bytes, ...]:
    """The keys in `raw`, oldest first; () for None. VaultError when it is damaged: it is then
    never replaced, so no key is lost."""
    if raw is None:
        return ()
    if not raw or len(raw) % KEY_BYTES:
        raise VaultError(
            "key_unreadable",
            f"The redaction key in {where} is damaged; Keepfold leaves it as it is.",
        )
    return tuple(raw[i : i + KEY_BYTES] for i in range(0, len(raw), KEY_BYTES))


def _store_keys(ks: Iterable[bytes]) -> None:
    """`ks` into the OS credential store, read back and compared: VaultError unless it holds
    exactly them."""
    raw = b"".join(ks)
    credstore.put(NAME, raw)
    if credstore.get(NAME) != raw:
        raise VaultError(
            "key_unreadable", f"{credstore.backend()} did not keep the redaction keys."
        )


LOCK_WAIT_S = 10.0


@contextlib.contextmanager
def _locked():
    """The OS lock (a byte-range lock on Windows, flock elsewhere) on a file in the keys folder,
    held around every read-modify-write of an OS store, so two processes (or threads) never
    each read the store, add a key, and write over the other's. Waits LOCK_WAIT_S, then
    VaultError."""
    lock = key_file().parent / ".keys.lock"
    lock.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(lock, os.O_RDWR | os.O_CREAT, 0o600)  # not inherited by children
    deadline = time.monotonic() + LOCK_WAIT_S
    try:
        while True:
            try:
                if os.name == "nt":
                    import msvcrt

                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() > deadline:
                    raise VaultError(
                        "key_unreadable",
                        "Another Keepfold process has held the "
                        "redaction keys for too long; try again in a moment.",
                    ) from None
                time.sleep(0.02)
        yield
    finally:
        os.close(fd)  # closing releases the lock


def _read_keys() -> tuple[bytes, ...]:
    """The keys, oldest first; () when there is none. With an OS store they live there; a
    key file this device still has (from before the store was used, or one a restore or a second
    device brought) is joined to them, store first, and renamed `<file>.migrated` once the store
    holds them (read back, compared). A failure leaves the file where it is and keeps using it.
    VaultError when what holds the keys cannot be read: it is then never replaced."""
    if credstore.is_file():
        return _parse(credstore.get(NAME), str(key_file()))
    if not key_file().exists():
        return _parse(credstore.get(NAME), credstore.backend())
    with _locked():  # the store and the file are read again inside: another process may have
        return _join()  # moved the file in while this one waited


def _join() -> tuple[bytes, ...]:
    held = _parse(credstore.get(NAME), credstore.backend())
    f = credstore.FileStore()
    try:
        old = _parse(f.get(NAME), str(key_file()))
    except VaultError as e:
        if not held:
            raise
        log.warning("%s", e)  # the store's keys are enough to go on with
        return held
    if not old:
        return held
    union = (*held, *(k for k in old if k not in held))
    try:
        if union != held:
            _store_keys(union)
    except VaultError as e:
        log.warning("%s Keepfold keeps using %s.", e, key_file())
    else:
        f.migrated(NAME)
    return union


def _write_keys(keys: Iterable[bytes]) -> None:
    """`keys` saved. An OS store keeps them joined to those it holds already (read again under
    the lock), so a key another process added is never dropped."""
    keys = tuple(keys)
    if credstore.is_file():
        credstore.put(NAME, b"".join(keys))
    else:
        with _locked():
            held = _parse(credstore.get(NAME), credstore.backend())
            _store_keys((*held, *(k for k in keys if k not in held)))
    _KEYS.clear()


def keys() -> tuple[bytes, ...]:
    """This device's redaction keys, oldest first. The key file is read again only when it
    changed; an OS store, which cannot be watched, at most every RESTAT_S (an empty answer
    too, so a device with no key yet does not ask the store on every call)."""
    p = key_file()
    if credstore.is_file():
        try:
            st = p.stat()
            sig = (st.st_mtime_ns, st.st_size, st.st_ino)
        except OSError:
            return ()
    else:
        sig = (id(credstore.current()), int(time.monotonic() / RESTAT_S))
    if (got := _KEYS.get(p)) and got[0] == sig:
        return got[1]
    ks = _read_keys()
    _KEYS[p] = (sig, ks)
    return ks


_NEW_FILE = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)


def _write_synced(fd: int, make_data: Callable[[], bytes]) -> None:
    """Write `make_data()` to the open descriptor `fd` (closed here) and flush it to disk."""
    with os.fdopen(fd, "wb") as f:
        f.write(make_data())
        f.flush()
        os.fsync(f.fileno())


def _place_key_file(tmp: Path, p: Path) -> None:
    """Link the key file `tmp` to `p`, which may already exist (then it stays)."""
    try:
        os.link(tmp, p)
    except FileExistsError:
        pass
    except OSError:  # a file system without hard links: created in place with O_EXCL, so an
        # existing key is never overwritten, whatever else runs. Honest limit: a crash (power
        # loss) between the create and the end of the write leaves a short file, which reads
        # as damaged and is never replaced (`_read_keys`): the owner restores or deletes it
        try:
            fd = os.open(p, _NEW_FILE, 0o600)
        except FileExistsError:
            return
        try:
            _write_synced(fd, tmp.read_bytes)
        except BaseException:  # a failed write: nothing half written stays
            p.unlink(missing_ok=True)
            raise


def _mint() -> bytes:
    """A first key for this device: written beside the file and linked into place, so two
    first forgets at once keep one key, which both then use."""
    p = key_file()
    p.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = p.with_name(f".{p.name}.{secrets.token_hex(4)}.tmp")
    fd = os.open(tmp, _NEW_FILE, 0o600)
    try:
        _write_synced(fd, lambda: _seal(secrets.token_bytes(KEY_BYTES)))
        _place_key_file(tmp, p)
    finally:
        tmp.unlink(missing_ok=True)
    _KEYS.clear()  # with an OS store the file is joined into it (`_read_keys`) when read next
    return keys()[-1]


def _newest_key() -> bytes:
    """This device's newest key; a first one is minted when it has none."""
    ks = keys()
    return ks[-1] if ks else _mint()


def export_keys() -> bytes:
    """Every key of this device, raw, for an encrypted backup, export or sync to carry inside its
    encryption. Never write it anywhere in the clear."""
    return b"".join(keys())


def import_keys(raw: bytes) -> list[str]:
    """Keys from another device of the user's (export_keys' bytes) added to this device's; the
    ids of all it now holds."""
    if not raw or len(raw) % KEY_BYTES:
        raise VaultError("invalid_argument", "These are not Keepfold redaction keys.")
    have = keys()
    new = [k for i in range(0, len(raw), KEY_BYTES) if (k := raw[i : i + KEY_BYTES]) not in have]
    if new:
        _write_keys([*have, *new])
    return [key_id(k) for k in keys()]


# ---- the tombstone ----------------------------------------------------------------------------


def _merge_spans(spans: list[tuple[int, int]]) -> list[list[int]]:
    """`spans` sorted, with the overlapping ones ("Royal Enfield", "Enfield Hunter") as one."""
    runs: list[list[int]] = []
    for a, b in sorted(spans):
        if runs and a <= runs[-1][1]:
            runs[-1][1] = max(runs[-1][1], b)
        else:
            runs.append([a, b])
    return runs


class Tombstone:
    """The ledger's fingerprints under this device's `keys`; `missing`, the ids of the keys the
    ledger names that this device lacks."""

    def __init__(
        self, entries: Iterable[str] = (), keys: Iterable[bytes] = (), missing: Iterable[str] = ()
    ):
        self.entries = frozenset(entries)
        self.keys = tuple(keys)
        self.missing = frozenset(missing)
        # an entry whose size part is not digits (a damaged or foreign one) is skipped
        sized = [m for e in self.entries if (m := _SIZED.match(e))]
        self.sizes = {s: sorted({int(m[2]) for m in sized if m[1] == s}) for s in "ao"}
        self._ids = any(e.startswith("i:") for e in self.entries)
        self.ident = (self.entries, tuple(map(key_id, self.keys)))  # no key in it
        # the words of forgotten phrases (`w:` entries) and the words known to be none of them,
        # as they are met: most text holds none, and is passed by without a phrase hash
        self._hot: set[str] = set()
        self._cold: set[str] = set()
        self._words = any(e.startswith("w:") for e in self.entries)
        self._kept: dict[tuple[str, bool], bool] = {}  # dict keys (a few, met again and again)
        self._seen: dict[tuple[str, str], bool] = {}  # phrase windows already asked about
        self._digest: str | None = None  # `clean`'s name for this ledger and keys

    def __bool__(self) -> bool:
        return bool(self.entries and self.keys)

    def has(self, prefix: str, d: bytes) -> bool:
        """Does the ledger hold an entry of kind `prefix` for the digest `d`, under any key?"""
        return any(f"{prefix}:{_mac(k, d)}" in self.entries for k in self.keys)

    def _warm(self, ws: set[str]) -> bool:
        """Does any of the normalised words `ws` belong to a forgotten phrase?"""
        for w in ws - self._cold - self._hot:
            (self._hot if self.has("w", _d(w)) else self._cold).add(w)
        return not ws.isdisjoint(self._hot)

    def redact(self, text: str, chat: bool = False, lines: bool = False) -> str:
        """`text` with each forgotten phrase and each forgotten page id (whole, or in a link
        form) replaced by MARK (`chat`: only the phrases a chat may lose). A slug is text like
        any other: `royal-enfield` holds the phrase "Royal Enfield". `lines`: page text, where
        a phrase never runs across a newline, so a frontmatter `---` or a bullet is not eaten."""
        if not text or not self.keys:
            return text
        if lines and "\n" in text:
            return "\n".join(self.redact(s, chat) for s in text.split("\n"))
        if self._ids and ID_RE.fullmatch(text) and self.has("i", _d(text)):
            return MARK
        spans = self._id_spans(text) if self._ids else []
        if any(self.sizes.values()):
            spans += self._whole_ids(text, self._phrase_spans(text, chat))
        if not spans:
            return text
        runs = _merge_spans(spans)
        if ID_RE.fullmatch(text) and any(
            not any(a <= s and e <= b for a, b in runs) for _, s, e in words(text)
        ):
            return text  # a live id that also holds other words (`farah-siddiqui-sessions`)
        for a, b in reversed(runs):
            text = text[:a] + MARK + text[b:]
        return text

    def holds(self, text: str, chat: bool = False) -> bool:
        """Does `text` (a page id: its dashes part the words) hold a forgotten phrase? The page
        whose id does is renamed by a forget (`forget.sweep._moves`)."""
        return bool(self.keys and any(self.sizes.values()) and self._phrase_spans(text, chat))

    @staticmethod
    def _whole_ids(text: str, spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
        """`spans` without those that lie inside the id of a link or a path in `text` and do
        not cover all of it: `[[farah-siddiqui-sessions]]` is a live page's link, however many
        forgotten words its id holds (a forgotten page's own id is caught by `_id_spans`)."""
        if not spans:
            return spans
        ids = [m.span(g) for m in LINK.finditer(text) for g in (1, 2, 3) if m.group(g)]
        return [s for s in spans if not any(p[0] <= s[0] and s[1] <= p[1] and s != p for p in ids)]

    def _id_spans(self, text: str) -> list[tuple[int, int]]:
        return [
            m.span()
            for m in LINK.finditer(text)
            if self.has("i", _d(next(g for g in m.groups() if g).removesuffix(".md")))
        ]

    def _phrase_spans(self, text: str, chat: bool) -> list[tuple[int, int]]:
        # `words`' words in one call: ASCII needs no NFKC, and NUL keeps them apart through it
        if self._words and not self._warm(
            set(_TOK.findall(text.lower()))
            if text.isascii()
            else set(_norm("\0".join(_TOK.findall(text))).split("\0"))
        ):
            return []
        ws = words(text)
        runs = self._hot_runs(ws)
        spans: list[tuple[int, int]] = []
        for scope in "a" if chat else "ao":
            for k in self.sizes[scope]:
                spans += self._window_spans(ws, runs, f"{scope}{k}", k)
        return spans

    def _hot_runs(self, ws: list[tuple[str, int, int]]) -> list[tuple[int, int]]:
        """(first, end) indexes of the runs of words that each belong to some forgotten phrase:
        a phrase lies inside one."""
        runs, a = [], None
        for i, (w, _, _) in enumerate(ws):
            if not self._words or w in self._hot:
                a = i if a is None else a
            elif a is not None:
                runs.append((a, i))
                a = None
        if a is not None:
            runs.append((a, len(ws)))
        return runs

    def _window_spans(
        self, ws: list[tuple[str, int, int]], runs: list[tuple[int, int]], prefix: str, k: int
    ) -> list[tuple[int, int]]:
        """The text spans of the forgotten phrases of `k` words (entry kind `prefix`) in `runs`."""
        return [
            (ws[i][1], ws[i + k - 1][2])
            for lo, hi in runs
            for i in range(lo, hi - k + 1)
            if self._phrase(prefix, " ".join(w for w, _, _ in ws[i : i + k]))
        ]

    def _phrase(self, prefix: str, phrase: str) -> bool:
        """Is `phrase` (normalised words) a forgotten one of kind `prefix`? Asked again and
        again of the same few windows (a log full of one topic), so remembered."""
        if (hit := self._seen.get((prefix, phrase))) is None:
            if len(self._seen) > 50_000:
                self._seen.clear()
            hit = self._seen[prefix, phrase] = self.has(prefix, _d(phrase))
        return hit

    def scrub(self, v, chat: bool = False):
        """`v` (JSON) with each string redacted and a dict entry keyed by a forgotten phrase
        dropped; FOLD values (the ids the levels fold over) stay as they are."""
        if isinstance(v, str):
            return self.redact(v, chat)
        if isinstance(v, list):
            return [self.scrub(x, chat) for x in v]
        if isinstance(v, dict):
            return {
                k: x if k in FOLD else self.scrub(x, chat)
                for k, x in v.items()
                if self._key(k, chat)
            }
        return v

    def _key(self, k: str, chat: bool) -> bool:
        """Is dict key `k` kept (no forgotten phrase in it)?"""
        if (ok := self._kept.get((k, chat))) is None:
            ok = self._kept[k, chat] = self.redact(k, chat) == k
        return ok

    def event(self, ev: dict) -> dict:
        """An event as every reader gets it: a copy, its text redacted (KEEP stays); a ledger
        event as it is."""
        if not self or ev.get("kind") == KIND:
            return dict(ev)
        return {k: v if k in KEEP else self.scrub(v) for k, v in ev.items()}

    def line(self, text: str) -> bool:
        """Is this whole line (a month page's) or origin (a file's path) forgotten?"""
        return self.has("l", _line(text))

    def sha(self, sha: str) -> bool:
        """Is this imported page's header sha forgotten (the same item again is skipped)?"""
        return self.has("s", _d(sha))

    def chat(self, source: str, cid: str) -> bool:
        """Is this chat (`<source>:<id>`) forgotten?"""
        return self.has("c", _d(f"{source}:{cid}"))

    def host(self, host: str) -> bool:
        """Is this host, or a domain above it, forgotten?"""
        parts = _bare_host(host or "").split(".")
        return any(
            self.has("h", _d(".".join(parts[i:]))) for i in range(len(parts)) if parts[i:] != [""]
        )

    def page(self, rel: str) -> bool:
        """Is the page at this vault path forgotten whole? A page is named by its legacy path
        (`logical`), so a forget made on a device with the other folder layout finds it; an entry
        under the path as written (an older one) counts too."""
        return self.has("p", _d(logical(rel))) or self.has("p", _d(rel))

    def claim(self, page: str, cid: str) -> bool:
        """Is this claim line (`<page>^<id>`) forgotten?"""
        return self.has("k", _d(f"{page}^{cid}"))


# ---- the ledger -------------------------------------------------------------------------------


def ledger(vault: Vault) -> list[dict]:
    """The vault's `redact` events (trusted RESTAT_S in this process; `add` reads again)."""
    from keepfold.events import EventLog

    now, root = time.monotonic(), vault.root
    if (got := _LEDGER.get(root)) and now - got[0] < RESTAT_S:
        return got[1]
    evs = [e for e in EventLog(vault).iter_events(session=SESSION) if e.get("kind") == KIND]
    _LEDGER[root] = (now, evs)
    return evs


def refresh(vault: Vault) -> None:
    """After ledger events another device wrote were added to the log (sync): drop the cached
    ledger so the next read sees them, and add them to this device's record of it (`mirror`)."""
    _LEDGER.pop(vault.root, None)
    mirror(vault)


def names(payloads: Iterable[dict]) -> tuple[set[str], set[str]]:
    """(the key ids the ledger `payloads` name, those they retire): only strings shaped like a
    key id count, so an event with no key, or a made-up one, locks nothing."""
    named, retired = set(), set()
    for p in payloads:
        if isinstance(k := p.get("key"), str) and KID.fullmatch(k):
            named.add(k)
        if isinstance(r := p.get("retired"), list):
            retired |= {x for x in r if isinstance(x, str) and KID.fullmatch(x)}
    return named, retired


def of(events: Iterable[dict]) -> Tombstone:
    """The tombstone of ledger `events` under this device's keys (an unreadable key file: none),
    the same object while both are unchanged."""
    evs = {
        e["id"]: e["payload"]
        for e in events
        if e.get("kind") == KIND
        and isinstance(e.get("id"), str)
        and isinstance(e.get("payload"), dict)
    }
    try:
        ks = keys()
    except VaultError as e:
        log.warning("%s", e)
        ks = ()
    ck = (tuple(sorted(evs)), ks)
    if (t := _OF.get(ck)) is None:
        have = set(map(key_id, ks))
        named, retired = names(evs.values())
        t = Tombstone(
            (
                x
                for p in evs.values()
                if isinstance(fp := p.get("fp"), list)
                for x in fp
                if isinstance(x, str)
            ),
            ks,
            named - have - retired,
        )
        if len(_OF) > 16:
            _OF.clear()
        _OF[ck] = t
    return t


def clean(root: Path, tomb: Tombstone, files: dict | None = None) -> dict:
    """The event files of the vault at `root` this device found holding nothing `tomb` takes
    ({path: stat key}, so a changed file is looked at again), from CLEAN in ~/.keepfold (per
    device, like the keys); with `files`, recorded as those. Lost or damaged: {}."""
    p = Path.home() / ".keepfold" / CLEAN
    if tomb._digest is None:  # the ledger and keys it was made under, in no particular order,
        # and the matching logic's version: a fix to it makes every file be looked at again
        tomb._digest = hashlib.sha256(
            "\n".join([f"logic{REDACT_LOGIC}", *sorted(tomb.entries), *tomb.ident[1]]).encode()
        ).hexdigest()[:24]
    try:
        st = p.stat()
        sig = (st.st_mtime_ns, st.st_size)
        data = (
            got[1] if (got := _CLEAN.get(p)) and got[0] == sig else json.loads(p.read_text("utf-8"))
        )
        _CLEAN[p] = (sig, data)
    except OSError, ValueError:
        data = {}
    if not isinstance(data, dict):
        data = {}
    if files is None:
        rec = data.get(str(root))
        return (
            rec[1]
            if (
                isinstance(rec, list)
                and len(rec) == 2
                and rec[0] == tomb._digest
                and isinstance(rec[1], dict)
            )
            else {}
        )
    data = {**data, str(root): [tomb._digest, files]}
    p.parent.mkdir(parents=True, exist_ok=True)
    atomic.replace(p, json.dumps(data))
    return files


def load(vault: Vault) -> Tombstone:
    """The vault's tombstone, for an import to ask first; VaultError(key_missing) when the
    ledger names a key this device lacks (see the top)."""
    t = of(ledger(vault))
    if t.missing:
        raise VaultError("key_missing", MISSING.format(ids=", ".join(sorted(t.missing))))
    return t


def applicable(events: Iterable[dict], tomb: Tombstone) -> set[str]:
    """The ids of the ledger `events` this device can apply: those under a key it holds or that
    was retired, or under none."""
    return {
        e["id"]
        for e in events
        if isinstance(e.get("payload"), dict) and not names([e["payload"]])[0] & tomb.missing
    }


def read(vault: Vault) -> Tombstone:
    """The vault's tombstone for a read (chat text served, a digest, a harvest): never raises.
    On a device that lacks a key the ledger names it redacts by the keys it has, so reads
    still work; only an import must refuse (`load`)."""
    return of(ledger(vault))


def leave_out(vault: Vault, args: dict, keep: Iterable[str] = ()) -> tuple[dict, bool]:
    """A write tool's `args` with forgotten text redacted (the importers' matcher, the same
    placeholder), the keys in `keep` (ids, kinds, ops) as they are; (args, whether any text went).
    Only an AI app's writes go through this: the owner's own (CLI, the app, the hook) are kept."""
    if not (tomb := read(vault)):
        return args, False
    out = {k: v if k in keep else tomb.scrub(v) for k, v in args.items()}
    return out, out != args


def lost(vault: Vault) -> list[str]:
    """The ids of the keys the ledger names that this device lacks and nobody retired."""
    return sorted(of(ledger(vault)).missing)


def retire(vault: Vault, ids: Iterable[str]) -> list[str]:
    """Give up on keys that are gone for good: one ledger event (scope `retire`, no fingerprints,
    this device's newest key, one minted when it has none) names them, so imports are no longer
    refused for them. Only ids the ledger names and this device lacks count; VaultError
    (invalid_argument) when one is not among them. The ids retired."""
    from keepfold import forget
    from keepfold.events import EventLog

    _LEDGER.pop(vault.root, None)
    ids, gone = sorted(set(ids)), lost(vault)
    if bad := [i for i in ids if i not in gone]:
        raise VaultError(
            "invalid_argument",
            f"The forget list does not need {', '.join(bad)}. "
            f"The keys it lacks: {', '.join(gone) or 'none'}.",
        )
    if not ids:
        return []
    key = _newest_key()
    ev = EventLog(vault).append(
        session=SESSION,
        kind=KIND,
        source="self",
        fields={"payload": {"fp": [], "key": key_id(key), "scope": "retire", "retired": ids}},
    )
    _LEDGER.pop(vault.root, None)
    forget.mark_applied(vault, [ev["id"]])  # nothing to sweep for it
    mirror(vault)
    return ids


def add(vault: Vault, entries: Iterable[tuple[str, bytes]], scope: str = "phrases") -> int:
    """`entries` (`phrases`, `lines`, ...: digests in memory) keyed under this device's newest
    key, one minted when it has none, and appended to the ledger as one `redact` event with
    `scope` (what the forget took: page, line, browse); those the ledger holds already are not
    written again. How many `entries` it now holds."""
    from keepfold.events import EventLog

    entries = set(entries)
    if not entries:
        return 0
    key = _newest_key()
    _LEDGER.pop(vault.root, None)
    if new := sorted({f"{p}:{_mac(key, d)}" for p, d in entries} - of(ledger(vault)).entries):
        ev = EventLog(vault).append(
            session=SESSION,
            kind=KIND,
            source="self",
            fields={"payload": {"fp": new, "key": key_id(key), "scope": scope}},
        )
        _LEDGER.pop(vault.root, None)
        # this device's forget sweeps what it writes: `forget._finish` marks it applied when the
        # sweep ends, so a sweep that stops half way is finished by the periodic pass
        PENDING.setdefault(vault.root, []).append(ev["id"])
        mirror(vault)
    if (old := vault.root / OLD_FILE).is_file():
        vault.remove(old)
    return len(entries)


# ---- this device's record of the ledger ---------------------------------------------------------

MIRROR = "redact-ledger"  # ~/.keepfold/redact-ledger/<vault_id>.jsonl
PENDING: dict[Path, list[str]] = {}  # ledger events this process wrote, their sweep not ended
_VAULT_ID = re.compile(r"[0-9A-Z]{26}")


def mirror_file(vault_id: str) -> Path | None:
    """This device's record file of the ledger of vault `vault_id`; None for a malformed id."""
    return (
        Path.home() / ".keepfold" / MIRROR / f"{vault_id}.jsonl"
        if _VAULT_ID.fullmatch(vault_id or "")
        else None
    )


def _vault_id(vault: Vault) -> str | None:
    """The vault's id from its format stamp; None for a vault with none yet (a backup stamps it
    and records its ledger then): a forget never adds an event to the log for it."""
    from keepfold import vault_format

    try:
        got = json.loads((vault.root / vault_format.STAMP).read_text("utf-8")).get("vault_id")
    except OSError, ValueError, AttributeError:
        return None
    return got if isinstance(got, str) else None


def mirrored(vault_id: str) -> list[dict]:
    """The ledger events this device recorded for the vault `vault_id` (fingerprints and key
    ids only, never text): they outlive the vault, so a backup restored after the vault is
    lost still has its forgets applied."""
    p = mirror_file(vault_id)
    out = []
    for ln in atomic.read_text(p).splitlines() if p else ():
        try:
            ev = json.loads(ln)
        except ValueError:
            continue
        if isinstance(ev, dict) and ev.get("kind") == KIND and isinstance(ev.get("id"), str):
            out.append(ev)
    return out


def mirror(vault: Vault) -> None:
    """The vault's ledger events added to this device's record of it (`mirrored`), under the
    vault lock and one atomic write; those it holds already stay as they are."""
    if (vid := _vault_id(vault)) is None or (p := mirror_file(vid)) is None:
        return
    with vault.lock():
        old = atomic.read_text(p)
        if not old and p.exists():  # unreadable (read_text gives "" after repeated refusals)
            log.warning("the forget record %s cannot be read now; left as it is", p)
            return
        have = {e["id"] for e in mirrored(vid)}
        new = [e for e in ledger(vault) if e["id"] not in have]
        if not new:
            return
        p.parent.mkdir(parents=True, exist_ok=True)
        atomic.replace(
            p,
            old
            + "".join(json.dumps(e, ensure_ascii=False, separators=(",", ":")) + "\n" for e in new),
        )


def phrases(own: Iterable[str], chat: Iterable[str]) -> set[tuple[str, bytes]]:
    """The entries for the texts a forget sweeps: `chat` (also swept from chats) as `a`, the
    rest of `own` as `o`, and each of their words as `w` (`Tombstone.redact` checks a phrase
    only where all its words are one)."""
    out, chat = set(), set(chat)
    for scope, texts in (("a", chat), ("o", set(own) - chat)):
        for t in texts:
            if ws := [w for w, _, _ in words(t)]:
                out |= {(f"{scope}{len(ws)}", _d(" ".join(ws))), *(("w", _d(w)) for w in ws)}
    return out


def lines(texts: Iterable[str]) -> set[tuple[str, bytes]]:
    """The `l` entries for whole lines (a forgotten page's month-page lines)."""
    return {("l", _line(t)) for t in texts if words(t)}


def chat_entry(source: str, cid: str) -> tuple[str, bytes]:
    """The `c` entry for a chat."""
    return "c", _d(f"{source}:{cid}")


def host_entries(hosts: Iterable[str]) -> set[tuple[str, bytes]]:
    """The `h` entries for hosts (a domain covers its subdomains)."""
    return {("h", _d(_bare_host(h))) for h in hosts if h}


def sha_entry(sha: str) -> tuple[str, bytes]:
    """The `s` entry for an imported page's header sha."""
    return "s", _d(sha)


def page_entry(rel: str) -> tuple[str, bytes]:
    """The `p` entry for a page that went whole: its legacy-layout path (`logical`), the same on
    every device whatever its folder layout."""
    return "p", _d(logical(rel))


def id_entry(pid: str) -> tuple[str, bytes]:
    """A page's id, which events, pages and caches name it by (`Tombstone.redact`)."""
    return "i", _d(pid)


def claim_entry(page: str, cid: str) -> tuple[str, bytes]:
    """The `k` entry for a claim line."""
    return "k", _d(f"{page}^{cid}")
