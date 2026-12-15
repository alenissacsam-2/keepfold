"""R45 C6: revocation and fail-closed visibility of connector items under a fake clock (D6, T-4 to
T-7, T-16). A person removed upstream loses access at the next ACL pass, and at the latest
`stale_after` after the last time their access list was confirmed, whatever else is broken (a
refused scope, a 5xx, a rate limit, a bug in the connector, a dead sync job, a lost credential).
An access list that cannot be had whole, an unknown scope and a principal nobody maps grant nobody.
Every bound is read off the injected clock: no test sleeps.

Askers (gate_kit.Lab): `a` is upstream user 1, `b` user 2, `admin` nobody, `d` user 4 outside the
connector's audience. The scene here is small: repo:a {1}, repo:ab {1, 2}, repo:pub (public)."""

from __future__ import annotations

from datetime import timedelta

import pytest
from gate_kit import (
    CID,
    CONN_CANARIES,
    CORPUS,
    Lab,
    build_world,
    conn_doors,
    conn_found,
    conn_read_doors,
    same_error,
    sign_in_both,
    tree_text,
    web_login,
)
from keepfold_business import conn, conn_ids, conn_sync

pytestmark = pytest.mark.team_gate
ASKERS = ("a", "b", "admin", "d")


def u(n) -> str:
    return conn.principal(CID, "u", n)


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    from keepfold_business import local_auth, web_auth

    monkeypatch.setattr("keepfold_business.rest.RATE_PER_MIN", 10**9)
    monkeypatch.setattr(web_auth, "limiter", local_auth.Limiter(limit=10_000))


@pytest.fixture
def lab(team_root, team_cfg, https_app, monkeypatch):
    w = sign_in_both(build_world(team_root, team_cfg, https_app))
    lab = Lab(w, monkeypatch)
    web_login(w, "d")
    lab.rng = 0.0  # a failed turn pauses until now: the next tick runs
    lab.up.scope("repo:a", [u("1")])
    lab.up.scope("repo:ab", [u("1"), u("2")])
    lab.up.scope("repo:pub", public=True)
    lab.put("aonly")  # repo:a, with its canary
    lab.put("ab", "repo:ab")
    lab.put("pub")
    assert lab.sync()["error"] == "none"
    assert shows(lab) == {
        "a": {"aonly", "ab", "pub"},
        "b": {"ab", "pub"},
        "admin": {"pub"},
        "d": set(),
    }
    return lab


def shows(lab: Lab) -> dict[str, set[str]]:
    return {who: lab.visible(who) for who in ASKERS}


def nobody_sees(lab: Lab) -> bool:
    return all(not v for v in shows(lab).values())


# ---- a reader removed upstream ---------------------------------------------------------------


def test_a_reader_removed_upstream_is_hidden_at_the_next_acl_pass(lab):
    lab.up.scope("repo:ab", [u("2")])  # a is no longer a reader of repo:ab
    lab.advance(minutes=5)
    assert lab.sync()["error"] == "none"  # a changes pass only: the ACL is not due yet
    assert lab.visible("a") == {"aonly", "ab", "pub"}  # the lag is bounded by the ACL interval
    lab.advance(minutes=6)  # T0+11: older than the 10-minute ACL interval
    assert lab.sync()["acls"] == 1  # the ACL pass
    assert lab.visible("a") == {"aonly", "pub"} and lab.visible("b") == {"ab", "pub"}
    ref, ghost = lab.ref("ab"), f"@conn/{CID}/i-" + "0" * 26
    for name, ask in conn_read_doors():  # and a's read of it is now the answer a missing id gets
        got = ask(lab.w, "a", ref)
        assert CONN_CANARIES["aonly"] not in got.blob.lower()
        assert same_error(got, ask(lab.w, "a", ghost), ref, ghost), name


def test_a_reader_added_upstream_sees_it_at_the_next_acl_pass_and_not_before(lab):
    lab.up.scope("repo:a", [u("1"), u("2")])
    lab.advance(minutes=5)
    lab.sync()
    assert "aonly" not in lab.visible("b")
    lab.advance(minutes=6)
    lab.sync()
    assert lab.visible("b") == {"aonly", "ab", "pub"}


FAILS = {
    "denied": lambda lab: conn_sync.Denied(),  # a 403 on our credential
    "server_error": lambda lab: conn_sync.Transient("server"),  # a 5xx or a timeout
    "rate_limited": lambda lab: conn_sync.RateLimited(lab.clock() + timedelta(seconds=30)),
    "connector_bug": lambda lab: RuntimeError("boom"),
}


