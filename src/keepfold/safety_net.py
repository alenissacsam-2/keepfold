"""The chat safety net (`keepfold safety-net`, the app after each chat import): record what a chat
model forgot to log, from the chat pages already in the vault (chat_import).

A pass looks at chat pages (semantic.is_chat with `**Me:**` turns: an ordinary chat's turns, or
a coding summary's "In my words" lines; a coding summary without them is left out) that are new
or changed since the last pass. STATE (JSON under
`.keepfold/`, a git-ignored cache) keeps per resource page its (mtime_ns, size), the body hash
(chat_import._hash) and what was done, so a pass with nothing new only stats files.

A chat is skipped when:
- memory was off for it (a line-start `//off`, or its session marked off by the prime
  hook before chat_import wrote the page);
- it is private (`private: true`, or its category is not "cloud" in the browse privacy
  settings, as chat_import judges it); private chats never touch or create public pages;
- its last turn is older than RECENT_DAYS (a first pass must not mark old chats taught today);
- one of its names matches a hidden concept (planner.hidden): the chat is about a private
  subject, so nothing public is written from it.

What the chat model already logged for a chat is never logged again: any live `ask`, `grade`
or `taught` event, or a `touch`, `taught` or `self_report` log, not written by this module or
an import, whose `ts` falls between the chat's first turn less BEFORE and its last turn plus
AFTER (turn times are the page's `### YYYY-MM-DD HH:MM` lines; a page with none uses its local
day). Live MCP logging carries no chat id, so the time span is the link. The ids those events
name are left out of both layers; the rest of the chat is still recorded.

Layer 1 (code only, always): concept titles and aliases (catalog) and topic hub titles and
aliases (the index) found as whole words in the user's turns, plus the hub `topics.attach`
picks for the chat's vector (FLOOR) when an embedder is already in memory. The new ids become one
`touch` log (no object: levels ignore it), each page at most once per chat.

Layer 2 (only with a runner whose model is already loaded; the app also needs the PC idle,
browse.titles.may_run): the model names at most PER_CHAT concepts the chat explained (JSON,
strict parse; junk, generic words and secrets refused, and a word of the name must occur in
the chat). Each goes through `Linker` (shared with keepfold_log taught/self_report and the
concepts of an assessment or problem): it resolves to an existing concept (catalog id, title,
alias or slug; then an embedding cosine >= MATCH_COS to a concept page; then the catalog's
near-duplicate "did you mean"). A name none of those knows, with no embedder in memory to judge
it, is a bare mention when it comes from a chat's layer 2 or a problem's concepts (`weak`): it
waits as a Review card (night.proposals CONCEPT, counted `held`) and no page is made until the
learner clicks Create. A `taught`, `self_report` or `stuck` log, an assessment's concepts,
felt_weak and keepfold_add make it at once. Otherwise it is created like keepfold_add
(Catalog.add) under the area most of the matched concepts share, else the area most concepts
filed under the name's hub share, else DOMAIN > AREA, and linked (`related`) to the hub
`topics.attach` picks for its name. A name matching a hidden concept never resolves or creates.
Each gets one `taught` event per chat, at most TAUGHT_PER_DAY a Keepfold day across chats
(counted from the day's live events); a chat a pass reaches after the cap gets layer 1 only (no
model call, no new concept; its touches are not capped by it).

Every event this writes has source SOURCE (server-stamped, never model output), session
`import` and payload {"auto": SOURCE, "chat": <page id>}. Caps: MAX_CHATS chats and MAX_EVENTS
events per pass. A pass that wrote something adds one journal line (the home feed). `undo`
voids the events (all, or one chat's); `keepfold void <event id>` voids one. Concepts it created
stay; merge or delete them by hand (`keepfold concept merge`).
"""

from __future__ import annotations

import json
import logging
import re
from collections import Counter
from contextlib import nullcontext
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import NamedTuple

from keepfold import chat_import, chats, filing, localllm, planner, tags, topics
from keepfold.catalog import Catalog, page_slug, slugify
from keepfold.events import EventLog, live, local_day, parse_ts, void_event
from keepfold.index import STOPWORDS, Index
from keepfold.textnorm import WORD_RE
from keepfold.vault import Note, Vault, VaultError, is_private, secret_pattern

log = logging.getLogger(__name__)

