"""B2: the access filter (design §3, §7.2) behind the real core read gate: one user never reads
another's personal space or a space outside their View, and every unknown denies."""

from __future__ import annotations

import dataclasses
import os
from pathlib import Path

import kit
import pytest
from keepfold_business import access, license, policy
from keepfold_business.access import SYSTEM, Caller, Filter
from keepfold_business.policy import View

from keepfold import seams
from keepfold.events import EventLog
from keepfold.vault import Vault, VaultError

F = Filter()


def view(root, uid="u-a", read=(), write=()):
    return View(
        uid, "member", root / "users" / uid, frozenset(read), frozenset(write), frozenset(), 1
    )


def caller(v):
    return Caller(kit.principal(v.user_id), v)


def test_the_core_loads_this_filter():
    assert isinstance(seams.filter(), Filter) and Filter.api == seams.API
    assert access.Caller is policy.Caller


def test_allows_only_the_view(tmp_path):
    r = tmp_path.resolve()
    me = caller(view(r, read={"hr", "ops"}, write={"ops"}))
    yes = [
        (r / "users" / "u-a", "read"),
        (r / "users" / "u-a", "write"),
        (r / "spaces" / "hr", "read"),
        (r / "spaces" / "ops", "read"),
        (r / "spaces" / "ops", "write"),
    ]
    no = [
        (r / "spaces" / "hr", "write"),
        (r / "spaces" / "legal", "read"),
        (r / "users" / "u-b", "read"),
        (r, "read"),
        (r / "server", "read"),
        (r / "users", "read"),
        (r / "spaces", "read"),
        (r / "spaces" / "hr" / "sub", "read"),
        (r / "users" / "u-a" / "notes", "read"),
        (r / "elsewhere" / "hr", "read"),
        (tmp_path.parent / "other" / "users" / "u-a", "read"),
        (r / "users" / "u-a", "delete"),
        (r / "spaces" / "hr", ""),
    ]
    assert all(F.allows(p, m, me) is True for p, m in yes)
    assert not any(F.allows(p, m, me) for p, m in no)
    for nobody in (None, "u-a", object(), me.view, me.principal):
        assert F.allows(r / "users" / "u-a", "read", nobody) is False
    assert F.allows(r / "spaces" / "anything", "write", SYSTEM) is True
    # the per-View answer kept after the first ask never outlives its View: a new View (a grant
    # removed, one added) is answered from its own sets, and a str root is the same as a Path
    less = caller(dataclasses.replace(me.view, read=frozenset({"ops"}), write=frozenset()))
    assert F.allows(r / "spaces" / "ops", "read", less) is True
    assert F.allows(r / "spaces" / "hr", "read", less) is False
    assert F.allows(r / "spaces" / "ops", "write", less) is False
    assert F.allows(r / "spaces" / "hr", "read", me) is True  # the first View is as it was
    assert F.allows(str(r / "spaces" / "hr"), "read", me) is True
    assert F.allows(str(r / "spaces" / "legal"), "read", me) is False


@pytest.fixture
def team(team_root):
    """ann: hr (write) and her own space; bob: only his own. Every vault marked, a page each."""
    st = kit.store(team_root)
    a, b = kit.user(st, "ann"), kit.user(st, "bob")
    kit.space(st, "hr", {a: "write"})
    roots = {
        "hr": team_root / "spaces" / "hr",
        a: team_root / "users" / a,
        b: team_root / "users" / b,
    }
    for name, r in roots.items():
        (r / "notes").mkdir(parents=True)
        (r / "notes" / "secret.md").write_text(
            f'---\nid: "secret"\ntitle: "Secret of {name}"\nkind: "note"\n---\n# Secret\n', "utf-8"
        )
        seams.mark(r, {"team": "t-test", "kind": "space" if name == "hr" else "personal"})
        with seams.acting_as(SYSTEM):
            EventLog(Vault(r)).append(
                session="cli",
                kind="log",
                source="self",
                fields={"payload": {"kind": "journal", "text": name}},
            )
    return team_root, st, a, b, roots


def reads(root) -> bool:
    """Can the current caller read the vault at `root` (a page by id and its event log)?"""
    v = Vault(root)
    try:
        page = v.read("note", "secret").fields["title"]
        events = list(EventLog(v).iter_events())
    except VaultError as e:
        assert e.code in ("unknown_id", "not_allowed")
        return False
    return page.startswith("Secret of") and len(events) >= 1


def writes(root) -> bool:
    try:
        EventLog(Vault(root)).append(
            session="cli",
            kind="log",
            source="self",
            fields={"payload": {"kind": "journal", "text": "x"}},
        )
    except VaultError as e:
        assert e.code == "not_allowed"
        return False
    return True


def test_through_the_core_gate(team):
    root, st, a, b, roots = team
    with seams.acting_as(kit.caller(root, a)):
        assert reads(roots[a]) and reads(roots["hr"]) and not reads(roots[b])
        assert writes(roots["hr"]) and not writes(roots[b])
    with seams.acting_as(kit.caller(root, b)):
        assert reads(roots[b]) and not reads(roots[a]) and not reads(roots["hr"])
        assert not writes(roots["hr"]) and not writes(roots[a])
    assert not any(reads(r) for r in roots.values())  # no caller at all
    with seams.acting_as(SYSTEM):
        assert all(reads(r) for r in roots.values())


def test_a_read_grant_reads_but_never_writes_and_a_removed_grant_applies(team):
    root, st, a, b, roots = team
    st.grants_add("hr", b, "read", "kit")
    with seams.acting_as(kit.caller(root, b)):
        assert reads(roots["hr"]) and not writes(roots["hr"])
    st.grants_remove("hr", b)
    with seams.acting_as(kit.caller(root, b)):  # the View the next call is given
        assert not reads(roots["hr"])


def test_expired_license_closes_spaces_and_keeps_personal(team, monkeypatch):
    root, st, a, b, roots = team
    monkeypatch.setattr(policy, "LICENSE_TTL", 0)
    license.set_setting(root, "eval_started", "2020-01-01")
    with seams.acting_as(kit.caller(root, a)):
        assert reads(roots[a]) and writes(roots[a])
        assert not reads(roots["hr"]) and not writes(roots["hr"])


def test_allows_answers_a_root_in_another_letter_case_as_the_path_compare_did(tmp_path):
    """Windows paths compare case-blind, but a space id is a name: the cached sets answer a root
    spelled in another case exactly as the per-ask `Path` compare did before they were kept."""
    r = tmp_path.resolve()
    me = caller(view(r, read={"hr", "ops"}, write={"ops"}))
    v = me.view

    def before(root, mode):  # Filter.allows as it was
        root = Path(root)
        return root == v.personal or (
            root.parent == v.personal.parent.parent / "spaces"
            and root.name in (v.read if mode == "read" else v.write)
        )

    up = Path(str(r).swapcase())
    roots = [
        r / "SPACES" / "hr",
        r / "Spaces" / "ops",
        r / "spaces" / "HR",
        r / "spaces" / "Ops",
        up / "spaces" / "hr",
        up / "SPACES" / "ops",
        Path(str(v.personal).upper()),
        Path(str(v.personal).lower()),
        r / "spaces" / "legal",
    ]
    for root in roots:
        for mode in ("read", "write"):
            assert F.allows(root, mode, me) is before(root, mode), (root, mode)
    assert F.allows(r / "SPACES" / "hr", "read", me) is (os.name == "nt")  # the dir is not a name
    assert F.allows(r / "spaces" / "HR", "read", me) is False  # the sid is
