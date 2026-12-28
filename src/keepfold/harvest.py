"""Harvest the imported chat pages into the wiki.

No LLM here: an attended agent session asks `keepfold_chats(action="harvest")` for a bundle,
writes notes, decisions, hub lines and about-me proposals itself, then logs `harvested`.
A bundle packs whole topic hubs (a chat belongs to its first hub; unfiled chats come last, one
unit per month) up to chats.PART_CHARS of the user's own redacted turns, best hub first: the
hub's member centroid against its nearest concept head. Same-day, same-app copies are folded
under the longest page. Progress is a fold over live `harvested` events, so a void or
`keepfold undo` re-queues chats; nothing else is stored and no imported page is edited.
"""

from __future__ import annotations

import datetime as dt
import hashlib
from collections import defaultdict

import numpy as np

from keepfold import chats, claims, foldcache, prime, topics
from keepfold.chat_import import MINE
from keepfold.events import live
from keepfold.index import GLYPHS, _wrap, link_targets
from keepfold.reflect import unconfirmed
from keepfold.render import plain
from keepfold.semantic import is_chat
from keepfold.vault import ID_RE, VaultError, is_private

DUPE_COS = 0.97  # same-day re-logs, not cross-app copies
CONCEPT_COS = 0.68  # above the everyday hubs' p90 (0.64) to their nearest concept head
CONCEPTS_MAX = 5
QUIET_WEIGHT = 0.4  # replaces the chat weight (semantic.fusion().chat, 0.8) for a harvested chat
KNOW_CHARS = 1200
CHATS_MAX, PAGES_MAX, FOUND_MAX = 80, 50, 50  # per bundle / harvested event
OUTCOMES = ("harvested", "empty", "skipped")
KNOW = "What I explored"  # the user's questions show interest, not knowledge
OLD_KNOW = "What I know"  # hand- or LLM-written on older hubs: read, never written or renamed
KEEP_DAYS = 7
ME = "**Me:**"


class _Turns:
    """The `**Me:**` turns of a chat page, read one line at a time."""

    def __init__(self, mine: bool, them: str):
        self.mine, self.them = mine, them  # `them`: the page app's own speaker line
        self.out: list[str] = []
        self.cur: list[str] | None = None  # the open turn's lines

    def _close(self) -> None:
        self.out.append("\n".join(self.cur).strip())
        self.cur = None

    def feed(self, ln: str) -> bool:
        """Read one line; False when a turn's end cannot be found (a `**Me:**` that has no reply
        before the next one)."""
        if self.mine and self.cur is not None and ln.startswith(("### ", ME)):
            self._close()
        if ln.startswith(ME):
            if self.cur is not None:
                return False
            self.cur = [ln[len(ME) :]]
        elif ln.startswith(self.them):
            if self.cur is not None:
                self._close()
        elif self.cur is not None:
            self.cur.append(ln)
        return True

    def result(self) -> list[str] | None:
        """The turns, None when one is still open or there is none."""
        if self.mine and self.cur is not None:
            self._close()
        return None if self.cur is not None or not self.out else self.out


def user_turns(body: str) -> list[str] | None:
    """The text of each `**Me:**` turn of an imported chat page, up to the page app's own
    speaker line (`**Gemini:**` on a Gemini page). None when a turn's end cannot be found (no
    `Source:` app, no turn, or a `**Me:**` with no reply before the next one or the end): the
    caller then serves the title only, never a guess that could hold assistant text. A page
    whose Timeline line says MINE (chat_import's) holds no reply: a turn ends at the next
    `### ` or `**Me:**` line, or the end."""
    app = topics.page_source(body)
    if not app:
        return None
    mine = MINE in (topics.TL_RE.search(body) or [""])[0]
    turns = _Turns(mine, f"**{app}:**")
    for ln in body.splitlines():
        if not turns.feed(ln):
            return None
    got = turns.result()
    # Keepfold's own prime text is not the user's word: a turn of nothing else goes
    return got if got is None else [t for t in map(chats.strip_own, got) if t]


def fold(events) -> tuple[set[str], set[str], dict[str, str]]:
    """(chats done, hubs skipped, {copy: keeper}) over the live `harvested` log events."""
    done, skipped, dupes = set(), set(), {}
    for e in live(events):
        p = e.get("payload")
        if e.get("kind") != "log" or not isinstance(p, dict) or p.get("kind") != "harvested":
            continue
        if p.get("outcome") == "skipped":
            skipped.add(p.get("hub"))
        else:
            done.update(p.get("chats") or ())
            dupes.update(p.get("dupes") or {})
    return done, skipped, dupes


