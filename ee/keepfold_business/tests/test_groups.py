"""Groups (R73): a grant may name a group; the View expands the user's groups in one snapshot;
`principals`; IdP group sync at OIDC sign-in; the admin routes, the CLI, remove_user, and a team.db
made before groups existed."""

from __future__ import annotations

import json
import sqlite3

import idp as idpmod
import kit
import pytest
from gate_kit import build_world, sign_in_both
from keepfold_business import audit, cascade, egress, groups, oidc, policy, spaces, web_auth
from keepfold_business import root as rootmod
from keepfold_business import store as storemod
from keepfold_business.config import TeamConfig
from keepfold_business.policy import Denied
from keepfold_business.store import Store
from webkit import call

A = "/api/team/admin/"
ISS = idpmod.ISSUER
OTHER = "https://other.idp.test"
NO_USER = "u-" + "0" * 26
NO_GROUP = "g-" + "0" * 26


def view(root, uid):
    return policy.view_for(root, kit.principal(uid))


@pytest.fixture
def st(team_root):
    return kit.store(team_root)


@pytest.fixture
def team(team_root, st):
    """ann (member), bob (member), and a space `eng` and a group `Eng` with ann in it."""
    ann, bob = kit.user(st, "ann"), kit.user(st, "bob")
    kit.space(st, "eng")
    gid = st.groups_add("Eng", "kit")
    st.groups_member(gid, ann, "kit")
    return st, ann, bob, gid


def actions(root) -> list[str]:
    audit.flush(root)
    return [r["action"] for r in audit.rows(root, {}, 0, 200)]


# ---- the View ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "perm,read,write,steward",
    [("read", True, False, False), ("write", True, True, False), ("steward", True, True, True)],
)
def test_a_group_grant_gives_a_member_the_level_and_a_non_member_nothing(
    team_root, team, perm, read, write, steward
):
    st, ann, bob, gid = team
    st.grants_add("eng", gid, perm, "kit")
    v = view(team_root, ann)
    assert (
        policy.can(v, "read", "eng"),
        policy.can(v, "write", "eng"),
        policy.can(v, "steward", "eng"),
    ) == (read, write, steward)
    assert view(team_root, bob).read == frozenset()


def test_the_highest_of_a_direct_and_a_group_grant_wins(team_root, team):
    st, ann, _, gid = team
    st.grants_add("eng", gid, "write", "kit")
    st.grants_add("eng", ann, "read", "kit")
    assert policy.can(view(team_root, ann), "write", "eng")


def test_removing_the_member_or_the_group_ends_access_at_the_next_view(team_root, team):
    st, ann, bob, gid = team
    st.grants_add("eng", gid, "write", "kit")
    held = view(team_root, ann)
    assert policy.can(held, "write", "eng")
    st.groups_member(gid, ann, "kit", add=False)
    now = view(team_root, ann)
    assert now.gen > held.gen and now.read == frozenset()
    st.groups_member(gid, ann, "kit")
    st.groups_member(gid, bob, "kit")
    held = view(team_root, bob)
    assert policy.can(held, "read", "eng") and st.groups_delete(gid) == (1, 2)
    gone = view(team_root, bob)
    assert gone.gen > held.gen and gone.read == frozenset()
    assert view(team_root, ann).read == frozenset()


def test_a_membership_change_makes_a_held_view_stale(team_root, team):
    st, _, bob, gid = team
    st.grants_add("eng", gid, "read", "kit")
    held = view(team_root, bob)
    st.groups_member(gid, bob, "kit")
    assert view(team_root, bob).gen > held.gen


def test_a_deleted_group_grants_nothing_even_with_a_stale_row(team_root, team):
    st, ann, _, gid = team
    st.grants_add("eng", gid, "write", "kit")
    with st.tx() as con:  # as if a delete had left its rows behind
        con.execute("UPDATE groups SET deleted_at='2026-01-01T00:00:00Z' WHERE id=?", (gid,))
    assert view(team_root, ann).read == frozenset()
    assert groups.principals(st, ann) == {ann, "*"}


