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
Backups (R37 T7): `remove_user` shreds the person's subject key, `shred_backups` (`keepfold business
backup-shred --before DATE`) the keys of older sealed backups, after the legal-hold check; each
writes a `backup.shred` record (key ids and counts only). Every keyring change is under
`rootbackup.keylock(root, "backup")`. A forget's `left` names the backups that are unreadable and
those that still hold the page.
Callers must not write a second record. The merged receipt keeps the core's `left` lines, adds
the team's own (the exports folder) and, for another user's personal space, drops the lines that
quote text."""

from __future__ import annotations

import argparse
import logging
import sqlite3
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from keepfold import atomic, seams, taint
from keepfold import backupkeys as bk
from keepfold import forget as core_forget
from keepfold.seal import SealedReader, read_stanzas
from keepfold.vault import Vault, VaultError
from keepfold_business import access, audit, conn, exports, queue, rootbackup, spaces
from keepfold_business import config as cfgmod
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


def _marked(path: Path) -> bool:
    return path.is_dir() and (path / seams.MARKER).is_file()


def _audit_space(key: str) -> tuple[str | None, dict]:
    """(the record's `space`, extra `meta`) for the vault `key`: a key the audit chain does not
    take as a space id (a personal space, or an id with dots) goes in `meta` instead."""
    if audit._SPACE.match(key):
        return key, {}
    return None, {"space": key}


def _allowed(root: Path, view, st: Store, key: str) -> Path | None:
    """The vault `key` names if `view`'s user may forget from it, else None."""
    try:
        if key.startswith("u-"):
            path = spaces.personal_root(root, key)
            row = None if key == view.user_id else st.users_get(key)
            ok = key == view.user_id or (view.role == "admin" and row and row["status"] in GONE)
        else:
            path = spaces.space_root(root, key)
            sp = st.spaces_get(key)
            ok = (
                sp
                and not sp["deleted_at"]
                and (view.role == "admin" or exports.steward_of(root, view, key))
            )
    except ValueError, AttributeError, TypeError:
        return None
    return path if ok and _marked(path) else None


def _targets(root: Path, view, scope) -> dict[str, Path]:
    """{key: vault} in `scope` that the View's user may forget from (see the module doc)."""
    st = Store(root)
    if scope == "all":
        keys = [s["id"] for s in st.spaces_list()] + [
            p.name for p in sorted((root / "users").glob("u-*")) if p.is_dir()
        ]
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
    if got := spaces.parse_ref(page_ref.strip()):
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
    audit.record(
        root,
        "connector.forget",
        actor=view.user_id,
        via=exports.caller_via(),
        space=f"conn-{cid}",
        ids=[iid],
        meta={"connector": cid, **({"reason": reason} if reason else {})},
    )
    return {
        "what": f"connector item {iid}",
        "vaults": [f"conn-{cid}"],
        "removed": {"connector items": 1},
        "notes": [],
        "skipped": [],
        "left": [
            f"The text still exists upstream in {c['kind']}: Keepfold removed only its "
            "copy, and a later sync will not bring it back."
        ],
    }


def find_everywhere(root, view, page_ref: str) -> list[dict]:
    """Where page `page_ref` (a bare id) exists among the vaults `view`'s user may forget from:
    [{"vault": key, "kind": "space"|"personal"|"connector", "what": "note page notes/x.md"}],
    no text."""
    root = Path(root).resolve()
    if got := _conn_ref(view, page_ref):
        cid, iid = got
        return (
            [{"vault": f"conn-{cid}", "kind": "connector", "what": f"connector item {iid}"}]
            if Store(root).connectors_get(cid) and _conn_key(root, cid, iid)
            else []
        )
    only, pid = _ref(page_ref)
    found = []
    with seams.acting_as(access.SYSTEM), taint.pinned(spaces._pinned(root)):
        for key, path in _targets(root, view, [only] if only else "all").items():
            try:
                what = core_forget.check(Vault(path), pid)
            except VaultError:
                continue
            found.append(
                {
                    "vault": key,
                    "kind": "personal" if key.startswith("u-") else "space",
                    "what": what,
                }
            )
    return found


@dataclass
class _Receipt:
    """What a forget did in each vault, merged into the one reply."""

    removed: Counter = field(default_factory=Counter)
    notes: list = field(default_factory=list)
    left: list = field(default_factory=list)
    hit: list = field(default_factory=list)
    skipped: list = field(default_factory=list)


def _refuse_on_hold(
    root: Path, view, targets: dict[str, Path], pid: str, *, held: set[str], via: str
) -> dict | None:
    """The refusal (audited) when page `pid` is in a target space on legal hold, before anything is
    deleted anywhere; None when no held space holds it."""
    for key in held & targets.keys():
        try:
            core_forget.check(Vault(targets[key]), pid)
        except VaultError:
            continue  # the page is not in that space: nothing to protect there
        sid, extra = _audit_space(key)
        audit.record(
            root,
            "forget.page",
            actor=view.user_id,
            via=via,
            space=sid,
            ids=[pid.rsplit("/", 1)[-1]] if sid else (),
            result="refused",
            meta={"held": True, **extra},
        )
        return {"error": "on_hold", "message": HOLD_REFUSAL, "skipped": []}
    return None


def _forget_in_vault(
    root: Path, view, key: str, path: Path, pid: str, *, reason, via: str, receipt: _Receipt
) -> None:
    """Forget page `pid` from the vault `key` into `receipt`; a vault without it is skipped."""
    try:
        queue.drop_decisions(Vault(path), [pid])  # first: the core's sweep hides the id
        r = core_forget.forget(Vault(path), pid)
    except VaultError as e:
        if e.code not in ("unknown_id", "invalid_argument"):
            raise
        receipt.skipped.append(key)
        return
    other = key.startswith("u-") and key != view.user_id
    receipt.removed.update(r["removed"])
    receipt.notes += [] if other else r["notes"]
    receipt.left += [x for x in r["left"] if not (other and x.startswith(QUOTES))]
    receipt.hit.append(key)
    page = pid.rsplit("/", 1)[-1]
    if not key.startswith("u-"):  # share links to it die for good (share.py)
        Store(root).shares_revoke_page(key, [page], view.user_id)
    audit.record(
        root,
        "forget.page",
        actor=view.user_id,
        via=via,
        space=key,
        ids=[page],
        meta={"removed": sum(r["removed"].values()), **({"reason": reason} if reason else {})},
    )


def _left_by_team(root: Path, vaults: list[str]) -> list[str]:
    """The `left` lines only the team can add: exports made earlier, and the backups."""
    left = []
    if zs := exports.listing(root):
        left.append(
            f"Exports: {len(zs)} zip{'s' * (len(zs) != 1)} in {root / 'server' / 'exports'}"
            f" made earlier may hold it (they are deleted after {exports.KEEP_DAYS} days; "
            "delete them now to remove it)."
        )
    return left + _backups_left(root, vaults)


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
    if got := _conn_ref(view, page_ref):
        return _forget_conn(root, view, *got, reason)
    only, pid = _ref(page_ref)
    targets = _targets(root, view, [only] if only else scope)
    receipt = _Receipt()
    via = exports.caller_via()  # before SYSTEM takes over: the record names how they reached us
    held = {s["id"] for s in Store(root).spaces_list() if s["held_at"]}
    with seams.acting_as(access.SYSTEM), taint.pinned(spaces._pinned(root)):
        # legal hold: refuse before anything is deleted anywhere
        if refusal := _refuse_on_hold(root, view, targets, pid, held=held, via=via):
            return refusal
        for key, path in targets.items():
            _forget_in_vault(root, view, key, path, pid, reason=reason, via=via, receipt=receipt)
    if not receipt.hit:
        return {
            "error": "unknown_id",
            "message": "No such page in that scope.",
            "skipped": receipt.skipped,
        }
    receipt.left += _left_by_team(root, receipt.hit)
    return {
        "what": f"page {pid}",
        "vaults": receipt.hit,
        "removed": dict(receipt.removed),
        "notes": list(dict.fromkeys(receipt.notes)),
        "left": list(dict.fromkeys(receipt.left)),
        "skipped": receipt.skipped,
    }


def _forget_parser() -> argparse.ArgumentParser:
    """The arguments of `keepfold business forget`."""
    from keepfold_business.tokens import ROOT

    ap = argparse.ArgumentParser(
        parents=[ROOT],
        prog="keepfold business forget",
        description="Forget a page everywhere in the team: its page, "
        "events and caches in every space (@space/page-id: one space). "
        "It cannot be undone.",
    )
    ap.add_argument("ref", help="The page id, or @space/page-id.")
    ap.add_argument("--yes", action="store_true", help="Do not ask to type the ref to confirm.")
    return ap


def _confirmed(ref: str, found: list[dict], assume_yes: bool) -> bool:
    """Show where the page was found and, unless `assume_yes`, ask for the ref to be typed."""
    import typer

    typer.echo(f"Found {ref} in {len(found)} place(s):")
    for f in found:
        typer.echo(f"  {f['vault']} ({f['kind']}): {f['what']}")
    if assume_yes:
        return True
    typed = typer.prompt(
        "Forgetting cannot be undone. Type the page ref to confirm",
        default="",
        show_default=False,
    )
    if typed.strip() != ref:
        typer.echo("Not confirmed: nothing was forgotten.", err=True)
        return False
    return True


def _forget_interactive(root: Path, op, ref: str, assume_yes: bool) -> dict | None:
    """Find the page, ask for confirmation and forget it as the operator `op`. The receipt, or
    None after saying why nothing was forgotten."""
    import typer

    try:
        with seams.acting_as(op):
            found = find_everywhere(root, op.view, ref)
            if not found:
                typer.echo(
                    "Nothing to forget: that page is in no space you may forget from.", err=True
                )
                return None
            if not _confirmed(ref, found, assume_yes):
                return None
            return forget(root, op.view, "all", ref)
    except Denied:
        typer.echo("Not forgotten: no such space, or the page is not a page id.", err=True)
    except typer.Abort:
        typer.echo("Not confirmed: nothing was forgotten.", err=True)
    return None


def _print_forgotten(out: dict) -> None:
    """What a forget did, one line each, as the CLI shows it."""
    import typer

    typer.echo(f"Forgotten from: {', '.join(out['vaults'])}")
    typer.echo(
        "Removed: "
        + (", ".join(f"{n} {k}" for k, n in sorted(out["removed"].items())) or "nothing counted")
    )
    for line in [*out["notes"], *(x for x in out["left"] if not x.startswith(QUOTES))]:
        typer.echo(f"  - {line}")


def cli_forget(args: list[str]) -> int:
    """`keepfold business forget <page-ref> [--yes] [--root DIR]`: the twin of the admin Forget
    page. `cascade.forget` over every space and every removed person's space (`@space/page-id`
    limits it); it shows where the page was found and asks for the ref to be typed, unless --yes."""
    import typer

    from keepfold_business.tokens import cli_store

    a = _forget_parser().parse_args(args)
    if (store := cli_store(getattr(a, "root", None))) is None:
        return 2
    root, ref = store.root.resolve(), a.ref.strip()
    out = _forget_interactive(root, exports.operator(root), ref, a.yes)
    if out is None:
        return 1
    if "error" in out:
        typer.echo(f"Not forgotten: {out['message']}", err=True)
        return 1
    _print_forgotten(out)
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
        store.spaces_set(
            space_id, held_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), hold_reason=reason
        )
    else:
        store.spaces_set(space_id, held_at=None, hold_reason=None)
    sid, extra = _audit_space(space_id)
    audit.record(
        root,
        "hold.set" if on else "hold.clear",
        actor=by,
        via=exports.caller_via(),
        space=sid,
        meta={"reason": reason, **extra},
    )
    return {"ok": True, "space": space_id, "held": on}


def cli_hold(args: list[str]) -> int:
    """`keepfold business hold <space> --reason TEXT [--root DIR]` puts a shared space on legal
    hold; `keepfold business hold <space> --clear` lifts it."""
    import argparse

    import typer

    from keepfold_business.tokens import ROOT, cli_store

    ap = argparse.ArgumentParser(
        parents=[ROOT],
        prog="keepfold business hold",
        description="Put a shared space on legal hold (no retention, "
        "forget or sweep deletes in it) or lift the hold.",
    )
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


# ---- backup keys: shred, and what a forget leaves in backups (R37 T7, plan D5 and D6) ----------

ESCROW = "keyring.age"


def _escrow_parents(root: Path, dirs=()) -> dict[Path, list[tuple[Path, dict]]]:
    """{escrow folder: [(backup folder, manifest)]} for the folders that hold backups: team.yaml's
    `backup_dir` and `dirs`. A folder named is either the one that holds backup folders (and the
    escrow `keyring.age`), or one backup folder (its parent then). Manifests are read, not
    verified."""
    names = [*dirs]
    try:
        if bd := cfgmod.load(root).backup_dir:
            names.insert(0, bd)
    except cfgmod.ConfigError:
        pass
    out: dict[Path, dict[Path, dict]] = {}
    for n in names:
        d = Path(n).resolve()
        try:
            if not d.is_dir():
                continue
            if m := rootbackup.read_manifest(d):
                out.setdefault(d.parent, {})[d] = m
                continue
            out.setdefault(d, {})
            for c in sorted(d.iterdir()):
                if c.is_dir() and not c.is_symlink() and (m := rootbackup.read_manifest(c)):
                    out[d][c] = m
        except OSError:
            continue
    return {p: list(f.items()) for p, f in out.items()}


def _kid(path: Path) -> str | None:
    try:
        for st in read_stanzas(path):
            if st.type in (bk.KEYRING, bk.SUBJECT) and len(st.args) > 1:
                return st.args[1]
    except OSError, VaultError:
        pass
    return None


def _probe(path: Path, ring: bk.Keyring) -> tuple[str | None, str]:
    """(key id, "open" | "gone" | "unknown") of a sealed backup file. The id in a header is not
    authenticated, so "open" needs the header to check out under the key `ring` holds for it (a
    forged or damaged file, or one of another team's, is "unknown"); "gone" is a shredded key."""
    kid = _kid(path)
    if kid is None:
        return None, "unknown"
    try:
        with SealedReader(path, bk.keyring_identities(ring)):
            return kid, "open"
    except VaultError as e:
        return kid, "gone" if e.code == "sealed_shredded" else "unknown"
    except OSError:
        return kid, "unknown"


def _open_ring(root: Path, s, parents) -> tuple[bk.Keyring, list[Path]]:
    """The live keyring with the first escrow copy that exists, and every escrow copy that exists
    (each checked to be this team's: `backup_escrow_differs` otherwise, before anything changes).
    Caller holds `rootbackup.keylock(root, "backup")`."""
    live = rootbackup.keys_dir(root) / rootbackup.KEYRING_FILE
    esc = [p / ESCROW for p in parents if (p / ESCROW).is_file()]
    for e in [None, *esc]:  # None first: no recovery key on this computer is `backup_key_missing`
        rootbackup.open_ring(root, s, live, e)
    return rootbackup.open_ring(root, s, live, esc[0] if esc else None), esc


def _shred_keys(root: Path, ring: bk.Keyring, esc: list[Path], kids, held: set[str]) -> list[str]:
    """Shred `kids` in the live keyring and every escrow copy; the core writes the live copy and
    the first escrow, the rest get the same file. A held space in a key's `covers` refuses the
    whole call (core: VaultError "held") before anything changes."""
    done = ring.shred(kids, lambda covers: bool(held & set(covers)), HOLD_REFUSAL)
    if done and len(esc) > 1:
        blob = (rootbackup.keys_dir(root) / rootbackup.KEYRING_FILE).read_bytes()
        for e in esc[1:]:
            atomic.replace(e, blob)
    return done


def _held(root: Path) -> set[str]:
    return {sp["id"] for sp in Store(root).spaces_list() if sp["held_at"]}


def _names(xs: list[str]) -> str:
    xs = sorted(set(xs))
    return ", ".join(x[:40] for x in xs[:5]) + (f" and {len(xs) - 5} more" if len(xs) > 5 else "")


def _kids_note(kids: list[str]) -> dict:
    """Key ids for an audit record: a meta value is one short string, so the first three, and the
    count of the rest."""
    return {"kids": ",".join(kids[:3]), "more": max(len(kids) - 3, 0)}


@dataclass
class _Scan:
    """What a look through the older sealed backups found: the keys that still open, the backups
    they belong to, the plain backups, the files that do not open and the personal-space files."""

    kids: dict[str, None] = field(default_factory=dict)
    names: set[str] = field(default_factory=set)
    plain: list[str] = field(default_factory=list)
    skipped: int = 0
    subject_files: int = 0


def _scan_backup(folder: Path, manifest: dict, ring: bk.Keyring, scan: _Scan) -> None:
    """One backup folder into `scan`. A person's key is shared by all their backups, so a
    personal-space file is only counted."""
    if manifest["format"] != rootbackup.SEALED_FORMAT:
        scan.plain.append(folder.name)
        return
    for rel in manifest["files"]:
        if not rootbackup.SEALED_NAME.fullmatch(rel):
            continue
        kid, state = _probe(folder.joinpath(*rel.split("/")), ring)
        scan.skipped += state == "unknown"
        if state != "open":
            continue
        if rel.startswith("users/"):
            scan.subject_files += 1
        else:
            scan.kids[kid] = None
            scan.names.add(folder.name)


def _scan_older(parents: dict, cut: str, ring: bk.Keyring) -> _Scan:
    """Look through every backup made before the day `cut` (the manifest's date)."""
    scan = _Scan()
    for folders in parents.values():
        for folder, manifest in folders:
            if str(manifest.get("made", ""))[:10] < cut:
                _scan_backup(folder, manifest, ring, scan)
    return scan


def _refuse_shred(root: Path, by: str, kids: dict, hit: set[str]) -> dict:
    """The refusal (audited) of a shred that would reach spaces on legal hold: nothing changes."""
    audit.record(
        root,
        "backup.shred",
        actor=by,
        via=exports.caller_via(),
        result="refused",
        meta={"keys": 0, "held": len(hit), "blocked": len(kids), **_kids_note(list(kids))},
    )
    return {
        "error": "on_hold",
        "message": HOLD_REFUSAL,
        "held": len(hit),
        "held_spaces": sorted(hit),
    }


def shred_backups(root, before: date, dirs=(), by: str = "cli") -> dict:
    """Shred the keys of every sealed team backup made before `before` (the manifest's date), so
    those backups can no longer be opened, by anyone, wherever the files are (plan D5). The
    backups are the ones in team.yaml's `backup_dir` and in `dirs` (see `_escrow_parents`); both
    keyring copies change, live and escrow. Legal hold: if any such backup holds a space that is on
    hold, nothing is shredded and nothing changes: {"error": "on_hold", "message": HOLD_REFUSAL,
    "held": count, "held_spaces": ids}. A personal space's key is shared by all of that person's
    backups, so it is left alone (`remove_user` shreds it): `subject_files` counts those files.
    Returns {"shredded": key ids, "backups": names, "subject_files", "skipped" (files that did not
    open under the keyring), "plain" (plain backups: delete them), "escrows" (copies reached)}.
    One `backup.shred` record, ids and counts only, a refused one too. BackupError for a missing
    recovery key (`backup_no_recovery`), no known backup folder (`backup_dir_unknown`), a keyring
    that cannot be opened, or another backup running (`backup_busy`). Limits: a copy of
    `keyring.age` made earlier, and an escrow copy in a folder not named here, still hold the
    keys; a portable or plain backup carries its own key or none."""
    root = Path(root).resolve()
    s = rootbackup.sealing(root, True)
    if not (parents := _escrow_parents(root, dirs)):
        raise rootbackup.BackupError(
            "No backup folder is known. Name one with --dir, or set backup_dir in team.yaml.",
            "backup_dir_unknown",
        )
    try:
        with rootbackup.keylock(root, "backup"):
            held = _held(root)
            ring, esc = _open_ring(root, s, parents)
            scan = _scan_older(parents, before.isoformat(), ring)
            hit = {c for k in scan.kids for c in ring.covers(k)} & held
            if hit:
                return _refuse_shred(root, by, scan.kids, hit)
            shredded = _shred_keys(root, ring, esc, list(scan.kids), held)
    except VaultError as e:
        raise rootbackup.BackupError(str(e), e.code) from None
    out = {
        "shredded": shredded,
        "backups": sorted(scan.names),
        "subject_files": scan.subject_files,
        "skipped": scan.skipped,
        "plain": scan.plain,
        "escrows": len(esc),
    }
    audit.record(
        root,
        "backup.shred",
        actor=by,
        via=exports.caller_via(),
        meta={
            "keys": len(shredded),
            "held": 0,
            **_kids_note(shredded),
            "plain": len(scan.plain),
            "skipped": scan.skipped,
        },
    )
    return out


def _shred_subject(root: Path, user_id: str, by: str) -> tuple[str, str | None]:
    """Shred the subject key SK_uid of `user_id` (everything of theirs in older sealed backups
    becomes unreadable). (state, reason word): "shredded", "none" (no recovery key, or no backup
    ever held a key for them), or "failed" with the code: the caller goes on, since the live data
    must go whatever the backups do, and says so; running `remove_user` again retries."""
    kid = rootbackup.subject_kid(user_id)
    try:
        s = rootbackup.sealing(root, True)
    except rootbackup.BackupError as e:
        return ("none", None) if e.code == "backup_no_recovery" else ("failed", e.code)
    try:
        with rootbackup.keylock(root, "backup"):
            ring, esc = _open_ring(root, s, _escrow_parents(root))
            done = _shred_keys(root, ring, esc, [kid], set())
    except (rootbackup.BackupError, VaultError) as e:
        code = e.code
    except OSError:
        code = "backup_io"
    else:
        if done:
            audit.record(
                root,
                "backup.shred",
                actor=by,
                via=exports.caller_via(),
                meta={"keys": 1, "held": 0, "subject": True, **_kids_note(done)},
            )
        return ("shredded" if done else "none"), None
    log.warning("backup key of a removed person was not shredded (%s)", code)
    return "failed", code


def _backup_states(
    folder: Path, manifest: dict, rels: list[str], ring_for, parent: Path
) -> list[str]:
    """One backup folder's answer for each of the vaults `rels` it holds: "gone" (its key was
    shredded) or "holds" (it still holds the vault as it was). A plain backup holds a vault when
    it lists a file under it. `ring_for(parent)` opens the keyring on first use."""
    if manifest["format"] != rootbackup.SEALED_FORMAT:
        listed = any(r.startswith(rel + "/") for r in manifest["files"] for rel in rels)
        return ["holds"] if listed else []
    states = []
    for rel in rels:
        if f"{rel}.zip.age" in manifest["files"]:
            _, state = _probe(folder.joinpath(*f"{rel}.zip.age".split("/")), ring_for(parent))
            states.append("gone" if state == "gone" else "holds")
    return states


def _holders(root: Path, parents: dict, keys: list[str]) -> tuple[list[str], list[str]]:
    """(names of the backups made unreadable by a shredded key, names of those that still hold the
    vaults `keys`) among the backups in `parents`."""
    rels = [(f"users/{k}" if k.startswith("u-") else f"spaces/{k}") for k in keys]
    gone: list[str] = []
    holds: list[str] = []
    rings: list[bk.Keyring] = []

    def ring_for(parent: Path) -> bk.Keyring:
        """The keyring, opened on first use from the escrow folder of the backup that asked."""
        if not rings:
            rings.append(_open_ring(root, rootbackup.sealing(root, True), [parent])[0])
        return rings[0]

    for parent, folders in parents.items():
        for folder, manifest in folders:
            for state in _backup_states(folder, manifest, rels, ring_for, parent):
                (gone if state == "gone" else holds).append(folder.name)
    return gone, holds


def _left_lines(gone: list[str], holds: list[str]) -> list[str]:
    """The `left` lines about backups, from the names `_holders` found."""
    gone = sorted(set(gone) - set(holds))
    out = []
    if gone:
        out.append(
            f"Backups made unreadable by a shredded key, though the files are still on "
            f"disk: {_names(gone)}."
        )
    if holds:
        out.append(
            f"Backups that still hold the page as it was: {_names(holds)}. Delete them, or "
            "run `keepfold business backup-shred --before DATE` (it refuses while a space "
            "is on legal hold)."
        )
    if not (gone or holds):
        out.append("No backup in the backup folder holds it.")
    out.append(
        "Backups kept in other folders are not checked, and a copy of `keyring.age` made "
        "before a shred still opens what that key covered."
    )
    return out


def _backups_left(root: Path, keys: list[str]) -> list[str]:
    """The `left` lines of a forget about backups: which of the team's backups (the folders
    team.yaml `backup_dir` names) are unreadable now (their key was shredded) and which still
    hold the vaults `keys` as they were. Without a known backup folder, or when the keyring
    cannot be read, the one general line."""
    general = [
        "Backups of the team root (`keepfold business backup`) hold the page as it was "
        "until you delete them, or shred their keys with `keepfold business "
        "backup-shred`."
    ]
    try:
        parents = _escrow_parents(root)
        if not parents:
            return general
        gone, holds = _holders(root, parents, keys)
    except rootbackup.BackupError, VaultError, OSError:
        return general
    return _left_lines(gone, holds)


