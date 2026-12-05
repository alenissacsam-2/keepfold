"""B2: server/team.db (design §2.1): the schema, policy_gen, the seat cap and several processes."""

from __future__ import annotations

import sqlite3
from contextlib import closing

import kit
import pytest
from keepfold_business import license
from keepfold_business.policy import Denied
from keepfold_business.store import Store

from keepfold.vault import ID_RE


def test_keeps_the_settings_table_root_and_license_use(team_root):
    license.set_setting(team_root, "team_id", "t-one")  # init (root.py) writes this shape first
    st = Store(team_root)
    assert st.get("team_id") == "t-one"
    st.set("eval_started", "2026-12-01")
    assert license.setting(team_root, "eval_started") == "2026-12-01"
    with closing(sqlite3.connect(st.path)) as con:
        assert con.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    with closing(st._con()) as con:
        assert con.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert con.execute("PRAGMA secure_delete").fetchone()[0] == 1


def test_users(team_root):
    st = Store(team_root)
    uid = st.users_add("  Ann@Firm.TEST ", "Ann", "admin")
    assert uid.startswith("u-") and ID_RE.match(uid)
    u = st.users_get(uid)
    assert (u["email"], u["role"], u["status"]) == ("ann@firm.test", "admin", "active")
    assert st.users_by_email("ANN@firm.test")["id"] == uid
    with pytest.raises(ValueError):
        st.users_add("ann@firm.test")
    with pytest.raises(ValueError):
        st.users_add("bob@firm.test", role="owner")
    st.sessions_add("h1", uid, "csrf", "2099-01-01T00:00:00Z")
    assert st.users_set(uid, role="member", status="disabled")
    u = st.users_get(uid)
    assert (u["role"], u["status"]) == ("member", "disabled") and u["disabled_at"]
    assert st.sessions_get("h1") is None  # disabling ends their web sessions
    assert st.users_delete(uid) and st.users_get(uid)["status"] == "deleted"
    again = st.users_add("ann@firm.test")  # the email is free again; the id never is
    assert again != uid and st.users_by_email("ann@firm.test")["id"] == again
    assert not st.users_set("u-nobody", role="member")


def test_every_policy_change_bumps_policy_gen(team_root):
    st = Store(team_root)
    g = st.gen()
    uid = kit.user(st)
    for change in (lambda: st.users_set(uid, role="viewer"),
                   lambda: st.spaces_add("hr", "HR"),
                   lambda: st.grants_add("hr", uid, "read", "kit"),
                   lambda: st.grants_remove("hr", uid),
                   lambda: st.spaces_set("hr", retention_days=30),
                   lambda: st.spaces_delete("hr"),
                   lambda: st.tokens_revoke("kit", all=True),
                   lambda: st.set("kill", "1", bump=True)):
        before = st.gen()
        change()
        assert st.gen() == before + 1
    assert st.gen() > g
    before = st.gen()  # sign-in state is not policy
    st.sessions_add("h", uid, "c", "2099-01-01T00:00:00Z")
    st.sessions_touch("h")
    st.creds_set(uid, failures=1)
    st.identities_bind("https://idp.test", "sub", uid, "x@firm.test")
    assert st.gen() == before
    assert st.bump() == before + 1


def test_spaces_and_grants(team_root):
    st = Store(team_root)
    uid = kit.user(st)
    for bad in ("users", "server", "u-x", "Bad", "../x", ""):
        with pytest.raises(ValueError):
            st.spaces_add(bad, "x")
    st.spaces_add("hr", "HR")
    with pytest.raises(ValueError):
        st.grants_add("hr", uid, "admin", "kit")
    with pytest.raises(ValueError):
        st.grants_add("hr", "ann@firm.test", "read", "kit")
    with pytest.raises(ValueError):
        st.grants_add("nope", uid, "read", "kit")  # no such space (foreign key)
    st.grants_add("hr", uid, "read", "kit")
    st.grants_add("hr", uid, "steward", "kit")  # replaces
    st.grants_add("hr", "*", "read", "kit")
    assert [(g["principal"], g["perm"]) for g in st.grants_list("hr")] == [
        ("*", "read"), (uid, "steward")]
    assert st.spaces_delete("hr") and not st.spaces_delete("hr")
    assert st.spaces_list() == [] and len(st.spaces_list(include_deleted=True)) == 1
    with pytest.raises(ValueError):
        st.spaces_add("hr", "HR again")  # ids are never reused


def test_credentials_and_identities(team_root):
    st = Store(team_root)
    uid = kit.user(st)
    st.creds_set(uid, pw="scrypt$x", totp_on=1)
    st.creds_set(uid, failures=2)
    c = st.creds_get(uid)
    assert (c["pw"], c["totp_on"], c["failures"]) == ("scrypt$x", 1, 2)
    with pytest.raises(ValueError):
        st.creds_set(uid, role="admin")
    st.identities_bind("https://idp.test", "sub-1", uid, "Ann@Firm.test")
    with pytest.raises(ValueError):
        st.identities_bind("https://idp.test", "sub-1", uid, "ann@firm.test")
    assert st.identities_get("https://idp.test", "sub-1")["user_id"] == uid
    assert [i["subject"] for i in st.identities_for(uid)] == ["sub-1"]
    assert st.identities_remove("https://idp.test", "sub-1")
    with pytest.raises(ValueError):
        st.sessions_remove()


def test_seat_cap_at_activation(team_root):
    """The evaluation allows 5 active users; the 6th is refused, an invited one takes no seat,
    and nobody already active is cut off."""
    st = Store(team_root)
    ids = [kit.user(st, f"u{i}") for i in range(5)]
    invited = kit.user(st, "later", status="invited")
    assert st.active_count() == 5
    with pytest.raises(Denied) as e:
        kit.user(st, "sixth")
    assert e.value.code == "license"
    with pytest.raises(Denied):
        st.users_set(invited, status="active")
    st.users_set(ids[0], status="disabled")
    st.users_set(invited, status="active")  # a seat came free
    assert st.active_count() == 5 and all(
        st.users_get(i)["status"] == "active" for i in ids[1:])
    st.users_set(ids[1], role="viewer")  # a change that is not an activation needs no seat


def test_another_process_change_is_seen_on_the_next_call(team_root):
    st = Store(team_root)
    assert st.users_list() == []
    gen = st.gen()
    kit.other_process("import sys; from pathlib import Path; from keepfold_business.store "
                      "import Store; Store(Path(sys.argv[1])).users_add('z@firm.test')",
                      str(team_root))
    assert [u["email"] for u in st.users_list()] == ["z@firm.test"]
    assert st.gen() == gen + 1