def test_the_viewer_role_caps_a_groups_write_to_read(team_root, team):
    st, ann, _, gid = team
    st.grants_add("eng", gid, "steward", "kit")
    st.users_set(ann, role="viewer")
    v = view(team_root, ann)
    assert policy.can(v, "read", "eng") and not policy.can(v, "write", "eng")


def test_a_disabled_member_is_denied(team_root, team):
    st, ann, _, gid = team
    st.grants_add("eng", gid, "read", "kit")
    st.users_set(ann, status="disabled")
    with pytest.raises(Denied) as e:
        view(team_root, ann)
    assert e.value.code == "disabled"


def test_a_group_on_a_deleted_space_grants_nothing(team_root, team):
    st, ann, _, gid = team
    st.grants_add("eng", gid, "read", "kit")
    st.spaces_delete("eng")
    assert view(team_root, ann).read == frozenset()


# ---- grants and the tables -----------------------------------------------------------------------


def test_grants_add_takes_a_live_group_and_refuses_the_rest(team):
    st, _, _, gid = team
    st.grants_add("eng", gid, "read", "kit")
    for bad in ("g-short", "g-" + "A" * 26, NO_GROUP, "x", "", None, 5, "u-short"):
        with pytest.raises(ValueError):
            st.grants_add("eng", bad, "read", "kit")
    st.groups_delete(gid)
    with pytest.raises(ValueError):
        st.grants_add("eng", gid, "read", "kit")
    assert st.grants_list("eng") == []  # the delete took the grant with it


def test_group_names_and_external_ids_are_unique_among_live_groups(team):
    st, _, _, gid = team
    for bad in ("Eng", "", "  ", "x" * 81, "a\nb"):
        with pytest.raises(ValueError):
            st.groups_add(bad, "kit")
    other = st.groups_add("Ops", "kit")
    assert st.groups_map(gid, ISS, "eng") and st.groups_map(other, OTHER, "eng")
    with pytest.raises(ValueError):
        st.groups_map(other, ISS, "eng")
    with pytest.raises(ValueError):
        st.groups_map(other, ISS, None)
    with pytest.raises(ValueError):
        st.groups_map(other, "local", "x")
    st.groups_delete(gid)
    assert st.groups_add("Eng", "kit") != gid  # the name is free again, the id never reused
    assert st.groups_map(other, ISS, "eng")


def test_only_a_live_user_joins_a_group(team):
    st, _, bob, gid = team
    with pytest.raises(ValueError):
        st.groups_member(gid, NO_USER, "kit")
    with pytest.raises(ValueError):
        st.groups_member(NO_GROUP, bob, "kit")
    st.users_delete(bob)
    with pytest.raises(ValueError):
        st.groups_member(gid, bob, "kit")


def test_a_team_db_from_before_groups_opens_and_works(team_root):
    st = kit.store(team_root)
    ann = kit.user(st, "ann")
    kit.space(st, "eng", {ann: "read"})
    with sqlite3.connect(st.path) as con:  # back to the old schema
        con.executescript("DROP TABLE group_members; DROP TABLE groups;")
    storemod._READY.discard(st.path)
    old = Store(team_root)
    assert old.groups_list() == [] and policy.can(view(team_root, ann), "read", "eng")
    gid = old.groups_add("Eng", "kit")
    old.grants_add("eng", gid, "write", "kit")
    old.groups_member(gid, ann, "kit")
    assert policy.can(view(team_root, ann), "write", "eng")


# ---- principals ----------------------------------------------------------------------------------


def test_principals_are_the_user_star_live_groups_and_bound_identities(team_root, team):
    st, ann, bob, gid = team
    gone = st.groups_add("Old", "kit")
    st.groups_member(gone, ann, "kit")
    st.groups_delete(gone)
    st.identities_bind(ISS, "sub-1", ann, "ann@firm.test")
    assert groups.principals(st, ann) == frozenset({ann, "*", gid, f"oidc:{ISS}|sub-1"})
    assert groups.principals(st, bob) == frozenset({bob, "*"})