def _shred_parser() -> argparse.ArgumentParser:
    """The arguments of `keepfold business backup-shred`."""
    from keepfold_business.tokens import ROOT

    ap = argparse.ArgumentParser(
        parents=[ROOT],
        prog="keepfold business backup-shred",
        description="Make old team backups unreadable: shred the keys of "
        "the sealed backups made before a date. The files stay; nobody "
        "can open them. Refused while a space on legal hold is in one. "
        "Not erasure: a copy of keyring.age made before still opens them.",
    )
    ap.add_argument(
        "--before", required=True, help="Shred backups made before this date (YYYY-MM-DD)."
    )
    ap.add_argument(
        "--dir",
        action="append",
        default=[],
        metavar="FOLDER",
        help="A folder that holds backups and their keyring.age, besides the one "
        "backup_dir names in team.yaml (repeat for more).",
    )
    return ap


def _say_shredded(out: dict, day: date) -> None:
    """What a shred did, as the CLI shows it."""
    import typer

    n = len(out["shredded"])
    typer.echo(
        f"Shredded {n} backup key{'s' * (n != 1)}: {len(out['backups'])} backup(s) made "
        f"before {day} can no longer be opened"
        + (f" ({_names(out['backups'])})." if out["backups"] else ".")
    )
    if out["subject_files"]:
        typer.echo(
            f"{out['subject_files']} personal-space file(s) in them still open: a person's "
            "key is shredded when that person is removed."
        )
    if out["skipped"]:
        typer.echo(
            f"Warning: {out['skipped']} file(s) do not open under this team's keyring "
            "(damaged, forged, or another server's), so nothing was shredded for them.",
            err=True,
        )
    if out["plain"]:
        typer.echo(
            f"{len(out['plain'])} plain backup(s) are not encrypted; delete them: "
            f"{_names(out['plain'])}"
        )