STATE, LOCK = ".keepfold/safety-net.json", ".keepfold/safety-net.lock"
BUSY = "A safety-net pass is already running."
SOURCE = "safety_net"
MAX_CHATS, MAX_EVENTS, PER_CHAT = 10, 15, 3  # per pass, per pass, model concepts per chat
TAUGHT_PER_DAY = 2  # layer-2 `taught` events per Keepfold day (04:00), across chats and passes
TOUCHES = 5  # ids in one touch event, as keepfold_log's TOUCH_MAX
RECENT_DAYS = 7
BEFORE, AFTER = timedelta(minutes=2), timedelta(minutes=30)  # around the chat's turn times
# bge-small cosine of a short concept name to a concept page's head: near-synonyms score
# 0.85-0.95, related but different concepts 0.70-0.82
MATCH_COS = 0.85
EMBED_CHARS, MODEL_CHARS = 1500, 3000
NAME_CHARS, NAME_WORDS, MIN_NAME = 60, 6, 4
DOMAIN, AREA = "From chats", "Unsorted"  # where a new concept goes when nothing else fits
# cosine of a new name to an area's concept centroid that counts as "close" (a guess: not yet
# tuned on a real vault)
AREA_COS = 0.70
_SLUG = re.compile(r"[a-z0-9]+(?:[-_][a-z0-9]+)+")
LEARNING = ("ask", "grade", "taught")  # event kinds
LEARNING_LOGS = ("touch", "taught", "self_report")  # log payload kinds
KEPT_KEYS = ("touched", "taught")  # what a chat's ledger row keeps when its text changed
GENERIC = frozenset(
    "concept concepts topic topics idea ideas programming code coding example examples question "
    "questions answer answers help thing things data function functions learning study studying "
    "chat explanation overview basics basic introduction intro general misc other none unknown "
    "test tests problem problems solution solutions method methods approach way ways".split()
)
_AT = re.compile(r"^### (\d{4}-\d{2}-\d{2} \d{2}:\d{2})\s*$", re.MULTILINE)
_BAD = re.compile(r"[\[\]{}<>|\\/`#*\n]|https?:|www\.", re.IGNORECASE)
SYSTEM = (
    "You read the user's side of a study chat with an AI tutor. Name the specific "
    f"concepts the tutor explained: at most {PER_CHAT}, each 1 to 5 words, as a textbook "
    'would title it (for example "Binary search" or "Two pointers"). Never generic words '
    'such as "programming" or "help". If nothing was taught, give an empty list. Reply '
    'with JSON only: {"concepts": ["..."]}'
)


@dataclass
class Chat:
    """A chat page as the pass reads it: the user's turns and when the chat ran."""

    id: str
    title: str
    turns: list[str]
    start: datetime | None  # UTC, from the turn headings
    end: datetime | None
    day: str
    at: list[datetime] = field(default_factory=list)  # each turn's time, when every turn has one

    @property
    def text(self) -> str:
        """The title and the user's turns: what names and the model are matched against."""
        return "\n".join([self.title, *self.turns])

    def last_day(self) -> str:
        """The Keepfold day of the last turn, else of the page."""
        return local_day(self.end) if self.end else self.day


def _fold(text: str) -> str:
    """`text` casefolded with its white space collapsed: how names are matched."""
    return " ".join(text.casefold().split())


def _payload(event: dict) -> dict:
    """An event's payload when it is a dict, else {}."""
    p = event.get("payload")
    return p if isinstance(p, dict) else {}


def chat_of(note) -> Chat | None:
    """The chat on an ordinary chat page (the user's turns), else None."""
    body = note.body
    if note.kind != "resource" or not topics.page_source(body):
        return None
    turns = [t for t in map(chats.strip_own, chat_import._ME.findall(body)) if t]
    if not turns:
        return None  # no turns (a coding summary with no "In my words" lines)
    times = []
    for s in _AT.findall(body):
        try:
            times.append(datetime.strptime(s, "%Y-%m-%d %H:%M").astimezone().astimezone(UTC))
        except ValueError:
            continue
    m = chat_import._DATE.search(body)
    day = m[1] if m else str(note.fields.get("date") or "")[:10]
    if not day and times:
        day = local_day(min(times))
    title = str(note.fields.get("title") or note.id)
    at = times if len(times) == len(turns) else []
    return Chat(note.id, title, turns, min(times, default=None), max(times, default=None), day, at)


