"""R10: one honest forget. `forget(vault, id)` takes a page (`people/<slug>`, a chat page, any
other page), or a claim line (`me/<page>^c-…`), out of every store Keepfold owns; `browse` does
the same around `keepfold.browse.forget.purge`. Each returns a receipt: what went from each
store, and what Keepfold cannot remove (`left`), named plainly.

Where a page's or line's text can sit, and how a forget clears it:
- the page or line: deleted through keepfold.vault (a claim line with the `## Past` lines that
  led to it; a people page with the voice samples and drafts addressed to it);
- the event log (events/**.jsonl): every event is rewritten in place through keepfold.vault's
  atomic write. A redacted event keeps its id, key shape, ts, day, session, kind, mode, source,
  schema, predicted_p, grader and ref, and the fold fields (object, also, problem, mistakes,
  targets_mistakes), so levels, voids and `keepfold undo` fold as before; in every other string
  each copy of the text becomes "[forgotten]", a dict entry keyed by it goes, and a forgotten
  claim line's hashes go too (the guard's line hashes, the dismiss/patch text hash);
- Keepfold's own pages (sessions/, rollups/, log.md, Today.md, index.md, inbox.md: an inbox
  line holding the text goes whole) and the chat pages (archive/chats/, the chat_saved
  ledger's pages): each copy replaced;
- `.keepfold/**.json(l)` caches (recall log, X-ray, cloud log, the local Chat's history, the
  fact-harvest and safety-net ledgers, the guard baseline, ...): each copy replaced, also in
  the recall-log and X-ray rows this process's keepfold.logwriter still holds queued; another
  process's queue (the MCP server's, when the CLI forgets) is out of reach until it writes;
- chat transcripts Keepfold keeps (chats.export_root(): imported exports and the live logs):
  swept, or deleted when the page forgotten is that chat's page; the chat import's state
  (.keepfold/chat-import.sqlite) loses the chat's record (a forgotten chat is marked so a
  re-import skips it);
- the search index store (R71, .keepfold/index.db and its -wal and -shm): the pages that went
  or changed are dropped or written again in place (FTS5 and SQLite secure_delete, the phonetic
  tables merged without them, the WAL truncated, `IndexStore.scrub`); a copy it moved aside
  (index.db.bad-*) is deleted. A brain of another process is asked to let go of the file first
  (the `compact` op). A file that cannot be scrubbed is deleted and built again;
- vectors (.keepfold/vectors.db, and each other search model's copy of it): the rows of pages
  that went or changed (`semantic.prune`), zeroed in each float32 file (.keepfold/vectors/*.f32)
  too, which is then copied without its dead rows (`vecmap.Matrix.compact`);
  the old .npz the store was read from is deleted when it holds such a row;
- the night ledger (.keepfold/night.sqlite): a forgotten page's rows, and its chats' rows,
  deleted (it holds ids and hashes, never text); likewise the flags and rows naming it in
  .keepfold/private-contra.json (night.nli's store of flags with a private page);
- the SQLite stores (vectors.db, chat-import.sqlite, night.sqlite; with a browse forget also
  the browse store, its vectors and the visit items' vectors; a vector store as every search
  model's copy of it): secure_delete, WAL checkpoint(TRUNCATE), VACUUM;
- damaged stores moved aside (`keepfold.quarantine`, `<store>.damaged-<stamp>` and sidecars):
  deleted, not pruned: a damaged file cannot be pruned reliably, and the live store is
  rebuilt from the pages (vectors) or the transcripts (chat import), so nothing else is lost;
- the AI apps' rules files whose Keepfold block carries the pinned core (keepfold.app.targets:
  Cursor, VS Code, Codex's AGENTS.md): rewritten through `targets.refresh_rules`, and the
  backup that rewrite makes is deleted (it holds only the old block beyond what the file
  keeps); older backups are named in `left` while they hold the text.
- the ledger (`keepfold.tombstone`, R17b: `redact` events in events/YYYY/MM/redact.jsonl):
  keyed fingerprints of the swept phrases, the page's path, imported sha and origin, a claim
  line's id, its chats and a browse forget's hosts, written first and kept out of the sweep, so
  importing the same export, notes or history again leaves it out, every event read redacts by
  it, and a restore or another device's sync re-applies it (`reapply`, `reapply_due`); the
  receipt says so. It never holds text.
A page's id is never swept as a substring: only a string that equals it, or its link forms
([[id]], [[id|...]], <folder>/<id>). A title, a line's text or a //forget's words are swept
only when specific (`_texts`: MIN_CHAT characters, or MIN_TEXT and two words or more; from
chats, MIN_CHAT); a person's name from MIN_TEXT everywhere, one word too, and the receipt
says so. The name phrases in the forgotten text (and a page's body) are swept everywhere too,
however short (`_phrases`: "Hunter 350", "Farah Siddiqui", "key Ramesh bhaiya"; never a lone
word), so a chat that names the thing in fewer words loses it. A name a people page already
holds (its title or an alias, two words or more or a Chinese one) is swept in any case or script
when the forgotten text has it (`_known`, `_seen`: "farah siddiqui", "रमेश शर्मा"), and the receipt
warns that such a match may have removed an unrelated mention. Word edges count the combining
marks of Indic scripts as word characters (`WORD`). The receipt names what was left
unswept. Copies in other words are not found.
Each file is checked outside the vault lock and replaced under it, one at a time, so AI
apps' writes (which wait 5 s for the lock) never wait for the whole sweep.
"""

from __future__ import annotations

import functools
import json
import logging
import re
import sqlite3
import threading
import time
from collections import Counter
from contextlib import closing
from pathlib import Path

from keepfold import index_store, logwriter, prefetch, seams, tombstone
from keepfold.vault import CHAT_ARCHIVE, ID_RE, Vault, VaultError, invalid

log = logging.getLogger(__name__)

MARK = "[forgotten]"
MIN_TEXT, MIN_CHAT = 4, 12  # characters; a page title like "Math" is never swept from chats
# event fields kept as written (the fold's ids, the server-stamped fields): one list, shared
# with the redaction every event read makes
FOLD, KEEP = tombstone.FOLD, tombstone.KEEP
OWN_DIRS = ("sessions", "rollups")  # pages Keepfold writes itself (chat pages: from the ledger)
OWN_FILES = ("log.md", "Today.md", "Pocket review.md", "index.md", "inbox.md")
SKIP_CACHE = ("backups", "tmp")  # .keepfold folders not swept (backups are named in `left`)
# watch-files.json keys each watched file by its path, and a dropped key would read the file as
# new and bring a forgotten page back (`left` says so). The old index-snapshot.json is swept like
# any cache now (no core code reads it; ee's team spaces still write one until brief H)
UNSWEPT = ("watch-files.json",)
# The cache registry (R71 H2): the disposable caches under .keepfold/ that hold text or vectors of
# pages, as patterns. `_finish` scrubs each in place (the store and its WAL through `_scrub_store`,
# a quarantined copy deleted, the float32 files zeroed by `semantic.prune` and compacted by
# `_compact_vectors`); `keepfold index rebuild` brings them back. A test reads the raw bytes of
# every file `cache_files` lists after a forget.
CACHES = (
    "index.db",
    "index.db-wal",
    "index.db-shm",
    "index.db.bad-*",
    "vectors/*.f32",
    "vectors/*.f16",  # .f16: the old layout, a file a crash left
    "vectors/*.ann",  # approximate-tier index files (`ann`): deleted, rebuilt on demand
    "folds/*",
)  # fold checkpoints (R72): question and concept text; deleted, not scrubbed
SWEEP_LOCK = ".keepfold/redact-sweep.lock"  # `sweep_synced`: one sweep at a time per vault
APPLIED = "redact-applied.json"  # ~/.keepfold: {vault folder: ledger event ids applied here}
STATE = ".keepfold/chat-import.sqlite"  # chat_import.STATE (not imported: it loads a lot)
NIGHT = ".keepfold/night.sqlite"  # night.ledger.PATH
DBS = (".keepfold/vectors.db", STATE, NIGHT)
BROWSE_DBS = (
    ".keepfold/browse/store.db",
    ".keepfold/browse/vectors-private.db",
    ".keepfold/browse/vectors-items.db",
)
# semantic.CACHE, browse vectors.CACHE and items.CACHE: each search model keeps its own copy
VECTOR_DBS = (
    ".keepfold/vectors.db",
    ".keepfold/browse/vectors-private.db",
    ".keepfold/browse/vectors-items.db",
)
NOT_PAGES = {
    "concept": "its entry lives in catalog.yaml; edit or remove it there",
    "area": "its entry lives in catalog.yaml; edit or remove it there",
    "domain": "its entry lives in catalog.yaml; edit or remove it there",
    "me": "forget one line with its id, me/<page>^c-xxxxx",
    "browse": "use `keepfold browse forget --site <domain>`",
}
CLAIM_RE = re.compile(r"^(?:me/(?P<page>[a-z-]+))?\s*#?\^?(?P<id>c-[a-z2-7]{5})$")