@pytest.mark.parametrize("fail", sorted(FAILS))
def test_a_failing_acl_pass_hides_everything_exactly_at_stale_after(lab, fail):
    lab.up.scope("repo:ab", [u("2")])  # a is removed upstream, and from now no pass can say so
    lab.up.boom = FAILS[fail](lab)
    for minutes in (10, 10, 10, 10, 10):  # T0+10 ... T0+50: every turn fails
        lab.advance(minutes=minutes)
        lab.sync()
        assert lab.visible("a") == {"aonly", "ab", "pub"}  # the last good ACL stands, no longer
        assert lab.visible("b") == {"ab", "pub"}
    lab.advance(minutes=9, seconds=59)  # T0+59:59
    assert lab.visible("a") == {"aonly", "ab", "pub"}
    lab.advance(seconds=2)  # T0+60:01: the bound passed
    assert nobody_sees(lab), shows(lab)  # everyone, the public item too
    for name, ask in conn_doors():  # over the wire as well, with no error
        for who in ASKERS:
            out = ask(lab.w, who, CORPUS)
            assert out.status == 200 and conn_found(out.blob) == set(), (name, who)
    lab.up.boom = None  # the upstream heals: the next pass confirms the new ACL
    lab.advance(minutes=1)
    lab.sync()
    assert lab.visible("a") == {"aonly", "pub"} and lab.visible("b") == {"ab", "pub"}


def test_a_dead_sync_job_hides_everything_after_the_bound(lab):
    lab.advance(minutes=59, seconds=59)  # no tick ever runs again
    assert lab.visible("a") == {"aonly", "ab", "pub"}
    lab.advance(seconds=2)
    assert nobody_sees(lab)


def test_a_lost_credential_syncs_nothing_and_the_bound_hides_everything(lab):
    lab.creds.data.clear()  # the credential store lost it
    lab.advance(minutes=11)
    assert lab.sync() is None  # it cannot run: it syncs nothing and does not guess
    assert lab.visible("a") == {"aonly", "ab", "pub"}
    lab.advance(minutes=50)
    lab.sync()
    assert nobody_sees(lab)


def test_the_bound_is_the_connectors_own_and_a_zero_or_a_typo_is_refused(lab):
    st = lab.w.store
    st.connectors_set(
        CID, config=conn.check_config("gate", {"stale_after_minutes": 15, "acl_every_minutes": 5})
    )
    lab.up.boom = conn_sync.Denied()
    lab.advance(minutes=14, seconds=59)
    assert lab.visible("a") == {"aonly", "ab", "pub"}
    lab.advance(seconds=2)
    assert nobody_sees(lab)
    for bad in (0, -5, True, "60", 14, 1441, 1.5, None, [60]):  # never "off", never "forever"
        with pytest.raises(ValueError):
            conn.check_config("gate", {"stale_after_minutes": bad})
    with pytest.raises(ValueError):
        conn.check_config("gate", {"stale_after_minute": 60})  # a typo is not ignored
    with pytest.raises(ValueError):
        conn.check_config("gate", {"stale_after_minutes": 20, "acl_every_minutes": 20})


# ---- gone upstream ---------------------------------------------------------------------------


def test_an_item_deleted_upstream_is_gone_after_the_next_changes_pass(lab):
    lab.up.remove("ab")  # a change event says so
    lab.advance(minutes=5)
    assert lab.sync()["deleted"] == 1
    assert lab.visible("a") == {"aonly", "pub"} and lab.visible("b") == {"pub"}
    assert "ab" not in lab.iids()


def test_a_deletion_nobody_announced_goes_with_the_daily_reconcile(lab):
    del lab.up.items["pub"]  # no change event (a missed webhook, an upstream that does not say)
    for hours in (1, 6, 12):
        lab.advance(hours=hours)
        lab.sync()
        assert "pub" in lab.visible("a")  # the design's bound for this case is the daily reconcile
    lab.advance(hours=7)  # 26 h after the first sync
    assert lab.sync()["deleted"] == 1
    assert "pub" not in lab.iids() and "pub" not in lab.visible("a")


def test_a_scope_that_answers_404_loses_its_items_in_that_pass(lab):
    lab.up.gone404.add("repo:a")
    lab.advance(minutes=11)
    out = lab.sync()
    assert out["deleted"] == 1 and out["scopes_gone"] == 1
    assert lab.visible("a") == {"ab", "pub"} and "aonly" not in lab.iids()
    assert CONN_CANARIES["aonly"] not in tree_text(lab.w.root / "connectors").lower(), (
        "the deleted item's text is still in the store files"
    )


