"""Deleting across a team root (design §3, §5 G4, §8 B8): forget a page everywhere, remove a user,
retention, and the periodic //forget sweep. Every function here runs the core's own
`forget.forget` (one honest forget per vault) as the maintenance caller, after its own role check.

Who may forget where (a scope key is a space id, or a user id `u-…` for a personal space):
- a shared space: an admin, or a steward of it (from the grants, so it works with the license
  expired: deleting is never held hostage);
- a personal space: its owner, or an admin for a disabled or deleted user only. An admin never
  forgets from an active user's personal space, as they never read it.
`scope="all"` means every vault the View's user may forget from; a list of keys must all be
allowed, or `Denied("policy")` (the same for a space that does not exist).

An admin also forgets a connector item by its `@conn/<cid>/<iid>` ref (R45 D13).

Each vault forgotten from writes one `forget.page` audit record (hashed page id, never text), a
connector item one `connector.forget`; `remove_user` writes `forget.user`, the retention pass
`retention.pass`, the sweep `forget.due`.
Callers must not write a second record. The merged receipt keeps the core's `left` lines, adds
the team's own (the exports folder) and, for another user's personal space, drops the lines that
quote text."""

from __future__ import annotations

import logging
import sqlite3
import time
from collections import Counter
from pathlib import Path

from keepfold import forget as core_forget
from keepfold import seams, taint
from keepfold.vault import Vault, VaultError
from keepfold_business import access, audit, conn, exports, queue, spaces
from keepfold_business.conn_store import ConnStore
from keepfold_business.policy import Denied
from keepfold_business.store import Store

log = logging.getLogger(__name__)
GONE = ("disabled", "deleted")
FORGET_REASONS = ("asked", "legal", "mistake", "retention", "other")  # codes, never free text
QUOTES = ("Too short", "Your own pages that still mention it", "Every mention of")
HOLD_REFUSAL = "This space is on legal hold; an admin must lift the hold first."
RETENTION_PAGES = 100  # pages one pass removes from one space; the next pass carries on
FORGET_EVERY, RETENTION_EVERY, EXPORTS_EVERY = 3600.0, 21600.0, 3600.0


def _via() -> str:
    c = seams.caller()
    return getattr(getattr(c, "principal", None), "via", None) or "system"


def _marked(path: Path) -> bool:
    return path.is_dir() and (path / seams.MARKER).is_file()


def _allowed(root: Path, view, st: Store, key: str) -> Path | None:
    """The vault `key` names if `view`'s user may forget from it, else None."""
    try:
        if key.startswith("u-"):
            path = spaces.personal_root(root, key)
            row = None if key == view.user_id else st.users_get(key)
            ok = key == view.user_id or (view.role == "admin" and row
                                         and row["status"] in GONE)
        else:
            path = spaces.space_root(root, key)
            sp = st.spaces_get(key)
            ok = sp and not sp["deleted_at"] and (
                view.role == "admin" or exports.steward_of(root, view, key))
    except (ValueError, AttributeError, TypeError):
        return None
    return path if ok and _marked(path) else None


def _targets(root: Path, view, scope) -> dict[str, Path]:
    """{key: vault} in `scope` that the View's user may forget from (see the module doc)."""
    st = Store(root)
    if scope == "all":
        keys = [s["id"] for s in st.spaces_list()] + [
            p.name for p in sorted((root / "users").glob("u-*")) if p.is_dir()]
        return {k: p for k in keys if (p := _allowed(root, view, st, k))}
    if isinstance(scope, str) or not isinstance(scope, list | tuple | set | frozenset):
        raise Denied("policy")
    out = {k: _allowed(root, view, st, k) for k in scope}
    if not out or not all(out.values()):
        raise Denied("policy")
    return out


def _ref(page_ref) -> tuple[str | None, str]:
    """(the one space a `@space/page` ref names or None, the bare page id)."""
    if not isinstance(page_ref, str) or not page_ref.strip():
        raise Denied("policy")
    if (got := spaces.parse_ref(page_ref.strip())):
        return got
    return None, page_ref.strip()


