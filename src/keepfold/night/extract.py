"""D8 §5.3 cut by D30 (N7): the night's `extract` pass, tier 0 over the chat backlog, no model.

Each tick (`tick`, from night.passes while `app.night` is on) reads at most BATCH chat pages
(safety_net.chat_of) the ledger has not settled, newest first (the day in a `chat-<day>-…` id,
else the file's mtime: stats only), until the tick's deadline. A page is settled while its
(mtime_ns, size) is the one its `extract` row holds and the row is done at a known `ext`,
skipped or failed; an `owner` row is left alone for good, and a capped one waits for its
`retry_at`. A page whose body hash did not change (only its frontmatter or Topics line did)
gets its new sig and nothing else.

A chat is skipped, with a row saying why and no text kept, when it is private (checked first:
a private page's body is never hashed or read), not a chat, memory was off, its category is
not cloud, it names a hidden concept (safety_net.skip_reason, whose own 7-day rule this pass
replaces), an AI app harvested it (harvest.fold: tier 2 done) or it is a folded copy.
A coding page is read only through its "In my words" lines (harvest.user_turns gives None
for it, so the `**Me:**` lines safety_net.chat_of finds).

- A chat whose last turn is at most RECENT_DAYS old: fact_harvest.tier0's lines become
  guesses through fact_harvest._save (an inferred about-me line: tier agent, served "(ask)"),
  stamped `producer: night_facts`, `ext` and `(since <the chat's day>)` (claims.stamp_since).
  Its decision and project phrases are counted as `candidates` (night.proposals turns them
  into proposals). A chat with more lines than `caps` leaves today is not read further: its
  row waits (`todo`, why `capped`) RETRY_S and the chat is read again.
- An older chat: only the //pref, //fact and //forget lines the owner typed at a line start,
  each proposed (A11, D-15: tags.SAID["import"], every forget a Review card), keyed by its
  turn's day as chat_import keys them, so a tag the import already proposed adds nothing.

`caps(producer)` is the one fold for PLAN §11's L1 numbers and where a producer stands against
them (guesses today, unconfirmed live, proposals today and waiting, and the pause rule over
its decided cards); §12's trust ladder replaces it. The ledger is seeded once from the safety
net's and the fact harvest's stores (night.ledger.Ledger.seed), so a chat their tier 0 read
is not read again."""

from __future__ import annotations

import re
import time
from collections import Counter
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta

from keepfold import chat_import, fact_harvest, harvest, planner, tags, undo
from keepfold import safety_net as sn
from keepfold.catalog import Catalog
from keepfold.events import EventLog, local_day
from keepfold.night.ledger import DAY, Ledger, key
from keepfold.vault import Vault, VaultError, is_private

PASS = "extract"
EXT, EXT_TAGS = "t0.1", "tags.1"  # the extractor of a recent chat (tier 0), of an older one
KNOWN = (EXT, EXT_TAGS, "legacy")  # a done row at another ext is read again
BATCH = 200  # chats read a tick
RECENT_DAYS = 14  # PLAN §11: guesses only from chats this new; older ones give tags only
RETRY_S = 3600  # a capped chat waits this long before it is read again
FACTS, PAGES = "night_facts", "night_pages"  # the night's review producers (D8 §6.2)
# PLAN §11's L1: guesses a Keepfold day and unconfirmed live; proposals a day (PLAN says 3-5:
# L1 takes the low end) and waiting; the pause after `undo_run` undos in a row, or over
# `reject_share` rejects across the last `reject_over` decided cards
L1 = {"guesses_day": 5, "unconfirmed": 10, "proposals_day": 3, "open_max": 10, "undo_run": 5,
      "reject_share": 0.4, "reject_over": 10}
KEEP_DAYS = 3  # D8 §6.4: a guess not undone this long is kept
OPEN_DAYS = 30  # D8 §6.2: a proposal unanswered this long leaves the view
_ID_DAY = re.compile(r"chat-(\d{4}-\d{2}-\d{2})-")
_NO_AGE = datetime(1970, 1, 8, tzinfo=UTC)  # skip_reason's 7-day rule never fires at this "now"


# ---- caps ---------------------------------------------------------------------------------