def _during(event: dict, chat: Chat) -> bool:
    """Was `event` logged while `chat` ran? A chat with no turn times counts by its day."""
    if chat.start is None:
        return event.get("day") == chat.day
    try:
        t = parse_ts(event["ts"])
    except KeyError, TypeError, ValueError:
        return False
    return chat.start - BEFORE <= t <= chat.end + AFTER


def recorded(chat: Chat, learning: list[dict]) -> set[str]:
    """The page ids a chat model already logged learning for during `chat` (the module
    docstring's rule): event objects and touch ids."""
    out: set[str] = set()
    for e in learning:
        if not _during(e, chat):
            continue
        if obj := str(e.get("object") or "").partition(":")[2]:
            out.add(obj)
        out.update(i for i in _payload(e).get("ids") or () if isinstance(i, str))
    return out


def _learning(events) -> list[dict]:
    """The live events that logged learning, but not those this module or an import wrote."""
    out = []
    for e in live(events):
        if e.get("source") in (SOURCE, "imported"):
            continue
        if e.get("kind") in LEARNING or (
            e.get("kind") == "log" and _payload(e).get("kind") in LEARNING_LOGS
        ):
            out.append(e)
    return out


def hidden_pattern(catalog: Catalog, hide: set[str]) -> re.Pattern | None:
    """Whole-word titles and aliases of the hidden concepts (planner.hidden), or None."""
    return _pattern(
        n
        for e in catalog.entries.values()
        if e.kind == "concept" and e.id in hide
        for n in (e.title, *e.aliases)
    )


def skip_reason(note, chat: Chat, ctx, hidden: re.Pattern | None, now: datetime) -> str | None:
    """Why a pass leaves `chat` alone (the module docstring's rules: "off", "private", "old",
    "hidden"), or None. `ctx`: a chat_import.Ctx; `hidden`: `hidden_pattern`'s."""
    if note.id in ctx.off_pages() or tags.off(chat_import._ME.sub(r"\1", note.body)):
        return "off"
    if is_private(note) or ctx.audience(chat.text) != "cloud":
        return "private"
    if chat.last_day() < (now - timedelta(days=RECENT_DAYS)).date().isoformat():
        return "old"
    if hidden is not None and hidden.search(chat.text):
        return "hidden"
    return None


def _usable(name: str, least: int = MIN_NAME) -> bool:
    """Is `name` long enough and more than stop words and generic words?"""
    words = name.casefold().split()
    return len(name) >= least and not all(w in STOPWORDS or w in GENERIC for w in words)


def _pattern(names) -> re.Pattern | None:
    """One case-insensitive whole-word pattern for every usable name, or None when none is."""
    alts = sorted(
        {r"\s+".join(map(re.escape, n.split())) for n in names if _usable(n)}, key=len, reverse=True
    )
    return re.compile(r"(?<!\w)(?:" + "|".join(alts) + r")(?!\w)", re.IGNORECASE) if alts else None


def _unslug(name: str) -> str:
    """A slug-shaped name ("tree-dp-height" or "binary_search") as title-case words; any other
    name as it is. One dash is left alone: "two-pointer" and "e-commerce" are words."""
    if _SLUG.fullmatch(name) and ("_" in name or name.count("-") >= 2):
        return " ".join(w.capitalize() for w in re.split(r"[-_]", name))
    return name


def clean_name(raw, text: str | None = None) -> str | None:
    """A model's concept name, tidied, or None when it is junk: too short or long, generic,
    markup or a link, a secret, or none of its longer words occurs in the chat `text`. With no
    `text` (a chat model named it in a tool call) there is no chat check and 2 letters do."""
    if not isinstance(raw, str):
        return None
    name = _unslug(" ".join(raw.split()).strip(" .,;:-'\""))
    if (
        not name
        or len(name) > NAME_CHARS
        or len(name.split()) > NAME_WORDS
        or _BAD.search(raw)
        or not re.search(r"[^\W\d_]", name)
        or secret_pattern(name)
        or not _usable(name, 2 if text is None else MIN_NAME)
    ):
        return None
    if text is None:
        return name
    low = text.casefold()
    words = [w for w in WORD_RE.findall(name.casefold()) if len(w) >= 4 and w not in GENERIC]
    return name if any(re.search(rf"(?<!\w){re.escape(w)}", low) for w in words) else None