# Kind-keyed memos. `fold` reads `harvested` log events and the voids that name them; a
# touch or chat turn leaves the key alone. `quiet` is `fold`'s weights, so it has the same key.
FOLD_SPEC = foldcache.Spec(
    "harvest.fold", ("keepfold.harvest",), frozenset({"log:harvested", "void"}), "none", False
)
QUIET_SPEC = foldcache.Spec(
    "harvest.quiet", ("keepfold.harvest",), frozenset({"log:harvested", "void"}), "none", False
)


def _weights(evs, ctx) -> dict[str, float]:  # the body of `quiet` below, without its memo
    done, _, dupes = fold(evs)
    return {**dict.fromkeys(done, QUIET_WEIGHT), **dict.fromkeys(dupes, 0.0)}


foldcache.memo(FOLD_SPEC, lambda evs, ctx: fold(evs))
foldcache.memo(QUIET_SPEC, _weights)


def cached_fold(view, ctx=None) -> tuple[set[str], set[str], dict[str, str]]:
    """`fold(events)` over `view`, one shared result: do not mutate it. `ctx` may be None."""
    return foldcache.get(view, FOLD_SPEC, ctx)


def cached_quiet(view, ctx=None) -> dict[str, float]:
    """`quiet(events)` over `view`; a copy each call, as `quiet` returns."""
    return dict(foldcache.get(view, QUIET_SPEC, ctx))


_QUIET: list = [None]  # (log view signature, quiet's weights) of the last view folded


def quiet(events) -> dict[str, float]:
    """Recall weights for semantic's `quiet`: 0 hides a folded copy, QUIET_WEIGHT a harvested
    (or empty) chat. Memoised (prime.MEMO) when `events` is the log's cached view, by its
    signature (prime.view_sig, which names the vault's files); a copy each call."""
    events = list(events)
    sig = prime.view_sig(events) if prime.MEMO else None
    if sig is not None and (hit := _QUIET[0]) is not None and hit[0] == sig:
        return dict(hit[1])
    done, _, dupes = fold(events)
    out = {**dict.fromkeys(done, QUIET_WEIGHT), **dict.fromkeys(dupes, 0.0)}
    if sig is not None:
        _QUIET[0] = (sig, out)
    return dict(out)


def _hub_sims(index, t, hv) -> tuple[list[str], list[str], np.ndarray]:
    """(hub ids, concept ids, hub x concept cosine): member chunk-0 centroid to concept head."""
    mem = topics.members(index, t)
    hubs = [h for h in sorted(mem) if any(p in hv for p in mem[h])]
    cids = sorted(i for i, n in index._notes.items() if n["kind"] == "concept" and i in hv)
    if not hubs or not cids:
        return hubs, cids, np.zeros((len(hubs), len(cids)), np.float32)
    cent = np.stack([np.sum([hv[p] for p in mem[h] if p in hv], axis=0) for h in hubs])
    cent /= np.maximum(np.linalg.norm(cent, axis=1, keepdims=True), 1e-9)
    return hubs, cids, cent @ np.stack([hv[c] for c in cids]).T


def private_hub(vault, id: str, notes) -> bool:
    """True for a topic hub on disk that the index leaves out: a private one."""
    if (
        id in notes
        or not isinstance(id, str)
        or not ID_RE.fullmatch(id)
        or not vault.path_for("note", id).is_file()
    ):
        return False
    try:
        n = vault.read("note", id)
    except VaultError:  # unreadable frontmatter: the index skipped it for that, not privacy
        return False
    tags = n.fields.get("tags")
    return is_private(n) and isinstance(tags, list) and "topic" in tags


def _units(index, t, done: set, skipped: set, within: str | None) -> dict[str, list]:
    """The chats still to harvest as (day, id) per unit: their first hub, else `month:YYYY-MM`."""
    units: dict[str, list[tuple[str, str]]] = defaultdict(list)
    private: dict[str, bool] = {}  # a hub id named on a Topics: line -> private on disk
    for i, n in index.iter_notes(("resource",)):  # a chat is a resource page
        if i in done or not is_chat(n):
            continue
        line = topics.TOP_RE.search(n["body"])
        if line and any(
            private.setdefault(h, private_hub(index.vault, h, index._notes))
            for h in link_targets(line.group(0))
        ):
            continue
        home = next(iter(topics.page_hubs(n, t.parent)), None)
        path = t.path(home) if home else []
        if skipped.intersection(path) or (within and within not in path):
            continue
        day = topics.page_date(i, n["fields"], n["body"])
        units[home or f"month:{day[:7]}"].append((day, i))
    return units