# ---- entry points ---------------------------------------------------------------------------


def _flow(fn):
    """A forget that runs in this process: the ledger events it writes are `tombstone.PENDING`
    until its sweep ends (`_finish` marks them applied). One that stops half way drops them, so
    the periodic pass (`reapply_due`) finishes it. The index store is opened (no file made) first,
    so every page this forget writes or removes marks itself for the store's next sync."""

    @functools.wraps(fn)
    def run(vault, *args, **kw):
        tombstone.PENDING.pop(vault.root, None)
        index_store.IndexStore.open(vault)
        prefetch.clear(vault.root)  # R56: the brain's kept results go before the first write
        try:
            return fn(vault, *args, **kw)
        except BaseException:
            tombstone.PENDING.pop(vault.root, None)
            raise
        finally:
            prefetch.clear(vault.root)  # ... and whatever was computed while it ran

    return run


def check(vault: Vault, id: str) -> str:
    """What `forget(vault, id)` would forget, in words; VaultError when it cannot."""
    seams.check(vault.root, "read")
    if m := CLAIM_RE.match(id.strip()):
        rows = _claim_rows(vault, m["page"], m["id"])
        return f'the line "{rows[0]["text"]}" on me/{rows[0]["page"]}'
    kind, path = _page(vault, id)
    return f"{kind} page {path.relative_to(vault.root).as_posix()}"


def forget(vault: Vault, id: str, also: tuple[str, ...] = ()) -> dict:
    """Forget a claim line (`me/<page>^c-…` or `^c-…`) or a page (`people/<slug>`, a page id,
    `<folder>/<id>`). `also`: more text to sweep (a //forget's own words). The receipt."""
    if m := CLAIM_RE.match(id.strip()):
        return claim(vault, m["page"], m["id"], also)
    return page(vault, id, also)


@_flow
def page(vault: Vault, id: str, also: tuple[str, ...] = ()) -> dict:
    return _pages(vault, [id], also)


@_flow
def batch(vault: Vault, ids, also: tuple[str, ...] = ()) -> dict:
    """Forget many pages (page ids, `<folder>/<id>`, `people/<slug>`; no claim lines) as one
    forget: every page removed, then one sweep of the stores, one scrub of the index, one pass of
    ledger, receipt and rules writes. Each store is as clean when it returns as after the same
    pages forgotten one by one; only the passes that cost a rewrite of a whole store (the index's
    phonetic tables, the events) are paid once. Every id is looked up before anything is
    removed, so an unknown one stops the call with the vault untouched. One receipt."""
    ids = list(dict.fromkeys(str(i).strip() for i in ids))
    if not ids:
        raise invalid("No pages to forget.")
    if any(CLAIM_RE.match(i) for i in ids):
        raise invalid("forget.batch takes pages; forget a claim line with forget.forget.")
    return _pages(vault, ids, also)


def _pages(vault: Vault, ids: list[str], also: tuple[str, ...]) -> dict:
    from keepfold import people, relink

    seams.check(vault.root, "write")
    found: dict[Path, str] = {}  # two ids of one page are one page
    for id in ids:
        kind, path = _page(vault, id)
        found[path] = kind
    notes = {p: vault.read_path(p) for p in found}
    known = _known(vault)  # before the pages go: their own aliases count
    chats_of = _chat_ledgers(vault, {n.id for n in notes.values()})  # one pass over the log
    texts, names, refs = set(also), set(), {}
    more: list[str] = []
    hashes: set = set()
    rels, raws, chats = [], [], {}
    for path, kind in found.items():
        note, rel = notes[path], path.relative_to(vault.root).as_posix()
        title, own_chats = str(note.fields.get("title") or ""), chats_of[note.id]
        texts.add(title)
        if kind == "person":
            names.add(title)
        refs[rel.removesuffix(".md")] = kind  # people/<slug> for a person
        hashes |= {
            *_page_hashes(note, own_chats),
            tombstone.page_entry(rel),
            tombstone.id_entry(note.id),
        }
        if not own_chats:  # its names, from chats too; a chat page's own chat goes whole
            more += [str(note.fields.get("summary") or ""), note.body]
        chats.update({(c.get("source"), c.get("chat_id")): c for c in own_chats})
        rels.append(rel)
        if (raw := str(note.fields.get("source") or "")).startswith("raw/"):
            raws.append(raw)
    held = tombstone.add(vault, hashes, "page")  # before the pages go
    removed: dict = {}
    for path, kind in found.items():
        if kind == "person":
            for k, n in people.drop_voice(vault, people.PREFIX + notes[path].id).items():
                removed[k] = removed.get(k, 0) + n
    with vault.lock():  # the files go together: one lock, not one each
        removed["page"] = sum(int(vault.remove(p)) for p in found)
    if "person" in found.values():
        relink.apply(vault, relink.people_fixes(vault))  # drop them from the hub
    if chats:
        removed["chats"] = _drop_chats(vault, list(chats.values()))
    _drop_night(
        vault,
        [
            *(n.id for n in notes.values()),
            *(f"{c.get('source')}:{c.get('chat_id')}" for c in chats.values()),
        ],
    )
    removed.update(_sweep(vault, texts, refs=refs, names=names, more=more, known=known))
    removed["tombstone"] = removed.get("tombstone", 0) + held
    removed.update(_finish(vault))
    what = (
        f"{next(iter(found.values()))} page {rels[0]}" if len(rels) == 1 else f"{len(rels)} pages"
    )
    return _receipt(
        what,
        removed,
        vault,
        rels,
        texts,
        raws,
        list(chats.values()),
        rules=_refresh_rules(vault),
        refs=refs,
        names=names,
        more=more,
        known=known,
    )


@_flow
def claim(vault: Vault, page_: str | None, cid: str, also: tuple[str, ...] = ()) -> dict:
    from keepfold import claims, review

    seams.check(vault.root, "write")
    rows = _claim_rows(vault, page_, cid)
    pg = rows[0]["page"]
    path = vault.root / "me" / f"{pg}.md"
    gone: list[dict] = []
    tombstone.add(vault, [tombstone.claim_entry(pg, cid)], "line")  # a restore drops it again

    def change(text: str) -> str:
        new, got = claims.drop(text, pg, cid)
        gone[:] = got
        return new

    vault.update_text(path, change)
    texts = {claims._MARK.sub("", r["text"]).strip() for r in gone} | set(also)
    hashes = {review.text_hash(r["text"]) for r in gone} | {
        review.line_hash(r["line"]) for r in gone
    }
    known = _known(vault)
    removed = {"lines": len(gone), **_sweep(vault, texts, hashes, known=known)}
    removed.update(_finish(vault))
    return _receipt(
        f"a line on me/{pg}",
        removed,
        vault,
        [f"me/{pg}.md"],
        texts,
        rules=_refresh_rules(vault),
        known=known,
    )


def due(events) -> list[dict]:
    """The //forget lines tags retired and queued (`forget_due` log events), oldest first, but
    those a `forget_done` names (its `ref`) or a void voided."""
    events = list(events)

    def kind(e):
        return e.get("kind") == "log" and isinstance(p := e.get("payload"), dict) and p.get("kind")

    closed = {e["payload"].get("ref") for e in events if kind(e) == "forget_done"} | {
        e.get("ref") for e in events if e.get("kind") == "void"
    }
    return [e for e in events if kind(e) == "forget_due" and e["id"] not in closed]


def run_due(vault: Vault) -> list[dict]:
    """Each `due` //forget swept from every store (`claim`; the line is in `## Past` by now),
    then a `forget_done` log event with the receipt's counts only (its `left` quotes the
    text). A line gone meanwhile (a CLI forget) has only the //forget's words swept. Only the
    Keepfold app's periodic pass runs this. The receipts."""
    from keepfold.events import EventLog

    reapply_due(vault)  # another device's forgets, synced in, first
    evlog, out = EventLog(vault), []
    for e in due(evlog.iter_events()):
        p = e["payload"]
        text = str(p.get("text") or "")
        try:
            out.append(claim(vault, p.get("page"), str(p.get("claim")), also=(text,)))
            removed = out[-1]["removed"]
        except VaultError as err:
            if err.code != "unknown_id":
                raise
            removed = _sweep(vault, {text})
        evlog.append(
            session="cli",
            kind="log",
            source="self",
            fields={"payload": {"kind": "forget_done", "ref": e["id"], "removed": removed}},
        )
    return out