def _conn_ref(view, page_ref) -> tuple[str, str] | None:
    """(cid, iid) of an `@conn/<cid>/<iid>` ref, else None. Only an admin forgets a connector
    item (R45 D13): the upstream text is not a member's."""
    got = conn.parse_ref(page_ref.strip()) if isinstance(page_ref, str) else None
    if got and view.role != "admin":
        raise Denied("policy")
    return got


def _conn_key(root: Path, cid: str, iid: str) -> str | None:
    """The upstream key of a stored connector item, read only (never makes a store)."""
    rd = ConnStore.reader(root, cid)
    if rd is None:
        return None
    try:
        return rd.key_of(iid)
    finally:
        rd.close()


def _forget_conn(root: Path, view, cid: str, iid: str, reason: str | None) -> dict:
    """Forget one connector item: the suppression lands first (a sync turn running now drops
    what it puts back of it, conn_sync), then its row, FTS row and vector, then the file is
    compacted. No legal hold: connector items are a cache of the upstream system."""
    c = Store(root).connectors_get(cid)
    if c is None or (key := _conn_key(root, cid, iid)) is None:
        return {"error": "unknown_id", "message": "No such connector item.", "skipped": []}
    Store(root).conn_suppress_add(cid, audit.hid(root, cid, key))
    st = ConnStore.writer(root, cid, c["kind"])
    try:
        st.forget(iid)
        try:
            st.compact()
        except sqlite3.Error as e:  # rows gone, pages zeroed; a sync turn's close checkpoints
            log.warning("connector %s compact after forget failed: %s", cid, type(e).__name__)
    finally:
        st.close()
    audit.record(root, "connector.forget", actor=view.user_id, via=_via(), space=f"conn-{cid}",
                 ids=[iid], meta={"connector": cid, **({"reason": reason} if reason else {})})
    return {"what": f"connector item {iid}", "vaults": [f"conn-{cid}"],
            "removed": {"connector items": 1}, "notes": [], "skipped": [],
            "left": [f"The text still exists upstream in {c['kind']}: Keepfold removed only its "
                     "copy, and a later sync will not bring it back."]}


def find_everywhere(root, view, page_ref: str) -> list[dict]:
    """Where page `page_ref` (a bare id) exists among the vaults `view`'s user may forget from:
    [{"vault": key, "kind": "space"|"personal"|"connector", "what": "note page notes/x.md"}],
    no text."""
    root = Path(root).resolve()
    if (got := _conn_ref(view, page_ref)):
        cid, iid = got
        return ([{"vault": f"conn-{cid}", "kind": "connector", "what": f"connector item {iid}"}]
                if Store(root).connectors_get(cid) and _conn_key(root, cid, iid) else [])
    only, pid = _ref(page_ref)
    found = []
    with seams.acting_as(access.SYSTEM), taint.pinned(spaces._pinned(root)):
        for key, path in _targets(root, view, [only] if only else "all").items():
            try:
                what = core_forget.check(Vault(path), pid)
            except VaultError:
                continue
            found.append({"vault": key, "kind": "personal" if key.startswith("u-") else "space",
                          "what": what})
    return found


