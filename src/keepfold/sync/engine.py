"""One sync round: receive what the other devices wrote, then send what changed here.

A round, in order (every step safe to run again; `crashpoint.point()` follows each that writes):
1. `pairing.sync_list`: the device list in the relay and ours are brought together, so a
   revocation made elsewhere arrives and a revoked device's bundles are no longer opened;
2. a bundle this device wrote and did not get to record (a crash after the file, before the state)
   is recorded from the file itself;
3. for each live device, its bundles above the last applied one, in order: not sealed to us is
   skipped, one whose `prev` is not our last applied number waits (the one before it has not
   reached the folder), a replay is refused, anything else is opened (signature first) and
   applied (`apply.apply_bundle`), then the state records it (the commit point of that bundle);
4. the acks file says how far we applied, so the sender can prune;
5. forgets the other devices wrote are applied to the vault (`forget.sweep_synced`); conflict copies
   that need no choice are settled (`sync_resolve.resolve`); what was written is committed;
6. a device on the list this one has never sent to gets a catch-up first: every event and page,
   sealed to it alone (it was not on the list for the earlier bundles, and its copy of the vault
   may be older than what another device wrote since). Then what changed here since the last round
   is sealed to every live device in bundles of at most `bundle.CHUNK_BYTES` of text: new events
   (not ones a bundle brought in), changed pages, deleted pages, and the forget keys; the state
   records each bundle after its file is whole;
7. our bundles every other live device has acked are deleted, and so is anything a revoked
   device left.

With nobody else on the list a round sends nothing and takes the vault as it is as the start.
`state` (`keepfold.sync.state`) is outside the vault. One round at a time per vault (a lock file).
A problem with one device's bundles (damaged, bad signature, a forget key missing) is named in
`Report.problems` and holds back only that device's later bundles; the rest of the round runs.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from keepfold import devicekeys as dk
from keepfold import forget, session, sync_resolve, tombstone
from keepfold.events import EventLog
from keepfold.vault import Vault, VaultError

from . import apply, bundle, crashpoint, evtail, pages, pairing, relay
from . import state as st

LOCK = ".keepfold/sync.lock"
TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
ROUTINE = {"id": "sync", "trigger": "every 10m", "action": "sync", "on": True}


@dataclass
class Report:
    sent: int = 0  # bundles written
    applied: int = 0  # bundles applied
    events: int = 0  # events added
    pages: int = 0  # pages written (new or changed)
    deleted: int = 0  # pages deleted because another device deleted them
    conflicts: int = 0  # incoming pages that became copies beside the page
    refused: int = 0  # pages or events not applied (forgotten text, malformed, too big)
    waiting: int = 0  # bundles that wait for an earlier one
    pruned: int = 0
    settled: int = 0  # copies `sync_resolve` settled
    problems: list[str] = field(default_factory=list)


# ---- the round ---------------------------------------------------------------------------------


def sync_now(vault: Vault, folder: Path | None = None, *, send: bool = True) -> Report:
    """Run one round (module doc). `send` False: receive only. VaultError (`busy`) when another
    round of this vault is running."""
    where = relay.folder_for(vault.root, folder)
    crashpoint.reset()
    with vault.job_lock(LOCK, 2.0, "Another sync is already running."):
        return _round(vault, where, send)


def _round(vault: Vault, folder: Path, send: bool) -> Report:
    devs = pairing.sync_list(vault, folder)
    me = dk.enrolled_kid(vault)
    live = [d["kid"] for d in devs if d["revoked_at"] is None]
    crashpoint.point()
    state, report, mark = st.load(vault), Report(), vault.writes
    _adopt_own(vault, folder, state, me, devs)
    for kid in live:
        if kid != me:
            _receive(vault, folder, state, kid, me=me, report=report)
    _write_acks(vault, folder, me, state, devs)
    _settle_vault(vault, state, mark, report)
    if send:
        _mend(vault, folder, state, me, devs)
        _send(vault, folder, state, me=me, live=live, report=report)
    _prune(vault, folder, me, devs, report)
    state["last_ok"] = time.time()
    st.save(vault, state)
    return report


def baseline(vault: Vault) -> None:
    """Take the vault as it is now as this device's start (a new device after its first copy, a
    first device with nobody to send to): nothing in it is sent as a change."""
    state = st.blank()
    pages.scan(vault, state)
    pages.settle_all(state)
    _settle_events(state, evtail.read(vault, None)[1])
    for d in dk.devices(vault):  # the devices already on the list have all of this: no catch-up
        if d["revoked_at"] is None:
            state["last_to"][d["kid"]] = 0
    st.save(vault, state)


def accept_clock(vault: Vault, kid: str, folder: Path | None = None) -> int:
    """Let the bundles of device `kid` that are in the folder now through the clock check, once:
    their events keep the stamps they were written with. Returns the last bundle number let
    through; `not_held` when no round has held one of its bundles."""
    where = relay.folder_for(vault.root, folder)
    if not any(d["kid"] == kid and d["revoked_at"] is None for d in dk.devices(vault)):
        raise VaultError("unknown_device", "That is not a device on this vault's list.")
    with vault.job_lock(LOCK, 2.0, "Another sync is already running."):
        state = st.load(vault)
        if kid not in state["clock_held"]:
            raise VaultError(
                "not_held",
                "No bundle of that device is held for its clock; run `keepfold sync now` first.",
            )
        state["clock_ok"][kid] = max(relay.bundle_seqs(where, kid), default=0)
        st.save(vault, state)
    return state["clock_ok"][kid]


def know(vault: Vault, kid: str) -> None:
    """Device `kid` is given a copy of this vault as it is (an approval): it needs no catch-up."""
    state = st.load(vault)
    state["last_to"].setdefault(kid, 0)
    st.save(vault, state)


# ---- receiving ---------------------------------------------------------------------------------


def _receive(vault: Vault, folder: Path, state: dict, kid: str, *, me: str, report: Report) -> None:
    """Apply device `kid`'s bundles above the last applied one, in order (step 3). A bundle that
    must wait is looked past, not stopped at: a catch-up (`_mend`) that follows the gap chains from
    the last bundle applied, and then the wait is no problem."""
    held = _bundles(vault, folder, state, kid, me=me, report=report)
    if held is not None:
        if held:
            report.problems.append(held)
        else:
            report.waiting += 1


def _bundles(
    vault: Vault, folder: Path, state: dict, kid: str, *, me: str, report: Report
) -> str | None:
    """The loop of `_receive`: what is left holding it back at the end (None: nothing; "": a
    bundle still to come; text: a bundle skipped)."""
    held = None
    for seq in relay.bundle_seqs(folder, kid):
        if seq <= state["peers"].get(kid, 0):
            continue
        try:
            got, ahead = _open(vault, folder, kid, seq, me=me, last=state["peers"].get(kid, 0))
            if got is None or ahead:  # not sealed to this device, or it names a bundle not here yet
                held = _wait(folder, kid, ahead) if ahead and held is None else held
                continue
            counts = _apply(vault, state, got)
        except VaultError as e:
            said = f" ({e})" if e.code == "clock_ahead" else ""  # its fix is the person's to do
            report.problems.append(f"{kid}/{seq}: {e.code}{said}")
            return held
        held = None
        _applied(vault, state, kid, seq, counts=counts, report=report)
    return held


def _open(
    vault: Vault, folder: Path, kid: str, seq: int, *, me: str, last: int
) -> tuple[bundle.Bundle | None, int]:
    """(the bundle, the number of the earlier bundle it names when that is not applied yet, else 0).
    No bundle: it was sealed before this device was on the list. A replay is refused."""
    got = bundle.open_bundle(vault, folder, kid, seq, me)
    named = got.prev.get(me, 0) if got else 0
    if got and named < last:
        raise VaultError("bundle_replay", "A bundle repeats one already applied.")
    return got, (named if named > last else 0)


def _applied(
    vault: Vault, state: dict, kid: str, seq: int, *, counts: dict, report: Report
) -> None:
    """Record bundle `seq` of `kid` as applied: the commit point of that bundle."""
    state["peers"][kid] = seq
    state["clock_held"].pop(kid, None)
    state["resolve"] = state["resolve"] or counts["conflict"] > 0  # owed until it ran
    st.save(vault, state)
    crashpoint.point()
    _count(report, counts)


def _apply(vault: Vault, state: dict, got: bundle.Bundle) -> dict:
    """`apply.apply_bundle`, where a hostile bundle's wrong shape is a named problem, not a crashed
    round (not `Exception`: the crash matrix raises its own at the stops inside)."""
    try:
        return apply.apply_bundle(vault, state, got)
    except (TypeError, ValueError, KeyError, IndexError, AttributeError, RecursionError) as e:
        raise VaultError("unexpected_error", type(e).__name__) from e


def _wait(folder: Path, kid: str, named: int) -> str:
    """A bundle names a bundle `named` of `kid` this device has not applied: still to come (""), or
    here and skipped (its unsigned header said it was not for this device): that is a problem
    (its text)."""
    return f"{kid}/{named}: bundle_skipped" if named in relay.bundle_seqs(folder, kid) else ""


def _count(report: Report, counts) -> None:
    report.applied += 1
    report.events += counts["events"]
    report.pages += counts["new"] + counts["overwrite"]
    report.deleted += counts["deleted"]
    report.conflicts += counts["conflict"]
    report.refused += counts["refused"] + counts["bad"] + counts["bad_events"]
    report.refused += counts["big_events"]


def _write_acks(vault: Vault, folder: Path, me: str, state: dict, devs: list[dict]) -> None:
    """Tell the others how far this device applied (step 4); written only when it changed."""
    acks = {k: v for k, v in state["peers"].items() if v}
    if not acks or bundle.read_acks(folder, me, devs) == acks:
        return
    bundle.write_acks(vault, folder, me, acks)
    crashpoint.point()


def _settle_vault(vault: Vault, state: dict, mark: int, report: Report) -> None:
    """Step 5: apply the forgets that arrived, settle the copies that need no choice (when a
    bundle left some; the state keeps that owed across a crash), commit."""
    forget.sweep_synced(vault)
    crashpoint.point()
    if state["resolve"]:
        try:
            report.settled = len(sync_resolve.resolve(vault)["applied"])
        except VaultError as e:  # a repo mid-operation, a busy vault: the copies stay for later
            report.problems.append(f"settle: {e.code}")
        else:
            state["resolve"] = False
            st.save(vault, state)
        crashpoint.point()
    if vault.writes > mark:
        session._commit(vault, "keepfold: sync", vault.wrote_since(mark))  # noqa: SLF001


# ---- sending -----------------------------------------------------------------------------------


def _send(
    vault: Vault, folder: Path, state: dict, *, me: str, live: list[str], report: Report
) -> None:
    pages.scan(vault, state)
    unsettled, marks = evtail.read(vault, state["ev_files"])  # before the log: see `evtail`
    events = list(EventLog(vault).iter_events())
    if len(live) < 2:  # nobody to send to: what is here now is the start
        pages.settle_all(state)
        _settle_events(state, marks)
        return
    redo = state["catchup"]
    if fresh := [k for k in live if k != me and (k not in state["last_to"] or k in redo)]:
        everything = pages.pending(vault, state, tombstone.read(vault), everything=True)
        _emit(
            vault,
            folder,
            state,
            me=me,
            to=[me, *fresh],
            live=live,
            what=(events, everything),
            report=report,
        )
        state["catchup"] = []
    todo_events = [e for e in events if e["id"] in unsettled and e["id"] not in state["ev_recent"]]
    todo_pages = pages.pending(vault, state, tombstone.read(vault))
    _emit(
        vault,
        folder,
        state,
        me=me,
        to=live,
        live=live,
        what=(todo_events, todo_pages),
        report=report,
    )
    _settle_events(state, marks)


def _emit(
    vault: Vault,
    folder: Path,
    state: dict,
    *,
    me: str,
    to: list[str],
    live: list[str],
    what: tuple[list[dict], list[dict]],
    report: Report,
) -> None:
    """Write `what` (events, pages) as bundles sealed for the devices `to` (all of `live`, or only
    the new ones of a catch-up)."""
    now = _stamp()
    for chunk_events, chunk_pages in _chunks(*what):
        seq = state["seq"] + 1
        prev = {k: state["last_to"].get(k, 0) for k in sorted(to)}
        out = bundle.Bundle(
            me, seq, sorted(to), prev, now, bundle.keys_part(vault), chunk_events, chunk_pages
        )
        bundle.write(vault, folder, out)
        crashpoint.point()
        _record_sent(state, out, live)
        st.save(vault, state)
        crashpoint.point()
        report.sent += 1


def _chunks(events: list[dict], page_list: list[dict]):
    """(events, pages) groups of at most `bundle.CHUNK_BYTES` of text each (a single item over it
    goes alone); nothing when both lists are empty."""
    chunk: tuple[list, list] = ([], [])
    size = 0
    for which, items in ((0, events), (1, page_list)):
        for item in items:
            n = len(json.dumps(item, ensure_ascii=False))
            if size and size + n > bundle.CHUNK_BYTES:
                yield chunk
                chunk, size = ([], []), 0
            chunk[which].append(item)
            size += n
    if size:
        yield chunk


def _record_sent(state: dict, out: bundle.Bundle, live: list[str]) -> None:
    """The state after bundle `out` is in the relay (also how an unrecorded one is recorded). Its
    events and pages are settled only when every live device has it: a catch-up for the new ones
    leaves them to go to the rest."""
    state["seq"] = out.seq
    for kid in out.to:
        state["last_to"][kid] = out.seq
    if all(kid in out.to for kid in live):
        state["ev_recent"].update({e["id"]: e["ts"] for e in out.events})
        pages.mark_sent(state, out.pages)


def _settle_events(state: dict, marks: dict) -> None:
    """Every event line here is settled (sent, received or old): the marks move to the end of each
    file, and the ids a bundle brought in (kept so they are not sent back) are forgotten."""
    state["ev_files"] = marks
    state["ev_recent"] = {}


def _adopt_own(vault: Vault, folder: Path, state: dict, me: str, devs: list[dict]) -> None:
    """Record this device's own bundles the state does not know (step 2). With a lost state, the
    numbers already used (in the folder, or acked by the others) are not used again."""
    live = [d["kid"] for d in devs if d["revoked_at"] is None]
    if not state["seq"]:
        seen = [
            *relay.bundle_seqs(folder, me),
            *(bundle.read_acks(folder, k, devs).get(me, 0) for k in live),
        ]
        state["seq"] = max(seen, default=0)
        for kid in live:
            state["last_to"][kid] = bundle.read_acks(folder, kid, devs).get(me, 0)
    while (seq := state["seq"] + 1) in relay.bundle_seqs(folder, me):
        try:
            own = bundle.open_bundle(vault, folder, me, seq, me)
        except VaultError:  # damaged: the next send writes it again
            return
        if own is None:
            return
        pages.scan(vault, state)
        _record_sent(state, own, live)
        st.save(vault, state)
        crashpoint.point()


def _mend(vault: Vault, folder: Path, state: dict, me: str, devs: list[dict]) -> None:
    """A live device that has not applied a bundle of mine addressed to it, when that bundle is gone
    from the folder (a sync tool, a full drive, a person removed it) or its unsigned header `to`
    was edited to leave the device out, would wait for it for good. That device gets a catch-up
    (`_send`): everything, chained from its last acked bundle; receivers add events by id, so a
    repeat is safe. Each loss is mended once: `mend[kid]` is the last bundle number the catch-up
    covers. Shortcut: a deleted page is not in a catch-up (`pages.pending`)."""
    acks = {
        k: bundle.read_acks(folder, k, devs).get(me, 0)
        for d in devs
        if d["revoked_at"] is None and (k := d["kid"]) != me and k in state["last_to"]
    }
    floor = {k: max(a, state["mend"].get(k, 0)) for k, a in acks.items()}
    open_ = {k: f for k, f in floor.items() if state["last_to"][k] > f}
    if not open_:
        return
    own = {}  # seq -> (bundle, header `to`); bundle None: the header leaves this device out
    for seq in relay.bundle_seqs(folder, me):
        if seq > min(open_.values()):
            try:
                own[seq] = (bundle.open_bundle(vault, folder, me, seq, me), _to(folder, me, seq))
            except VaultError:  # damaged: `_adopt_own` and the next send deal with it
                continue
    for kid, f in open_.items():
        if _lost(kid, f, state["last_to"][kid], own):
            state["last_to"][kid] = acks[kid]  # the catch-up chains from what it applied
            state["mend"][kid] = state["seq"]
            state["catchup"] = sorted({*state["catchup"], kid})
    st.save(vault, state)


def _lost(kid: str, floor: int, last_to: int, own: dict) -> bool:
    """Is a bundle of mine above `floor` that `kid` should apply gone (nothing in the folder is for
    it, or the first one that is names an earlier one) or hidden from it (its header `to` leaves
    `kid` out)? `own` is {seq: (bundle or None, header `to`)}; `last_to`: the last sent to `kid`."""
    mine = [(b, hint) for s, (b, hint) in sorted(own.items()) if s > floor]
    sent = [b for b, _ in mine if b is None or kid in b.to]
    if any(kid not in hint and (b is None or kid in b.to) for b, hint in mine):
        return True
    if not sent:
        return last_to > floor
    return sent[0] is not None and sent[0].prev.get(kid, 0) > floor


# ---- pruning -----------------------------------------------------------------------------------


def _prune(vault: Vault, folder: Path, me: str, devs: list[dict], report: Report) -> None:
    """Step 7: delete this device's bundles every other live device it was sealed to has applied,
    and the bundles of a revoked device (they are refused anyway)."""
    live = {d["kid"] for d in devs if d["revoked_at"] is None}
    acks = {k: bundle.read_acks(folder, k, devs).get(me, 0) for k in live if k != me}
    _drop_snapshots(folder, live - {me}, devs)
    for seq in relay.bundle_seqs(folder, me):
        try:  # the signed `to` inside, not the header's hint: anyone with the folder can edit that
            own = bundle.open_bundle(vault, folder, me, seq, me)
        except VaultError:
            continue
        if own is not None and all(acks.get(k, 0) >= seq for k in own.to if k in live and k != me):
            relay.bundle_path(folder, me, seq).unlink(missing_ok=True)
            report.pruned += 1
    for d in devs:
        if d["revoked_at"] is not None:
            for seq in relay.bundle_seqs(folder, d["kid"]):
                relay.bundle_path(folder, d["kid"], seq).unlink(missing_ok=True)
    crashpoint.point()


def _drop_snapshots(folder: Path, kids: set[str], devs: list[dict]) -> None:
    """The first copy of a device that has joined (it acked) is not kept: it is the whole vault."""
    for kid in kids:
        if bundle.read_acks(folder, kid, devs):
            for name in (relay.SNAPSHOT, relay.SNAPSHOT_SIG):
                (relay.device_dir(folder, kid) / name).unlink(missing_ok=True)


# ---- what the app and doctor show ----------------------------------------------------------------


def status(vault: Vault, folder: Path | None = None) -> dict:
    """Where sync stands, without running it: the folder, this device, the other devices with
    how many of their bundles wait here, and the last finished round (epoch seconds, 0: never)."""
    where = relay.folder_for(vault.root, folder)
    devs = dk.devices(vault)
    me = dk.enrolled_kid(vault)
    state = st.load(vault)
    rows = []
    for d in devs:
        waiting = 0
        if d["kid"] != me and d["revoked_at"] is None:
            waiting = sum(
                1
                for s in relay.bundle_seqs(where, d["kid"])
                if s > state["peers"].get(d["kid"], 0) and me in _to(where, d["kid"], s)
            )
        rows.append(
            {
                "kid": d["kid"],
                "name": d["name"],
                "revoked": d["revoked_at"],
                "waiting": waiting,
                "clock_ahead": state["clock_held"].get(d["kid"]),  # {seq, text}, or None
            }
        )
    return {
        "folder": str(where),
        "folder_exists": where.is_dir(),
        "this_device": me,
        "devices": rows,
        "last_ok": state["last_ok"],
        "waiting": sum(r["waiting"] for r in rows),
    }


def _to(folder: Path, kid: str, seq: int) -> list[str]:
    try:
        return bundle.addressed_to(folder, kid, seq) or []
    except VaultError:
        return []


def schedule(vault: Vault) -> None:
    """Add the routine that runs a round every 10 minutes (keepfold.routines), unless a rule
    with that id is there already (the person may have turned it off). `keepfold sync setup` is
    the owner's act that sets it; nothing else does."""
    from keepfold import routines

    rules = routines.load(vault)
    if all(r["id"] != ROUTINE["id"] for r in rules):
        routines.save(vault, [*rules, ROUTINE])


def _stamp() -> str:
    """The time written in a bundle (UTC, whole seconds); a conflict copy's name is made from it."""
    return datetime.now(UTC).strftime(TIME_FORMAT)