def _unit_row(unit: str, rows: list, sims, cids: list[str]) -> dict:
    """The queue entry of one unit: its chats newest first, and the concepts its centroid is
    near (`sims`: the hub's cosine to each concept, empty for a month)."""
    rows.sort(reverse=True)
    top = [
        (cids[j], float(sims[j]))
        for j in np.argsort(-sims, kind="stable")[:CONCEPTS_MAX]
        if sims[j] >= CONCEPT_COS
    ]
    return {
        "unit": unit,
        "chats": [i for _, i in rows],
        "newest": rows[0][0],
        "score": float(sims.max()) if len(sims) else 0.0,
        "concepts": top,
    }


def queue(index, t, stack, done, skipped, *, within: str | None = None) -> list[dict]:
    """Units to harvest, best first: [{unit, chats (newest first), newest, score, concepts
    [(id, cos)]}]. A hub's score is its centroid's best concept cosine (then its newest chat);
    unfiled chats come last as `month:YYYY-MM` units, newest month first. Done chats, chats
    under a skipped hub, chats whose `Topics:` line names a private hub and, with `within`
    (a hub), chats outside its subtree are left out."""
    hubs, cids, sims = _hub_sims(index, t, topics.heads(stack))
    row = {h: k for k, h in enumerate(hubs)}
    units = _units(index, t, done, skipped, within)
    out = [
        _unit_row(u, rows, sims[row[u]] if u in row else np.zeros(0), cids)
        for u, rows in units.items()
    ]
    month = [x for x in out if x["unit"].startswith("month:")]
    return sorted(
        (x for x in out if x not in month),
        reverse=True,
        key=lambda x: (round(x["score"], 2), x["newest"], x["unit"]),
    ) + sorted(month, key=lambda x: x["unit"], reverse=True)


def _norm_turns(body: str) -> set[str] | None:
    turns = user_turns(body)
    return None if turns is None else {" ".join(x.split()).lower() for x in turns}


def dupes(index, hv, ids) -> dict[str, str]:
    """{copy: keeper} among `ids`: the same day and app, chunk-0 cosine >= DUPE_COS, and every
    user turn of the copy also in the keeper (chunk 0 sees only the first 1,500 characters, so
    two chats that open alike and then diverge stay apart). The longest page keeps."""
    notes = index._notes
    info, size = {}, {}
    for i in ids:  # one read of each body (a lazy row fetches it per read)
        body = notes[i]["body"]
        info[i] = (
            topics.page_date(i, notes[i]["fields"], body),
            topics.page_source(body),
            _norm_turns(body),
        )
        size[i] = len(body)
    out: dict[str, str] = {}
    keepers: list[str] = []
    for i in sorted(ids, key=lambda i: (-size[i], i)):
        day, app, turns = info[i]
        k = next(
            (
                k
                for k in keepers
                if day
                and turns is not None
                and info[k][:2] == (day, app)
                and info[k][2] is not None
                and turns <= info[k][2]
                and i in hv
                and k in hv
                and float(hv[i] @ hv[k]) >= DUPE_COS
            ),
            None,
        )
        if k is None:
            keepers.append(i)
        else:
            out[i] = k
    return out


def _line(turn: str) -> str:
    s = "Me: " + " ".join(chats.redact(turn).split())
    return s if len(s) <= chats.LINE_CHARS else s[: chats.LINE_CHARS - 1] + "…"


def _block(index, i: str, n: int, copies: list[str]) -> tuple[str, dict]:
    """One chat's text block and its row in the bundle's `chats`."""
    note = index._notes[i]
    body = note["body"]
    day, app = topics.page_date(i, note["fields"], body), topics.page_source(body)
    turns = user_turns(body)
    head = f"[{n}] {day} {app} [[{i}]]" + (f" (×{len(copies) + 1} same day)" if copies else "")
    row = {"id": i, "date": day, "source": app, "turns": len(turns or ()), "dupes": copies}
    if turns is None:  # Y: refuse rather than guess where the user's turn ends
        row["title_only"] = True
        return f"{head} (turns unreadable: title only)\nTitle: {chats.redact(note['title'])}", row
    return "\n".join([head, *(_line(x) for x in turns if x.strip())]), row


def _know(index, h: str) -> str:
    """The tail of a hub's `## What I know` and `## What I explored`, wrapped; '' without
    either."""
    lines = index._notes[h]["body"].splitlines(keepends=True)
    secs = [s for name in (OLD_KNOW, KNOW) if (s := topics._find(lines, (name,)))]
    text = "\n".join("".join(lines[a:b]).strip() for a, b in secs).strip()
    return _wrap(f"know:{h}", text[-KNOW_CHARS:]) if text else ""