def test_a_scope_missing_from_the_listing_is_gone_with_its_items(lab):
    del lab.up.scopes["repo:ab"]  # the upstream's complete scope listing no longer holds it
    lab.up.items = {k: i for k, i in lab.up.items.items() if i.scope != "repo:ab"}
    lab.advance(minutes=11)
    assert lab.sync()["scopes_gone"] == 1
    assert lab.visible("b") == {"pub"} and "ab" not in lab.iids()


# ---- an ACL that cannot be had whole, and principals that grant nobody -----------------------


def test_an_unknown_scope_is_invisible_until_its_acl_lands(lab):
    lab.up.scope("repo:new", [u("1"), u("2")])
    lab.up.deny.add("repo:new")  # its ACL cannot be fetched yet
    lab.put("fresh", "repo:new")
    lab.advance(minutes=11)
    lab.sync()
    assert "fresh" in lab.iids() and nobody_sees_key(lab, "fresh")  # stored, and hidden
    lab.up.deny.discard("repo:new")
    lab.advance(minutes=11)
    lab.sync()
    assert lab.visible("a") >= {"fresh"} and lab.visible("b") >= {"fresh"}


def nobody_sees_key(lab, key: str) -> bool:
    return all(key not in v for v in shows(lab).values())


def test_half_an_acl_is_never_written(lab):
    lab.up.scope("repo:a", [u("1"), u("2"), u("3"), u("4")])  # widened ...
    lab.up.half.add("repo:a")  # ... but its second page is refused: only {1, 2} came back
    lab.advance(minutes=11)
    lab.sync()
    assert "aonly" not in lab.visible("b")  # not the first half of the new list
    assert "aonly" in lab.visible("a")  # the old one stands, until the bound
    lab.advance(minutes=51)  # T0+62: this scope was last confirmed at T0 (the others at T0+11)
    assert "aonly" not in lab.visible("a") and "aonly" not in lab.visible("b")
    assert lab.visible("a") == {"ab", "pub"}


def test_an_acl_the_store_refuses_changes_nothing_and_a_new_scope_with_it_stays_hidden(lab):
    other = conn.principal("other", "u", "1")  # another connector's principal: never written
    lab.up.scope("repo:ab", [u("1"), other])
    lab.up.scope("repo:evil", ["*"], public=False)  # a connector claiming `*` for a private scope
    lab.put("evil", "repo:evil")
    lab.advance(minutes=11)
    lab.sync()
    assert lab.visible("a") == {"aonly", "ab", "pub"} and lab.visible("b") == {"ab", "pub"}
    assert nobody_sees_key(lab, "evil")
    s = lab.reader()
    try:
        assert not s._q("SELECT 1 FROM readers WHERE principal = ?", (other,))
        assert s._q("SELECT acl FROM scopes WHERE ext = 'repo:evil'")[0][0] is None
    finally:
        s.close()
    lab.advance(minutes=51)  # the refused ACL never became good: the bound hides repo:ab
    assert "ab" not in lab.visible("a") and "ab" not in lab.visible("b")


def test_a_principal_nobody_holds_never_changes_anyones_view(lab):
    before = shows(lab)
    lab.up.scope("repo:aonly2", [u("9"), u("55"), conn.principal(CID, "g", "staff")])
    lab.put("extra", "repo:aonly2")
    lab.advance(minutes=11)
    lab.sync()
    lab.up.scope("repo:ab", [u("1"), u("2"), u("12"), conn.principal(CID, "d", "elsewhere.test")])
    lab.advance(minutes=11)
    lab.sync()
    after = shows(lab)
    assert {w: v - {"extra"} for w, v in after.items()} == before
    assert nobody_sees_key(lab, "extra")


def test_a_domain_reader_reaches_only_mapped_people_of_that_domain_inside_the_audience(lab):
    lab.up.scope("repo:dom", [conn.principal(CID, "d", "firm.test")])
    lab.put("dom", "repo:dom")
    lab.advance(minutes=11)
    lab.sync()
    got = shows(lab)
    assert "dom" in got["a"] and "dom" in got["b"]  # mapped, on firm.test
    assert "dom" not in got["admin"]  # on firm.test, but mapped to nobody upstream
    assert "dom" not in got["d"]  # mapped and on the domain, but outside the audience


# ---- changes on our side take effect at once, with no sync -----------------------------------