def caps(producer: str, events, vault: Vault, now: datetime | None = None) -> dict:
    """PLAN §11's numbers (L1) for `producer`, and its standing as a fold over `events`:
    `guesses` saved today and `unconfirmed` still in effect (its guess changes, undo.Fold),
    `proposals` made today and `open` (its `proposed` events with no decide or dismiss click
    on their pid, made in the last OPEN_DAYS), `accept` and `reject` (since its latest clicked
    `resume`: a voided guess or a dismiss click rejects, a guess kept KEEP_DAYS or a decide
    click accepts), `paused`, and `guesses_left` and `proposals_left` (0 while paused)."""
    now = now or datetime.now(UTC)
    events = list(events)
    today = local_day(now)
    kept = local_day(now - timedelta(days=KEEP_DAYS))
    fresh = local_day(now - timedelta(days=OPEN_DAYS))
    voids = {e.get("ref"): e.get("ts") or "" for e in events if e.get("kind") == "void"}
    fold = undo.Fold(vault, events)
    n: Counter = Counter()
    votes: list[tuple[str, bool]] = []  # (when, rejected)
    asked, answered, since = {}, set(), ""
    for e in events:
        c, p, eid, ts = undo._change(e), undo._payload(e), e.get("id"), e.get("ts") or ""
        if producer not in (c.get("producer"), p.get("producer")):
            continue
        if undo._guess(e):
            n["guesses"] += e.get("day") == today  # an undone one counts too: no save-undo loop
            if eid in voids:
                votes.append((voids[eid], True))
            else:
                n["unconfirmed"] += fold.in_effect(e)
                if e.get("day") and e["day"] <= kept:
                    votes.append((ts, False))
        elif eid in voids:
            continue
        elif e.get("kind") == "log" and p.get("kind") == "proposed" and isinstance(
                p.get("pid"), str):
            n["proposals"] += e.get("day") == today
            asked[p["pid"]] = e.get("day") or ""
        elif c.get("confirm") == "clicked" and c.get("tool") == "resume":
            since = max(since, ts)
        elif c.get("confirm") == "clicked" and c.get("tool") in ("decide", "dismiss") \
                and c.get("id") == "night":
            answered.add(c.get("hash"))
            votes.append((ts, c["tool"] == "dismiss"))
    said = [no for when, no in sorted(votes) if when > since]
    run, over = L1["undo_run"], L1["reject_over"]
    paused = (len(said) >= run and all(said[-run:])) or (
        len(said) >= over and sum(said[-over:]) > L1["reject_share"] * over)
    n["open"] = sum(pid not in answered and day > fresh for pid, day in asked.items())
    left = {"guesses_left": min(L1["guesses_day"] - n["guesses"],
                                L1["unconfirmed"] - n["unconfirmed"]),
            "proposals_left": min(L1["proposals_day"] - n["proposals"],
                                  L1["open_max"] - n["open"])}
    return {**L1, **{k: n[k] for k in ("guesses", "unconfirmed", "proposals", "open")},
            "accept": said.count(False), "reject": said.count(True), "paused": paused,
            **{k: 0 if paused else max(0, v) for k, v in left.items()}}


# ---- the pass -----------------------------------------------------------------------------

def _waits(r: dict | None, sig: str, now: float) -> bool:
    """Is the page whose `extract` row is `r` nothing to do at `sig` (the module docstring)?"""
    if r is None:
        return False
    if r["state"] == "owner":
        return True
    if r["sig"] != sig:
        return False
    if r["state"] == "done":
        return r["tier"] is not None and r["tier"] >= 0 and r["ext"] in KNOWN
    if r["state"] == "todo":
        return (r["retry_at"] or 0) > now
    return r["state"] in ("skip", "failed", "quarantined")


def _newest(path, sig: str) -> tuple[str, str]:
    m = _ID_DAY.match(path.stem)
    day = m[1] if m else local_day(datetime.fromtimestamp(int(sig.split(":")[0]) / 1e9, UTC))
    return day, path.stem


def _tags(body: str, turns: list[str]) -> list[tuple[str, str, str]]:
    """(tag, text, day) of the //tags typed at a line start of `turns` (as chat_import.Chat.turn
    finds them), each dated by its turn's `### ` heading (the import's key day), at most
    chat_import.TAGS."""
    out: list[tuple[str, str, str]] = []
    for t in turns:
        typed = "\n".join(x for x in t.splitlines() if x.lstrip().startswith("//"))
        if not typed:
            continue
        at = body.find(t.split("\n", 1)[0])
        heads = list(sn._AT.finditer(body, 0, max(at, 0)))
        try:
            day = local_day(datetime.strptime(heads[-1][1], "%Y-%m-%d %H:%M").astimezone()) \
                if heads else ""
        except ValueError:
            day = ""
        out += [i for tag, x in tags.find(typed) if tag != "off"
                and (i := (tag, x, day)) not in out]
    return out[:chat_import.TAGS]


