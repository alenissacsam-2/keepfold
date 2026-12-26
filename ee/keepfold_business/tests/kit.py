"""Test kit: users, spaces with grants, tokens and Callers on a team root.

st = kit.store(team_root)
a = kit.user(st, "ann")                       # active member ann@firm.test
kit.space(st, "hr", {a: "write", "*": "read"})
tid, raw = kit.token(st, a)
caller = kit.caller(team_root, a, tid)        # what seams.acting_as carries
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from keepfold_business import policy, tokens
from keepfold_business.store import Store


def store(root: Path) -> Store:
    return Store(root)


def user(st: Store, name: str = "ann", role: str = "member", status: str = "active") -> str:
    return st.users_add(f"{name}@firm.test", name.title(), role, status)


def space(st: Store, sid: str, grants: dict[str, str] | None = None, by: str = "kit") -> str:
    """Space `sid` (made if missing) with `grants` {user id or "*": read|write|steward}."""
    if st.spaces_get(sid) is None:
        st.spaces_add(sid, sid.upper())
    for who, perm in (grants or {}).items():
        st.grants_add(sid, who, perm, by)
    return sid


def token(st: Store, user_id: str, label: str = "laptop", days: int = 90) -> tuple[str, str]:
    return tokens.issue(st, user_id, label, days, by=user_id)


def principal(user_id: str, token_id: str | None = None, label: str = "laptop"):
    return policy.Principal(user_id, "mcp", token_id, label)


def caller(root: Path, user_id: str, token_id: str | None = None) -> policy.Caller:
    p = principal(user_id, token_id)
    return policy.Caller(p, policy.view_for(root, p))


def other_process(code: str, *args: str) -> str:
    """Run `code` in a fresh interpreter (another process on the same team.db); its stdout."""
    out = subprocess.run(
        [sys.executable, "-c", code, *args], capture_output=True, text=True, timeout=120, check=True
    )
    return out.stdout


def page_path(root: Path, kind: str, page_id: str) -> Path:
    """The file of page `page_id` of `kind` in a vault, in whichever layout the vault has."""
    from keepfold.vault import Vault

    return Vault(root).path_for(kind, page_id)


def kind_dir(root: Path, kind: str) -> Path:
    """The folder a vault keeps pages of `kind` in, in the vault's own layout."""
    from keepfold.vault import Vault

    v = Vault(root)
    return v.root / v.home(kind)