def cli_backup_shred(args: list[str]) -> int:
    """`keepfold business backup-shred --before DATE [--dir FOLDER ...] [--root DIR]`: shred the
    keys of the team's sealed backups made before DATE, after checking legal hold."""
    import typer

    from keepfold_business.tokens import cli_store

    a = _shred_parser().parse_args(args)
    try:
        day = date.fromisoformat(a.before)
    except ValueError:
        typer.echo("--before takes a date, YYYY-MM-DD.", err=True)
        return 2
    if (store := cli_store(getattr(a, "root", None))) is None:
        return 2
    root = store.root.resolve()
    op = exports.operator(root)
    try:
        with seams.acting_as(op):
            out = shred_backups(root, day, a.dir, by=op.view.user_id)
    except rootbackup.BackupError as e:
        typer.echo(
            f"Not shredded ({e.code}): {e}" if e.code != "backup_refused" else f"Not shredded: {e}",
            err=True,
        )
        return 1
    if "error" in out:
        typer.echo(
            f"Not shredded: {out['message']} {out['held']} space(s) on hold are in "
            f"backups made before {day}: {', '.join(out['held_spaces'])}. Nothing was "
            "changed.",
            err=True,
        )
        return 1
    _say_shredded(out, day)
    return 0


# ---- offboarding -----------------------------------------------------------------------------