def ask_model(runner, chat: Chat) -> list[str]:
    """At most PER_CHAT clean concept names from the runner; [] on any malformed reply."""
    raw = runner.chat(SYSTEM, chat.text[:MODEL_CHARS], max_tokens=200)
    obj = localllm._first_json(raw) if isinstance(raw, str) else None
    items = obj.get("concepts") if isinstance(obj, dict) else None
    if not isinstance(items, list) or not all(isinstance(x, str) for x in items):
        return []
    out: list[str] = []
    for x in items:
        n = clean_name(x, chat.text)
        if n and n.casefold() not in {o.casefold() for o in out}:
            out.append(n)
    return out[:PER_CHAT]


# ---- the pass ---------------------------------------------------------------------------------


def _load(vault: Vault, state: str = STATE) -> dict:
    """The ledger (STATE), or {} when it is missing or unreadable."""
    try:
        ledger = json.loads((vault.root / state).read_text(encoding="utf-8"))
    except OSError, ValueError:
        return {}
    return ledger if isinstance(ledger, dict) else {}


def _todo(vault: Vault, ledger: dict, model: bool) -> list:
    """(path, sig) of resource pages new or changed since the ledger, plus (with a model)
    chats layer 2 has not seen yet. Stats only."""
    out = []
    for p in vault.note_paths("resource"):
        try:
            st = p.stat()
        except OSError:
            continue
        sig = [st.st_mtime_ns, st.st_size]
        rec = ledger.get(p.stem)
        if not isinstance(rec, dict) or rec.get("sig") != sig or (model and rec.get("l2") is False):
            out.append((p, sig))
    return out