def forget(root, view, scope, page_ref: str, reason: str | None = None) -> dict:
    """Forget page `page_ref` from every vault in `scope` that holds it (`core forget.forget` in
    each: page, events, caches, snapshot, vectors, compacted stores). Returns the merged receipt:
    {"what", "vaults" (where it was found), "removed" (summed counts), "notes", "left", "skipped"
    (vaults the page is not in)}; "error" when it was found nowhere. `left` lists what the team
    cannot remove, the exports and backups among it (G4). `reason` is one of FORGET_REASONS and
    goes into each audit record; None (the CLI) records none."""
    if reason is not None and reason not in FORGET_REASONS:
        raise ValueError("reason")
    root = Path(root).resolve()
    if (got := _conn_ref(view, page_ref)):
        return _forget_conn(root, view, *got, reason)
    only, pid = _ref(page_ref)
    targets = _targets(root, view, [only] if only else scope)
    removed, notes, left, hit, skipped = Counter(), [], [], [], []
    via = _via()  # before SYSTEM takes over: the record names how the person reached us
    held = {s["id"] for s in Store(root).spaces_list() if s["held_at"]}
    with seams.acting_as(access.SYSTEM), taint.pinned(spaces._pinned(root)):
        for key in held & targets.keys():  # legal hold: refuse before anything is deleted anywhere
            try:
                core_forget.check(Vault(targets[key]), pid)
            except VaultError:
                continue  # the page is not in that space: nothing to protect there
            sid = key if audit._SPACE.match(key) else None
            audit.record(root, "forget.page", actor=view.user_id, via=via, space=sid,
                         ids=[pid.rsplit("/", 1)[-1]] if sid else (), result="refused",
                         meta={"held": True, **({} if sid else {"space": key})})
            return {"error": "on_hold", "message": HOLD_REFUSAL, "skipped": []}
        for key, path in targets.items():
            try:
                queue.drop_decisions(Vault(path), [pid])  # first: the core's sweep hides the id
                r = core_forget.forget(Vault(path), pid)
            except VaultError as e:
                if e.code not in ("unknown_id", "invalid_argument"):
                    raise
                skipped.append(key)
                continue
            other = key.startswith("u-") and key != view.user_id
            removed.update(r["removed"])
            notes += [] if other else r["notes"]
            left += [x for x in r["left"] if not (other and x.startswith(QUOTES))]
            hit.append(key)
            if not key.startswith("u-"):  # share links to it die for good (share.py)
                Store(root).shares_revoke_page(key, [pid.rsplit("/", 1)[-1]], view.user_id)
            audit.record(root, "forget.page", actor=view.user_id, via=via, space=key,
                         ids=[pid.rsplit("/", 1)[-1]],
                         meta={"removed": sum(r["removed"].values()),
                               **({"reason": reason} if reason else {})})
    if not hit:
        return {"error": "unknown_id", "message": "No such page in that scope.",
                "skipped": skipped}
    if zs := exports.listing(root):
        left.append(f"Exports: {len(zs)} zip{'s' * (len(zs) != 1)} in {root / 'server' / 'exports'}"
                    f" made earlier may hold it (they are deleted after {exports.KEEP_DAYS} days; "
                    "delete them now to remove it).")
    left.append("Backups of the team root (`keepfold business backup`) hold the page as it "
                "was until you delete them.")
    return {"what": f"page {pid}", "vaults": hit, "removed": dict(removed),
            "notes": list(dict.fromkeys(notes)), "left": list(dict.fromkeys(left)),
            "skipped": skipped}


def cli_forget(args: list[str]) -> int:
    """`keepfold business forget <page-ref> [--yes] [--root DIR]`: the twin of the admin Forget
    page. `cascade.forget` over every space and every removed person's space (`@space/page-id`
    limits it); it shows where the page was found and asks for the ref to be typed, unless --yes."""
    import argparse

    import typer

    from keepfold_business.tokens import ROOT, cli_store
    ap = argparse.ArgumentParser(parents=[ROOT], prog="keepfold business forget",
                                 description="Forget a page everywhere in the team: its page, "
                                 "events and caches in every space (@space/page-id: one space). "
                                 "It cannot be undone.")
    ap.add_argument("ref", help="The page id, or @space/page-id.")
    ap.add_argument("--yes", action="store_true", help="Do not ask to type the ref to confirm.")
    a = ap.parse_args(args)
    if (store := cli_store(getattr(a, "root", None))) is None:
        return 2
    root, ref = store.root.resolve(), a.ref.strip()
    op = exports.operator(root)
    try:
        with seams.acting_as(op):
            found = find_everywhere(root, op.view, ref)
            if not found:
                typer.echo("Nothing to forget: that page is in no space you may forget from.",
                           err=True)
                return 1
            typer.echo(f"Found {ref} in {len(found)} place(s):")
            for f in found:
                typer.echo(f"  {f['vault']} ({f['kind']}): {f['what']}")
            if not a.yes:
                typed = typer.prompt("Forgetting cannot be undone. Type the page ref to confirm",
                                     default="", show_default=False)
                if typed.strip() != ref:
                    typer.echo("Not confirmed: nothing was forgotten.", err=True)
                    return 1
            out = forget(root, op.view, "all", ref)
    except Denied:
        typer.echo("Not forgotten: no such space, or the page is not a page id.", err=True)
        return 1
    except typer.Abort:
        typer.echo("Not confirmed: nothing was forgotten.", err=True)
        return 1
    if "error" in out:
        typer.echo(f"Not forgotten: {out['message']}", err=True)
        return 1
    typer.echo(f"Forgotten from: {', '.join(out['vaults'])}")
    typer.echo("Removed: " + (", ".join(f"{n} {k}" for k, n in sorted(out["removed"].items()))
                             or "nothing counted"))
    for line in [*out["notes"], *(x for x in out["left"] if not x.startswith(QUOTES))]:
        typer.echo(f"  - {line}")
    return 0