def _remove_proposal(vault: Vault, path: Path, result: str) -> None:
    """Delete an open proposal (text and file) and close it with `result`, as the system."""
    vault.remove(path)
    queue._event(
        vault, "queue_done", {"ref": path.stem, "result": result, "by": "system"}, "system"
    )


def _count_matching(vault: Vault, who) -> int:
    """How many open proposals of the vault `who(record)` is true for (an unreadable one counts)."""
    kept = 0
    for p in queue._files(vault):
        rec = queue._load(vault, p)
        kept += rec is None or bool(who(rec))
    return kept


def _drop_matching(vault: Vault, who, result: str) -> int:
    """Delete the open proposals of the vault `who(record)` is true for (an unreadable one goes
    too), closing each with `result`; how many."""
    n = 0
    for p in queue._files(vault):
        rec = queue._load(vault, p)
        if rec is None or who(rec):
            _remove_proposal(vault, p, result)
            n += 1
    return n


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
            kept += _count_matching(vault, who)
            continue
        n += _drop_matching(vault, who, result)
        if n:  # `n` runs over every space so far, so a later space is refreshed even when empty
            queue.refresh(vault)  # the proposals left lose their refs to the deleted ones
    return n, kept


_KEY_LEFT = {
    "shredded": "Their personal space in older team backups is now unreadable. Their name "
    "and email in older copies of team.db, and their pages and events in "
    "shared spaces, stay in those backups until the backups are shredded or "
    "deleted.",
    "kept": "Their backup key was kept on purpose (legal claims): older backups still "
    "open with their personal space in them.",
    "failed": "Their backup key could not be shredded now (the removal is done). Fix the "
    "cause and run the removal again.",
    "none": "No backup key of theirs was found, so older backups are unchanged. Plain "
    "backups hold their personal space until you delete them.",
}  # the `left` line of a removal, by what became of the person's backup key