def run(vault: Vault, *, now: datetime | None = None, until: float | None = None, guard=None,
        ledger: Ledger | None = None, batch: int = BATCH) -> Counter:
    """One tick of the pass (the module docstring). `until`: a time.monotonic() deadline, after
    which no chat is read; `guard`: a lock held while writing (the app's Review lock). Counts:
    chats, skipped_<why>, facts, candidates, capped, tags, left (not read this tick) and
    fact_harvest._save's saved, review and not_saved."""
    now = now or datetime.now(UTC)
    at = now.timestamp()
    led = ledger or Ledger(vault)
    out: Counter = Counter()
    try:
        led.seed(vault, PASS)
        rows = {r["item"]: r for r in led.items(PASS)}
        todo = []
        for path in vault.note_paths("resource"):
            try:
                st = path.stat()
            except OSError:
                continue
            sig = f"{st.st_mtime_ns}:{st.st_size}"
            if not _waits(r := rows.get(key(path.stem)), sig, at):
                todo.append((path, sig, r))
        if not todo:
            return out
        todo.sort(key=lambda x: _newest(*x[:2]), reverse=True)
        events = list(EventLog(vault).iter_events())
        left = caps(FACTS, events, vault, now)["guesses_left"]
        attended, _, copies = harvest.fold(events)
        ctx, cat = chat_import.Ctx(vault), Catalog.load(vault)
        hidden = sn.hidden_pattern(cat, planner.hidden(vault, cat))
        cut = local_day(now - timedelta(days=RECENT_DAYS))
        found, since, tagged, done = [], {}, [], []
        for path, sig, r in todo:
            if out["chats"] >= batch or (until is not None and time.monotonic() >= until):
                out["left"] += 1
                continue
            try:
                note = vault.read("resource", path.stem)
            except VaultError as e:  # unreadable: tried again once the file changes
                led.put(PASS, path.stem, "failed", sig=sig, why=e, at=at)
                continue
            out["chats"] += 1
            if is_private(note):  # never read: no hash, no turns
                led.put(PASS, note.id, "skip", sig=sig, why="private", at=at)
                out["skipped_private"] += 1
                continue
            h = chat_import._hash(note.body)
            if r is not None and r["hash"] == h and _waits({**r, "sig": sig}, sig, at):
                led.put(PASS, note.id, r["state"], sig=sig, hash=h, tier=r["tier"],
                        ext=r["ext"], why=r["why"], tries=r["tries"], retry_at=r["retry_at"],
                        at=r["at"])
                continue
            chat = sn.chat_of(note)
            why = ("not_chat" if chat is None else sn.skip_reason(note, chat, ctx, hidden, _NO_AGE)
                   or ("attended" if note.id in attended else "copy" if note.id in copies
                       else None))
            if why:
                led.put(PASS, note.id, "skip", sig=sig, hash=h, why=why, at=at)
                out[f"skipped_{why}"] += 1
                continue
            turns = harvest.user_turns(note.body) or chat.turns
            if chat.last_day() < cut:
                tagged += _tags(note.body, turns)
                done.append((note.id, sig, h, EXT_TAGS))
                continue
            props: list = []
            facts = fact_harvest.tier0(turns, props)
            if len(facts) > left:
                led.put(PASS, note.id, "todo", sig=sig, hash=h, why="capped",
                        retry_at=at + RETRY_S, at=at)
                out["capped"] += 1
                continue
            left -= len(facts)
            found += [(note.id, *f) for f in facts]
            if DAY.fullmatch(chat.day):
                since[note.id] = chat.day
            out["facts"] += len(facts)
            out["candidates"] += len(props)  # night.proposals: TIER0's decisions and projects
            done.append((note.id, sig, h, EXT))
        if found:
            with guard or nullcontext():
                saved, _ = fact_harvest._save(vault, found, producer=FACTS, stamp={"ext": EXT},
                                              since=since)
            out.update(saved)
        if tagged:
            with guard or nullcontext():
                out["tags"] += len(tags.apply_in(vault, tagged, forget_said=False,
                                                 said=tags.SAID["import"]))
        for page, sig, h, ext in done:  # after the writes: a crash reads the chat again
            led.put(PASS, page, "done", sig=sig, hash=h, tier=0, ext=ext, at=at)
    finally:
        if ledger is None:
            led.close()
    return out


def tick(app, until: float) -> Counter:
    """The app's tick (night.passes `fn(app, until)`): `run` on its vault under its Review
    lock."""
    return run(Vault(app.root), until=until, guard=app.reviewing)