def _unit_blocks(index, u: dict, folded: dict[str, str], *, start: int, hub: str | None) -> list:
    """(text block, row) of each chat of unit `u` that is not a folded copy, numbered from
    `start` + 1 and tagged with its `hub` (None for a month)."""
    blocks = []
    for i in u["chats"]:
        if i not in folded:
            copies = sorted(c for c, k in folded.items() if k == i)
            b, r = _block(index, i, start + len(blocks) + 1, copies)
            blocks.append((b, {**r, "hub": hub}))
    return blocks


def _hub_row(index, t, u: dict) -> dict:
    """A bundle's entry for the hub of unit `u`: title, path, what the user explored, concepts."""
    h = u["unit"]
    return {
        "id": h,
        "title": plain(t.title[h], 80),
        "path": plain(_path(t, h), 200),
        "know": _know(index, h),
        "concepts": [
            {
                "id": c,
                "title": plain(index._notes[c]["title"], 80),
                "state": GLYPHS[index._state(c)],
            }
            for c, _ in u["concepts"]
        ],
    }


class _Pack:
    """The units a bundle takes so far: their text blocks, chat rows and hub entries."""

    def __init__(self) -> None:
        self.hubs: list[dict] = []
        self.rows: list[dict] = []
        self.text: list[str] = []
        self.size = self.count = 0  # characters and chat ids taken

    def add(self, index, t, hv, u: dict) -> bool:
        """Take unit `u` whole when it fits; False when the bundle is full. A first unit too big
        alone is cut by date (`_page`) and the rest waits."""
        h = u["unit"]
        month = h.startswith("month:")
        head = f"## Unfiled chats, {h[6:] or 'undated'}" if month else f"## {h}: {_path(t, h)}"
        folded = dupes(index, hv, u["chats"])
        blocks = _unit_blocks(index, u, folded, start=len(self.rows), hub=None if month else h)
        need = len(head) + 1 + sum(len(b) + 1 for b, _ in blocks)
        ids = sum(1 + len(r["dupes"]) for _, r in blocks)
        if self.size + need > chats.PART_CHARS or self.count + ids > CHATS_MAX:
            if self.rows:
                return False
            blocks = _page(blocks, chats.PART_CHARS - len(head) - 1)
        self.text += [head, *(b for b, _ in blocks)]
        self.rows += [r for _, r in blocks]
        self.size += need
        self.count += ids
        if not month:
            self.hubs.append(_hub_row(index, t, u))
        return len(blocks) >= len(u["chats"]) - len(folded)  # a paged unit fills the bundle


def bundle(
    index, t, stack, done, skipped, within: str | None = None, stamp: str = ""
) -> dict | None:
    """The next bundle, or None when nothing is left: whole units in queue order while their
    text fits chats.PART_CHARS and CHATS_MAX ids; a first unit too big alone is cut by date
    and the rest comes next time. Returns {bundle, hubs [{id, title, path, know, concepts}],
    chats [{id, hub, date, source, turns, dupes, title_only?}], text (wrapped), progress}.
    `bundle` hashes `stamp` (the serve time) with the ids, so a key never outlives a void."""
    hv = topics.heads(stack)
    units = queue(index, t, stack, done, skipped, within=within)
    if not units:
        return None
    pack = _Pack()
    for u in units:
        if not pack.add(index, t, hv, u):
            break
    ids = [i for r in pack.rows for i in (r["id"], *r["dupes"])]
    left = sum(len(u["chats"]) for u in units)
    total = sum(1 for _, n in index.iter_notes(("resource",)) if is_chat(n))
    return {
        "bundle": hashlib.sha256(f"{stamp}|{' '.join(ids)}".encode()).hexdigest()[:16],
        "hubs": pack.hubs,
        "chats": pack.rows,
        "text": _wrap("harvest", "\n".join(pack.text)),
        "progress": {"chats": total, "harvested": len(done & set(index._notes)), "left": left},
    }


def _path(t, h: str) -> str:
    return " › ".join(t.title[x] for x in t.path(h) if x != topics.ROOT)


def _page(blocks: list, cap: int) -> list:
    """The blocks (newest first) that fit `cap` characters and CHATS_MAX ids; at least the
    first, cut to fit."""
    out, size, ids = [], 0, 0
    for b, r in blocks:
        n = 1 + len(r["dupes"])
        if size + len(b) + 1 > cap or ids + n > CHATS_MAX:
            if not out:
                out.append((b[: cap - 2] + "…", r))
            break
        out.append((b, r))
        size, ids = size + len(b) + 1, ids + n
    return out