def _export_and_drop(root: Path, path: Path, user_id: str, export: bool):
    """(the export zip or None, proposals deleted, proposals kept under legal hold): the
    person's personal space zipped first, then their open proposals deleted."""
    zipped = None
    with seams.acting_as(access.SYSTEM), taint.pinned(spaces._pinned(root)):
        if export and _marked(path):
            zipped = exports.archive(root, path, f"personal-{user_id}")
        dropped, held = _drop_proposals(root, lambda r: r["by"] == user_id, "withdrawn")
    return zipped, dropped, held


def _erase_account(root: Path, store, user_id: str, by: str, status: str) -> tuple[int, int, int]:
    """Take the person out of the team: grants and group memberships removed, connector identities
    dropped, tokens revoked, personal space deleted, the row marked deleted and its personal data
    erased. (grants removed, group memberships, connector identities)."""
    grants = [g for g in store.grants_list() if g["principal"] == user_id]
    for g in grants:
        store.grants_remove(g["space_id"], user_id)
    memberships = store.groups_drop_user(user_id)
    mappings = store.conn_ids_drop_user(user_id)  # their connector identities (R45 D13)
    store.tokens_revoke(by, user_id=user_id)
    spaces.delete_personal(root, user_id)
    if status != "deleted":
        store.users_set(user_id, status="deleted")
    store.users_erase(user_id)  # their email, name and sign-ins: personal data
    return len(grants), memberships, mappings