class Linker:
    """A concept name to an existing concept, or a new one made like keepfold_add and linked to a
    hub (the module docstring's layer-2 rules). Shared by the safety net, keepfold_log taught and
    self_report, and the concepts an assessment or problem names. `embed`: an embedder already
    in memory, or None; the vectors are built on first use."""

    def __init__(self, vault: Vault, catalog: Catalog, index: Index, hide: set[str], embed=None):
        self.vault, self.catalog, self.index, self.hide, self.embed = (
            vault,
            catalog,
            index,
            hide,
            embed,
        )
        self.tree = topics.tree(index)
        self.hidden = hidden_pattern(catalog, hide)
        self._vecs = None

    def vectors(self):
        """(hub centroids, (concept ids, head vectors) or None), or None with no embedder."""
        if self.embed is None:
            return None
        if self._vecs is None:
            stack = topics.head_stack(self.index, self.embed)
            hv = topics.heads(stack)
            ids = [
                c
                for c, e in self.catalog.entries.items()
                if e.kind == "concept" and c in hv and c not in self.hide
            ]
            self._vecs = (
                topics.centroids(self.index, self.tree, stack),
                (ids, [hv[c] for c in ids]) if ids else None,
            )
        return self._vecs

    def vec(self, text: str):
        from keepfold import semantic

        return semantic._embed(self.embed, [text])[0]

    def hub(self, text: str) -> str | None:
        """The hub `topics.attach` picks for `text`, or None (no embedder or no clear fit)."""
        v = self.vectors()
        return topics.attach(self.vec(text), self.tree, v[0]).hub if v is not None else None

    def resolve(self, name: str) -> tuple[str, str | None]:
        """("match", id), ("new", None) or ("drop", None: it names a hidden concept)."""
        if self.hidden is not None and self.hidden.search(name):
            return "drop", None
        try:
            cid = self.catalog.resolve(name)  # no skip: a hidden hit is dropped, never copied
            return ("drop", None) if cid in self.hide else ("match", cid)
        except VaultError as e:
            if e.code != "unknown_concept":
                raise
        v = self.vectors()
        if v is not None and v[1] is not None:
            import numpy as np

            ids, vs = v[1]
            cos = np.asarray(vs) @ self.vec(name)
            k = int(np.argmax(cos))
            if float(cos[k]) >= MATCH_COS:
                return "match", ids[k]
        return "new", None

    def area(
        self, matched: list[str], hub: str | None = None, *, name: str = "", hours=None
    ) -> str:
        """The area to file a new concept `name` under, the first that fits: the one most
        `matched` concepts share (weighed by `hours`, see filing.weighted_area), taken only when
        `name` is close to it; the one most concepts under `hub` share; the fullest area of the
        domain `name` clearly belongs to; else DOMAIN > AREA (made once)."""
        cat, hide = self.catalog, self.hide
        aid = filing.weighted_area(cat, hide, matched, hours or {})
        if aid and name and not self._close(name, aid):
            aid = None
        aid = (
            aid
            or (
                hub
                and filing.weighted_area(
                    cat, hide, sorted(topics.members(self.index, self.tree).get(hub, ())), {}
                )
            )
            or (name and filing.fullest_area(cat, hide, name))
        )
        return aid or self._drawer()

    def _close(self, name: str, aid: str) -> bool:
        """Is `name` close to area `aid`: shared words, or (an embedder in memory) the cosine to
        the centroid of the area's concept pages."""
        if filing.close_to_area(self.catalog, name, aid):
            return True
        v = self.vectors()
        if v is None or v[1] is None:
            return False
        import numpy as np

        ids, vs = v[1]
        rows = [k for k, c in enumerate(ids) if self.catalog.entries[c].parent == aid]
        if not rows:
            return False
        centre, mine = np.asarray(vs)[rows].mean(axis=0), np.asarray(self.vec(name))
        norm = float(np.linalg.norm(centre) * np.linalg.norm(mine))
        return norm > 0 and float(centre @ mine) / norm >= AREA_COS

    def _drawer(self) -> str:
        """The catch-all area, DOMAIN > AREA, made when it is not there yet."""
        cat = self.catalog
        did = slugify(DOMAIN)
        if getattr(cat.entries.get(did), "kind", None) != "domain":
            did = cat.add("domain", DOMAIN, force=True)
        aid = f"{did}.{slugify(AREA)}"
        if aid not in cat.entries:
            aid = cat.add("area", AREA, did, force=True)
        return aid

    def create(
        self,
        name: str,
        matched: list[str],
        text: str = "",
        parent: str | None = None,
        *,
        hours=None,
    ) -> tuple[str | None, bool]:
        """(concept id, created) for a name no concept matched; (None, False) when refused.
        `text`: more words to place it by (a summary), embedded with the name. `parent`: the
        area to file it under, instead of the one the session's concepts share. `hours`: as
        `area`'s."""
        hub = self.hub(f"{name}\n{text}".strip())
        try:
            cid = self.catalog.add(
                "concept", name, parent or self.area(matched, hub, name=name, hours=hours)
            )
        except VaultError as e:
            dups = e.did_you_mean or []
            if e.code == "duplicate_suggested":  # keepfold_add's "did you mean": the first one
                ok = dups and not any(d in self.hide for d in dups)  # never near a hidden one
                return (dups[0], False) if ok else (None, False)
            if e.code in ("invalid_argument", "invalid_id", "secret_detected"):
                return None, False
            raise
        if hub:
            self.vault._edit_fields("concept", cid, {"related": [f"[[{hub}]]"]})
        self.index.refresh()
        return cid, True

    def unjudged(self, name: str) -> bool:
        """Is `name` near no concept (the catalog's near-duplicate test, which `create` turns
        into a link) with no embedder in memory to judge it further?"""
        return self.embed is None and not self.catalog._near_duplicates("concept", [name], None)

    def hold(self, name: str, why: str, sources: list[str] | None = None) -> None:
        """Keep `name` as a Review card (night.proposals CONCEPT) instead of a page: its Create
        makes the concept as `create` does. `why`: where the name came from."""
        from keepfold.night import proposals

        proposals.make_concept(self.vault, name, why, sources or [])

    def link(
        self,
        name: str,
        matched: list[str],
        text: str = "",
        parent: str | None = None,
        *,
        hours=None,
        weak: str | None = None,
    ) -> tuple[str | None, bool]:
        """(concept id, created), or (None, False) for a name refused, hidden or held. `weak`:
        where a bare mention of the name came from (no taught or graded event, no word of the
        learner's); a new name nothing can judge is then held for the learner's click."""
        what, cid = self.resolve(name)
        if what != "new":
            return cid, False
        if weak and self.unjudged(name):
            self.hold(name, weak)
            return None, False
        return self.create(name, matched, text, parent, hours=hours)