@_flow
def browse(vault: Vault, rule, what: str) -> dict:
    """`keepfold browse forget`: `purge` (every browse store), then the shared finish and the
    browse stores compacted. The receipt; `removed` holds purge's counts too."""
    from keepfold.browse import forget as bf
    from keepfold.browse import sites

    seams.check(vault.root, "write")
    held = tombstone.add(vault, tombstone.host_entries(rule.hosts), "browse")  # before an import
    dropped: set[str] = set()  # a category's sites: their hosts join the tombstone
    removed = Counter(bf.purge(vault, rule, hosts=dropped))
    held += tombstone.add(vault, tombstone.host_entries(dropped), "browse")
    fin = _finish(vault, build=False)
    fin.pop("index").release()  # no page's text is named in this receipt: the file closes now
    removed.update(fin)  # adds
    with sites.busy(vault, bf.FORGET_WAIT_S):
        removed["compacted"] += sum(_compact(p) for p in _stores(vault.root, BROWSE_DBS))
    removed["tombstone"] = held
    left = [
        "Your browsers still hold their recent history: "
        + (
            "Keepfold leaves these sites out of every import from now on."
            if held
            else "add it to browse.deny_domains (or set the category to skip) so the next "
            "import leaves it out."
        )
    ]
    return _receipt(what, removed, vault, ["browse"], set(), extra=left)


# ---- finding what to forget ---------------------------------------------------------------


def _page(vault: Vault, id: str) -> tuple[str, Path]:
    """(kind, path) of page `id`: a bare id, `<folder>/<id>` or `people/<slug>`."""
    ref = id.strip().removesuffix(".md")
    folder, _, stem = ref.rpartition("/")
    if ID_RE.fullmatch(stem):
        for kind in vault.KIND_DIRS:
            for d in vault.dirs(kind):
                if folder in ("", d) and (p := vault.root / d / f"{stem}.md").is_file():
                    if kind in NOT_PAGES:
                        raise invalid(f"{ref} is a {kind} page: {NOT_PAGES[kind]}.")
                    return kind, p
    raise VaultError(
        "unknown_id",
        f"No page '{ref}'; use its id (as keepfold_find shows it), "
        "people/<slug> or me/<page>^c-xxxxx.",
    )


def _claim_rows(vault: Vault, page_: str | None, cid: str) -> list[dict]:
    from keepfold import claims

    rows = [r for r in claims.rows(vault) if r["id"] == cid and page_ in (None, r["page"])]
    if not rows:
        raise VaultError(
            "unknown_id",
            f"No claim line ^{cid}"
            + (f" on me/{page_}" if page_ else "")
            + "; read the me/ page and use a line's ^c-xxxxx id.",
        )
    return rows


def _page_hashes(note, chats_: list[dict]) -> set[str]:
    """What an import must not bring back of a page that goes whole (hashes, `tombstone`): its
    chats, the sha and origin an imported page's header carries, and its list lines (a month
    page's events)."""
    from keepfold import sources

    out = {tombstone.chat_entry(str(c.get("source")), str(c.get("chat_id"))) for c in chats_}
    out |= {tombstone.sha_entry(h) for h in sources._HASH.findall(note.body)}
    if (m := sources.HEADER.search(note.body)) and m[3]:
        out |= tombstone.lines([m[3]])
    return out | tombstone.lines(
        ln for ln in note.body.splitlines() if ln.startswith("- ") and len(tombstone.words(ln)) >= 3
    )


def _chat_ledgers(vault: Vault, pids: set[str]) -> dict[str, list[dict]]:
    """The chat_saved payloads (any, voided too) that list each page of `pids`: its chats, from
    one pass over the log however many pages ask."""
    from keepfold.events import EventLog

    out: dict[str, list[dict]] = {p: [] for p in pids}
    for e in EventLog(vault).iter_events():
        if (
            e.get("kind") == "log"
            and isinstance(p := e.get("payload"), dict)
            and p.get("kind") == "chat_saved"
        ):
            for pid in pids.intersection(x for x in p.get("pages") or [] if isinstance(x, str)):
                out[pid].append(p)
    return out


# ---- sweeping ---------------------------------------------------------------------------------


def _texts(texts, names=(), more=(), known=()) -> tuple[set[str], set[str]]:
    """(texts swept from Keepfold's own files, from chats). A free text is swept only when it is
    specific: MIN_CHAT characters, or MIN_TEXT and two words or more ("Python" alone would
    hit years of chats); from chats, MIN_CHAT. A person's name (`names`) is swept everywhere
    from MIN_TEXT, one word too: forgetting a person means every mention of them. The name
    phrases (`_phrases`) of `texts` and of `more` (a forgotten page's body: no bare pairs, as
    its other names are forgotten only in its own words) are swept from both, however short:
    a chat says "Hunter 350" where the forgotten line said "Royal Enfield Hunter 350". The names
    `known` (`_known`) that `texts` or `more` hold in any case or script are swept too (`_seen`)."""

    def norm(t):
        return " ".join(str(t).split())

    names = {n for n in map(norm, names) if len(n) >= MIN_TEXT}
    own = {t for t in map(norm, texts) if len(t) >= MIN_CHAT or (len(t) >= MIN_TEXT and " " in t)}
    found = (
        {p for t in texts for p in _phrases(str(t))}
        | {p for t in more for p in _phrases(str(t), pairs=False)}
        | _seen([*texts, *more], known)
    )
    return own | names | found, {t for t in own if len(t) >= MIN_CHAT} | names | found


# a capitalized word is a name, but a month or a weekday ("in October 2026" is no name)
CALENDAR = frozenset(
    "january february march april may june july august september october "
    "november december monday tuesday wednesday thursday friday saturday "
    "sunday".split()
)
TITLES = frozenset({"dr", "mr", "mrs", "ms", "prof", "st"})  # "Dr. Farah": no sentence end
EDGE = "\"'“”‘’()[]{}<>,;:.!?*_`"
MAX_PHRASES = 400


def _known(vault: Vault) -> set[str]:
    """The names Keepfold already knows: every people page's title and aliases (whitespace
    normalized) that is two words or more, or a caseless-script word (a lone Latin word is no
    name here: "Ramesh" is another chat's Ramesh too)."""
    from keepfold.index import aliases

    out = set()
    for n in vault.iter_notes("person"):
        for name in (str(n.fields.get("title") or ""), *aliases(n.fields)):
            name = " ".join(str(name).split())
            if len(name) >= 2 and (" " in name or CJK.search(name)):
                out.add(name)
    return out


def _seen(texts, known) -> set[str]:
    """The names in `known` that `texts` hold whole, in any case or script: a chat that wrote
    "ramesh bhaiya" or "रमेश शर्मा" names the same person as the page that says so. Capitalised
    names are `_phrases`'s; these are the ones it cannot see."""
    flat = [" ".join(str(t).split()).casefold() for t in texts]
    return {
        n
        for n in known
        if any(n.casefold() in t for t in flat)
        and any(re.search(_pattern([n]).pattern, t, re.IGNORECASE) for t in flat)
    }


def _phrases(text: str, pairs: bool = True) -> set[str]:
    """The name phrases of a forgotten text: each run of 2 to 4 words inside one clause that
    holds a name word (capitalized but not first in its sentence, not a stopword, month,
    weekday or a title like Dr alone): two words only when both are names or numbers ("Farah
    Siddiqui", "Hunter 350"), three or four when two of them are not stopwords ("key Ramesh
    bhaiya"). A lone word never
    ("Ramesh", "Pune": another chat's Ramesh is someone else), nor a run of small words around
    one ("in the US"), so a chat keeps what does not carry the forgotten thing.
    shortcut: the first MAX_PHRASES (a long page's body); a later name is left in chats."""
    from keepfold.index import STOPWORDS

    out: list[str] = []
    for line in text.splitlines():
        words, first = [], True  # (word, "name" | "num" | "", a stopword); first: sentence start
        clauses = [words]
        for tok in line.split():
            core = tok.strip(EDGE)
            if tok[0] in EDGE and words:
                clauses.append(words := [])
            if re.search(r"\w", core):  # not a bullet or a heading's marks
                low = core.casefold()
                kind = (
                    "num"
                    if any(c.isdigit() for c in core)
                    else "name"
                    if core[0].isupper()
                    and not first
                    and len(core) > 1
                    and low not in STOPWORDS
                    and low not in CALENDAR
                    else ""
                )
                words.append((core, kind, low in STOPWORDS))
                first = False
            if tok[-1] in ".!?" and core.casefold() not in TITLES:
                first = True
            if tok[-1] in EDGE and words:
                clauses.append(words := [])
        for ws in clauses:
            for n in (2, 3, 4)[not pairs :]:
                for i in range(len(ws) - n + 1):
                    run = ws[i : i + n]
                    if not any(k == "name" and w.casefold() not in TITLES for w, k, _ in run):
                        continue
                    if all(k for _, k, _ in run) if n == 2 else sum(not s for _, _, s in run) >= 2:
                        out.append(" ".join(w for w, _, _ in run))
    return set(out[:MAX_PHRASES])