def _settle_backup_key(
    root: Path, user_id: str, by: str, *, keep: bool, reason: str
) -> tuple[str, str | None]:
    """Shred the person's backup key, or keep it on purpose (audited as "kept"). (state, code)
    as `_shred_subject` answers."""
    if not keep:
        return _shred_subject(root, user_id, by)
    audit.record(
        root,
        "backup.shred",
        actor=by,
        via=exports.caller_via(),
        result="kept",
        meta={
            "keys": 0,
            "held": 0,
            "subject": True,
            "reason_len": len(reason),
            **_kids_note([rootbackup.subject_kid(user_id)]),
        },
    )
    return "kept", None


def remove_user(
    root,
    store,
    user_id: str,
    by: str,
    *,
    export: bool = True,
    keep_backup_key: bool = False,
    reason: str | None = None,
) -> dict:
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
    does not erase them later by itself; the person's account is gone, so a steward closes them.
    Backups (R37, plan D6): their subject key SK_uid is shredded last, after the export and the
    deletions, in the live keyring and every escrow copy `shred_backups` reaches, so their personal
    space in every older sealed backup becomes unreadable with no backup rewritten ("backup_key":
    "shredded"; "none" when the team has no recovery key or no backup ever held a key for them).
    Their name and email in older copies of team.db, and their pages in shared spaces, stay in
    those backups. A key that cannot be shredded now ("failed", with "backup_key_code") does not
    stop the removal: the live data goes whatever the backups do; run it again to retry.
    `keep_backup_key` (with a `reason`, 200 characters, needed) keeps the key for the Art. 17(3)(e)
    case: older backups stay readable on purpose, and `forget.user` and a `backup.shred` record
    (result "kept") name the key id and the reason's length, never its text."""
    root = Path(root).resolve()
    reason = (reason or "").strip()[:200]
    if keep_backup_key and not reason:
        return {"error": "invalid_argument", "message": "Keeping the backup key needs a reason."}
    try:
        path = spaces.personal_root(root, user_id)
    except ValueError:
        return {"error": "unknown_id", "message": "No such user."}
    row = store.users_get(user_id)
    if row is None:
        return {"error": "unknown_id", "message": "No such user."}
    if row["status"] not in GONE:
        return {"error": "invalid_argument", "message": "Disable the user first."}
    zipped, dropped, held = _export_and_drop(root, path, user_id, export)
    grants, memberships, mappings = _erase_account(root, store, user_id, by, row["status"])
    state, code = _settle_backup_key(root, user_id, by, keep=keep_backup_key, reason=reason)
    audit.record(
        root,
        "forget.user",
        actor=by,
        via=exports.caller_via(),
        meta={
            "export": bool(zipped),
            "proposals": dropped,
            "grants": grants,
            "groups": memberships,
            "mappings": mappings,
            "kept_under_hold": held,
            "backup_key": state,
            **({"backup_key_code": code} if code else {}),
            **({"reason_len": len(reason)} if keep_backup_key else {}),
        },
    )
    return {
        "ok": True,
        "user": user_id,
        "export": str(zipped) if zipped else None,
        "proposals": dropped,
        "grants": grants,
        "mappings": mappings,
        "kept_under_hold": held,
        "backup_key": state,
        "left": [_KEY_LEFT[state]],
        **({"backup_key_code": code} if code else {}),
    }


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


