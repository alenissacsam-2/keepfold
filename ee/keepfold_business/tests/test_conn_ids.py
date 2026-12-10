"""Connector identity mapping (R45 C4, D8): the caller's principal set, every source and its
ambiguity rule, the admin route and the CLI, and the audit and policy_gen on every change."""

from __future__ import annotations

from types import SimpleNamespace

import conn_kit
import pytest
from gate_kit import build_world, sign_in_both
from keepfold_business import audit, conn, conn_ids
from keepfold_business.store import Store
from webkit import call

from keepfold import credstore

A = "/api/team/admin/connectors/map"


@pytest.fixture(autouse=True)
def creds():
    c = conn_kit.use_fake_creds()
    conn_kit.register_fake_kind()
    yield c
    credstore.use(None)


@pytest.fixture
def w(team_root, team_cfg, https_app):
    w = sign_in_both(build_world(team_root, team_cfg, https_app))
    Store(w.root).connectors_add("eng", "fake", {}, ["*"], "t")
    return w


@pytest.fixture
def st(team_root):
    s = Store(team_root)
    s.connectors_add("eng", "fake", {}, ["*"], "t")
    s.users = {n: s.users_add(f"{n}@firm.test") for n in ("a", "b", "c")}
    return s


def maps(st, cid="eng"):
    return {r["ext"]: (r["user_id"], r["how"]) for r in st.conn_ids_list(cid=cid)}


def records(root, action="connector.map"):
    audit.flush(root)
    return audit.rows(root, {"action": action}, limit=1000)[::-1]  # oldest first


# ---- the caller's principals ---------------------------------------------------------------------

def test_principals_are_star_user_ids_and_the_email_domain(st):
    a = st.users["a"]
    assert conn_ids.caller_principals(st, "eng", a) == {"*"}  # nobody mapped: public only
    st.conn_ids_set("eng", "42", a, "admin", "t")
    st.conn_ids_set("eng", "43", a, "email", "t")
    assert conn_ids.caller_principals(st, "eng", a) == {
        "*", "c:eng:u:42", "c:eng:u:43", "c:eng:d:firm.test"}
    assert conn_ids.caller_principals(st, "eng", st.users["b"]) == {"*"}


def test_principals_never_cross_connectors_and_fail_closed(st):
    a = st.users["a"]
    st.connectors_add("ops", "fake", {}, ["*"], "t")
    st.conn_ids_set("ops", "7", a, "admin", "t")
    assert conn_ids.caller_principals(st, "eng", a) == {"*"}
    assert "c:ops:u:7" in conn_ids.caller_principals(st, "ops", a)
    assert conn_ids.caller_principals(st, "nope", a) == frozenset()
    st.connectors_set("ops", enabled=False)
    assert conn_ids.caller_principals(st, "ops", a) == frozenset()
    st.users_set(a, status="disabled")
    assert conn_ids.caller_principals(st, "eng", a) == frozenset()
    assert conn_ids.caller_principals(st, "eng", "u-nobody") == frozenset()


def test_every_principal_is_a_valid_connector_principal(st):
    st.conn_ids_set("eng", "a.b@c+d=e-1", st.users["a"], "admin", "t")
    for p in conn_ids.caller_principals(st, "eng", st.users["a"]) - {"*"}:
        assert conn.reader_ok("eng", p, public=False)


def test_a_pending_login_grants_nothing(st):
    a = st.users["a"]
    conn_ids.admin_map(st.root, st, "cli", "cli", "eng", a, login="Alice")
    assert maps(st) == {"login:alice": (a, "admin")}
    assert conn_ids.caller_principals(st, "eng", a) == {"*"}


def test_google_sign_in_maps_without_a_row(st):
    st.connectors_add("gws", "fake", {}, ["*"], "t")
    s = Store(st.root)
    s.identities_bind(conn_ids.GOOGLE, "1234567890", st.users["a"], "a@firm.test")
    s.identities_bind("https://other.test", "999", st.users["a"], "a@firm.test")
    assert conn_ids.caller_principals(st, "eng", st.users["a"]) == {"*"}  # kind fake: no
    s2 = Store(st.root)
    with s2.tx(bump=True) as con:  # make `gws` a google connector (the kind is not registered)
        con.execute("UPDATE connectors SET kind='google' WHERE id='gws'")
    p = conn_ids.caller_principals(st, "gws", st.users["a"])
    assert "c:gws:u:1234567890" in p and "c:gws:u:999" not in p


# ---- sources and order ---------------------------------------------------------------------------

