"""R17, R17b: what a forget leaves behind so nothing brings the text back. Fingerprints only,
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
  takes them out again (`forget.reapply`).

The ledger is the source of truth: each forget appends `redact` events (session SESSION, so
they sit in events/YYYY/MM/redact.jsonl, read alone and cheaply) holding only the fingerprints,
the key's id and the forget's scope. It syncs and is backed up with the vault. Every event
reader honours it (EventLog.iter_events redacts what it serves); restore copies in the ledger of
the vault it is restored beside and re-applies it, and the app's periodic pass re-applies a
ledger another device wrote (`forget.reapply_due`). R17's plain-hash tombstones.json (never in
a release) is not read; the next forget deletes it.

The key (KEY_BYTES random bytes) lives outside the vault, in `key_file()`; one file may hold
several keys, oldest first: a device that lacked the key mints its own at its first forget, and
a device then needs every key the ledger names. Windows wraps the file with DPAPI (the user's
account); elsewhere it is mode 0o600 in a 0o700 folder. `_read_keys` and `_write_keys` are the
seam where R74 (the OS keychain or a DPAPI credential) takes over. The key reaches the user's
other devices only inside an encrypted backup or export (R37) or encrypted sync (R77), never in
the vault in the clear: `export_keys` and `import_keys` are their interface.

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

import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import sys
import time
import unicodedata
from collections.abc import Iterable
from pathlib import Path

from keepfold.vault import ID_RE, Vault, VaultError

log = logging.getLogger(__name__)

OLD_FILE = ".keepfold/tombstones.json"  # R17's plain hashes: deleted by the next forget
SESSION = KIND = "redact"
MARK = "[forgotten]"  # forget.MARK
KEY_BYTES = 32
KID = re.compile(r"[0-9a-f]{16}")  # the shape of key_id()
MISSING = ("This vault's forget list is locked with a key this device does not have, so "
           "Keepfold will not import here: an import could bring forgotten text back. Import on "
           "the device where you forgot it. If that key is gone for good, run `keepfold "
           "retire-key <id>` (the keys it lacks: {ids}); then phrases forgotten under that key "
           "can come back through an import.")
# event fields a redaction keeps as written: the ids levels, voids and the review fold over, at
# any depth (a payload's `concept` too) ...
FOLD = frozenset({"kind", "ref", "object", "also", "problem", "mistakes", "targets_mistakes",
                  "concept", "assessment", "claim"})
# ... and at the top the server-stamped fields and the event's place
KEEP = FOLD | {"id", "ts", "day", "session", "mode", "source", "schema", "predicted_p",
               "grader"}
# letters, digits, and the combining marks of the scripts Keepfold reads (Indic, Arabic, Thai)
_TOK = re.compile(
    r"[\w\u0300-\u036f\u064b-\u065f\u0900-\u0963\u0966-\u0dff\u0e00-\u0e7f\u200c\u200d]+")
RESTAT_S = 2.0  # a vault's ledger is trusted this long in a process (events.RESTAT_S)
_LEDGER: dict[Path, tuple[float, list[dict]]] = {}
# ~/.keepfold: {vault folder: [ledger digest, {event file: stat key}]}, the event files this
# device found holding nothing forgotten, so every read need not look again
CLEAN = "redact-clean.json"
_CLEAN: dict[Path, tuple[tuple, dict]] = {}
_KEYS: dict[Path, tuple[tuple, tuple[bytes, ...]]] = {}
_OF: dict[tuple, Tombstone] = {}


def _norm(t: str) -> str:
    return unicodedata.normalize("NFKC", t).casefold()


def _d(text: str) -> bytes:
    """The unkeyed digest an entry is made from: in memory only, never written."""
    return hashlib.sha256(text.encode("utf-8", "replace")).digest()


def _mac(key: bytes, d: bytes) -> str:
    return hmac.digest(key, d, "sha256").hex()[:24]


def words(text: str) -> list[tuple[str, int, int]]:
    """(normalised word, start, end) of each word of `text`."""
    return [(_norm(m[0]), m.start(), m.end()) for m in _TOK.finditer(text)]


def _line(text: str) -> bytes:
    return _d(" ".join(w for w, _, _ in words(text)))


# ---- the key ----------------------------------------------------------------------------------

def key_file() -> Path:
    return Path.home() / ".keepfold" / "keys" / "redaction.key"


def key_id(key: bytes) -> str:
    """A name for `key` that the ledger may carry: it tells nothing about the key."""
    return hmac.digest(key, b"keepfold redaction key id", "sha256").hex()[:16]


def _dpapi(data: bytes, protect: bool) -> bytes:
    """`data` sealed (or opened) by Windows DPAPI for the signed-in user."""
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    buf = ctypes.create_string_buffer(data, len(data))
    src, out = Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), Blob()
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    fn = crypt.CryptProtectData if protect else crypt.CryptUnprotectData
    # data in, description, entropy, reserved, prompt, CRYPTPROTECT_UI_FORBIDDEN, data out
    if not fn(ctypes.byref(src), None, None, None, None, 0x1, ctypes.byref(out)):
        raise OSError(ctypes.get_last_error(), "DPAPI refused the redaction key")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(out.pbData)


def _seal(raw: bytes) -> bytes:
    return _dpapi(raw, True) if sys.platform == "win32" else raw


# R74 replaces _read_keys and _write_keys with the OS keychain or a DPAPI credential store.
def _read_keys() -> tuple[bytes, ...]:
    """The keys in key_file(), oldest first; () when there is none. VaultError when the file is
    there but cannot be read: it is then never replaced, so no key is lost."""
    p = key_file()
    try:
        raw = p.read_bytes()
        if sys.platform == "win32":
            raw = _dpapi(raw, False)
    except FileNotFoundError:
        return ()
    except OSError as e:
        raise VaultError("key_unreadable", f"The redaction key {p} cannot be read ({e}); "
                         "Keepfold leaves it as it is.") from None
    if not raw or len(raw) % KEY_BYTES:
        raise VaultError("key_unreadable", f"The redaction key {p} is damaged; Keepfold leaves "
                         "it as it is.")
    return tuple(raw[i:i + KEY_BYTES] for i in range(0, len(raw), KEY_BYTES))


def _write_keys(keys: Iterable[bytes]) -> None:
    from keepfold import atomic

    p = key_file()
    p.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    atomic.replace(p, _seal(b"".join(keys)))  # mkstemp's temp file: mode 0o600


def keys() -> tuple[bytes, ...]:
    """This device's redaction keys, oldest first (read again only when the file changed)."""
    p = key_file()
    try:
        st = p.stat()
        sig = (st.st_mtime_ns, st.st_size, st.st_ino)
    except OSError:
        return ()
    if (got := _KEYS.get(p)) and got[0] == sig:
        return got[1]
    ks = _read_keys()
    _KEYS[p] = (sig, ks)
    return ks


