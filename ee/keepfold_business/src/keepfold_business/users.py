"""`keepfold business users ...`: the smallest user management the CLI needs so an operator can
issue tokens before the team web pages (B9) exist. Each change writes one audit record; the web
pages audit their own."""

from __future__ import annotations

import argparse

from keepfold_business.policy import Denied
from keepfold_business.store import ROLES
from keepfold_business.tokens import ROOT, audit, cli_store, cli_user


def cli_users(args: list[str]) -> int:
    ap = argparse.ArgumentParser(parents=[ROOT], prog="keepfold business users",
                                 description="Add, list, disable and enable users; set roles.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("add", help="Add an active user (takes a seat).", parents=[ROOT])
    p.add_argument("email")
    p.add_argument("--name", default="")
    p.add_argument("--role", choices=ROLES, default="member")
    sub.add_parser("list", help="List users.", parents=[ROOT])
    p = sub.add_parser("role", help="Set a user's role.", parents=[ROOT])
    p.add_argument("user", help="The user's id (u-...) or email.")
    p.add_argument("role", choices=ROLES)
    for cmd in ("disable", "enable"):
        sub.add_parser(cmd, help=f"{cmd.title()} a user.", parents=[ROOT]).add_argument("user")
    a = ap.parse_args(args)
    if (store := cli_store(getattr(a, "root", None))) is None:
        return 2
    if a.cmd == "list":
        for u in store.users_list():
            print(f"{u['id']}  {u['email']:<32} {u['role']:<7} {u['status']:<9} {u['name']}")
        return 0
    try:
        if a.cmd == "add":
            uid = store.users_add(a.email, a.name, a.role)
            audit(store.root, "user.create", "cli", "cli", user=uid, role=a.role)
            print(f"Added {uid} ({a.email.strip().lower()}, {a.role}).")
            return 0
        if (u := cli_user(store, a.user)) is None:
            return 1
        if a.cmd == "role":
            store.users_set(u["id"], role=a.role)
            audit(store.root, "user.role", "cli", "cli", user=u["id"], role=a.role)
        else:
            store.users_set(u["id"], status="active" if a.cmd == "enable" else "disabled")
            audit(store.root, f"user.{a.cmd}", "cli", "cli", user=u["id"])
    except (ValueError, Denied) as e:
        print(f"Not done: {e}" + (" (the license's seats are all taken)"
                                  if getattr(e, "code", "") == "license" else "") + ".")
        return 1
    print(f"Done: {u['email']} {a.cmd} {getattr(a, 'role', '')}".rstrip() + ".")
    return 0