# ---- sync ----------------------------------------------------------------------------------------


@pytest.fixture
def mapped(team_root, st):
    ann = kit.user(st, "ann")
    g = {n: st.groups_add(n, "kit") for n in ("eng", "ops", "mine", "theirs", "unmapped")}
    st.groups_map(g["eng"], ISS, "eng")
    st.groups_map(g["ops"], ISS, "ops")
    st.groups_map(g["theirs"], OTHER, "eng")
    st.groups_member(g["mine"], ann, "kit")  # a local group
    st.groups_member(g["theirs"], ann, "kit")  # another issuer's
    return st, ann, g


def members(st, ann) -> set[str]:
    return set(st.principal_rows(ann)[0])


def test_sync_adds_and_removes_only_this_issuers_mapped_groups(team_root, mapped):
    st, ann, g = mapped
    groups.sync(
        team_root, st, ISS, "groups", user_id=ann, claims={"groups": ["eng", "unknown", "theirs"]}
    )
    assert members(st, ann) == {g["eng"], g["mine"], g["theirs"]}  # unknown values do nothing
    assert len(st.groups_list()) == 5  # and create nothing
    groups.sync(team_root, st, ISS, "groups", user_id=ann, claims={"groups": ["ops"]})
    assert members(st, ann) == {g["ops"], g["mine"], g["theirs"]}
    groups.sync(team_root, st, ISS, "groups", user_id=ann, claims={"groups": []})
    assert members(st, ann) == {g["mine"], g["theirs"]}


def test_sync_bumps_the_generation_only_when_something_changed(team_root, mapped):
    st, ann, _ = mapped
    groups.sync(team_root, st, ISS, "groups", user_id=ann, claims={"groups": ["eng"]})
    gen = st.gen()
    groups.sync(team_root, st, ISS, "groups", user_id=ann, claims={"groups": ["eng"]})
    assert st.gen() == gen


@pytest.mark.parametrize(
    "claims,reason",
    [
        ({}, "missing"),
        ({"groups": "eng"}, "not_list"),
        ({"groups": {"eng": 1}}, "not_list"),
        ({"_claim_names": {"groups": "src1"}}, "overage"),
        ({"hasgroups": True}, "overage"),
        ({"groups": ["eng"], "hasgroups": True}, "overage"),
        ({"groups": ["eng"] * (groups.MAX_VALUES + 1)}, "too_many"),
        ({"groups": ["eng", 5]}, "bad_value"),
        ({"groups": ["eng", "x" * 257]}, "bad_value"),
        ({"groups": ["eng", ""]}, "bad_value"),
    ],
)
def test_sync_skips_and_keeps_memberships_when_the_claim_cannot_be_used(
    team_root, mapped, claims, reason
):
    st, ann, g = mapped
    st.groups_member(g["ops"], ann, "kit")
    before = members(st, ann)
    groups.sync(team_root, st, ISS, "groups", user_id=ann, claims=claims)
    assert members(st, ann) == before
    audit.flush(team_root)
    row = [r for r in audit.rows(team_root, {"action": "group.sync"}, 0, 5)][0]
    assert row["meta"] == {"skipped": True, "reason": reason}


def test_a_claim_at_the_cap_is_used(team_root, mapped):
    st, ann, g = mapped
    vals = ["x"] * (groups.MAX_VALUES - 1) + ["eng"]
    groups.sync(team_root, st, ISS, "groups", user_id=ann, claims={"groups": vals})
    assert g["eng"] in members(st, ann)


def test_a_failing_sync_never_raises_and_leaves_memberships(team_root, mapped, monkeypatch):
    st, ann, g = mapped
    st.groups_member(g["eng"], ann, "kit")
    monkeypatch.setattr(Store, "groups_sync", lambda *a: 1 / 0)
    groups.sync(team_root, st, ISS, "groups", user_id=ann, claims={"groups": []})
    assert g["eng"] in members(st, ann)