class _Pass:
    """The state of one pass: the catalog, index and event log, what each chat model already
    logged, the counts so far and the layer-1 and layer-2 work on one chat at a time."""

    def __init__(self, vault: Vault, runner, embed, dry_run: bool, now: datetime):
        self.vault, self.runner, self.embed, self.dry, self.now = vault, runner, embed, dry_run, now
        self.evlog = EventLog(vault)
        self.catalog = Catalog.load(vault)
        self.index = Index(vault, self.catalog, save=not dry_run)  # a dry run writes nothing
        self.hide = planner.hidden(vault, self.catalog)
        self.link = Linker(vault, self.catalog, self.index, self.hide, embed)
        evs = live(self.evlog.iter_events())
        self.learning = _learning(evs)
        today = local_day(now)
        self.taught_today = sum(
            1
            for e in evs
            if e.get("kind") == "taught" and e.get("source") == SOURCE and e.get("day") == today
        )
        self.ctx = chat_import.Ctx(vault)
        self.counts: Counter = Counter()
        self.new_ids: list[str] = []
        self.taught_ids: list[str] = []
        self.events = 0
        self._names()

    def _names(self) -> None:
        """`by_name` (every public concept and topic hub name, folded, to its page id) and
        `public`, the pattern that finds those names in a chat."""
        self.by_name: dict[str, str] = {}
        self._add_concept_names()
        self._add_hub_names()
        self.public = _pattern(self.by_name)

    def _add_names(self, names, page_id: str) -> None:
        for n in names:
            self.by_name.setdefault(_fold(n), page_id)

    def _add_concept_names(self) -> None:
        notes = self.index._notes
        for e in self.catalog.entries.values():
            if e.kind == "concept" and e.id not in self.hide and e.id in notes:
                self._add_names([e.title, *e.aliases], e.id)

    def _add_hub_names(self) -> None:
        notes = self.index._notes
        for h, title in self.link.tree.title.items():
            if h == topics.ROOT or h not in notes:
                continue
            al = notes[h]["fields"].get("aliases")
            self._add_names(
                map(str, [title, *(al if isinstance(al, list) else [al] if al else [])]), h
            )

    # ---- one chat ----

    def skip(self, note, chat: Chat) -> str | None:
        """Why this pass leaves the chat alone (see `skip_reason`), or None."""
        return skip_reason(note, chat, self.ctx, self.link.hidden, self.now)

    def layer1(self, chat: Chat) -> list[str]:
        """The page ids named in the chat as whole words, plus the hub its text is nearest to."""
        ids = list(
            dict.fromkeys(
                self.by_name[_fold(m[0])]
                for m in (self.public.finditer(chat.text) if self.public else ())
            )
        )
        if (hub := self.link.hub(chat.text[:EMBED_CHARS])) and hub not in ids:
            ids.append(hub)
        return ids

    def _append(self, kind: str, fields: dict, key: str) -> None:
        """Write one event (nothing on a dry run) and count it against the pass's cap."""
        if not self.dry:
            self.evlog.append(
                session="import", kind=kind, source=SOURCE, fields=fields, key=key, now=self.now
            )
        self.events += 1

    def touch(self, chat: Chat, digest: str, ids: list[str], rec: dict) -> None:
        """Log one touch event for the ids this chat has not touched yet (at most TOUCHES)."""
        new = [i for i in ids if i not in rec["touched"]][:TOUCHES]
        if not new:
            return
        self._append(
            "log",
            {"payload": {"kind": "touch", "ids": new, "auto": SOURCE, "chat": chat.id}},
            f"safety-net:{chat.id}:{digest}:touch",
        )
        rec["touched"] += new
        self.counts["touches"] += len(new)

    def layer2(self, chat: Chat, matched: list[str], rec: dict, done: set[str]) -> None:
        """Ask the model what the chat explained and record each concept as taught, up to the
        day's cap. `matched` grows with the concept ids found; `rec` is the chat's ledger row."""
        if self.taught_today >= TAUGHT_PER_DAY:
            return  # the day's cap: no model call, no new concept
        for name in ask_model(self.runner, chat):
            if self.taught_today >= TAUGHT_PER_DAY:
                break
            cid = self._concept_to_teach(name, matched, rec, done, chat)
            if cid is not None:
                self._record_taught(chat, cid, matched, rec)

    def _concept_to_teach(
        self, name: str, matched: list[str], rec: dict, done: set[str], chat: Chat
    ) -> str | None:
        """The concept id a model's `name` stands for, made when it is new; None when nothing
        is to be recorded: a hidden concept, a refused or (dry run) not yet made name, or one the
        chat model logged already."""
        what, cid = self.link.resolve(name)
        if what == "drop":
            return None
        made = False
        if what == "new":
            if self.link.unjudged(name):  # a chat's passing mention: the learner's click decides
                if not self.dry:
                    self.link.hold(name, "a chat explained it", [chat.id])
                self.counts["held"] += 1
                return None
            if self.dry:
                self.counts["new"] += 1
                self.new_ids.append(page_slug(name))
                return None
            cid, made = self.link.create(name, matched, hours=self._hours(chat, name, matched))
            if cid is None:
                return None
        if made:
            self.counts["new"] += 1
            self.new_ids.append(cid)
        elif cid in rec["taught"] or cid in done:  # the chat model logged it already
            return None
        return cid

    def _hours(self, chat: Chat, name: str, matched: list[str]) -> dict[str, float]:
        """Hours between the chat turn that names `name` and each matched concept's turn."""
        names_of = {c: [e.title, *e.aliases] for c in matched if (e := self.catalog.entries.get(c))}
        return filing.turn_hours(chat.turns, chat.at, name, names_of)

    def _record_taught(self, chat: Chat, cid: str, matched: list[str], rec: dict) -> None:
        """Log one `taught` event for concept `cid` and count it."""
        matched.append(cid)
        self._append(
            "taught",
            {
                "object": f"concept:{cid}",
                "payload": {"kind": "taught", "auto": SOURCE, "chat": chat.id},
            },
            f"safety-net:{chat.id}:taught:{cid}",
        )
        rec["taught"].append(cid)
        self.counts["taught"] += 1
        self.taught_today += 1
        self.taught_ids.append(cid)

    def one(self, note, chat: Chat, digest: str, rec: dict) -> dict:
        """Look at one chat: skip it, or run layer 1 (and layer 2 with a runner). Returns the
        chat's new ledger row."""
        if why := self.skip(note, chat):
            self.counts[f"skipped_{why}"] += 1
            return {**rec, "what": why, "l2": None}
        rec = {"touched": [], "taught": [], **rec, "what": "done"}
        self.counts["chats"] += 1
        done = recorded(chat, self.learning)
        ids = self.layer1(chat)
        self.touch(chat, digest, [i for i in ids if i not in done], rec)
        if self.runner is not None:
            self.layer2(
                chat,
                [i for i in dict.fromkeys([*ids, *sorted(done)]) if i in self.catalog.entries],
                rec,
                done,
            )
        rec["l2"] = self.runner is not None
        return rec

    def line(self) -> str:
        """The journal line that says what the pass recorded."""
        n = self.counts
        text = (
            f"Safety net: from {n['chats']} chat{'s' * (n['chats'] != 1)}, {n['new']} new "
            f"concept{'s' * (n['new'] != 1)}, {n['taught']} taught, {n['touches']} "
            f"touch{'es' * (n['touches'] != 1)}"
        )
        if self.new_ids:
            text += " (new: " + ", ".join(f"[[{i}]]" for i in self.new_ids) + ")"
        taught_only = [i for i in self.taught_ids if i not in self.new_ids]
        if taught_only:
            text += " (taught: " + ", ".join(f"[[{i}]]" for i in taught_only) + ")"
        return text