def _mint() -> bytes:
    """A first key for this device: written beside the file and linked into place, so two
    first forgets at once keep one key, which both then use."""
    p = key_file()
    p.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = p.with_name(f".{p.name}.{secrets.token_hex(4)}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(_seal(secrets.token_bytes(KEY_BYTES)))
            f.flush()
            os.fsync(f.fileno())
        try:
            os.link(tmp, p)
        except FileExistsError:
            pass
        except OSError:  # a file system without hard links: a plain replace
            if not p.exists():
                os.replace(tmp, p)
    finally:
        tmp.unlink(missing_ok=True)
    return keys()[-1]


def export_keys() -> bytes:
    """Every key of this device, raw, for R37 (an encrypted backup or export) and R77 (encrypted
    sync) to carry inside their encryption. Never write it anywhere in the clear.
    TODO(R37, R77): call it when sealing a bundle, and import_keys when opening one."""
    return b"".join(keys())


def import_keys(raw: bytes) -> list[str]:
    """Keys from another device of the user's (export_keys' bytes) added to this device's; the
    ids of all it now holds."""
    if not raw or len(raw) % KEY_BYTES:
        raise VaultError("invalid_argument", "These are not Keepfold redaction keys.")
    have = keys()
    new = [k for i in range(0, len(raw), KEY_BYTES) if (k := raw[i:i + KEY_BYTES]) not in have]
    if new:
        _write_keys([*have, *new])
    return [key_id(k) for k in keys()]


# ---- the tombstone ----------------------------------------------------------------------------

class Tombstone:
    """The ledger's fingerprints under this device's `keys`; `missing`, the ids of the keys the
    ledger names that this device lacks."""

    def __init__(self, entries: Iterable[str] = (), keys: Iterable[bytes] = (),
                 missing: Iterable[str] = ()):
        self.entries = frozenset(entries)
        self.keys = tuple(keys)
        self.missing = frozenset(missing)
        self.sizes = {s: sorted({int(e[1:e.index(":")]) for e in self.entries
                                 if e[0] == s and e[1].isdigit()}) for s in "ao"}
        self.ident = (self.entries, tuple(map(key_id, self.keys)))  # no key in it
        # the words of forgotten phrases (`w:` entries) and the words known to be none of them,
        # as they are met: most text holds none, and is passed by without a phrase hash
        self._hot: set[str] = set()
        self._cold: set[str] = set()
        self._words = any(e.startswith("w:") for e in self.entries)
        self._kept: dict[tuple[str, bool], bool] = {}  # dict keys (a few, met again and again)
        self._digest: str | None = None  # `clean`'s name for this ledger and keys

    def __bool__(self) -> bool:
        return bool(self.entries and self.keys)

    def has(self, prefix: str, d: bytes) -> bool:
        return any(f"{prefix}:{_mac(k, d)}" in self.entries for k in self.keys)

    def _warm(self, ws: set[str]) -> bool:
        """Does any of the normalised words `ws` belong to a forgotten phrase?"""
        for w in ws - self._cold - self._hot:
            (self._hot if self.has("w", _d(w)) else self._cold).add(w)
        return not ws.isdisjoint(self._hot)

    def redact(self, text: str, chat: bool = False) -> str:
        """`text` with each forgotten phrase replaced by MARK (`chat`: only those a chat may
        lose)."""
        if not text or not self.keys or not any(self.sizes.values()):
            return text
        # `words`' words in one call: ASCII needs no NFKC, and NUL keeps them apart through it
        if self._words and not self._warm(
                set(_TOK.findall(text.lower())) if text.isascii()
                else set(_norm("\0".join(_TOK.findall(text))).split("\0"))):
            return text
        ws, spans = words(text), []
        hot = [not self._words or w in self._hot for w, _, _ in ws]
        for scope in "a" if chat else "ao":
            for k in self.sizes[scope]:
                for i in range(len(ws) - k + 1):
                    if all(hot[i:i + k]) and self.has(
                            f"{scope}{k}", _d(" ".join(w for w, _, _ in ws[i:i + k]))):
                        spans.append((ws[i][1], ws[i + k - 1][2]))
        runs: list[list[int]] = []  # overlapping spans ("Royal Enfield", "Enfield Hunter") as one
        for a, b in sorted(spans):
            if runs and a <= runs[-1][1]:
                runs[-1][1] = max(runs[-1][1], b)
            else:
                runs.append([a, b])
        for a, b in reversed(runs):
            text = text[:a] + MARK + text[b:]
        return text

    def scrub(self, v, chat: bool = False):
        """`v` (JSON) with each string redacted and a dict entry keyed by a forgotten phrase
        dropped; FOLD values and bare ids (an id, a slug: structure, as `forget` sweeps ids
        only whole) stay as they are."""
        if isinstance(v, str):
            return v if ID_RE.fullmatch(v) else self.redact(v, chat)
        if isinstance(v, list):
            return [self.scrub(x, chat) for x in v]
        if isinstance(v, dict):
            return {k: x if k in FOLD else self.scrub(x, chat) for k, x in v.items()
                    if self._key(k, chat)}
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
        return self.has("s", _d(sha))

    def chat(self, source: str, cid: str) -> bool:
        return self.has("c", _d(f"{source}:{cid}"))

    def host(self, host: str) -> bool:
        parts = (host or "").lower().rstrip(".").removeprefix("www.").split(".")
        return any(self.has("h", _d(".".join(parts[i:]))) for i in range(len(parts))
                   if parts[i:] != [""])

    def page(self, rel: str) -> bool:
        return self.has("p", _d(rel))

    def claim(self, page: str, cid: str) -> bool:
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
    evs = {e["id"]: e["payload"] for e in events if e.get("kind") == KIND
           and isinstance(e.get("id"), str) and isinstance(e.get("payload"), dict)}
    try:
        ks = keys()
    except VaultError as e:
        log.warning("%s", e)
        ks = ()
    ck = (tuple(sorted(evs)), ks)
    if (t := _OF.get(ck)) is None:
        have = set(map(key_id, ks))
        named, retired = names(evs.values())
        t = Tombstone((x for p in evs.values() if isinstance(fp := p.get("fp"), list)
                       for x in fp if isinstance(x, str)), ks, named - have - retired)
        if len(_OF) > 16:
            _OF.clear()
        _OF[ck] = t
    return t


def clean(root: Path, tomb: Tombstone, files: dict | None = None) -> dict:
    """The event files of the vault at `root` this device found holding nothing `tomb` takes
    ({path: stat key}, so a changed file is looked at again), from CLEAN in ~/.keepfold (per
    device, like the keys); with `files`, recorded as those. Lost or damaged: {}."""
    from keepfold import atomic

    p = Path.home() / ".keepfold" / CLEAN
    if tomb._digest is None:  # the ledger and keys it was made under, in no particular order
        tomb._digest = hashlib.sha256("\n".join([*sorted(tomb.entries), *tomb.ident[1]])
                                      .encode()).hexdigest()[:24]
    try:
        st = p.stat()
        sig = (st.st_mtime_ns, st.st_size)
        data = got[1] if (got := _CLEAN.get(p)) and got[0] == sig else json.loads(
            p.read_text("utf-8"))
        _CLEAN[p] = (sig, data)
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    if files is None:
        rec = data.get(str(root))
        return rec[1] if (isinstance(rec, list) and len(rec) == 2 and rec[0] == tomb._digest
                          and isinstance(rec[1], dict)) else {}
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
    return {e["id"] for e in events if isinstance(e.get("payload"), dict)
            and not names([e["payload"]])[0] & tomb.missing}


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
        raise VaultError("invalid_argument", f"The forget list does not need {', '.join(bad)}. "
                         f"The keys it lacks: {', '.join(gone) or 'none'}.")
    if not ids:
        return []
    ks = keys()
    key = ks[-1] if ks else _mint()
    ev = EventLog(vault).append(session=SESSION, kind=KIND, source="self", fields={
        "payload": {"fp": [], "key": key_id(key), "scope": "retire", "retired": ids}})
    _LEDGER.pop(vault.root, None)
    forget.mark_applied(vault, [ev["id"]])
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
    ks = keys()
    key = ks[-1] if ks else _mint()
    _LEDGER.pop(vault.root, None)
    if new := sorted({f"{p}:{_mac(key, d)}" for p, d in entries} - of(ledger(vault)).entries):
        ev = EventLog(vault).append(session=SESSION, kind=KIND, source="self", fields={
            "payload": {"fp": new, "key": key_id(key), "scope": scope}})
        _LEDGER.pop(vault.root, None)
        from keepfold import forget  # this device's forget sweeps what it writes

        forget.mark_applied(vault, [ev["id"]])
    if (old := vault.root / OLD_FILE).is_file():
        vault.remove(old)
    return len(entries)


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
    return {("l", _line(t)) for t in texts if words(t)}


def chat_entry(source: str, cid: str) -> tuple[str, bytes]:
    return "c", _d(f"{source}:{cid}")


def host_entries(hosts: Iterable[str]) -> set[tuple[str, bytes]]:
    return {("h", _d(h.lower().rstrip(".").removeprefix("www."))) for h in hosts if h}


def sha_entry(sha: str) -> tuple[str, bytes]:
    return "s", _d(sha)


def page_entry(rel: str) -> tuple[str, bytes]:
    return "p", _d(rel)


def claim_entry(page: str, cid: str) -> tuple[str, bytes]:
    return "k", _d(f"{page}^{cid}")