# ---- legal hold ------------------------------------------------------------------------------

def set_hold(root, store, space_id, on: bool, reason: str | None, by: str) -> dict:
    """Put a shared space on legal hold, or lift it (R24). The caller has checked `by` is an
    admin. While held: retention and the //forget sweep skip the space, a forget of a page in it
    is refused, and `remove_user` keeps that person's proposals there. A personal space cannot be
    held. `reason` (needed to set, at most 200 characters) is kept on the space; the `hold.set` and
    `hold.clear` records carry it only as audit redacts free text (its length), never page text."""
    row = store.spaces_get(space_id) if isinstance(space_id, str) else None
    if isinstance(space_id, str) and space_id.startswith("u-"):
        return {"error": "personal_space", "message": "A personal space cannot be put on hold."}
    if row is None or row["deleted_at"]:
        return {"error": "unknown_id", "message": "No such space."}
    reason = (reason or "").strip()[:200]
    if on and not reason:
        return {"error": "invalid_argument", "message": "A legal hold needs a reason."}
    if on:
        store.spaces_set(space_id, held_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                         hold_reason=reason)
    else:
        store.spaces_set(space_id, held_at=None, hold_reason=None)
    sid = space_id if audit._SPACE.match(space_id) else None
    audit.record(root, "hold.set" if on else "hold.clear", actor=by, via=_via(), space=sid,
                 meta={"reason": reason, **({} if sid else {"space": space_id})})
    return {"ok": True, "space": space_id, "held": on}


def cli_hold(args: list[str]) -> int:
    """`keepfold business hold <space> --reason TEXT [--root DIR]` puts a shared space on legal
    hold; `keepfold business hold <space> --clear` lifts it."""
    import argparse

    import typer

    from keepfold_business.tokens import ROOT, cli_store
    ap = argparse.ArgumentParser(parents=[ROOT], prog="keepfold business hold",
                                 description="Put a shared space on legal hold (no retention, "
                                 "forget or sweep deletes in it) or lift the hold.")
    ap.add_argument("space", help="The space id.")
    ap.add_argument("--reason", default="", help="Why (needed to set a hold; 200 characters).")
    ap.add_argument("--clear", action="store_true", help="Lift the hold.")
    a = ap.parse_args(args)
    if (store := cli_store(getattr(a, "root", None))) is None:
        return 2
    root = store.root.resolve()
    op = exports.operator(root)
    with seams.acting_as(op):
        out = set_hold(root, store, a.space.strip(), not a.clear, a.reason, op.view.user_id)
    if "error" in out:
        typer.echo(f"Not changed: {out['message']}", err=True)
        return 1
    typer.echo(f"{a.space}: legal hold {'lifted' if a.clear else 'set'}.")
    return 0


# ---- offboarding -----------------------------------------------------------------------------