def test_an_unmapped_person_loses_their_view_at_once_and_a_mapping_restores_it(lab):
    st, a = lab.w.store, lab.w.ids["a"]
    assert st.conn_ids_remove(CID, "1")
    assert lab.visible("a") == {"pub"}  # no sync ran: only the public scope is left
    st.conn_ids_set(CID, "1", a, "admin", "t")
    assert lab.visible("a") == {"aonly", "ab", "pub"}


def test_a_disabled_person_has_no_principals_and_no_door(lab):
    st, a = lab.w.store, lab.w.ids["a"]
    assert conn_ids.caller_principals(st, CID, a) >= {"*", u("1")}
    st.users_set(a, status="disabled")
    assert conn_ids.caller_principals(st, CID, a) == frozenset()
    assert lab.w.rest("a").get("/find?q=" + CORPUS).status in (401, 403)


def test_a_narrowed_audience_or_a_disabled_connector_hides_at_once(lab):
    st, w = lab.w.store, lab.w
    st.connectors_set(CID, audience=[w.ids["b"]])
    assert shows(lab) == {"a": set(), "b": {"ab", "pub"}, "admin": set(), "d": set()}
    st.connectors_set(CID, audience=["*"], enabled=False)
    assert nobody_sees(lab)
    lab.advance(minutes=11)
    assert lab.sync() is None  # a disabled connector is not synced either
    st.connectors_set(CID, enabled=True)
    assert lab.visible("a") == {"aonly", "ab", "pub"}


def test_a_removed_connector_leaves_no_hit_no_folder_and_no_credential(lab):
    st, w = lab.w.store, lab.w
    refs = {k: lab.ref(k) for k in ("aonly", "ab", "pub")}
    assert lab.creds.data, "control: the credential was stored"
    conn.remove(w.root, st, "t", "test", CID)
    assert not (w.root / "connectors" / CID).exists() and not lab.creds.data
    ghost = f"@conn/{CID}/i-" + "0" * 26
    for who in ASKERS:
        for name, ask in conn_doors():
            out = ask(w, who, CORPUS)
            assert out.status == 200 and conn_found(out.blob) == set(), (name, who)
        for name, ask in conn_read_doors():
            for ref in refs.values():
                got = ask(w, who, ref)
                assert conn_found(got.blob) == set() and same_error(
                    got, ask(w, who, ghost), ref, ghost
                ), (name, who)
    assert lab.sync() is None  # nothing left to sync


def test_an_audience_of_a_group_follows_its_membership_at_once(lab):
    st, w = lab.w.store, lab.w
    gid = st.groups_add("Eng", "t")
    for who in ("a", "b"):
        st.groups_member(gid, w.ids[who], "t")
    st.connectors_set(CID, audience=[gid])
    assert shows(lab) == {
        "a": {"aonly", "ab", "pub"},
        "b": {"ab", "pub"},
        "admin": set(),
        "d": set(),
    }
    st.groups_member(gid, w.ids["b"], "t", add=False)  # b leaves the group: no sync needed
    assert lab.visible("b") == set() and lab.visible("a") == {"aonly", "ab", "pub"}
    st.groups_delete(gid)  # the group is gone: an audience nobody is in
    assert nobody_sees(lab)


def test_an_item_moved_between_scopes_takes_the_new_scopes_access_at_the_next_changes_pass(lab):
    body = f"{CORPUS} moved"
    lab.up.add("ab", "repo:a", title="Moved", body=body)  # was repo:ab {1, 2}; now repo:a {1}
    assert lab.visible("b") == {"ab", "pub"}  # until the changes pass: the old scope's readers
    lab.advance(minutes=6)
    lab.sync()
    assert lab.visible("b") == {"pub"} and lab.visible("a") == {"aonly", "ab", "pub"}
    lab.up.scope("repo:fresh", [u("1"), u("2")])  # now into a scope whose ACL is not known yet
    lab.up.deny.add("repo:fresh")
    lab.up.add("ab", "repo:fresh", title="Moved again", body=body)
    lab.advance(minutes=6)
    lab.sync()
    assert "ab" in lab.iids() and nobody_sees_key(lab, "ab")  # hidden at once, for everyone


def test_a_public_scope_made_private_loses_its_star_and_back(lab):
    lab.up.scope("repo:pub", [u("1")])  # public -> readers {1}
    lab.advance(minutes=11)
    lab.sync()
    assert shows(lab) == {"a": {"aonly", "ab", "pub"}, "b": {"ab"}, "admin": set(), "d": set()}
    lab.up.scope("repo:pub", public=True)
    lab.advance(minutes=11)
    lab.sync()
    assert lab.visible("admin") == {"pub"} and lab.visible("b") == {"ab", "pub"}