# a word character: \w, the hyphen and the combining marks of Indic scripts (Devanagari to
# Malayalam) that \w leaves out ("शर्मा" ends in a vowel sign); a name must not match inside a longer
# word
WORD = "[\\w\\-\u0300-\u036f\u0900-\u0dff]"
CJK = re.compile("[\u3040-\u30ff\u3400-\u9fff]")  # no spaces between words: no edge to check


def _edge(c: str) -> bool:
    """Whether a text starting or ending in `c` needs a word edge."""
    return bool(re.match(WORD, c)) and not CJK.match(c)


def _pattern(texts, refs=None, exact: bool = True) -> re.Pattern | None:
    """Each of `texts` whole (not inside a longer word or id), any case, any run of whitespace
    between its words; each page in `refs` ({`<folder>/<id>`: kind}) never as a substring, only
    in its link forms ([[id]], [[id|...]], [[id#...]], <folder>/<id>, and `<kind> <id>` as
    session notes name it) and, with `exact`, as a whole string, case as written."""
    alts = [
        (rf"(?<!{WORD})" if _edge(t[0]) else "")
        + r"\s+".join(map(re.escape, t.split(" ")))
        + (rf"(?!{WORD})" if _edge(t[-1]) else "")
        for t in sorted(filter(None, texts), key=len, reverse=True)
    ]
    for ref, kind in (refs or {}).items():
        folder, _, pid = ref.rpartition("/")
        f, i, k = re.escape(folder), re.escape(pid), re.escape(kind)
        link = (
            rf"\[\[(?:{f}/)?{i}(?:[#|][^\]\n]*)?\]\]|(?<![\w.-]){f}/{i}(?:\.md)?(?![\w-])"
            rf"|(?<![\w-]){k} {i}(?![\w-])"
        )
        alts.append(f"(?-i:{link}" + (rf"|\A{i}\Z" if exact else "") + ")")
    return re.compile("|".join(alts), re.IGNORECASE) if alts else None


def _needles(texts, refs=(), hashes=()) -> list[str] | None:
    """Casefolded words one of which every match holds as written in a file, so a file without
    any is skipped unread (JSON escapes only quotes, backslashes, control and, from some
    writers, non-ASCII characters); None (read every file) when a text has no such word."""
    out = [*(r.rpartition("/")[2] for r in refs), *hashes]
    for t in texts:
        w = max(t.split(), key=len)
        if not (w.isascii() and w.isprintable()) or '"' in w or "\\" in w:
            return None
        out.append(w)
    return [n.casefold() for n in out]


def _scrub(v, pat: re.Pattern | None, hashes=frozenset(), keep=frozenset()):
    """`v` with each match of `pat` in a string replaced by MARK, a string that is one of
    `hashes` replaced (in a list: dropped) and a dict entry keyed by a match dropped; the
    values of dict keys in `keep` stay as they are."""
    if isinstance(v, str):
        return MARK if v in hashes else (pat.sub(MARK, v) if pat else v)
    if isinstance(v, list):
        return [_scrub(x, pat, hashes, keep) for x in v if not (isinstance(x, str) and x in hashes)]
    if isinstance(v, dict):
        return {
            k: x if k in keep else _scrub(x, pat, hashes, keep)
            for k, x in v.items()
            if k not in hashes and not (pat and pat.search(k))
        }
    return v


def _lines(path: Path, fix, needles=None) -> tuple[str, int] | None:
    """Each line of a JSONL file through `fix` (a parsed object -> new object; an unparsable
    line is passed as its text); (new text, lines changed), None when unreadable or when it
    holds none of `needles` (`_needles`)."""
    try:
        text = path.read_bytes().decode("utf-8")
    except OSError, UnicodeDecodeError:
        return None
    if needles is not None and not any(n in text.casefold() for n in needles):
        return None
    out, n = [], 0
    for line in text.splitlines(keepends=True):
        body = line.rstrip("\r\n")
        if (new := _line(body, fix)) != body:
            n += 1
            line = new + line[len(body) :]
        out.append(line)
    return "".join(out), n


def _line(body: str, fix) -> str:
    """One JSONL line (no line end) through `fix`, as `_lines` takes it; the same text when
    unchanged."""
    try:
        obj = json.loads(body)
    except ValueError:
        obj = body
    if (new := fix(obj)) == obj:
        return body
    return (
        new if isinstance(new, str) else json.dumps(new, ensure_ascii=False, separators=(",", ":"))
    )


def _write(vault: Vault, path: Path, text: str) -> None:
    vault._atomic_write(path, text)  # a vault file or a chat transcript: temp file, os.replace


def _rewrite(vault: Vault, p: Path, fix, needles) -> int:
    """A JSONL file of the vault through `_lines`: checked outside the vault lock (most files
    hold nothing), then read again and replaced under it, so AI apps' writes wait for one
    file at most, never the whole sweep. Lines changed."""
    if not ((got := _lines(p, fix, needles)) and got[1]):
        return 0
    with vault.lock():
        if (got := _lines(p, fix)) and got[1]:  # again: it may have grown meanwhile
            _write(vault, p, got[0])
            return got[1]
    return 0


def _sweep(vault: Vault, texts, hashes=frozenset(), refs=(), names=(), more=(), known=()) -> dict:
    """Every store's copies of `texts` (those `_texts` keeps), `hashes` and the pages `refs`,
    one file at a time; counts."""
    out = {}
    own, chat = _texts(texts, names, more, known)
    pat, chat_pat = _pattern(own, refs), _pattern(chat, refs, exact=False)
    # first: an import then skips it
    if n := tombstone.add(vault, tombstone.phrases(own, chat), "phrases"):
        out["tombstone"] = n
    from keepfold import foldcache

    foldcache.drop(vault)  # `run_due` sweeps with no `_finish`: the fold slots hold question text
    if pat is None and not hashes:
        return out

    def event(ev):
        if not isinstance(ev, dict):
            return pat.sub(MARK, ev) if pat else ev
        if ev.get("kind") == tombstone.KIND:  # the ledger: fingerprints, never text
            return ev
        return {k: v if k in KEEP else _scrub(v, pat, hashes, FOLD) for k, v in ev.items()}

    return out | _walk(
        vault, event, pat, chat_pat, hashes, _needles(own, refs, hashes), _needles(chat, refs)
    )


def _walk(vault: Vault, event, pat, chat_pat, hashes, needles, chat_needles) -> dict:
    """`_sweep`'s pass over every store, one file at a time: each event through `event`, the
    rest by `pat` (`chat_pat` for chats) and `hashes`; `needles` skip files unread. Counts."""
    root, out = vault.root, {}
    ledger = _ledger_pages(vault)  # before the events are rewritten: a warm parse, not a re-read
    for p in sorted((root / "events").glob("*/*/*.jsonl")):
        if n := _rewrite(vault, p, event, needles):
            out["events"] = out.get("events", 0) + n
    mine = [
        *(root / f for f in OWN_FILES),
        *(p for d in OWN_DIRS for p in (root / d).rglob("*.md")),
    ]
    chat_pages = [*(root / CHAT_ARCHIVE).glob("*.md"), *ledger]
    for p, use in [*((p, pat) for p in mine), *((p, chat_pat) for p in dict.fromkeys(chat_pages))]:
        if use is not None and p.is_file() and _sweep_page(vault, p, use):  # locks per page
            out["pages"] = out.get("pages", 0) + 1
    logwriter.flush(vault)  # this process's queued log rows land and are swept below ...
    fix = _cache_fix(pat, hashes)
    logwriter.rewrite(vault, lambda ln: _line(ln, fix))  # ... or are swept in the queue
    cache = root / ".keepfold"
    for p in sorted(cache.rglob("*.json*")) if cache.is_dir() else []:
        rel = p.relative_to(cache).parts
        if p.suffix not in (".json", ".jsonl") or rel[0] in SKIP_CACHE or p.name in UNSWEPT:
            continue
        if rel[:2] == ("browse", "chat"):  # the local Chat's history: a chat
            n = _sweep_json(vault, p, chat_pat, (), chat_needles)
        else:
            n = _sweep_json(vault, p, pat, hashes, needles)
        if n:
            out["caches"] = out.get("caches", 0) + 1
    if chat_pat is not None:
        swept = _sweep_transcripts(vault, chat_pat, chat_needles)
        if swept:
            out["chats"] = len(swept)
            out["chat_state"] = _drop_state(vault, swept, mark=False)
        out["chat_state"] = out.get("chat_state", 0) + _scrub_state(vault, chat_pat)
    return {k: n for k, n in out.items() if n}