def test_an_admin_mapping_survives_an_email_one_and_an_idp_one(st):
    a, b = st.users["a"], st.users["b"]
    conn_ids.admin_map(st.root, st, "cli", "cli", "eng", a, ext="42")
    gen = st.gen()
    n = conn_ids.apply_identities(st.root, st, "eng", [("42", "email", "b@firm.test"),
                                                       ("42", "idp", "b@firm.test")])
    assert maps(st) == {"42": (a, "admin")} and st.gen() == gen and n["added"] == 0
    conn_ids.admin_map(st.root, st, "cli", "cli", "eng", b, ext="42")  # admin may change admin
    assert maps(st) == {"42": (b, "admin")}


def test_idp_beats_email_and_email_never_replaces_idp(st):
    a, b = st.users["a"], st.users["b"]
    conn_ids.apply_identities(st.root, st, "eng", [("5", "email", "a@firm.test")])
    assert maps(st) == {"5": (a, "email")}
    conn_ids.apply_identities(st.root, st, "eng", [("5", "idp", "b@firm.test")])
    assert maps(st) == {"5": (b, "idp")}
    conn_ids.apply_identities(st.root, st, "eng", [("5", "email", "a@firm.test")])
    assert maps(st) == {"5": (b, "idp")}


def test_idp_and_email_in_one_pass_use_the_stronger_source(st):
    b = st.users["b"]
    conn_ids.apply_identities(st.root, st, "eng", [("5", "email", "a@firm.test"),
                                                   ("5", "idp", "b@firm.test")])
    assert maps(st) == {"5": (b, "idp")}


def test_a_repeat_pass_changes_nothing_and_bumps_nothing(st):
    entries = [("5", "email", "a@firm.test")]
    conn_ids.apply_identities(st.root, st, "eng", entries)
    gen, n_audit = st.gen(), len(records(st.root))
    assert conn_ids.apply_identities(st.root, st, "eng", entries) == {
        "added": 0, "changed": 0, "ambiguous": 0}
    assert st.gen() == gen and len(records(st.root)) == n_audit


def test_one_user_may_hold_several_upstream_ids(st):
    a = st.users["a"]
    conn_ids.apply_identities(st.root, st, "eng", [("1", "email", "a@firm.test"),
                                                   ("2", "email", "a@firm.test")])
    assert maps(st) == {"1": (a, "email"), "2": (a, "email")}


def test_missing_maps_to_nobody(st):
    conn_ids.apply_identities(st.root, st, "eng", [("1", "email", "stranger@elsewhere.test"),
                                                   ("2", "email", "not-an-email"),
                                                   ("3", "bogus", "a@firm.test")])
    assert maps(st) == {}


def test_only_an_active_user_matches_by_email(st):
    st.users_set(st.users["a"], status="disabled")
    conn_ids.apply_identities(st.root, st, "eng", [("1", "email", "a@firm.test")])
    assert maps(st) == {}


def test_bad_entries_are_skipped_not_fatal(st):
    n = conn_ids.apply_identities(st.root, st, "eng", [
        ("bad ext", "email", "a@firm.test"), (5, "email", "a@firm.test"),
        ("6", "email", "a@firm.test" + "x" * 400), ("7", "email", None),
        ("8", "email", "b@firm.test")])
    assert maps(st) == {"8": (st.users["b"], "email")} and n["added"] == 1


def test_an_unknown_connector_changes_nothing(st):
    assert conn_ids.apply_identities(st.root, st, "nope", [("1", "email", "a@firm.test")])[
        "added"] == 0


# ---- ambiguity -----------------------------------------------------------------------------------

def test_two_users_claiming_one_id_write_nothing_and_are_audited(st):
    conn_ids.apply_identities(st.root, st, "eng", [("9", "idp", "a@firm.test"),
                                                   ("9", "idp", "b@firm.test")])
    assert maps(st) == {}
    (r,) = records(st.root)
    assert r["meta"] == {"connector": "eng", "change": "ambiguous", "how": "idp", "ext": "9"}


def test_ambiguity_leaves_an_existing_mapping_alone(st):
    a = st.users["a"]
    conn_ids.admin_map(st.root, st, "cli", "cli", "eng", a, ext="9")
    conn_ids.apply_identities(st.root, st, "eng", [("9", "idp", "b@firm.test"),
                                                   ("9", "idp", "c@firm.test")])
    assert maps(st) == {"9": (a, "admin")}