class _Work(NamedTuple):
    """One chat page a pass will look at, with its ledger row so far."""

    note: Note
    chat: Chat
    sig: list[int]
    digest: str
    rec: dict


def _triage(vault: Vault, ledger: dict, todo: list, runner) -> tuple[list[_Work], Counter]:
    """Go through the changed pages: those whose text did not change only get a new signature
    in the ledger, non-chats are marked, and the chats are returned newest first."""
    skipped: Counter = Counter()
    work: list[_Work] = []
    for path, sig in todo:
        try:
            note = vault.read("resource", path.stem)
        except VaultError:
            continue
        h = chat_import._hash(note.body)
        prior = ledger.get(path.stem)
        rec = prior if isinstance(prior, dict) else {}
        if rec.get("hash") == h and not (runner is not None and rec.get("l2") is False):
            ledger[path.stem] = {**rec, "sig": sig}  # only frontmatter or Topics: changed
        elif (chat := chat_of(note)) is None:  # most resources: no index or catalog needed
            skipped["skipped_not_chat"] += 1
            ledger[path.stem] = {"what": "not_chat", "sig": sig, "hash": h}
        else:
            carried = rec if rec.get("hash") == h else {k: rec[k] for k in KEPT_KEYS if k in rec}
            work.append(_Work(note, chat, sig, h, carried))
    work.sort(key=lambda w: (w.chat.last_day(), w.note.id), reverse=True)  # newest first
    return work, skipped