def _sweep_page(vault: Vault, p: Path, pat: re.Pattern) -> bool:
    """One page Keepfold wrote: each copy replaced; an inbox line holding one goes whole."""

    def change(text: str) -> str:
        if p.name == "inbox.md":
            return "".join(ln for ln in text.splitlines(keepends=True) if not pat.search(ln))
        return pat.sub(MARK, text)

    try:
        text = p.read_bytes().decode("utf-8")
    except OSError, UnicodeDecodeError:
        return False
    if change(text) == text:
        return False
    return vault.update_text(p, change)


def _sweep_json(vault: Vault, p: Path, pat, hashes, needles) -> bool:
    """One .keepfold cache, as `_rewrite` does (a .json file whole)."""
    if pat is None and not hashes:
        return False
    if p.suffix == ".jsonl":
        return bool(_rewrite(vault, p, _cache_fix(pat, hashes), needles))

    def scrubbed():  # the new content, None when there is nothing to change
        try:
            raw = p.read_bytes().decode("utf-8")
            if needles is not None and not any(n in raw.casefold() for n in needles):
                return None
            data = json.loads(raw)
        except OSError, ValueError:
            return None
        return None if (out := _scrub(data, pat, hashes)) == data else out

    if scrubbed() is None:  # outside the lock: most caches hold nothing
        return False
    with vault.lock():
        if (out := scrubbed()) is None:
            return False
        _write(vault, p, json.dumps(out, ensure_ascii=False))
    return True


def _cache_fix(pat, hashes):
    """`_lines`'s fix for a .keepfold JSONL cache: an object scrubbed, a bare text swept. A
    recall-log row (`query` and `ids`) whose ids lost a forgotten page found it, so its query
    goes whole too: a lone name asked for is in no phrase `pat` holds."""

    def fix(o):
        if isinstance(o, str):
            return pat.sub(MARK, o) if pat else o
        new = _scrub(o, pat, hashes)
        if (
            isinstance(o, dict)
            and "query" in o
            and isinstance(o.get("ids"), list)
            and new.get("ids") != o["ids"]
        ):
            new["query"] = MARK
        return new

    return fix


# ---- the ledger again (R17b) ------------------------------------------------------------------


class _Gone:
    """A tombstone standing in for `_walk`'s regex: `sub` redacts page text (a phrase never runs
    across a newline, so a `---` or a bullet stays) and `search` tells. A string that is an id
    is redacted too when it is a forgotten page's id or holds a forgotten phrase."""

    def __init__(self, tomb: tombstone.Tombstone, chat: bool):
        self.tomb, self.chat = tomb, chat

    def sub(self, _mark: str, s: str) -> str:
        return self.tomb.redact(s, self.chat, lines=True)

    def search(self, s: str) -> bool:
        return self.sub(MARK, s) != s


def reapply(vault: Vault, tomb: tombstone.Tombstone | None = None) -> dict:
    """The ledger applied again to a vault that may still hold what it took (a restored backup,
    another device's files): pages a forget took and claim lines it dropped go again, each
    forgotten phrase is swept from the stores a forget sweeps (`_walk`), and the index
    store and vectors are scrubbed again. Counts; nothing to do with an empty ledger. A forget
    under a key this device lacks cannot be applied (its fingerprints cannot be told); the rest
    is, so one lost key never stops the others. The AI apps' rules files are left alone: a
    restore's folder is not the vault they point at."""
    from keepfold import claims, people, relink

    seams.check(vault.root, "write")
    tomb = tomb or tombstone.of(tombstone.ledger(vault))
    if not tomb:
        return {}
    out, root = Counter(), vault.root
    for kind in vault.KIND_DIRS:
        for d in vault.dirs(kind):
            for p in sorted((root / d).glob("*.md")):
                if kind in NOT_PAGES or not tomb.page(p.relative_to(root).as_posix()):
                    continue
                if kind == "person":
                    out.update(people.drop_voice(vault, people.PREFIX + vault.read_path(p).id))
                out["page"] += vault.remove(p)
                if kind == "person":
                    relink.apply(vault, relink.people_fixes(vault))
    for r in claims.rows(vault):
        if tomb.claim(r["page"], r["id"]):
            vault.update_text(
                root / "me" / f"{r['page']}.md",
                lambda t, r=r: claims.drop(t, r["page"], r["id"])[0],
            )
            out["lines"] += 1
    out.update(
        _walk(
            vault,
            lambda ev: tomb.event(ev) if isinstance(ev, dict) else tomb.redact(ev),
            _Gone(tomb, False),
            _Gone(tomb, True),
            frozenset(),
            None,
            None,
        )
    )
    fin = _finish(vault, mark=False, full=True, build=False)  # a restore changed files under it
    fin.pop("index_left")
    fin.pop("index").release()  # the file closed (opened again on use): a restore moves this folder
    return {k: n for k, n in (out + Counter(fin)).items() if n}


def _applied() -> tuple[Path, dict]:
    p = Path.home() / ".keepfold" / APPLIED
    try:
        data = json.loads(p.read_text("utf-8"))
    except OSError, ValueError:
        data = {}
    return p, data if isinstance(data, dict) else {}


def mark_applied(vault: Vault, ids) -> None:
    """Ledger events this device has applied to `vault` (written by its own forget, or
    re-applied), so `reapply_due` passes them by. Per device, so outside the vault."""
    from keepfold import atomic

    p, data = _applied()
    have = set(data.get(str(vault.root)) or [])
    if set(ids) - have:
        data[str(vault.root)] = sorted(have | set(ids))
        p.parent.mkdir(parents=True, exist_ok=True)
        atomic.replace(p, json.dumps(data))


def reapply_due(vault: Vault) -> dict:
    """`reapply` when the ledger holds events this device neither wrote nor applied (another
    device's forget, synced in): the app's periodic pass, through `run_due`. Counts; {} when
    there is none. An event under a key this device lacks waits (it is not marked applied, and
    does not start a sweep by itself); the ones under keys it has are applied now. One sweep
    at a time per vault (a lock file): a caller that finds another sweeping, the app and an MCP
    server for one, skips it cleanly with {}."""
    try:
        with vault.job_lock(SWEEP_LOCK, 0.2, "another sweep runs"):
            return _reapply_due(vault)
    except VaultError as e:
        if e.code == "busy":
            return {}
        raise


def _reapply_due(vault: Vault) -> dict:
    evs = tombstone.ledger(vault)
    tomb = tombstone.of(evs)
    done = set(_applied()[1].get(str(vault.root)) or [])
    # not the ids of a forget this process is running (`tombstone.PENDING`): its own sweep marks
    # them when it ends, and a pass that runs meanwhile must not do it early
    ready = ({e["id"] for e in evs} - done) & tombstone.applicable(evs, tomb) - set(
        tombstone.PENDING.get(vault.root, ())
    )
    if not ready:
        return {}
    out = reapply(vault, tomb)
    mark_applied(vault, ready)
    if tomb.missing:
        log.warning(
            "forget: this device lacks the key(s) %s, so what was forgotten under them "
            "is not applied here",
            ", ".join(sorted(tomb.missing)),
        )
    return out