def test_the_stronger_tier_decides_ambiguity(st):
    b = st.users["b"]
    conn_ids.apply_identities(st.root, st, "eng", [("9", "idp", "b@firm.test"),
                                                   ("9", "email", "a@firm.test"),
                                                   ("9", "email", "c@firm.test")])
    assert maps(st) == {"9": (b, "idp")}


# ---- login: an admin maps by login, resolved to the id at the next sync -------------

def test_an_admin_login_becomes_the_numeric_id_and_survives_a_rename(st):
    a = st.users["a"]
    conn_ids.admin_map(st.root, st, "cli", "cli", "eng", "a@firm.test", login="Alice")
    assert maps(st) == {"login:alice": (a, "admin")}
    n = conn_ids.apply_identities(st.root, st, "eng", [("42", "login", "Alice")])
    assert maps(st) == {"42": (a, "admin")} and n["changed"] == 1
    # the login is renamed, then re-used by a stranger: the mapping follows the immutable id
    conn_ids.apply_identities(st.root, st, "eng", [("42", "login", "alice2"),
                                                   ("99", "login", "alice")])
    assert maps(st) == {"42": (a, "admin")}
    assert conn_ids.caller_principals(st, "eng", a) >= {"c:eng:u:42"}
    assert "c:eng:u:99" not in conn_ids.caller_principals(st, "eng", a)


def test_a_login_two_ids_claim_stays_pending(st):
    conn_ids.admin_map(st.root, st, "cli", "cli", "eng", st.users["a"], login="alice")
    conn_ids.apply_identities(st.root, st, "eng", [("1", "login", "alice"),
                                                   ("2", "login", "alice")])
    assert list(maps(st)) == ["login:alice"]


def test_a_login_that_meets_another_admin_choice_is_dropped_and_audited(st):
    a, b = st.users["a"], st.users["b"]
    conn_ids.admin_map(st.root, st, "cli", "cli", "eng", b, ext="42")
    conn_ids.admin_map(st.root, st, "cli", "cli", "eng", a, login="alice")
    n = conn_ids.apply_identities(st.root, st, "eng", [("42", "login", "alice")])
    assert maps(st) == {"42": (b, "admin")} and n["ambiguous"] == 1


# ---- policy_gen and audit ------------------------------------------------------------------------

def test_every_change_bumps_policy_gen_and_audits_ids_only(st):
    a = st.users["a"]
    g = st.gen()
    conn_ids.admin_map(st.root, st, "cli", "cli", "eng", a, login="Secret-Login")
    conn_ids.admin_map(st.root, st, "cli", "cli", "eng", a, ext="42")
    conn_ids.apply_identities(st.root, st, "eng", [("43", "email", "b@firm.test")])
    assert conn_ids.admin_unmap(st.root, st, "cli", "cli", "eng", ext="42")
    assert st.gen() >= g + 4
    recs = records(st.root)
    assert [r["meta"]["change"] for r in recs] == ["added", "added", "added", "removed"]
    blob = repr(recs).lower()
    assert "secret-login" not in blob and "firm.test" not in blob
    assert all(set(r["meta"]) <= {"connector", "change", "how", "user", "ext"} for r in recs)
    assert "ext" not in recs[0]["meta"]  # a pending login is never recorded


def test_admin_map_twice_is_a_no_op(st):
    a = st.users["a"]
    conn_ids.admin_map(st.root, st, "cli", "cli", "eng", a, ext="42")
    g, k = st.gen(), len(records(st.root))
    conn_ids.admin_map(st.root, st, "cli", "cli", "eng", a, ext="42")
    assert st.gen() == g and len(records(st.root)) == k


@pytest.mark.parametrize("kw", [{}, {"ext": "1", "login": "x"}, {"ext": "a:b"}, {"ext": ""},
                                {"login": "has space"}, {"login": ""}, {"ext": 5}])
def test_admin_map_refuses_bad_keys(st, kw):
    with pytest.raises(ValueError):
        conn_ids.admin_map(st.root, st, "cli", "cli", "eng", st.users["a"], **kw)
    assert maps(st) == {}


def test_admin_map_refuses_an_unknown_user_or_connector(st):
    with pytest.raises(ValueError):
        conn_ids.admin_map(st.root, st, "cli", "cli", "eng", "ghost@firm.test", ext="1")
    with pytest.raises(conn.Refuse):
        conn_ids.admin_map(st.root, st, "cli", "cli", "nope", st.users["a"], ext="1")
    st.users_set(st.users["c"], status="disabled")  # a disabled user may be mapped ahead
    conn_ids.admin_map(st.root, st, "cli", "cli", "eng", "c@firm.test", ext="1")  # by email too