def _drop_proposals(root: Path, who, result: str) -> tuple[int, int]:
    """Delete (text and file) the open proposals of every live space for which `who(record)` is
    true, closing each with `result`. A space on legal hold keeps them: (dropped, kept under
    hold). Runs as the maintenance caller."""
    n = kept = 0
    for sp in Store(root).spaces_list():
        path = root / "spaces" / sp["id"]
        if not _marked(path):
            continue
        vault = Vault(path)
        if sp["held_at"]:
            for p in queue._files(vault):
                rec = queue._load(vault, p)
                kept += rec is None or bool(who(rec))
            continue
        for p in queue._files(vault):
            rec = queue._load(vault, p)
            if rec is None or who(rec):
                qid = p.stem
                vault.remove(p)
                queue._event(vault, "queue_done", {"ref": qid, "result": result, "by": "system"},
                             "system")
                n += 1
        if n:
            queue.refresh(vault)  # the proposals left lose their refs to the deleted ones
    return n, kept


def remove_user(root, store, user_id: str, by: str, export: bool = True) -> dict:
    """Offboard a user who is already disabled (or deleted): their personal space is zipped first
    (`export`: the path is returned), then removed with its SQLite stores compacted; their open
    proposals are deleted, their tokens revoked and grants removed, and the user is marked deleted
    (the row and id stay, so the id is never reused; their email, name and sign-in bindings are
    erased). The caller has checked `by` is an admin.
    Their pages and events in shared spaces stay: they belong to the space.
    Legal hold: the account is removed and their lines are erased everywhere else, but their open
    proposals in a space on legal hold are kept, and `forget.user` says how many (a count, never
    text). That is the GDPR Art. 17(3)(e) exemption: erasure does not apply where the data is
    needed for the establishment, exercise or defence of legal claims. An admin lifting the hold
    does not erase them later by itself; the person's account is gone, so a steward closes them."""
    root = Path(root).resolve()
    try:
        path = spaces.personal_root(root, user_id)
    except ValueError:
        return {"error": "unknown_id", "message": "No such user."}
    row = store.users_get(user_id)
    if row is None:
        return {"error": "unknown_id", "message": "No such user."}
    if row["status"] not in GONE:
        return {"error": "invalid_argument", "message": "Disable the user first."}
    zipped = None
    with seams.acting_as(access.SYSTEM), taint.pinned(spaces._pinned(root)):
        if export and _marked(path):
            zipped = exports.archive(root, path, f"personal-{user_id}")
        dropped, held = _drop_proposals(root, lambda r: r["by"] == user_id, "withdrawn")
    grants = [g for g in store.grants_list() if g["principal"] == user_id]
    for g in grants:
        store.grants_remove(g["space_id"], user_id)
    memberships = store.groups_drop_user(user_id)
    mappings = store.conn_ids_drop_user(user_id)  # their connector identities (R45 D13)
    store.tokens_revoke(by, user_id=user_id)
    spaces.delete_personal(root, user_id)
    if row["status"] != "deleted":
        store.users_set(user_id, status="deleted")
    store.users_erase(user_id)  # their email, name and sign-ins: personal data
    audit.record(root, "forget.user", actor=by, via=_via(),
                 meta={"export": bool(zipped), "proposals": dropped, "grants": len(grants),
                       "groups": memberships, "mappings": mappings, "kept_under_hold": held})
    return {"ok": True, "user": user_id, "export": str(zipped) if zipped else None,
            "proposals": dropped, "grants": len(grants), "mappings": mappings,
            "kept_under_hold": held}


# ---- the jobs --------------------------------------------------------------------------------

def _old_pages(vault: Vault, days: float) -> list[str]:
    """Ids of the pages not changed for `days` days (the file's time), oldest first."""
    cut = time.time() - days * 86400
    found = []
    for kind in vault.KIND_DIRS:
        if kind in core_forget.NOT_PAGES:
            continue
        for p in vault.note_paths(kind):
            try:
                if (t := p.stat().st_mtime) < cut:
                    found.append((t, p.stem))
            except OSError:
                continue
    return [i for _, i in sorted(found)]