def _summarize(
    vault: Vault, p: _Pass | None, skipped: Counter, now: datetime, dry_run: bool
) -> dict:
    """The counts of a pass; when it recorded something, the ids and the line (also journaled)."""
    out: dict = dict(skipped + (p.counts if p else Counter()))
    if p is not None and p.events:
        out.update(new_ids=p.new_ids, taught_ids=p.taught_ids, line=p.line())
        if not dry_run:
            at = now.astimezone()
            vault.append_journal(local_day(now), at.strftime("%H:%M"), p.line())
    return out


def run(
    vault: Vault, runner=None, embed=None, *, dry_run: bool = False, now: datetime | None = None
) -> dict:
    """One pass. `runner`: a local runner whose model is already loaded, or None (layer 2 is
    skipped); `embed`: an embedder already in memory, or None. Returns counts (chats, touches,
    taught, new, skipped_<why>), `new_ids`, `taught_ids` and `line` when anything was recorded.
    VaultError("busy") while another pass runs."""
    now = now or datetime.now(UTC)
    ledger = _load(vault)
    todo = _todo(vault, ledger, runner is not None)
    if not todo:
        return {}
    lock = nullcontext() if dry_run else vault.job_lock(LOCK, 0, BUSY)
    with lock:
        work, skipped = _triage(vault, ledger, todo, runner)
        p = None
        try:
            for w in work:
                p = p or _Pass(vault, runner, embed, dry_run, now)
                if p.skip(w.note, w.chat) is None and (
                    p.counts["chats"] >= MAX_CHATS or p.events + 1 + PER_CHAT > MAX_EVENTS
                ):
                    p.counts["left"] += 1  # next pass
                    continue
                ledger[w.note.id] = {
                    **p.one(w.note, w.chat, w.digest, w.rec),
                    "sig": w.sig,
                    "hash": w.digest,
                }
        finally:
            if not dry_run:
                vault.write_text(vault.root / STATE, json.dumps(ledger, sort_keys=True))
        return _summarize(vault, p, skipped, now, dry_run)


def pending(vault: Vault) -> bool:
    """Is there a page for a pass to look at (stats only)? The app asks before it probes
    for a loaded model."""
    return bool(_todo(vault, _load(vault), True))


def undo(vault: Vault, chat: str | None = None, now: datetime | None = None) -> int:
    """Void every live safety-net event (only `chat`'s with a page id); returns how many. The
    ledger keeps those chats done, so the next pass does not record them again."""
    evlog = EventLog(vault)
    n = 0
    for e in live(evlog.iter_events()):
        p = _payload(e)
        if (
            e.get("source") == SOURCE
            and p.get("auto") == SOURCE
            and (chat is None or p.get("chat") == chat)
        ):
            void_event(
                evlog,
                session="cli",
                event_id=e["id"],
                reason="safety net undo",
                source="external",
                now=now,
            )
            n += 1
    return n


def background_tools():
    """(runner, embed) for the app: the runner only when the PC is idle and the model is
    already loaded (browse.titles.may_run), the embedder only when already in memory (not
    after its idle drop, which the next foreground call undoes), and then one whose use keeps
    it no longer than a person's last use would (`semantic.loaded_embedder`)."""
    from keepfold import semantic
    from keepfold.browse import titles

    return titles.may_run()[0], semantic.loaded_embedder()


def cli_tools():
    """(runner, embed) for `keepfold safety-net`: an already-loaded model (no idle wait: the
    owner ran it) and the downloaded embedder, if any; nothing is downloaded or loaded."""
    from keepfold import semantic

    try:
        runner = localllm.find_loaded()
    except ValueError:
        runner = None
    return runner, semantic.load_embedder()
