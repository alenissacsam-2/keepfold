"""B2: the View (design §2.2, §7.3): the role × grant table, who is refused, the license folded
in, and a change from anywhere applying on the next call."""

from __future__ import annotations

import kit
import pytest
from keepfold_business import license, policy
from keepfold_business.policy import Denied, View, can, view_for

# role × grant -> what the View holds for the space: r(ead) w(rite) s(teward). Admin is not a
# read grant; a viewer is capped at read.
TABLE = {
    ("admin", None): "", ("admin", "read"): "r", ("admin", "write"): "rw",
    ("admin", "steward"): "rws",
    ("member", None): "", ("member", "read"): "r", ("member", "write"): "rw",
    ("member", "steward"): "rws",
    ("viewer", None): "", ("viewer", "read"): "r", ("viewer", "write"): "r",
    ("viewer", "steward"): "r",
}


def held(v: View, sid: str) -> str:
    return "".join(c for c, s in zip("rws", (v.read, v.write, v.steward), strict=True)
                   if sid in s)


@pytest.mark.parametrize("to", ["user", "*"])
@pytest.mark.parametrize(("role", "perm"), sorted(TABLE, key=str))
def test_role_by_grant_table(team_root, role, perm, to):
    st = kit.store(team_root)
    uid = kit.user(st, "ann", role)
    other = kit.user(st, "bob")
    kit.space(st, "hr", {(uid if to == "user" else "*"): perm} if perm else {})
    kit.space(st, "ops", {other: "steward"})  # someone else's grant never shows
    v = view_for(team_root, kit.principal(uid))
    assert held(v, "hr") == TABLE[role, perm]
    assert held(v, "ops") == ""
    assert v.write <= v.read and v.steward <= v.write
    assert (v.user_id, v.role) == (uid, role)
    assert v.personal == team_root.resolve() / "users" / uid
    for p in ("read", "write", "steward"):
        assert can(v, p, "hr") == (p[0] in TABLE[role, perm])
        assert not can(v, p, "ops")


def test_the_higher_of_a_direct_and_an_everyone_grant_counts(team_root):
    st = kit.store(team_root)
    uid = kit.user(st)
    kit.space(st, "hr", {"*": "write", uid: "read"})
    kit.space(st, "ops", {"*": "read", uid: "steward"})
    v = view_for(team_root, kit.principal(uid))
    assert (held(v, "hr"), held(v, "ops")) == ("rw", "rws")


def test_who_is_refused(team_root):
    st = kit.store(team_root)
    for status in ("invited", "disabled", "deleted"):
        uid = kit.user(st, status, status=status)
        with pytest.raises(Denied) as e:
            view_for(team_root, kit.principal(uid))
        assert e.value.code == "disabled"
    with pytest.raises(Denied) as e:
        view_for(team_root, kit.principal("u-" + "0" * 26))
    assert e.value.code == "auth"
    with pytest.raises(Denied) as e:  # no team.db: refused, never an empty-but-allowed View
        view_for(team_root / "nowhere", kit.principal("u-" + "0" * 26))
    assert e.value.code == "policy"
    assert Denied("anything else").code == "policy"


def test_changes_apply_on_the_next_call(team_root):
    st = kit.store(team_root)
    uid = kit.user(st)
    kit.space(st, "hr", {uid: "steward"})
    p = kit.principal(uid)
    v1 = view_for(team_root, p)
    assert can(v1, "steward", "hr")
    st.grants_add("hr", uid, "read", "kit")
    v2 = view_for(team_root, p)
    assert held(v2, "hr") == "r" and v2.gen > v1.gen
    st.spaces_delete("hr")
    assert "hr" not in view_for(team_root, p).read
    st.users_set(uid, role="viewer")
    assert view_for(team_root, p).role == "viewer"
    st.users_set(uid, status="disabled")
    with pytest.raises(Denied):
        view_for(team_root, p)


def test_a_grant_from_another_process_applies_on_the_next_call(team_root):
    st = kit.store(team_root)
    uid = kit.user(st)
    kit.space(st, "hr")
    p = kit.principal(uid)
    assert view_for(team_root, p).read == frozenset()
    kit.other_process("import sys; from pathlib import Path; from keepfold_business.store import "
                      "Store; Store(Path(sys.argv[1])).grants_add('hr', sys.argv[2], 'write', "
                      "'cli')", str(team_root), uid)
    assert held(view_for(team_root, p), "hr") == "rw"


def test_expired_license_empties_shared_sets_and_keeps_personal(team_root, monkeypatch):
    monkeypatch.setattr(policy, "LICENSE_TTL", 0)
    st = kit.store(team_root)
    uid = kit.user(st)
    kit.space(st, "hr", {uid: "steward"})
    p = kit.principal(uid)
    assert view_for(team_root, p).steward == {"hr"}
    license.set_setting(team_root, "eval_started", "2020-01-01")  # the evaluation ran out
    assert license.state(team_root)["mode"] == "expired"
    v = view_for(team_root, p)
    assert v.read == v.write == v.steward == frozenset()
    assert v.personal == team_root.resolve() / "users" / uid


def test_a_broken_license_check_fails_closed(team_root, monkeypatch):
    monkeypatch.setattr(policy, "LICENSE_TTL", 0)
    st = kit.store(team_root)
    uid = kit.user(st)
    kit.space(st, "hr", {uid: "read"})

    def boom(root):
        raise OSError("disk")

    monkeypatch.setattr(license, "shared_allowed", boom)
    assert view_for(team_root, kit.principal(uid)).read == frozenset()


def test_can_knows_only_the_three_perms(team_root):
    v = View("u-x", "member", team_root, frozenset({"hr"}), frozenset({"hr"}),
             frozenset({"hr"}), 1)
    assert can(v, "read", "hr") and not can(v, "admin", "hr") and not can(v, "read", "ops")