def _forget_one_by_one(vault: Vault, sid: str, pids: list[str]) -> list[str]:
    """The core's forget of each page in turn, for when a batch stopped; the ids that went."""
    gone = []
    for pid in pids:
        try:
            core_forget.forget(vault, pid)
            gone.append(pid)
        except VaultError as e:
            log.warning("retention: %s not removed: %s", sid, e.code)
    return gone


def _forget_old_pages(vault: Vault, sid: str, days: float) -> list[str]:
    """Forget the pages of space `sid` unchanged for `days` days, at most RETENTION_PAGES; the ids
    that went."""
    old = _old_pages(vault, days)[:RETENTION_PAGES]
    try:  # one forget for the pass: one scrub of the index, one sweep of the stores
        if old:
            queue.drop_decisions(vault, old)
            core_forget.batch(vault, old)
        return old
    except VaultError as e:  # a page gone meanwhile stops a batch: one by one, then
        log.warning("retention: %s batch not run (%s)", sid, e.code)
    return _forget_one_by_one(vault, sid, old)


def _expire_proposals(vault: Vault, days: float) -> int:
    """Delete the open proposals of the vault older than `days` days (an unreadable one goes too);
    how many."""
    cut = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - days * 86400))
    props = 0
    for p in queue._files(vault):
        rec = queue._load(vault, p)
        if rec is None or rec["ts"] < cut:
            _remove_proposal(vault, p, "expired")
            props += 1
    if props:
        queue.refresh(vault)
    return props


