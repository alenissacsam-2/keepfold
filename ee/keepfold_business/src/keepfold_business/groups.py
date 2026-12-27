"""Groups: a grant may name a group (`g-` + a ULID) as well as a user or `*`. A group is
local (an admin keeps its members) or mapped to a group value of a sign-in provider, whose members
`sync` sets at each sign-in. `store.view_rows` expands a user's groups in the same snapshot as
their grants, so a membership or group change applies at the next call (it bumps policy_gen).

`principals` is the set a connector puts inside its SQL: everything a stored reader row may name
for this user. `sync` never creates a group and never touches a local group or another provider's
group; a claim it cannot trust leaves memberships as they are and says why in the audit.

`keepfold business groups list|add|rm|members|map` is the operator's command line."""

from __future__ import annotations

import argparse
import logging

from keepfold_business import audit
from keepfold_business.store import GROUP_RE, Store
from keepfold_business.tokens import ROOT, cli_store, cli_user

log = logging.getLogger(__name__)
MAX_VALUES = 500  # a claim with more group values than this is not used
MAX_VALUE_LEN = 256


def principals(store: Store, user_id: str) -> frozenset[str]:
    """The user id, `*`, the ids of their live groups, and `oidc:<issuer>|<subject>` for each
    bound identity: one read snapshot. A deleted group is not in it."""
    groups, idents = store.principal_rows(user_id)
    ids = (f"oidc:{i['issuer']}|{i['subject']}" for i in idents)
    return frozenset({user_id, "*", *groups, *ids})


# ---- sync at sign-in -----------------------------------------------------------------------------


def _values(claims: dict, claim: str) -> tuple[list[str] | None, str]:
    """(the group values, "") or (None, why the claim is not used). IdP input is untrusted."""
    names = claims.get("_claim_names")  # Entra: the list was too long for the token
    if claims.get("hasgroups") or (isinstance(names, dict) and claim in names):
        return None, "overage"
    if claim not in claims:
        return None, "missing"
    v = claims[claim]
    if not isinstance(v, list):
        return None, "not_list"
    if len(v) > MAX_VALUES:
        return None, "too_many"
    if not all(isinstance(x, str) and 0 < len(x) <= MAX_VALUE_LEN for x in v):
        return None, "bad_value"
    return v, ""


def sync(
    root, store: Store, issuer: str, claim: str, *, user_id: str, claims: dict, via: str = "web"
) -> None:
    """Set the user's memberships in the groups mapped to `issuer` from the id_token's `claim`;
    one `group.sync` record (counts, or `skipped` and a reason). Never raises: a failed sync
    leaves memberships as they were and must not stop a sign-in."""
    try:
        values, why = _values(claims, claim)
        if values is None:
            audit.record(
                root, "group.sync", actor=user_id, via=via, meta={"skipped": True, "reason": why}
            )
            return
        added, removed = store.groups_sync(user_id, issuer, values)
        audit.record(
            root, "group.sync", actor=user_id, via=via, meta={"added": added, "removed": removed}
        )
    except Exception:  # noqa: BLE001  (fail closed: memberships stay, the sign-in goes on)
        log.warning("group sync failed", exc_info=True)


# ---- command line --------------------------------------------------------------------------------


def _find(store: Store, ref: str) -> dict | None:
    g = store.groups_get(ref) if GROUP_RE.fullmatch(ref) else store.groups_by_name(ref)
    if g is None:
        print(f"No group {ref!r}.")
    return g


def cli_groups(args: list[str]) -> int:
    """Run `keepfold business groups ...`; the exit code."""
    a = _groups_parser().parse_args(args)
    if (store := cli_store(getattr(a, "root", None))) is None:
        return 2
    try:
        return _run(store, a)
    except ValueError as e:
        print(f"Not done: {e}.")
        return 1


def _groups_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        parents=[ROOT], prog="keepfold business groups", description="Groups: a grant may name one."
    )
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="List groups with their member counts.", parents=[ROOT])
    p = sub.add_parser("add", help="Make a local group.", parents=[ROOT])
    p.add_argument("name")
    p = sub.add_parser(
        "rm", help="Delete a group, with its grants and memberships.", parents=[ROOT]
    )
    p.add_argument("group", help="The group's id (g-...) or name.")
    p = sub.add_parser(
        "members", help="List a group's members, or add or remove one.", parents=[ROOT]
    )
    p.add_argument("group", help="The group's id (g-...) or name.")
    p.add_argument("--add", metavar="USER", help="Add this user (id u-... or email).")
    p.add_argument("--remove", metavar="USER", help="Remove this user (id u-... or email).")
    p = sub.add_parser(
        "map",
        help="Map a group to a group value of a sign-in provider, so "
        "sign-in sets its members; without --issuer, make it local again.",
        parents=[ROOT],
    )
    p.add_argument("group", help="The group's id (g-...) or name.")
    p.add_argument("--issuer", help="The provider's issuer, exactly as in team.yaml.")
    p.add_argument("--external-id", help="The group value the provider sends.")
    return ap


def _run(store: Store, a: argparse.Namespace) -> int:
    """list and add need no group; the others act on the one `a.group` names."""
    if a.cmd == "list":
        return _cli_list(store)
    if a.cmd == "add":
        return _cli_add(store, a)
    if (g := _find(store, a.group)) is None:
        return 1
    return {"rm": _cli_rm, "members": _cli_members, "map": _cli_map}[a.cmd](store, g, a)


def _audit_cli(store: Store, action: str, **meta) -> None:
    audit.record(store.root, action, actor="cli", via="cli", meta=meta)


def _done(a: argparse.Namespace) -> int:
    print(f"Done: {a.cmd}.")
    return 0


def _cli_list(store: Store) -> int:
    for g in store.groups_list():
        src = " ".join(filter(None, (g["source"], g["external_id"])))
        print(f"{g['id']}  {g['members']:>4} members  {src}  {g['name']}")
    return 0


def _cli_add(store: Store, a: argparse.Namespace) -> int:
    gid = store.groups_add(a.name, "cli")
    _audit_cli(store, "group.create", group=gid)
    print(f"Added {gid} ({a.name.strip()}).")
    return 0


def _cli_rm(store: Store, g: dict, a: argparse.Namespace) -> int:
    gone = store.groups_delete(g["id"])
    _audit_cli(
        store,
        "group.delete",
        group=g["id"],
        grants=gone[0] if gone else 0,
        members=gone[1] if gone else 0,
    )
    print(f"Deleted {g['id']}.")
    return _done(a)


def _cli_members(store: Store, g: dict, a: argparse.Namespace) -> int:
    if not (a.add or a.remove):
        return _print_members(store, g)
    for who, add in ((a.add, True), (a.remove, False)):
        if not who:
            continue
        if (u := cli_user(store, who)) is None:
            return 1
        if store.groups_member(g["id"], u["id"], "cli", add):
            action = "group.member.add" if add else "group.member.remove"
            _audit_cli(store, action, group=g["id"], user=u["id"])
    return _done(a)


def _print_members(store: Store, g: dict) -> int:
    for uid in next(r["member_ids"] for r in store.groups_list() if r["id"] == g["id"]):
        u = store.users_get(uid)
        print(f"{uid}  {u['email'] if u else ''}")
    return 0


def _cli_map(store: Store, g: dict, a: argparse.Namespace) -> int:
    if bool(a.issuer) != bool(a.external_id):
        print("Give --issuer and --external-id together, or neither.")
        return 1
    store.groups_map(g["id"], a.issuer or None, a.external_id or None)
    _audit_cli(store, "group.map", group=g["id"], mapped=bool(a.issuer))
    return _done(a)