def sweep_synced(vault: Vault, wait: bool = True) -> threading.Thread | dict:
    """`reapply_due` for a process that is not the app (a CLI command, an MCP server), which
    would otherwise never sweep a ledger another device synced in; the vault's own commit
    afterwards. Never raises: a failed sweep is logged and the next pass tries again. `wait`
    False: in a daemon thread (the MCP server's start must not wait for it); the thread."""

    def run() -> dict:
        # a Vault of its own: the caller's (the MCP server's) `written` map holds the live
        # session's files, which this commit must never take. `reapply_due` takes the sweep lock:
        # servers that start together skip it when another holds it.
        own = Vault(vault.root)
        try:
            out = reapply_due(own)
            if out and own.writes:
                from keepfold import session

                session._commit(own, "keepfold: forget (synced)", own.wrote_since(0))
            return out
        except Exception as e:  # noqa: BLE001 - a sweep is never worth a crash
            log.warning("forget: the synced forgets were not applied (%s)", e)
            return {}

    if wait:
        return run()
    t = threading.Thread(target=run, name="keepfold-forget-sweep", daemon=True)
    t.start()
    return t


# ---- chats ------------------------------------------------------------------------------------


def _ledger_pages(vault: Vault) -> list[Path]:
    """The chat pages the chat_saved ledger names (archive/chats/ or resources/)."""
    from keepfold.events import EventLog

    out = []
    for e in EventLog(vault).iter_events():
        p = e.get("payload")
        if e.get("kind") == "log" and isinstance(p, dict) and p.get("kind") == "chat_saved":
            for pid in p.get("pages") or []:
                if isinstance(pid, str) and ID_RE.fullmatch(pid):
                    out += [
                        f
                        for d in vault.dirs("resource")
                        if (f := vault.root / d / f"{pid}.md").is_file()
                    ]
    return out


def _transcripts() -> list[tuple[str, Path]]:
    """(chat_import's state key, path) of every transcript Keepfold keeps: the imported exports
    and the live logs under chats.export_root(); Claude Code's own are not Keepfold's."""
    from keepfold import chats

    out = []
    for d, source in [*chats.EXPORT_DIRS.values(), (chats.LIVE, chats.LIVE)]:
        out += [
            (f"{source}:{d}/{p.stem}", p) for p in sorted((chats.export_root() / d).glob("*.jsonl"))
        ]
    return out


def _chat_lock(vault: Vault):
    return vault.job_lock(
        ".keepfold/chat-import.lock",
        10,
        "A chat import is running; try the forget again in a minute.",
    )


def _sweep_transcripts(vault: Vault, pat: re.Pattern, needles) -> list[str]:
    """Each copy of a text in the transcripts Keepfold keeps, replaced; their state keys."""
    swept = []
    with _chat_lock(vault):
        for key, p in _transcripts():
            got = _lines(
                p, lambda o: _scrub(o, pat) if not isinstance(o, str) else pat.sub(MARK, o), needles
            )
            if got and got[1]:
                # shortcut: a live log appended to during this rewrite loses that turn; a forget
                # is rare and the next turn logs again
                _write(vault, p, got[0])
                swept.append(key)
    return swept


def _drop_chats(vault: Vault, chats_: list[dict]) -> int:
    """A forgotten chat page's chats: the transcript Keepfold keeps deleted, and its state record
    replaced by a mark (no text) that makes chat_import skip that chat for good, so neither a
    later turn nor importing the export again brings it back. How many transcripts went."""
    from keepfold import chats

    n = 0
    with _chat_lock(vault):
        for c in chats_:
            cid = str(c.get("chat_id") or "")
            if c.get("source") != "claude-code" and re.fullmatch(r"[\w.-]+/[\w.-]+", cid):
                p = chats.export_root() / f"{cid}.jsonl"
                if p.is_file():
                    p.unlink()
                    n += 1
    _drop_state(vault, [f"{c.get('source')}:{c.get('chat_id')}" for c in chats_], mark=True)
    return n


def _drop_night(vault: Vault, items: list[str]) -> int:
    """The night ledger's rows of a forgotten page and its chats (any pass); none when the
    ledger was never made. Rows deleted; not on the receipt (ids and hashes, never text)."""
    from keepfold.night import ledger, nli

    nli.forget(vault, items)  # R61 Q3: its app-only store of flags with a private page
    if not (vault.root / NIGHT).is_file():
        return 0
    with closing(ledger.Ledger(vault)) as led:
        return led.forget(items)


def _db(path: Path) -> sqlite3.Connection:
    con = sqlite3.connect(path, timeout=10, isolation_level=None)
    con.execute("PRAGMA secure_delete=ON")
    return con


def _drop_state(vault: Vault, keys: list[str], mark: bool) -> int:
    """chat_import's records of `keys`: deleted (the swept transcript is read again from the
    start), or with `mark` replaced by {"adopted": "forgotten"}. Rows changed."""
    p = vault.root / STATE
    if not keys or not p.is_file():
        return 0
    n = 0
    with _chat_lock(vault), closing(_db(p)) as con:
        for k in keys:
            if mark:  # the sig stays: unchanged it is not read; changed, `adopted` skips it
                n += con.execute(
                    "UPDATE files SET data = ? WHERE key = ?",
                    (json.dumps({"adopted": "forgotten"}), k),
                ).rowcount
                n += con.execute(
                    "INSERT OR IGNORE INTO files VALUES (?, 0, 0, ?)",
                    (k, json.dumps({"adopted": "forgotten"})),
                ).rowcount
            else:
                n += con.execute("DELETE FROM files WHERE key = ?", (k,)).rowcount
    return n


def _scrub_state(vault: Vault, pat: re.Pattern) -> int:
    """Copies left in chat_import's records (a Claude Code chat's summary): replaced."""
    p = vault.root / STATE
    if not p.is_file():
        return 0
    n = 0
    with _chat_lock(vault), closing(_db(p)) as con:
        for key, data in con.execute("SELECT key, data FROM files").fetchall():
            try:
                rec = json.loads(data)
            except TypeError, ValueError:
                continue
            if (new := _scrub(rec, pat)) != rec:
                con.execute("UPDATE files SET data = ? WHERE key = ?", (json.dumps(new), key))
                n += 1
    return n


# ---- finishing ------------------------------------------------------------------------------


def _finish(vault: Vault, mark: bool = True, full: bool = False, build: bool = True) -> dict:
    """The search index store (`.keepfold/index.db`) brought level with the pages and scrubbed in
    place, the vectors of pages that went or changed deleted, the SQLite stores compacted,
    damaged copies of them deleted. `mark`: the forget this process runs is applied now (a
    `reapply` is not that forget: it leaves the mark to the forget in flight). `full`: read
    every page's stat, for a vault that changed under the store (a restore); else only the
    files this forget wrote (`_flow` opened the store first, so each was marked). `build`: a
    vault with no store gets one now, for the receipt's list of pages that still mention the
    text; without it (a restore's re-apply, a browse forget) there is nothing to scrub."""
    from keepfold import ann, brainmap, foldcache, quarantine, semantic
    from keepfold.events import EventLog

    # approximate-tier index files hold page vectors: deleted. A tier that fails must not stop the
    # forget half way: every step below runs, then the first error is raised
    ann_error = None
    try:
        ann.drop(vault.root)
    except Exception as e:  # noqa: BLE001
        ann_error = e
    foldcache.drop(vault)  # the fold checkpoints hold question text: deleted, rebuilt by a refold
    prefetch.clear(vault.root)  # the brain's kept prime selections hold page text, as the maps do
    # the files the sweep left clean are recorded so, so later reads (the prime hook's too) skip
    # them instead of redacting a big log again
    EventLog(vault).settle()
    _brain_compact(vault.root)  # a brain of another process lets go of the store and the maps
    if (vault.root / ".keepfold" / "vectors").is_dir():  # release collects garbage: not for nothing
        semantic.release(vault.root)  # this process's maps: a mapped file cannot be replaced
    store, left = _scrub_store(vault, full, build)
    if mark and (ids := tombstone.PENDING.pop(vault.root, None)):  # its sweep ended: applied
        mark_applied(vault, ids)
    out = {
        "index_store": int(store is not None and left == 0),
        "vectors": semantic.prune(vault),
    }  # zeroes the float32 rows; VACUUM: its own DB lock
    out["vectors"] += _compact_vectors(vault)  # copied without the dead rows, the old file gone
    try:  # again: a build that read the rows before the prune and landed its files since is gone
        ann.drop(vault.root)  # (the prune changed the stamp, so a later build deletes its own)
    except Exception as e:  # noqa: BLE001
        ann_error = ann_error or e
    for rel in (brainmap.BLOB, brainmap.MEMO):  # the same for the brain map's view caches: their
        vault.remove(vault.root / rel)  # writes check the stamp, which only the prune changed
    out["compacted"] = sum(_compact(p) for p in _stores(vault.root, DBS))
    out["damaged"] = sum(vault.remove(p) for p in quarantine.found(vault.root))
    if ann_error is not None:
        raise ann_error
    return {**out, "index": store, "index_left": left}