def _placement(index, t, stack, *, skipped: set, done: set, bridged: set) -> dict:
    """The placement numbers: the chats in a hub that has a concept at CONCEPT_COS."""
    units = [u for u in queue(index, t, stack, set(), skipped) if u["concepts"]]
    place = {i for u in units for i in u["chats"]}
    return {
        "hubs": len(units),
        "chats": len(place),
        "harvested": len(place & done),
        "coverage": round(len(place & done) / len(place), 3) if place else 0.0,
        "bridged": len(bridged & {u["unit"] for u in units}),
    }


def _yes_rate(vault) -> dict:
    """Live me/ lines that cite a [[chat-…]] against `## Not me` ones."""
    cited = [r for r in claims.rows(vault) if "[[chat-" in r["text"]]
    yes, no = (sum(r["status"] == s for r in cited) for s in ("live", "not_me"))
    return {"yes": yes, "no": no, "rate": round(yes / (yes + no), 3) if yes + no else None}


def _keep_share(index, evs: list, today: str) -> dict:
    """The share of pages that harvested events at least KEEP_DAYS old name and that still exist."""
    cut = (dt.date.fromisoformat(today) - dt.timedelta(days=KEEP_DAYS)).isoformat()
    old = [p for e in evs if str(e.get("day", "")) <= cut for p in e["payload"].get("pages") or ()]
    kept = sum(p in index._notes for p in old)
    return {"pages": len(old), "kept": kept, "share": round(kept / len(old), 3) if old else None}


def _empty_and_runs(index, evs: list) -> tuple[dict, list]:
    """(chats and empty ones per app with the empty rate, one entry per harvesting session)."""
    apps: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    runs: dict[str, dict] = {}
    for e in evs:
        p, sid = e["payload"], str(e.get("session"))
        for c in p.get("chats") or ():
            n = index._notes.get(c)
            a = apps[topics.page_source(n["body"]) if n else "?"]
            a[0] += 1
            a[1] += p.get("outcome") == "empty"
        r = runs.setdefault(
            sid,
            {
                "session": sid,
                "day": e.get("day"),
                "bundles": 0,
                "chats": 0,
                "pages": [],
                "undo": f"keepfold undo {sid}",
            },
        )
        r["bundles"] += 1
        r["chats"] += len(p.get("chats") or ())
        r["pages"] += [x for x in p.get("pages") or () if x not in r["pages"]]
    empty = {
        a: {"chats": c, "empty": k, "rate": round(k / c, 3)} for a, (c, k) in sorted(apps.items())
    }
    return empty, list(runs.values())


def status(index, t, stack, events, today: str, since: str | None = None) -> dict:
    """The `keepfold harvest status` numbers, read-only. Placement chats sit in a hub with a concept
    at CONCEPT_COS (None without `stack`, the vectors); a hub is bridged when it links a concept
    page (index edges); the yes-rate counts live me/ lines citing a [[chat-…]] against
    `## Not me` ones; `waiting` is the about-me backlog; the keep share is the share of pages
    that harvested events at least KEEP_DAYS old name and that still exist; `since` (a day)
    limits the event-based numbers (keep share, empty rate per app, runs)."""
    events = list(events)
    done, skipped, _ = fold(events)
    evs = [
        e
        for e in live(events)
        if e.get("kind") == "log"
        and isinstance(p := e.get("payload"), dict)
        and p.get("kind") == "harvested"
        and (since is None or str(e.get("day", "")) >= since)
    ]
    ids = {i for i, n in index.iter_notes(("resource",)) if is_chat(n)}
    concepts = {i for i, n in index._notes.items() if n["kind"] == "concept"}
    bridged = {s for s, d in index.edge_pairs() if s in t.parent and d in concepts}
    out: dict = {
        "chats": len(ids),
        "harvested": len(done & ids),
        "placement": None,
        "hubs": len(t.parent),
        "bridged_hubs": len(bridged),
        "waiting": len(unconfirmed(index.vault, today)[0]),
    }
    if stack is not None:
        out["placement"] = _placement(index, t, stack, skipped=skipped, done=done, bridged=bridged)
    out["yes_rate"] = _yes_rate(index.vault)
    out["keep"] = _keep_share(index, evs, today)
    out["empty"], out["runs"] = _empty_and_runs(index, evs)
    return out
