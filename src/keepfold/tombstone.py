"""R17: what a forget leaves behind so an import cannot bring the text back. Hashes only, never
the text: `.keepfold/tombstones.json` is `{"v": 1, "gone": [entry, ...]}`, each entry a prefix and
a sha256 (24 hex) of casefolded, NFKC-normalised word tokens (`_TOK`: punctuation and spacing
ignored). A short phrase is guessable from its hash, so the file is a local cache like the
others under `.keepfold/` (git-ignored); it holds nothing that reads back as text.

- `a<k>:` / `o<k>:` a phrase of k words, swept from any text (`a`: chats too; `o`: not from
  chats, as `forget._texts` keeps short, common phrases out of them);
- `l:` a whole line (a forgotten page's month-page lines, a file's origin);
- `s:` the sha an imported page carries in its header (the same item again is skipped);
- `c:` a chat (`<source>:<id>`), `h:` a host (a domain covers its subdomains).

Every import path asks first: `chats.import_export` and `chat_import` (turns), `sources.run`
(items), `browse.store.ingest` (visits). `forget` writes it (`add`) from the same sets it sweeps.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections.abc import Iterable

from keepfold.vault import Vault

FILE = ".keepfold/tombstones.json"
MARK = "[forgotten]"  # forget.MARK
# letters, digits, and the combining marks of the scripts Keepfold reads (Indic, Arabic, Thai)
_TOK = re.compile(
    r"[\w\u0300-\u036f\u064b-\u065f\u0900-\u0963\u0966-\u0dff\u0e00-\u0e7f\u200c\u200d]+")
_cache: dict = {}


def _norm(t: str) -> str:
    return unicodedata.normalize("NFKC", t).casefold()


def _h(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:24]


def words(text: str) -> list[tuple[str, int, int]]:
    """(normalised word, start, end) of each word of `text`."""
    return [(_norm(m[0]), m.start(), m.end()) for m in _TOK.finditer(text)]


def _line(text: str) -> str:
    return _h(" ".join(w for w, _, _ in words(text)))


class Tombstone:
    def __init__(self, entries: Iterable[str] = ()):
        self.entries = frozenset(entries)
        self.sizes = {s: sorted({int(e[1:e.index(":")]) for e in self.entries
                                 if e[0] == s and e[1].isdigit()}) for s in "ao"}

    def __bool__(self) -> bool:
        return bool(self.entries)

    def redact(self, text: str, chat: bool = False) -> str:
        """`text` with each forgotten phrase replaced by MARK (`chat`: only those a chat may
        lose)."""
        if not text or not any(self.sizes.values()):
            return text
        ws, spans = words(text), []
        for scope in "a" if chat else "ao":
            for k in self.sizes[scope]:
                for i in range(len(ws) - k + 1):
                    if f"{scope}{k}:{_h(' '.join(w for w, _, _ in ws[i:i + k]))}" in self.entries:
                        spans.append((ws[i][1], ws[i + k - 1][2]))
        out, end = text, len(text)
        for a, b in sorted(spans, reverse=True):  # right to left; an overlap is cut at its start
            if a < end:
                out, end = out[:a] + MARK + out[min(b, end):], a
        return out

    def line(self, text: str) -> bool:
        """Is this whole line (a month page's) or origin (a file's path) forgotten?"""
        return f"l:{_line(text)}" in self.entries

    def sha(self, sha: str) -> bool:
        return f"s:{sha}" in self.entries

    def chat(self, source: str, cid: str) -> bool:
        return f"c:{_h(f'{source}:{cid}')}" in self.entries

    def host(self, host: str) -> bool:
        parts = (host or "").lower().rstrip(".").removeprefix("www.").split(".")
        return any(f"h:{_h('.'.join(parts[i:]))}" in self.entries for i in range(len(parts))
                   if parts[i:] != [""])


def load(vault: Vault) -> Tombstone:
    """The vault's tombstone, read again only when the file changed; empty when there is none."""
    p = vault.root / FILE
    try:
        st = p.stat()
        sig = (st.st_mtime_ns, st.st_size)
        if (got := _cache.get(p)) and got[0] == sig:
            return got[1]
        t = Tombstone(json.loads(p.read_text("utf-8")).get("gone") or [])
    except (OSError, ValueError, AttributeError):
        return Tombstone()
    _cache[p] = (sig, t)
    return t


def add(vault: Vault, entries: Iterable[str]) -> int:
    """Entries recorded under the vault lock (through its atomic write); how many `entries` are
    now held, new or not."""
    new = set(entries)
    if not new:
        return 0
    p = vault.root / FILE
    with vault.lock():
        try:
            have = set(json.loads(p.read_text("utf-8")).get("gone") or [])
        except (OSError, ValueError, AttributeError):
            have = set()
        if new - have:
            p.parent.mkdir(parents=True, exist_ok=True)
            vault._atomic_write(p, json.dumps({"v": 1, "gone": sorted(have | new)}))
    return len(new)


def phrases(own: Iterable[str], chat: Iterable[str]) -> set[str]:
    """The entries for the texts a forget sweeps: `chat` (also swept from chats) as `a`, the
    rest of `own` as `o`."""
    out, chat = set(), set(chat)
    for scope, texts in (("a", chat), ("o", set(own) - chat)):
        for t in texts:
            if ws := words(t):
                out.add(f"{scope}{len(ws)}:{_h(' '.join(w for w, _, _ in ws))}")
    return out


def lines(texts: Iterable[str]) -> set[str]:
    return {f"l:{_line(t)}" for t in texts if words(t)}


def chat_entry(source: str, cid: str) -> str:
    return f"c:{_h(f'{source}:{cid}')}"


def host_entries(hosts: Iterable[str]) -> set[str]:
    return {f"h:{_h(h.lower().rstrip('.').removeprefix('www.'))}" for h in hosts if h}


def sha_entry(sha: str) -> str:
    return f"s:{sha}"