def _retain_space(root: Path, store, sp: dict, days: float, path: Path) -> dict | None:
    """One retention pass over one live space that is not on hold: `{"space", "pages",
    "proposals"}` when it lost something, with its `retention.pass` record; else None."""
    vault = Vault(path)
    gone = _forget_old_pages(vault, sp["id"], days)
    store.shares_revoke_page(sp["id"], gone, "system")
    props = _expire_proposals(vault, days)
    if not (gone or props):
        return None
    audit.record(
        root,
        "retention.pass",
        actor="system",
        via="job",
        space=sp["id"],
        ids=gone,
        meta={"pages": len(gone), "proposals": props, "days": days},
    )
    return {"space": sp["id"], "pages": len(gone), "proposals": props}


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
                audit.record(
                    root,
                    "retention.pass",
                    actor="system",
                    via="job",
                    space=sp["id"],
                    meta={"pages": 0, "proposals": 0, "days": days, "held": True},
                )
            elif row := _retain_space(root, store, sp, days, path):
                out.append(row)
    return out


def forget_due_pass(root, store) -> int:
    """Run the core's `//forget` sweep (`forget.run_due`) in every live vault: each user's personal
    space and each shared space. Returns the number of lines swept; one `forget.due` record per
    vault that had any. A vault that fails is logged by type only and the rest go on."""
    root, total = Path(root).resolve(), 0
    keys = [s["id"] for s in store.spaces_list() if not s["held_at"]] + [  # held: no sweep
        u["id"] for u in store.users_list() if u["status"] != "deleted"
    ]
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
                audit.record(
                    root, "forget.due", actor="system", via="job", space=key, meta={"lines": n}
                )
    return total


def team_parts(root, cfg) -> tuple[list, list]:
    """No routes; the three jobs: the //forget sweep, retention and the exports clean-up. None
    runs at start, so a server that has just come up does no deleting before it is asked."""
    from keepfold_business.server import Job

    return [], [
        Job(
            "cascade.forget_due",
            lambda: forget_due_pass(root, Store(root)),
            every=FORGET_EVERY,
            on_start=False,
        ),
        Job(
            "cascade.retention",
            lambda: retention_pass(root, Store(root)),
            every=RETENTION_EVERY,
            on_start=False,
        ),
        Job("cascade.exports", lambda: exports.expire(root), every=EXPORTS_EVERY, on_start=False),
    ]