def test_a_local_issuer_word_never_syncs(team_root, mapped):
    st, ann, g = mapped
    groups.sync(team_root, st, "local", "groups", user_id=ann, claims={"groups": []})
    assert g["mine"] in members(st, ann)


@pytest.fixture
def idp(monkeypatch):
    p = idpmod.Idp()
    monkeypatch.setattr(egress, "_OPENER", p)
    monkeypatch.setattr(egress, "_private", lambda url: True)
    for cache in (oidc._docs, oidc._jwks, oidc._pending):
        cache.clear()
    monkeypatch.setattr(web_auth, "limiter", web_auth.local_auth.Limiter())
    return p


def test_sign_in_sets_memberships_from_the_groups_claim(team_root, idp, mapped):
    from urllib.parse import parse_qs, urlsplit

    from keepfold_business.server import build_app
    from starlette.testclient import TestClient

    st, ann, g = mapped
    ann_email = st.users_get(ann)["email"]
    cfg = TeamConfig(
        hosts=("team.test", "localhost"),
        oidc=({"issuer": ISS, "client_id": idpmod.CLIENT, "groups_claim": "groups"},),
    )
    with TestClient(
        build_app(team_root, cfg, [web_auth.routes()], ()), base_url="https://team.test"
    ) as client:

        def sign_in(**claims):
            idp.token_claims = claims
            r = client.get("/auth/oidc/start?p=0", follow_redirects=False)
            q = {k: v[0] for k, v in parse_qs(urlsplit(r.headers["location"]).query).items()}
            code = idp.authorize(r.headers["location"], sub="sub-1", email=ann_email)
            done = client.get(f"/auth/oidc/callback?code={code}&state={q['state']}")
            assert done.status_code == 200

        sign_in(groups=["eng"])
        assert members(st, ann) == {g["eng"], g["mine"], g["theirs"]}
        sign_in(groups=None)  # no claim: nothing changes, and the sign-in still works
        assert members(st, ann) == {g["eng"], g["mine"], g["theirs"]}
        sign_in(groups=["ops"], _claim_names={"groups": "src1"})  # overage: skipped
        assert members(st, ann) == {g["eng"], g["mine"], g["theirs"]}
        sign_in(groups=["ops"])
        assert members(st, ann) == {g["ops"], g["mine"], g["theirs"]}
    assert actions(team_root).count("group.sync") == 4


def test_a_provider_with_no_groups_claim_never_syncs(team_root, st):
    ann = kit.user(st, "ann")
    gid = st.groups_add("Eng", "kit", ISS, "eng")
    st.groups_member(gid, ann, "kit")
    p = oidc.Provider("0", ISS, "c", "n", "", ())
    oidc.sync_groups(team_root, st, p, ann, {"groups": []})
    assert members(st, ann) == {gid} and "group.sync" not in actions(team_root)


# ---- remove_user ---------------------------------------------------------------------------------


def test_remove_user_drops_their_memberships_and_says_how_many(team_root, team):
    st, ann, bob, gid = team
    other = st.groups_add("Ops", "kit")
    st.groups_member(other, ann, "kit")
    st.groups_member(gid, bob, "kit")
    admin = kit.user(st, "root", "admin")
    rootmod.set_setting(team_root, "team_id", "t-test")
    spaces.ensure_personal(team_root, ann)
    st.users_set(ann, status="disabled")
    assert cascade.remove_user(team_root, st, ann, admin, export=False)["ok"]
    assert groups.principals(st, ann) == {ann, "*"}
    assert [m for r in st.groups_list() for m in r["member_ids"]] == [bob]
    audit.flush(team_root)
    row = audit.rows(team_root, {"action": "forget.user"}, 0, 1)[0]
    assert row["meta"]["groups"] == 2


# ---- the admin routes ----------------------------------------------------------------------------


@pytest.fixture
def w(team_root, team_cfg, https_app):
    return sign_in_both(build_world(team_root, team_cfg, https_app))