def retention_pass(root, store) -> list[dict]:
    """For each live space with `retention_days`: forget the pages unchanged for that long (the
    core's full forget, at most RETENTION_PAGES per pass) and delete the open proposals older
    than that. Returns [{"space", "pages", "proposals"}] for the spaces that lost something; one
    `retention.pass` record each, with counts and hashed ids."""
    root, out = Path(root).resolve(), []
    with seams.acting_as(access.SYSTEM), taint.pinned(spaces._pinned(root)):
        for sp in store.spaces_list():
            days, path = sp["retention_days"], root / "spaces" / sp["id"]
            if not days or not _marked(path):
                continue
            if sp["held_at"]:  # legal hold: nothing is deleted
                audit.record(root, "retention.pass", actor="system", via="job", space=sp["id"],
                             meta={"pages": 0, "proposals": 0, "days": days, "held": True})
                continue
            vault, gone = Vault(path), []
            old = _old_pages(vault, days)[:RETENTION_PAGES]
            try:  # one forget for the pass: one scrub of the index, one sweep of the stores
                if old:
                    queue.drop_decisions(vault, old)
                    core_forget.batch(vault, old)
                gone = old
            except VaultError as e:  # a page gone meanwhile stops a batch: one by one, then
                log.warning("retention: %s batch not run (%s)", sp["id"], e.code)
                for pid in old:
                    try:
                        core_forget.forget(vault, pid)
                        gone.append(pid)
                    except VaultError as e2:
                        log.warning("retention: %s not removed: %s", sp["id"], e2.code)
            store.shares_revoke_page(sp["id"], gone, "system")
            cut = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - days * 86400))
            props = 0
            for p in queue._files(vault):
                rec = queue._load(vault, p)
                if rec is None or rec["ts"] < cut:
                    vault.remove(p)
                    queue._event(vault, "queue_done", {"ref": p.stem, "result": "expired",
                                                       "by": "system"}, "system")
                    props += 1
            if props:
                queue.refresh(vault)
            if gone or props:
                out.append({"space": sp["id"], "pages": len(gone), "proposals": props})
                audit.record(root, "retention.pass", actor="system", via="job", space=sp["id"],
                             ids=gone, meta={"pages": len(gone), "proposals": props,
                                             "days": days})
    return out


def forget_due_pass(root, store) -> int:
    """Run the core's `//forget` sweep (`forget.run_due`) in every live vault: each user's personal
    space and each shared space. Returns the number of lines swept; one `forget.due` record per
    vault that had any. A vault that fails is logged by type only and the rest go on."""
    root, total = Path(root).resolve(), 0
    keys = [s["id"] for s in store.spaces_list() if not s["held_at"]] + [  # held: no sweep
        u["id"] for u in store.users_list() if u["status"] != "deleted"]
    with seams.acting_as(access.SYSTEM), taint.pinned(spaces._pinned(root)):
        for key in keys:
            path = root / ("users" if key.startswith("u-") else "spaces") / key
            if not _marked(path):
                continue
            try:
                n = len(core_forget.run_due(Vault(path)))
            except Exception as e:  # noqa: BLE001  (a page's text can be in the message)
                log.error("forget sweep failed: %s", type(e).__name__)
                continue
            if n:
                total += n
                audit.record(root, "forget.due", actor="system", via="job", space=key,
                             meta={"lines": n})
    return total


def team_parts(root, cfg) -> tuple[list, list]:
    """No routes; the three jobs: the //forget sweep, retention and the exports clean-up. None
    runs at start, so a server that has just come up does no deleting before it is asked."""
    from keepfold_business.server import Job
    return [], [
        Job("cascade.forget_due", lambda: forget_due_pass(root, Store(root)),
            every=FORGET_EVERY, on_start=False),
        Job("cascade.retention", lambda: retention_pass(root, Store(root)),
            every=RETENTION_EVERY, on_start=False),
        Job("cascade.exports", lambda: exports.expire(root), every=EXPORTS_EVERY,
            on_start=False)]