def _brain_compact(root: Path) -> None:
    """The brain of another process asked to let go of the store and the maps
    (`index_admin.brain_compact`), so the compaction below finds no reader that pins a WAL
    frame and no mapped file; `_truncate` asks again while a checkpoint stays busy."""
    from keepfold import index_admin

    index_admin.brain_compact(root)


TRUNCATE_TRIES = 6


def _truncate(con: sqlite3.Connection, root: Path | None = None) -> bool:
    """`PRAGMA wal_checkpoint(TRUNCATE)` until it reports busy = 0 (a reader pinned a frame:
    ask the brain to let go again, wait a little). False when it never did."""
    for i in range(TRUNCATE_TRIES):
        if con.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0] == 0:
            return True
        if root is not None:
            _brain_compact(root)
        time.sleep(0.05 * 2**i)
    return False


def _scrub_store(vault: Vault, full: bool, build: bool = True):
    """(the vault's IndexStore, 0), or (store, 1) when text of a forgotten page may still sit in
    its files. The store is brought level with the pages (`full`: every stat; else only the
    files this process wrote), then `IndexStore.scrub`: the freed pages zeroed (secure_delete),
    the phonetic tables merged without the dropped rows, the WAL truncated, with the checkpoint
    asked again while a reader pins it. A store with no file (nothing was ever written) is built
    first, so the receipt can name the pages that still mention the text. If the file cannot be
    scrubbed it is deleted whole and built again; if even that fails the caller says so."""
    from keepfold import index_admin
    from keepfold.catalog import Catalog
    from keepfold.index_store import IndexStore, _unlink

    store = IndexStore.open(vault)
    # copies of a damaged file, and an old index-snapshot.json (no core code reads or writes one
    # now; one left by an older Keepfold or a downgrade holds page text this forget cannot sweep)
    left = sum(
        not _unlink(p)
        for p in (
            *(vault.root / ".keepfold").glob("index.db.bad-*"),
            vault.root / index_admin.SNAPSHOT,
        )
    )
    cat = Catalog.load(vault)
    store.catalog = cat
    try:
        fresh = not store.is_open() and not (store.path and store.path.is_file())
        if fresh and not build:
            return store, left
        store.sync(cat, None if full or fresh else ())
        if store.pending():  # busy: the files were not read, so their old text is still in it
            raise sqlite3.OperationalError("busy")
        store.scrub()
        if store.path is not None:
            with store.lock:
                if not _truncate(store.db, vault.root):
                    raise sqlite3.OperationalError("busy")
        # shortcut: the file is not VACUUMed (secure_delete zeroes what a page frees, and a
        # VACUUM of a 50k store costs seconds a forget); upgrade if the file's size matters
        return store, left
    except sqlite3.Error as e:
        log.warning(
            "forget: the index store could not be scrubbed (%s), deleting it", type(e).__name__
        )
    store.rebuild("full")  # the file and its WAL deleted, an empty one made
    try:  # a file another process holds open stays: then its old rows are still there
        left += store.count(open_only=False) > 0
    except sqlite3.Error:
        left += 1
    return store, left


def cache_files(root: Path) -> list[Path]:
    """The files of the cache registry (`CACHES`) that exist under the vault at `root`."""
    kf = Path(root) / ".keepfold"
    return sorted(p for pat in CACHES for p in kf.glob(pat) if p.is_file())


def _stores(root: Path, rels) -> list[Path]:
    """The stores `rels` under `root`, a vector store as every search model's copy of it
    (`semantic.stores`: the fast model's under its own name, another's with its tag)."""
    from keepfold import semantic

    return [p for r in rels for p in (semantic.stores(root, r) if r in VECTOR_DBS else [root / r])]


def _compact(path: Path) -> bool:
    """Deleted rows overwritten, the WAL emptied into the file, the file rebuilt (VACUUM), so no
    free page or WAL frame keeps a forgotten row. False when absent or busy."""
    if not path.is_file():
        return False
    try:
        with closing(_db(path)) as con:
            _truncate(con, path.parents[1] if path.parent.name == ".keepfold" else None)
            con.execute("VACUUM")
            return _truncate(con)
    except sqlite3.Error as e:
        log.warning("forget: %s not compacted: %s", path.name, e)
        return False


def _compact_vectors(vault: Vault) -> int:
    """Each vector store's float32 file copied without its dead rows (`prune` zeroed the rows
    of the pages that went), so the old generation, and with it every zeroed row, is deleted;
    the old file stays (`keepfold doctor` lists it) while a program of another process maps it.
    Dead rows that went."""
    from keepfold import semantic, vecmap, vecstore

    n = 0
    for p in semantic.stores(vault.root):
        try:
            with closing(vecstore.connect(p, create=False)) as con:
                row = (
                    con.execute("SELECT dim FROM mat").fetchone()
                    if con.execute("SELECT 1 FROM sqlite_master WHERE name = 'mat'").fetchone()
                    else None
                )
            if row:
                mx = vecmap.Matrix.open(p, row[0])
                n += mx.compact()
                mx.close()  # lets go of the mapping and tries the old generations once more
        except (sqlite3.Error, OSError, ValueError) as e:  # a disposable cache: `leftovers`
            log.warning("forget: %s not compacted (%s)", p.name, type(e).__name__)
    return n


# ---- the receipt ------------------------------------------------------------------------------

TOMBSTONED = (
    "Future imports skip it: importing the same chat export, notes, calendar or "
    "browsing history again leaves it out. "
)
REMOVED = (
    ("page", "the page"),
    ("lines", "claim lines"),
    ("samples", "voice samples"),
    ("drafts", "voice drafts"),
    ("events", "events redacted (their ids, kinds, days and grades kept)"),
    ("pages", "of Keepfold's own pages swept (sessions, logs, chat pages)"),
    ("caches", "cache files swept"),
    ("chats", "chat transcripts swept or deleted"),
    ("chat_state", "chat import records"),
    ("vectors", "search vectors"),
    ("index_store", "search index scrubbed"),
    ("compacted", "databases compacted"),
    ("damaged", "files of damaged database copies deleted"),
    ("rules", "AI apps' rules files rewritten (the Keepfold block)"),
)