def test_removing_a_user_drops_their_mappings(st):
    conn_ids.admin_map(st.root, st, "cli", "cli", "eng", st.users["a"], ext="1")
    st.conn_ids_drop_user(st.users["a"])
    assert maps(st) == {}


# ---- the admin route -----------------------------------------------------------------------------

def test_the_route_refuses_the_anonymous_and_a_member(w):
    for method, path in (("GET", "?id=eng"), ("POST", ""), ("POST", "/remove")):
        assert call(w, None, method, A + path).status_code == 401
        assert call(w, "b", method, A + path, {"id": "eng"}).status_code == 403


def test_a_post_needs_csrf_and_a_same_origin_like_the_other_admin_routes(w):
    import json
    s = w.web["admin"]
    for path in ("", "/remove"):
        for headers in ({"Origin": "https://team.test", "Content-Type": "application/json"},
                        {"Origin": "https://team.test", "Content-Type": "application/json",
                         "X-Keepfold-CSRF": "wrong"},
                        {"Origin": "https://evil.test", "Content-Type": "application/json",
                         "X-Keepfold-CSRF": s["csrf"]}):
            r = w.client.post(A + path, headers=headers, cookies={"kf_session": s["cookie"]},
                              content=json.dumps({"id": "eng", "ext": "1", "user": w.ids["a"]}))
            assert r.status_code == 403
    assert Store(w.root).conn_ids_list() == []


def test_the_route_maps_lists_and_unmaps(w):
    r = call(w, "admin", "POST", A, {"id": "eng", "ext": "42", "user": w.ids["a"]})
    assert r.status_code == 200
    assert call(w, "admin", "POST", A, {"id": "eng", "login": "Bob", "user": "b@firm.test"}
                ).status_code == 200
    rows = call(w, "admin", "GET", A + "?id=eng").json()["mappings"]
    assert {(m["ext"], m["user_id"], m["how"], m["pending"]) for m in rows} == {
        ("42", w.ids["a"], "admin", False), ("login:bob", w.ids["b"], "admin", True)}
    assert call(w, "admin", "POST", A + "/remove", {"id": "eng", "ext": "42"}).status_code == 200
    assert call(w, "admin", "POST", A + "/remove", {"id": "eng", "ext": "42"}).status_code == 404
    assert [m["ext"] for m in call(w, "admin", "GET", A + "?id=eng").json()["mappings"]] == [
        "login:bob"]


@pytest.mark.parametrize("body", [{"id": "eng", "user": "ghost@x.test", "ext": "1"},
                                  {"id": "eng", "user": "a@firm.test"},
                                  {"id": "eng", "user": "a@firm.test", "ext": "a b"},
                                  {"id": "nope", "user": "a@firm.test", "ext": "1"}])
def test_the_route_refuses_bad_input(w, body):
    assert call(w, "admin", "POST", A, body).status_code in (400, 404)
    assert Store(w.root).conn_ids_list() == []


def test_the_route_is_mounted_by_team_parts():
    cfg = SimpleNamespace(zero_egress=False, zero_egress_except_connectors=None)  # R46D reads it
    routes, _ = conn.team_parts(None, cfg)
    paths = {r.path for r in routes}
    assert {"/api/team/admin/connectors", A, A + "/remove"} <= paths


# ---- the command line ----------------------------------------------------------------------------

def run(root, *args) -> int:
    return conn.cli_connector(["map", "--root", str(root), *args])


def test_the_cli_maps_lists_and_removes(st, capsys):
    root = st.root
    assert run(root, "eng", "--ext", "42", "--user", "a@firm.test") == 0
    assert run(root, "eng", "--login", "Bob", "--user", st.users["b"]) == 0
    assert maps(st) == {"42": (st.users["a"], "admin"), "login:bob": (st.users["b"], "admin")}
    capsys.readouterr()
    assert run(root, "eng", "--list") == 0
    out = capsys.readouterr().out
    assert "42" in out and "login:bob" in out and "pending" in out
    assert run(root, "eng", "--ext", "42", "--remove") == 0
    assert run(root, "eng", "--ext", "42", "--remove") == 1
    assert run(root, "eng", "--ext", "5") == 1  # no --user
    assert run(root, "eng", "--ext", "5", "--user", "ghost@x.test") == 1
    assert run(root, "nope", "--ext", "5", "--user", "a@firm.test") == 1
    assert run(root, "nope", "--list") == 1
    assert list(maps(st)) == ["login:bob"]
