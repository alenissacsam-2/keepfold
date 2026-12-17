"""`keepfold business users ...`: the smallest user management the CLI needs so an operator can
issue tokens before the team web pages exist. Each change writes one audit record; the web
pages audit their own."""

from __future__ import annotations

import argparse

from keepfold_business.policy import Denied
from keepfold_business.store import ROLES, Store
from keepfold_business.tokens import ROOT, audit, cli_store, cli_user


def cli_users(args: list[str]) -> int:
    """Run `keepfold business users ...`; the exit code."""
    a = _users_parser().parse_args(args)
    if (store := cli_store(getattr(a, "root", None))) is None:
        return 2
    if a.cmd == "list":
        return _cli_list(store)
    try:
        return _change(store, a)
    except (ValueError, Denied) as e:
        print(
            f"Not done: {e}"
            + (
                " (the license's seats are all taken)"
                if getattr(e, "code", "") == "license"
                else ""
            )
            + "."
        )
        return 1


def _users_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        parents=[ROOT],
        prog="keepfold business users",
        description="Add, list, disable and enable users; set roles.",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("add", help="Add an active user (takes a seat).", parents=[ROOT])
    p.add_argument("email")
    p.add_argument("--name", default="")
    p.add_argument("--role", choices=ROLES, default="member")
    sub.add_parser("list", help="List users.", parents=[ROOT])
    p = sub.add_parser("role", help="Set a user's role.", parents=[ROOT])
    p.add_argument("user", help="The user's id (u-...) or email.")
    p.add_argument("role", choices=ROLES)
    p = sub.add_parser(
        "link",
        help="Print a one-time sign-in link (72 hours) for the team "
        "web pages: a person's first sign-in, or a reset when they lost their "
        "phone or password (yours too, when you are the only admin).",
        parents=[ROOT],
    )
    p.add_argument("user", help="The user's id (u-...) or email.")
    for cmd in ("disable", "enable"):
        sub.add_parser(cmd, help=f"{cmd.title()} a user.", parents=[ROOT]).add_argument("user")
    return ap


def _cli_list(store: Store) -> int:
    for u in store.users_list():
        print(f"{u['id']}  {u['email']:<32} {u['role']:<7} {u['status']:<9} {u['name']}")
    return 0


def _change(store: Store, a: argparse.Namespace) -> int:
    """add, link, role, enable or disable; Denied and ValueError go to the caller."""
    if a.cmd == "add":
        uid = store.users_add(a.email, a.name, a.role)
        audit(store.root, "user.create", "cli", "cli", user=uid, role=a.role)
        print(
            f"Added {uid} ({a.email.strip().lower()}, {a.role}). For the team web pages: "
            f"keepfold business users link {a.email.strip().lower()}"
        )
        return 0
    if (u := cli_user(store, a.user)) is None:
        return 1
    if a.cmd == "link":
        return _link(store, u)
    if a.cmd == "role":
        store.users_set(u["id"], role=a.role)
        audit(store.root, "user.role", "cli", "cli", user=u["id"], role=a.role)
    else:
        store.users_set(
            u["id"],
            status="active" if a.cmd == "enable" else "disabled",
            disabled_by="admin" if a.cmd == "disable" else None,
        )
        audit(store.root, f"user.{a.cmd}", "cli", "cli", user=u["id"])
    print(f"Done: {u['email']} {a.cmd} {getattr(a, 'role', '')}".rstrip() + ".")
    return 0


def _link(store, u: dict) -> int:
    """The operator's sign-in link: on the server machine, so it works with a sign-in provider too
    and is how the only admin gets back in after losing their phone."""
    if u["status"] not in ("invited", "active"):
        print("Not done: turn this person on first.")
        return 1
    from keepfold_business import config as cfgmod  # lazy: the web stack loads only here
    from keepfold_business import web_auth
    from keepfold_business.root import base_url

    reset = u["status"] == "active"
    code = web_auth.invite_code(store, u["id"], by="cli", reset=reset, via="cli")
    print(
        f"Sign-in link for {u['email']} (works once, for 72 hours"
        + ("; their password and authenticator are off until they use it" if reset else "")
        + "; their AI app tokens keep working):"
    )
    print(f"  {base_url(cfgmod.load(store.root))}/auth/invite#{code}")
    return 0