def _receipt(
    what: str,
    removed: dict,
    vault: Vault,
    paths: list[str],
    texts,
    raw: list[str] = (),
    chats_: list[dict] = (),
    extra: list[str] = (),
    rules: list[str] = (),
    refs=(),
    names=(),
    more=(),
    known=(),
) -> dict:
    root = vault.root
    idx = removed.pop("index", None)  # the IndexStore `_finish` scrubbed
    stuck = removed.pop("index_left", 0)
    held = removed.pop("tombstone", 0)
    removed = {**removed, "rules": len(rules)}
    own, chat = _texts(texts, names, more, known)
    pat = _pattern(own, refs)
    notes = [
        f'Every mention of "{n}" was redacted, including other people with that name.'
        for n in sorted(_texts((), names)[0])
    ]
    # the short names swept with it (`_phrases`), so the person sees what left other chats too
    if short := sorted(
        {p for t in texts for p in _phrases(str(t))}
        | {p for t in more for p in _phrases(str(t), pairs=False)}
    ):
        shown = ", ".join(f'"{p}"' for p in short[:10])
        notes.append(
            f"Short names from it were redacted wherever they appear, chats included: "
            f"{shown}"
            + (f" and {len(short) - 10} more" if len(short) > 10 else "")
            + ". A chat that used them for something else lost them there too."
        )
    if loose := sorted(_seen([*texts, *more], known)):
        notes.append(
            "Names Keepfold already knew were redacted in any case or script, chats "
            "included, so a lowercase or caseless mention ("
            + ", ".join(f'"{p}"' for p in loose[:10])
            + ") may have removed an unrelated "
            "mention of someone with that name."
        )
    if held:
        notes.append(
            TOMBSTONED + "Restoring an older backup beside this vault, or syncing "
            "another of your devices, forgets it again. Keepfold keeps fingerprints of "
            "it, never its text, locked with a key kept outside the vault."
        )
    left = list(extra)
    if (root / ".git").exists():
        spec = " ".join(f'--path "{p}"' for p in paths)
        left.append(
            f"The vault's git history still holds the old versions. Keepfold never "
            f"rewrites it; to remove them for good, run git filter-repo yourself: "
            f'git -C "{root}" filter-repo --invert-paths {spec} for a page, or '
            "--replace-text <file> (one `literal:<text>==>[forgotten]` line each) for "
            "a line, then delete any remote or cloned copy too."
        )
    from keepfold import backup

    try:
        bdir = backup.folder(root)
    except VaultError:  # backup.folder is inside the vault, where no backup is made
        bdir = None
    dirs = list(dict.fromkeys(filter(None, (bdir, root / ".keepfold" / "backups"))))  # + 0.x's
    for d in dirs:
        if (n := len(backup.zips(d))) or d == dirs[0]:
            k = backup.kinds(d)
            if k["portable"] or k["shreddable"]:  # R37: encrypted backups
                left.append(
                    f"Backups: {n} files in {d} hold the vault as it was: {k['plain']} plain "
                    f"zip{'s' * (k['plain'] != 1)}, {k['portable']} encrypted and portable (the "
                    f"file carries its own key: delete the file), {k['shreddable']} encrypted "
                    "and shreddable (`keepfold backup shred --before <date>` makes those "
                    "unreadable; it is not erasure: a copy of keyring.age or of the file made "
                    "earlier still opens). So does any file made with `keepfold backup --to`; "
                    "delete them to remove it."
                )
                continue
            left.append(
                f"Backups: {n} zip{'s' * (n != 1)} in {d} {'hold' if n != 1 else 'holds'} "
                "the vault as it was, as does any zip made with `keepfold backup --to`; "
                "delete them to remove it."
            )
    left += [f"{r}: the raw file this page was made from; delete it yourself." for r in raw]
    left.append(
        "Raw exports under raw/ and the export files you imported (in Downloads or "
        "wherever you saved them) still hold what they held."
    )
    from keepfold import watch

    if watch.watched(vault):
        left.append(
            "Watched folders and Zotero keep their files, and Keepfold keeps their paths "
            "(.keepfold/watch-files.json) so an unchanged file is not read again; a file "
            "that changes comes in again without the forgotten text (the page, file path "
            "and phrases are in the tombstone); delete it there, or stop watching its "
            "folder."
        )
    for c in chats_:
        if c.get("source") == "claude-code":
            left.append(
                f"Claude Code keeps its own transcript of chat {c.get('chat_id')} in "
                "~/.claude/projects; Keepfold will not import it again."
            )
    left.append(
        "AI apps keep what they were already sent: chats in Claude, ChatGPT and other "
        "apps, and any memory they keep of their own."
    )
    if held := _rules_left(pat):
        left.append(
            "AI apps' rules files, or the backups Keepfold keeps beside each one it "
            "changes (*.keepfold-<date>.bak), that still hold it; delete the backups (and "
            f"check the rules files) yourself: {', '.join(held)}."
        )
    if sync := _sync_service(root):
        left.append(
            f"The vault is in a {sync} folder: its version history and recycle bin may "
            "keep old copies."
        )

    def quoted(ts):  # case variants once
        return ", ".join(
            f'"{t}"' for t in sorted({t.casefold(): t for t in sorted(ts, reverse=True)}.values())
        )

    free = {" ".join(t.split()) for t in texts} - {""}
    if short := free - own:
        left.append(f"Too short or common to sweep safely: {quoted(short)}.")
    if short := own - chat:
        left.append(f"Too short to sweep from chats safely: {quoted(short)}.")
    if mine := _mentions(vault, pat, idx, own, refs):
        left.append(
            "Your own pages that still mention it (Keepfold leaves them as you wrote "
            f"them): {', '.join(mine[:5])}"
            + (f" and {len(mine) - 5} more" if len(mine) > 5 else "")
            + "."
        )
    if stuck:
        left.append(
            "The search index (.keepfold/index.db) could not be cleaned: another "
            "program holds it open, so it may still hold the text. Close Keepfold's "
            "other windows and AI apps, then run `keepfold index rebuild`."
        )
    if idx is not None:  # its file closed (opened again on use): a restore moves this folder
        idx.release()
    return {
        "what": what,
        "removed": {k: n for k, n in removed.items() if n},
        "notes": notes,
        "left": left,
        "rules": list(rules),
    }


_SYNC: dict[Path, tuple[float, str | None]] = {}
SYNC_TTL_S = 300.0


def _sync_service(root: Path) -> str | None:
    """`sync_copies.sync_service(root)` (its one list of sync services), kept for SYNC_TTL_S: it
    walks every file of the vault looking for conflict copies, a second at 50,000 pages, and a
    run of forgets would pay it each. shortcut: a conflict copy made within the last 5 minutes
    is not named; drop the cache entry (or lower the TTL) if that matters."""
    from keepfold import sync_copies

    now = time.monotonic()
    if (hit := _SYNC.get(root)) is None or now - hit[0] > SYNC_TTL_S:
        hit = _SYNC[root] = (now, sync_copies.sync_service(root))
    return hit[1]


def _rule_files() -> list[Path]:
    """Each AI app's rules file Keepfold keeps its block in (keepfold.app.targets), then the
    backups Keepfold made beside it."""
    from keepfold.app import targets

    out = []
    for t in targets.targets():
        if isinstance(t, targets.Rules):
            try:
                p = t.rule_path()
                out += [p, *sorted(p.parent.glob(f"{p.name}.keepfold-*.bak"))]
            except OSError, ValueError:
                continue
    return out


def _refresh_rules(vault: Vault) -> list[str]:
    """The AI apps' rules files whose Keepfold block (the pinned core) the forget changed,
    rewritten now through targets.refresh_rules: their paths."""
    from keepfold import clients
    from keepfold.app import targets

    before = set(_rule_files())
    try:
        rows = targets.refresh_rules(clients.server_entry(clients.mcp_command(), vault.root))
    except Exception as e:  # noqa: BLE001  (the app's own pass tries again; the receipt says)
        log.warning("forget: rules files not refreshed: %s", e)
        return []
    for b in set(_rule_files()) - before:  # this rewrite's backup: the old block, the rest is
        if b.suffix == ".bak":  # still in the file, so it would only keep the text
            b.unlink(missing_ok=True)
    return [r["file"] for r in rows]


def _rules_left(pat) -> list[str]:
    """The AI apps' rules files, and older backups Keepfold made beside them, still holding a
    match of `pat`."""
    if pat is None:
        return []
    out = []
    for f in _rule_files():
        try:
            if f.is_file() and pat.search(f.read_text(encoding="utf-8", errors="replace")):
                out.append(str(f))
        except OSError:
            continue
    return out


def _mentions(vault: Vault, pat, store, texts, refs) -> list[str]:
    """Pages Keepfold does not write that still hold a match of `pat`, from the index store
    `_finish` scrubbed (no second parse of every page). `texts` (the swept phrases) and `refs`
    (the forgotten pages') pick the candidates in the store (`IndexStore.mentioning`: a full-text
    phrase each, and the links to the ids, not a read of every page); `pat` decides, but one
    alternation of every phrase and link form costs ~20 ms a page at 100 pages forgotten, so each
    candidate is matched by a pattern of only the phrases and ids it holds (a casefolded substring
    test, whitespace folded; a non-ASCII one is always kept)."""
    if pat is None or store is None:
        return []
    skip = tuple(f"{d}/" for d in (*OWN_DIRS, CHAT_ARCHIVE, "browse"))
    refs = dict(refs or {})
    ids = [r.rpartition("/")[2] for r in refs]
    plain = [" ".join(t.split()).casefold() for t in texts]
    sub = [i.casefold() for i in ids]

    def holds(s: str) -> bool:
        low = " ".join(s.casefold().split())
        mine = _pattern(
            [t for t, p in zip(texts, plain, strict=True) if not p.isascii() or p in low],
            {
                r: k
                for (r, k), i in zip(refs.items(), sub, strict=True)
                if not i.isascii() or i in low
            },
        )
        return mine is not None and bool(mine.search(s))

    return sorted(
        rel
        for rel, body, fields in store.mentioning(
            [t for t in (*texts, *ids) if re.search(r"\w", t)], ids
        )
        if not rel.startswith(skip)
        and (holds(body) or holds(json.dumps(json.loads(fields), default=str, ensure_ascii=False)))
    )


def lines(receipt: dict) -> list[str]:
    """The receipt as the CLI prints it."""
    got = [
        f"{n if n != 1 or k not in ('page', 'index_store') else ''} {label}".strip()
        for k, label in REMOVED
        if (n := receipt["removed"].get(k))
    ]
    out = [f"forgot {receipt['what']}: removed " + ("; ".join(got) if got else "nothing")]
    out += [*(receipt.get("notes") or []), *(f"rewritten: {p}" for p in receipt.get("rules") or [])]
    return out + ["Keepfold cannot remove:"] + [f"- {x}" for x in receipt["left"]]