ROUTES = [
    ("GET", "groups"),
    ("POST", "groups"),
    ("POST", "groups/remove"),
    ("POST", "groups/members"),
    ("POST", "groups/map"),
]


@pytest.mark.parametrize("method,path", ROUTES)
def test_every_group_route_refuses_the_anonymous_and_a_member(w, method, path):
    body = {"id": NO_GROUP, "name": "x", "user": w.ids["a"], "action": "add"}
    assert call(w, None, method, A + path, body).status_code == 401
    assert call(w, "b", method, A + path, body).status_code == 403
    assert call(w, "a", method, A + path, body).status_code == 403
    assert Store(w.root).groups_list() == []


def test_routes_make_fill_map_and_delete_a_group(w):
    st = Store(w.root)
    r = call(w, "admin", "POST", A + "groups", {"name": "Eng"})
    gid = r.json()["id"]
    assert (
        r.status_code == 200
        and call(w, "admin", "POST", A + "groups", {"name": "Eng"}).status_code == 400
    )
    assert call(w, "admin", "POST", A + "groups", {}).status_code == 400
    m = {"id": gid, "user": w.ids["b"], "action": "add"}
    assert call(w, "admin", "POST", A + "groups/members", m).status_code == 200
    for bad in (
        {**m, "user": NO_USER},
        {**m, "action": "x"},
        {**m, "id": NO_GROUP},
        {**m, "user": 5},
        {**m, "id": 5},
    ):
        assert call(w, "admin", "POST", A + "groups/members", bad).status_code in (400, 404)
    listed = call(w, "admin", "GET", A + "groups").json()["groups"]
    assert [(x["id"], x["name"], x["members"], x["source"]) for x in listed] == [
        (gid, "Eng", 1, "local")
    ]
    # a grant to the group shows in the spaces list under the group's name, and gives b access
    g = call(w, "admin", "POST", A + "grants", {"space": "hr", "user": gid, "perm": "read"})
    assert g.status_code == 200
    assert (
        call(
            w, "admin", "POST", A + "grants", {"space": "hr", "user": NO_GROUP, "perm": "read"}
        ).status_code
        == 400
    )
    hr = [s for s in call(w, "admin", "GET", A + "spaces").json()["spaces"] if s["id"] == "hr"][0]
    assert {"user": gid, "who": "Eng", "perm": "read"} in hr["grants"]
    assert policy.can(view(w.root, w.ids["b"]), "read", "hr")
    # mapping needs a configured provider; unmap with nulls
    for bad in (
        {"id": gid, "issuer": "https://nope.test", "external_id": "x"},
        {"id": gid, "issuer": ISS, "external_id": ""},
        {"id": gid, "issuer": ISS},
    ):
        assert call(w, "admin", "POST", A + "groups/map", bad).status_code == 400
    assert (
        call(w, "admin", "POST", A + "groups/map", {"id": NO_GROUP, "issuer": None}).status_code
        == 404
    )
    assert call(w, "admin", "POST", A + "groups/map", {"id": gid}).status_code == 200
    m["action"] = "remove"
    assert call(w, "admin", "POST", A + "groups/members", m).status_code == 200
    assert not policy.can(view(w.root, w.ids["b"]), "read", "hr")
    call(w, "admin", "POST", A + "groups/members", {**m, "action": "add"})
    r = call(w, "admin", "POST", A + "groups/remove", {"id": gid})
    assert r.json() == {"ok": True, "grants": 1, "members": 1}
    assert call(w, "admin", "POST", A + "groups/remove", {"id": gid}).status_code == 404
    assert st.groups_list() == [] and gid not in {x["principal"] for x in st.grants_list("hr")}
    assert actions(w.root).count("group.member.add") == 2


