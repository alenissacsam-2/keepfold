"""One pass over the new chat pages, and the app's two entry points for it."""

from __future__ import annotations

import json
import time
from collections import Counter
from contextlib import nullcontext
from datetime import UTC, datetime

from keepfold import chat_import, flags, harvest, localllm, planner
from keepfold import safety_net as sn
from keepfold.catalog import Catalog
from keepfold.events import local_day
from keepfold.vault import Vault, VaultError

from . import pass_ledger, rules, saving
from .checks import _norm
from .consts import BUSY, LOCK, MAX_CHATS, PASSES, PASSES_MAX, STATE
from .model import ask_model

__all__ = (
    "PIGGY_S",
    "PIGGY_WAIT_S",
    "after_chat",
    "auto",
    "cli_runner",
    "run",
)


def run(
    vault: Vault,
    runner=None,
    *,
    now: datetime | None = None,
    guard=None,
    budget_s: float | None = None,
    gate=None,
) -> dict:
    """One pass. `runner`: a local runner whose model is already loaded, or None (Tier 0
    only); `guard`: a lock held while writing (the app's Review lock); `budget_s`: no chat is
    started after this many seconds, and none once `gate()` turns False (the chat in progress
    finishes; the rest are `left`, pending for a later pass). Returns counts (chats,
    facts, tier0, saved, review, not_saved, left, skipped_<why>) and `session` when a line was
    offered for saving. VaultError("busy") while another pass runs."""
    if pass_ledger.paused(vault):
        return {}
    now = now or datetime.now(UTC)
    state = sn._load(vault, STATE)
    model = runner is not None
    todo = sn._todo(vault, state, model)  # with a model: also the chats only Tier 0 read
    if not todo:
        return {}
    stop_at = None if budget_s is None else time.monotonic() + budget_s
    halt = False
    with vault.job_lock(LOCK, 0, BUSY):
        counts: Counter = Counter()
        work, found, done = [], [], {}
        for path, sig in todo:
            try:
                note = vault.read("resource", path.stem)
            except VaultError:
                continue
            h = chat_import._hash(note.body)
            rec = state.get(path.stem) if isinstance(state.get(path.stem), dict) else {}
            again = rec.get("hash") == h and rec.get("l2") is False  # Tier 0 read it already
            if rec.get("hash") == h and not (model and again):
                state[path.stem] = {**rec, "sig": sig}  # only frontmatter or Topics: changed
            elif (chat := sn.chat_of(note)) is None:
                counts["skipped_not_chat"] += 1
                state[path.stem] = {"what": "not_chat", "sig": sig, "hash": h}
            else:
                work.append((note, chat, sig, h, again))
        work.sort(key=lambda x: (x[1].last_day(), x[0].id), reverse=True)  # newest first
        sid = None
        try:
            if work:
                ctx = chat_import.Ctx(vault)
                cat = Catalog.load(vault)
                hidden = sn.hidden_pattern(cat, planner.hidden(vault, cat))
            for note, chat, sig, h, again in work:
                if why := sn.skip_reason(note, chat, ctx, hidden, now):
                    counts[f"skipped_{why}"] += 1
                    state[note.id] = {"what": why, "sig": sig, "hash": h}
                    continue
                halt = (
                    halt
                    or (stop_at is not None and time.monotonic() >= stop_at)
                    or (gate is not None and not gate())
                )
                if halt or counts["chats"] >= MAX_CHATS:
                    counts["left"] += 1  # next pass
                    continue
                turns = harvest.user_turns(note.body) or chat.turns
                t0 = rules.tier0(turns)  # again: only to drop the model's copies of its lines
                facts = [] if again else t0
                if n := len(facts):
                    counts["tier0"] += n
                got = ask_model(runner, turns) if model else None
                if got is None and (again or not facts and model):
                    continue  # no answer: pending for a later pass
                seen = {_norm(f) for _, f, _ in t0}
                facts += [x for x in got or () if _norm(x[1]) not in seen]
                counts["chats"] += 1
                counts["facts"] += len(facts)
                found += [(chat.id, *x) for x in facts]
                done[note.id] = {
                    "what": "done",
                    "facts": len(facts),
                    "sig": sig,
                    "hash": h,
                    "l2": got is not None,
                }
            if found:
                with guard or nullcontext():
                    saved, sid = saving._save(vault, found)
                counts.update(saved)
                if saved["saved"]:  # RR-10: `ledger` judges the pass by its session later
                    state[PASSES] = [
                        *(state.get(PASSES) or ()),
                        {
                            "session": sid,
                            "ts": now.isoformat(),
                            "day": local_day(now),
                            "saved": saved["saved"],
                        },
                    ][-PASSES_MAX:]
            state.update(done)
        finally:
            vault.write_text(vault.root / STATE, json.dumps(state, sort_keys=True))
    return {**counts, **({"session": sid} if sid else {})}


def auto(app) -> dict | None:
    """The app's pass (server.py's chats loop, after the safety net): only with the chat import
    on, a vault set up and no job running; Tier 0 always, the model pass only with a model
    already loaded and the PC idle. Its counts, or None when it did not run. With `app.night`
    on the night's extract pass reads the chats instead (night.extract), so this does not."""
    if flags.night() or not chat_import.enabled() or not app.entry() or app.jobs.running():
        return None
    v = Vault(app.root)
    if not pass_ledger.pending(v) or pass_ledger.paused(
        v
    ):  # stats first: no model probe when nothing changed
        return None
    return run(v, sn.background_tools()[0], guard=app.reviewing)


PIGGY_WAIT_S, PIGGY_S = 3.0, 10.0  # C8: the wait after a Chat turn; the pass's time budget


def after_chat(app) -> dict | None:
    """C8: the app's piggyback pass right after a local Chat turn ended (server.py
    App.piggyback, PIGGY_WAIT_S later): only with the chat import on, a vault set up, no job
    running, no Chat turn in flight, something pending, the producer not paused and the local
    model enabled and already loaded. Its counts, or None when it did not run; never with
    `app.night` on (`auto`)."""
    # `auto`'s idle check is replaced: the owner just finished a Chat turn and none is in
    # flight, so the model is warm and nobody waits on it
    if (
        flags.night()
        or not chat_import.enabled()
        or not app.entry()
        or app.jobs.running()
        or app.chatting.locked()
    ):
        return None
    v = Vault(app.root)
    if not pass_ledger.pending(v) or pass_ledger.paused(v) or not localllm.enabled():
        return None
    runner = cli_runner()  # find_loaded: Keepfold never loads a model in the background
    if runner is None:
        return None
    return run(
        v,
        runner,
        guard=app.reviewing,
        budget_s=PIGGY_S,
        gate=lambda: not app.chatting.locked() and not app.jobs.running(),
    )


def cli_runner():
    """`keepfold fact-harvest`'s runner: a model already loaded (no idle wait), or None."""
    try:
        return localllm.find_loaded()
    except ValueError:
        return None