def test_the_map_route_sets_a_configured_issuer(team_root, https_app):
    cfg = TeamConfig(
        hosts=("team.test", "localhost"), oidc=({"issuer": ISS, "client_id": idpmod.CLIENT},)
    )
    from keepfold_business.server import build_app
    from starlette.testclient import TestClient

    w = build_world(
        team_root,
        cfg,
        lambda routers=(), jobs=(): TestClient(
            build_app(team_root, cfg, routers, jobs), base_url="https://team.test"
        ),
    )
    sign_in_both(w)
    gid = Store(team_root).groups_add("Eng", "kit")
    ok = call(
        w, "admin", "POST", A + "groups/map", {"id": gid, "issuer": ISS, "external_id": "eng"}
    )
    assert ok.status_code == 200
    g = call(w, "admin", "GET", A + "groups").json()["groups"][0]
    assert (g["source"], g["external_id"]) == (ISS, "eng")
    other = Store(team_root).groups_add("Ops", "kit")
    dup = call(
        w, "admin", "POST", A + "groups/map", {"id": other, "issuer": ISS, "external_id": "eng"}
    )
    assert dup.status_code == 400
    assert call(w, "admin", "POST", A + "groups/map", {"id": gid}).status_code == 200
    assert Store(team_root).groups_get(gid)["source"] == "local"


def test_the_audit_has_each_group_action_and_no_token(w):
    gid = call(w, "admin", "POST", A + "groups", {"name": "Eng"}).json()["id"]
    call(w, "admin", "POST", A + "groups/members", {"id": gid, "user": w.ids["b"], "action": "add"})
    call(
        w,
        "admin",
        "POST",
        A + "groups/members",
        {"id": gid, "user": w.ids["b"], "action": "remove"},
    )
    call(w, "admin", "POST", A + "groups/remove", {"id": gid})
    audit.flush(w.root)
    rows = [r for r in audit.rows(w.root, {}, 0, 200) if r["action"].startswith("group.")][::-1]
    assert [r["action"] for r in rows] == [
        "group.create",
        "group.member.add",
        "group.member.remove",
        "group.delete",
    ]
    assert all(r["actor"] == w.ids["admin"] and r["via"] == "web" for r in rows)
    assert rows[0]["meta"] == {"group": gid}
    blob = json.dumps(rows) + "".join(
        p.read_text(encoding="utf-8", errors="replace")
        for p in (w.root / "server" / "audit").rglob("*.jsonl")
    )
    assert "kft_" not in blob and w.web["admin"]["cookie"] not in blob
    assert {
        "group.create",
        "group.delete",
        "group.member.add",
        "group.member.remove",
        "group.map",
        "group.sync",
    } <= audit.ACTIONS


# ---- the command line ----------------------------------------------------------------------------


def test_cli_list_add_members_map_and_rm(team_root, st, capsys):
    ann = kit.user(st, "ann")
    root = ["--root", str(team_root)]

    def run(*a) -> tuple[int, str]:
        capsys.readouterr()
        code = groups.cli_groups([*a, *root])
        return code, capsys.readouterr().out

    assert run("add", "Eng")[0] == 0 and run("add", "Eng")[0] == 1
    gid = st.groups_by_name("Eng")["id"]
    assert run("members", "Eng", "--add", "ann@firm.test")[0] == 0
    assert run("members", gid, "--add", "nobody@firm.test")[0] == 1
    assert groups.principals(st, ann) >= {gid}
    code, out = run("members", "Eng")
    assert code == 0 and ann in out
    assert run("map", "Eng", "--issuer", ISS, "--external-id", "eng")[0] == 0
    assert run("map", "Eng", "--issuer", ISS)[0] == 1
    code, out = run("list")
    assert gid in out and "1 members" in out and ISS in out
    assert run("map", "Eng")[0] == 0 and st.groups_get(gid)["source"] == "local"
    assert run("members", "Eng", "--remove", ann)[0] == 0
    assert run("rm", "Nope")[0] == 1 and run("rm", "Eng")[0] == 0 and st.groups_list() == []
    assert {
        "group.create",
        "group.member.add",
        "group.member.remove",
        "group.map",
        "group.delete",
    } <= set(actions(team_root))


def test_the_cli_command_is_registered():
    import typer.main
    from keepfold_business import cli

    assert "groups" in typer.main.get_command(cli.app).commands
