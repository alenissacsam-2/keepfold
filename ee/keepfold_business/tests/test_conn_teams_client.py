"""R49 C3: the Teams connector, on hand-written fixtures (`tests/fixtures/teams/*.json`, shapes from
Microsoft's Graph docs, no recorded data). No network, no real credential store, no sleep:
`FakeTeams` is `egress.fetch_raw` for the token endpoint and Graph (teams, channels, member lists
with paging, `getAllMessages` with its time filter, channel messages with `$expand=replies`). The
unit tests drive the connector through a real `conn_sync._Http`; the end-to-end tests run
`conn_sync.sync_all` and the member surfaces (paired askers, revocation under the fake clock,
deletion by changes and by reconcile)."""

# ruff: noqa: F401, F811  (fixtures are taken as parameters: clock, env)
# ruff: noqa: F401, F811  (fixtures are taken as parameters: clock, env)
from __future__ import annotations

import json
import logging

import pytest
from _teams_fakes import (
    CFG,
    CID,
    GEN,
    GRAPH,
    K_GEN1,
    K_GEN20,
    K_GEN80,
    K_OPS,
    K_PRIV,
    K_SHARED,
    KEY,
    LOGIN,
    ODD,
    PRIV,
    RAW,
    S_GEN,
    S_OPS,
    S_PRIV,
    S_SHARED,
    SECRET,
    SHARED,
    T1,
    T2,
    TENANT,
    U,
    _clean,
    clock,
    drain,
    env,
    fresh,
    keyed,
    msg,
    prin,
    run_http,
)
from keepfold_business import conn, conn_teams, egress
from keepfold_business.conn_sync import Denied, NotFound, SyncError, Transient
from keepfold_business.conn_teams import Teams, thread_key

# ---- config and registration ---------------------------------------------------------------------


def test_config_defaults_and_normalises():
    got = conn.check_config("teams", {**RAW, "teams": [T1.upper(), T2, T1]})
    assert got["teams"] == [T1, T2]
    assert got["reconcile_every_minutes"] == 60 and got["max_age_days"] == 90  # X6
    assert conn.check_config("teams", {**RAW, "teams": "all"})["teams"] == "all"
    own = conn.check_config("teams", {**RAW, "max_age_days": 30, "reconcile_every_minutes": 120})
    assert own["max_age_days"] == 30 and own["reconcile_every_minutes"] == 120
    assert "cid" not in got and got["thumbprint"]


@pytest.mark.parametrize(
    "bad",
    [
        {"teams": []},
        {"teams": "some"},
        {"teams": None},
        {"teams": [5]},
        {"teams": ["not-a-guid"]},
        {"teams": [f"30000000-0000-4000-8000-{n:012d}" for n in range(201)]},
        {"teams": [T1, "30000000-0000-4000-8000-0000000000zz"]},
        {"nope": 1},
        {"sharepoint_host": "x.sharepoint.com"},
        {"tenant": "common"},
        {"max_age_days": 0},
        {"reconcile_every_minutes": 59},
        {"thumbprint": "abc"},
    ],
)
def test_config_refuses_every_bad_value(bad):
    with pytest.raises(ValueError):
        conn.check_config("teams", {**RAW, **bad})


def test_teams_are_required():
    with pytest.raises(ValueError):
        conn.check_config("teams", {k: v for k, v in RAW.items() if k != "teams"})


def test_the_kind_names_the_two_hosts_and_has_an_egress_row():
    k = conn.find_kind("teams")
    assert k is not None and k.email_verified is True
    assert k.make(CFG).hosts() == (GRAPH, LOGIN)
    assert any(
        "`teams` connector" in row.what + row.dest and "Microsoft" in row.dest
        for row in egress.REGISTRY
    )
    assert any("never a chat" in row.what for row in egress.REGISTRY)


def test_keys_are_immutable_ids_and_fit_the_framework_pattern():
    assert f"thread:{T1}:{GEN}:1700000000001" == K_GEN1 and conn.KEY_RE.fullmatch(K_GEN1)
    assert conn.KEY_RE.fullmatch(S_PRIV) and f"chan:{T1}:{PRIV}" == S_PRIV
    for bad in (
        ("x", GEN, "1"),
        (T1, "19:bad chan@thread.tacv2", "1"),
        (T1, GEN, "abc"),
        (T1, GEN, ""),
        (T1, "not-a-channel", "1"),
    ):
        assert thread_key(*bad) is None


# ---- the channels --------------------------------------------------------------------------------


def test_scopes_are_standard_private_and_shared_channels_never_public_and_never_chats(env):
    fake, c, http = env
    got = c.scopes(http)
    assert got == [(s, False) for s in sorted([S_GEN, S_PRIV, S_SHARED, S_OPS])]
    assert all(conn.KEY_RE.fullmatch(s) for s, _ in got)
    assert all("/chats" not in p for _, _, p, _, _ in fake.calls)  # chats are never requested
    assert fake.calls_to("/teams") == []  # a listed team set needs no listing of all teams


def test_teams_all_lists_the_tenants_teams_and_refuses_a_part(env, clock):
    fake, _, _ = env
    cfg = conn.check_config("teams", {**RAW, "teams": "all"}) | {"cid": CID}
    c = Teams(cfg)
    http = run_http(fake, c, clock)
    assert len(c.scopes(http)) == 4 and len(fake.calls_to("/v1.0/teams")) == 1
    many = Teams(cfg)
    fake.teams = {
        "value": [
            {"id": f"30000000-0000-4000-8000-{n:012d}"} for n in range(1, conn_teams.MAX_TEAMS + 2)
        ]
    }
    with pytest.raises(SyncError) as e:  # more than we read: nothing is mirrored from a part
        many.scopes(http)
    assert e.value.reason == "too_many_teams"


def test_a_team_that_is_gone_has_no_scopes_and_a_failed_listing_returns_no_part(env, clock):
    fake, c, http = env
    del fake.channels[T2]  # the team left: its channels leave with the next complete listing
    assert [s for s, _ in c.scopes(http)] == sorted([S_GEN, S_PRIV, S_SHARED])
    fake.status[f"/v1.0/teams/{T2}/channels"] = 502
    c2, http2 = fresh(fake, clock)
    with pytest.raises(Transient):
        c2.scopes(http2)


# ---- who may read: the plan's table --------------------------------------------------------------


def test_a_standard_channel_is_read_through_its_team_group_and_makes_no_member_call(env):
    fake, c, http = env
    n = len(fake.calls)
    assert c.acl(http, S_GEN, None).readers == frozenset({prin("g", T1)})
    assert c.acl(http, S_OPS, None).readers == frozenset({prin("g", T2)})
    assert not any("allMembers" in p for _, _, p, _, _ in fake.calls[n:])


def test_private_and_shared_channels_grant_only_enabled_members_of_this_tenant(env):
    fake, c, http = env
    # the fixtures hold a guest (role and userType), a disabled user, a user of another tenant that
    # /users does not list, and a listed user whose tenantId is not ours
    assert c.acl(http, S_PRIV, None).readers == frozenset({prin("u", U["1"])})
    assert c.acl(http, S_SHARED, None).readers == frozenset({prin("u", U["3"])})
    for s in (S_GEN, S_PRIV, S_SHARED, S_OPS):
        assert c.acl(http, s, None).public is False


def test_a_member_row_that_is_not_an_entra_user_or_has_no_valid_id_grants_nobody(env):
    fake, c, http = env
    fake.cmembers[T1, PRIV] = {
        "value": [
            {
                "@odata.type": "#microsoft.graph.anonymousGuestConversationMember",
                "roles": [],
                "userId": U["1"],
            },  # another member type, even with a good id
            {
                "@odata.type": "#microsoft.graph.aadUserConversationMember",
                "roles": ["guest"],
                "userId": U["3"],
            },  # a Member in the directory that the team marks a guest
            {
                "@odata.type": "#microsoft.graph.aadUserConversationMember",
                "roles": [],
                "userId": "bob",
            },
            {
                "@odata.type": "#microsoft.graph.aadUserConversationMember",
                "roles": "owner",
                "userId": U["2"].upper(),
                "tenantId": TENANT.upper(),
            },  # case never matters
            {"roles": []},
        ]
    }
    assert c.acl(http, S_PRIV, None).readers == frozenset({prin("u", U["2"])})


def test_a_user_the_directory_snapshot_does_not_know_yet_grants_nothing(env):
    fake, c, http = env
    fake.users["value"] = [u for u in fake.users["value"] if u["id"] != U["1"]]
    assert c.acl(http, S_PRIV, None).readers == frozenset()  # fail closed until the snapshot is new


def test_an_unreadable_member_list_raises_and_never_returns_a_part(env, clock):
    fake, c, http = env
    fake.page = 2
    fake.status[f"/v1.0/teams/{T1}/channels/{PRIV}/allMembers"] = 500
    with pytest.raises(Transient):
        c.acl(http, S_PRIV, None)
    fake.status[f"/v1.0/teams/{T1}/channels/{PRIV}/allMembers"] = 403
    c2, http2 = fresh(fake, clock)
    with pytest.raises(Denied):
        c2.acl(http2, S_PRIV, None)
    del fake.status[f"/v1.0/teams/{T1}/channels/{PRIV}/allMembers"]
    fake.cmembers[T1, PRIV]["value"].append(
        {
            "@odata.type": "#microsoft.graph.aadUserConversationMember",
            "roles": [],
            "userId": U["2"],
            "tenantId": TENANT,
        }
    )
    fake.page = 1  # the second page fails: the first page's readers are never an ACL
    real = fake._list
    fake._list = lambda rows, path, q: (
        (500, {}, b"{}") if "$skiptoken" in q else real(rows, path, q)
    )
    c3, http3 = fresh(fake, clock)
    with pytest.raises(Transient):
        c3.acl(http3, S_PRIV, None)


def test_an_unchanged_acl_is_unchanged_and_a_new_member_changes_it(env):
    fake, c, http = env
    first = c.acl(http, S_PRIV, None)
    with pytest.raises(conn.Unchanged):
        c.acl(http, S_PRIV, first.etag)
    fake.cmembers[T1, PRIV]["value"].append(
        {
            "@odata.type": "#microsoft.graph.aadUserConversationMember",
            "roles": [],
            "userId": U["2"],
            "tenantId": TENANT,
        }
    )
    second = c.acl(http, S_PRIV, first.etag)
    assert second.etag != first.etag and prin("u", U["2"]) in second.readers
    with pytest.raises(conn.Unchanged):
        c.acl(http, S_GEN, c.acl(http, S_GEN, None).etag)


def test_an_acl_for_a_channel_that_is_not_listed_is_gone(env):
    fake, c, http = env
    fake.channels[T1]["value"] = [r for r in fake.channels[T1]["value"] if r["id"] != PRIV]
    c2, http2 = fresh(fake, http.run.clock)
    for scope in (
        S_PRIV,
        f"chan:{T1}:19:nosuch@thread.tacv2",
        S_PRIV.replace(T1, "x"),
        "garbage",
        None,
        5,
    ):
        with pytest.raises(NotFound):
            c2.acl(http2, scope, None)


def test_a_404_past_the_first_page_of_a_list_is_never_read_as_the_scope_being_gone(env, clock):
    fake, _, _ = env
    fake.page = 2
    fake.msgs += [msg(f"17000000002{n}", PRIV, "x") for n in range(5)]
    real = fake._list
    for tail, call in (
        ("/allMembers", lambda c, h: c.acl(h, S_PRIV, None)),
        ("/messages", lambda c, h: c.keys(h, S_PRIV)),
        ("/channels", lambda c, h: c.scopes(h)),
        ("/members", lambda c, h: c.members(h)),
    ):
        # the channel was just listed, then a later page of the list answers 404: not "gone"
        fake._list = lambda rows, path, q, t=tail: (
            (404, {}, b"{}") if (path.endswith(t) and "$skiptoken" in q) else real(rows, path, q)
        )
        fake.channels[T1]["value"] = (
            fake.channels[T1]["value"][:3] if tail != "/channels" else (fake.channels[T1]["value"])
        )
        c, http = fresh(fake, clock)
        with pytest.raises(SyncError) as e:
            call(c, http)
        assert e.value.reason == "listing_lost" and not isinstance(e.value, NotFound)


# ---- the group closure (X1) ----------------------------------------------------------------------


def test_the_closure_is_flat_users_of_teams_with_a_standard_channel_and_no_guests(env):
    fake, c, http = env
    # Alice owner, Bob member; the guest role, the disabled user, the other tenant, the mismatched
    # tenantId and the anonymous row are out
    assert c.members(http) == [(T1, U["1"]), (T1, U["2"]), (T2, U["3"])]
    assert all("transitiveMembers" not in p and "/groups/" not in p for _, _, p, _, _ in fake.calls)


def test_a_team_with_no_standard_channel_is_not_in_the_closure_and_is_not_read(env, clock):
    fake, _, _ = env
    fake.channels[T1]["value"] = [
        r for r in fake.channels[T1]["value"] if r["membershipType"] != "standard"
    ]
    c, http = fresh(fake, clock)
    assert c.members(http) == [(T2, U["3"])]
    assert not fake.calls_to(f"/v1.0/teams/{T1}/members")  # no ACL names `g:<T1>`: not fetched


def test_the_closure_is_whole_or_raises_and_a_gone_team_has_no_members(env, clock):
    fake, c, http = env
    fake.page = 1
    real = fake._list
    fake._list = lambda rows, path, q: (
        (500, {}, b"{}")
        if (path.endswith("/members") and "$skiptoken" in q)
        else real(rows, path, q)
    )
    with pytest.raises(Transient):
        c.members(http)
    fake._list = real
    c2, http2 = fresh(fake, clock)
    assert len(c2.members(http2)) == 3  # paged lists are read to the end
    fake.tmembers.pop(T2)
    fake.channels[T2] = {"value": fake.channels[T2]["value"]}
    c3, http3 = fresh(fake, clock)
    fake.status[f"/v1.0/teams/{T2}/members"] = 404
    assert c3.members(http3) == [(T1, U["1"]), (T1, U["2"])]


# ---- changes -------------------------------------------------------------------------------------


def test_one_round_reads_each_team_and_each_shared_channel(env, clock):
    fake, _, _ = env
    got, cur = drain(fake, clock)
    # a reply and its root are one change; a deleted root is a delete; a system event, a channel of
    # a type we do not read, and a message older than max_age_days are none
    assert keyed(got) == {
        K_GEN1: False,
        K_PRIV: False,
        K_GEN20: True,
        K_GEN80: False,
        K_SHARED: False,
        K_OPS: False,
    }
    assert all(
        c.scope == conn_teams.scope_of(m[1], m[2])
        for c in got
        if (m := conn_teams.KEY_RE.fullmatch(c.key))
    )
    assert not any("0050" in c.key or "0070" in c.key or "0040" in c.key for c in got)
    firsts = [c for c in fake.calls_to("/getAllMessages")]
    flt = firsts[0][3]["$filter"]
    assert "lastModifiedDateTime gt 2026-09-09T12:00:00.000Z" in flt
    assert "lastModifiedDateTime lt 2026-12-08T12:00:00.000Z" in flt
    assert json.loads(cur)["p"] == 0 and len(json.loads(cur)["s"]) == 3


def test_a_reply_changes_its_thread_and_a_deleted_reply_re_renders_it_not_deletes_it(env, clock):
    fake, _, _ = env
    fake.msgs = [m for m in fake.msgs if m["id"] not in ("1700000000001", "1700000000010")]
    got, _ = drain(fake, clock)  # only the replies are left upstream
    assert keyed(got)[K_GEN1] is False  # the reply 002 names root 001
    assert keyed(got)[K_PRIV] is False  # the deleted reply 011 names root 010: re-render, no delete


def test_a_deleted_root_wins_over_an_update_of_its_thread_in_one_page(env, clock):
    fake, _, _ = env
    fake.page = 0
    fake.msgs.append(msg("1700000000021", GEN, "late reply", reply="1700000000020"))
    got, _ = drain(fake, clock)
    assert keyed(got)[K_GEN20] is True


def test_the_next_window_starts_two_minutes_before_the_last_one_ended(env, clock):
    fake, _, _ = env
    _, cur = drain(fake, clock)
    clock.advance(minutes=5)
    fake.msgs.append(msg("1700000000090", GEN, "on the edge", mod="2026-12-08T11:59:00.000Z"))
    fake.msgs.append(msg("1700000000091", GEN, "before the edge", mod="2026-12-08T11:57:00.000Z"))
    got, cur2 = drain(fake, clock, cur)
    assert set(keyed(got)) == {thread_key(T1, GEN, "1700000000090")}  # read twice, never missed
    flt = [c for c in fake.calls_to("/getAllMessages")][-1][3]["$filter"]
    assert "gt 2026-12-08T11:58:00.000Z" in flt and "lt 2026-12-08T12:05:00.000Z" in flt
    assert json.loads(cur2)["s"][T1] == "2026-12-08T12:03:00.000Z"


def test_a_shared_channel_is_read_by_its_own_list_cut_to_the_window_and_sees_replies(env, clock):
    fake, _, _ = env
    got, cur = drain(fake, clock)
    assert K_SHARED in keyed(got)
    assert fake.calls_to(f"/channels/{SHARED}/messages")
    clock.advance(minutes=5)
    assert K_SHARED not in keyed(drain(fake, clock, cur)[0])  # old: not a change again
    fake.msgs.append(
        msg(
            "1700000000031",
            SHARED,
            "a new reply",
            reply="1700000000030",
            mod="2026-12-08T12:03:00.000Z",
            by=U["3"],
        )
    )
    assert K_SHARED in keyed(drain(fake, clock, cur)[0])  # the root is old, its reply is not
    fake.msgs[:] = [m for m in fake.msgs if m["id"] != "1700000000031"]
    fake.msgs[[m["id"] for m in fake.msgs].index("1700000000030")]["deletedDateTime"] = (
        "2026-12-04T09:30:00.000Z"
    )
    assert keyed(drain(fake, clock, cur)[0])[K_SHARED] is True  # a deleted root is a delete


def test_shared_channel_messages_that_also_appear_in_get_all_messages_make_one_change(env, clock):
    fake, _, _ = env
    fake.shared_in_all = True
    got, _ = drain(fake, clock)
    assert [c.key for c in got].count(K_SHARED) >= 1 and keyed(got)[K_SHARED] is False


def test_a_page_in_flight_resumes_from_the_cursor_in_a_new_turn(env, clock):
    fake, c, http = env
    fake.page = 2
    got, cur, more = c.changes(http, None, 50)
    assert more and json.loads(cur)["u"].startswith(f"https://{GRAPH}/v1.0/teams/{T1}/channels/")
    c2, http2 = fresh(fake, clock)
    c2.changes(http2, cur, 50)
    assert fake.calls_to("/getAllMessages")[-1][3]["$skiptoken"] == "2"
    assert (
        fake.calls_to("/getAllMessages")[-1][3]["$filter"]
        == (fake.calls_to("/getAllMessages")[0][3]["$filter"])
    )


def test_an_expired_link_starts_the_stream_over_and_a_corrupt_cursor_starts_the_round_over(
    env, clock
):
    fake, c, http = env
    fake.page = 2
    _, cur, _ = c.changes(http, None, 50)
    fake.expire_tokens = True
    c2, http2 = fresh(fake, clock)
    got, cur2, more = c2.changes(http2, cur, 50)
    assert got == [] and more and json.loads(cur2)["u"] == ""
    fake.expire_tokens = False
    for bad in (
        "not json",
        "[]",
        json.dumps({"p": "x", "s": 5, "u": 5, "w": 5}),
        json.dumps({"p": 99, "s": {"x": 1}, "u": "https://other.test/x", "w": ""}),
    ):
        c3, http3 = fresh(fake, clock)
        assert c3.changes(http3, bad, 50)[0] is not None
    assert not any(c[1] != GRAPH and c[1] != LOGIN for c in fake.calls)  # never off the Graph host


def test_a_stream_whose_first_page_keeps_answering_404_is_passed_not_retried(env, clock):
    fake, c, http = env
    gone = c._streams(http)[0][1]  # the first stream is a team stream
    real = fake._all_messages
    fake._all_messages = lambda team, path, q: (
        (404, {}, b"{}") if team == gone else real(team, path, q)
    )
    got, cur, more = c.changes(http, None, 50)
    st = json.loads(cur)
    assert got == [] and more and st["p"] == 1 and st["u"] == "" and gone not in st["s"]
    rest, _ = drain(fake, clock)  # the round ends and still reads every other stream
    assert rest


def test_a_cursor_link_to_another_host_is_refused_not_followed(env, clock):
    fake, c, http = env
    bad = json.dumps(
        {
            "p": 0,
            "s": {},
            "w": "2026-12-08T12:00:00.000Z",
            "u": "https://evil.test/v1.0/teams/x/channels/getAllMessages",
        }
    )
    with pytest.raises(SyncError) as e:
        c.changes(http, bad, 50)
    assert e.value.reason == "bad_host"
    assert not [c for c in fake.calls if c[1] == "evil.test"]


def test_no_team_means_no_changes_and_a_small_budget_is_fine(env, clock):
    fake, c, http = env
    fake.channels = {T1: {"value": []}, T2: {"value": []}}
    got, cur, more = c.changes(http, None, 1)
    assert got == [] and more is False and json.loads(cur)["p"] == 0


def test_a_message_of_a_channel_that_is_not_listed_or_with_a_bad_id_is_never_a_change(env, clock):
    fake, _, _ = env
    fake.msgs += [
        msg("1700000000100", "19:nosuch@thread.tacv2", "x"),
        msg("17000000001xx", GEN, "x"),
        msg("1700000000101", GEN, "x", team=T2),
    ]  # a message that names the wrong team
    got, _ = drain(fake, clock)
    assert all("nosuch" not in c.key and "1xx" not in c.key and "101" not in c.key for c in got)


# ---- one item ------------------------------------------------------------------------------------


def test_a_thread_is_its_root_and_replies_as_plain_text(env):
    fake, c, http = env
    it = c.text(http, K_GEN1)
    assert it.key == K_GEN1 and it.scope == S_GEN and it.kind == "thread"
    assert it.title.startswith("Launch plan for the gammateam rollout")
    assert "Alice: Launch plan" in it.body and "Bob please review" in it.body  # the mention stays
    assert "Bob: Reviewed, looks fine zetareply" in it.body
    assert "alert" not in it.body and "<" not in it.body  # script, attachment and tags are gone
    assert it.url.startswith("https://teams.microsoft.com/l/message/") and it.author == "Alice"
    assert it.origin == "member" and it.updated == "2026-12-01T10:00:00.000Z"


def test_a_deleted_reply_is_not_in_its_thread_and_the_subject_is_the_title(env):
    fake, c, http = env
    it = c.text(http, K_PRIV)
    assert it.title == "Payroll" and "quartzprivate" in it.body and "deletedwordxx" not in it.body
    assert it.updated == "2026-12-02T09:00:00.000Z"  # the deleted reply's time is not the item's


def test_a_guest_or_unknown_author_makes_an_external_thread(env):
    fake, c, http = env
    assert c.text(http, K_GEN80).origin == "external"
    fake.msgs.append(msg("1700000000110", GEN, "bot says hi"))
    fake.msgs[-1]["from"] = {"application": {"displayName": "A bot"}}
    assert c.text(http, thread_key(T1, GEN, "1700000000110")).origin == "external"


def test_what_is_no_thread_gives_none_and_a_missing_one_is_gone(env, clock):
    fake, c, http = env
    assert c.text(http, K_GEN20) is None  # a deleted root
    assert c.text(http, thread_key(T1, GEN, "1700000000040")) is None  # a system event
    assert c.text(http, thread_key(T1, GEN, "1700000000002")) is None  # a reply, not a root
    assert c.text(http, thread_key(T1, ODD, "1700000000050")) is None  # not a mirrored channel
    for bad in ("garbage", "thread:x:y:z", None, 5, S_GEN):
        assert c.text(http, bad) is None
    with pytest.raises(NotFound):
        c.text(http, thread_key(T1, GEN, "1700000009999"))


def test_html_without_text_and_hostile_markup_never_crash(env):
    fake, c, http = env
    fake.msgs.append(msg("1700000000120", GEN, ""))
    fake.msgs[-1]["body"] = {"contentType": "html", "content": "<attachment id='1'></attachment>"}
    fake.msgs.append(msg("1700000000121", GEN, ""))
    fake.msgs[-1]["body"] = {"contentType": "html", "content": "<p>un<b>closed &amp; <<<"}
    fake.msgs.append(msg("1700000000122", GEN, ""))
    fake.msgs[-1]["body"] = None
    assert c.text(http, thread_key(T1, GEN, "1700000000120")).title == "(no text)"
    assert "closed &" in c.text(http, thread_key(T1, GEN, "1700000000121")).body
    assert c.text(http, thread_key(T1, GEN, "1700000000122")).body == ""


# ---- reconcile listing ---------------------------------------------------------------------------


def test_keys_are_the_live_recent_roots_of_a_channel(env):
    fake, c, http = env
    assert c.keys(http, S_GEN) == sorted([K_GEN1, K_GEN80])  # not the tombstone, not June's
    assert c.keys(http, S_PRIV) == [K_PRIV] and c.keys(http, S_SHARED) == [K_SHARED]
    assert c.keys(http, S_OPS) == [K_OPS]
    fake.msgs.append(
        msg(
            "1700000000130",
            GEN,
            "a recent reply to June's root",
            reply="1700000000070",
            mod="2026-12-07T08:00:00.000Z",
        )
    )
    assert thread_key(T1, GEN, "1700000000070") in c.keys(http, S_GEN)  # old root, new reply


def test_keys_raise_on_a_listing_that_does_not_finish_and_name_a_gone_scope(env, clock):
    fake, c, http = env
    fake.page = 1
    real = fake._list
    fake._list = lambda rows, path, q: (
        (500, {}, b"{}") if "$skiptoken" in q else real(rows, path, q)
    )
    with pytest.raises(Transient):
        c.keys(http, S_GEN)
    fake._list = real
    for bad in (f"chan:{T1}:19:nosuch@thread.tacv2", "garbage", None):
        c2, http2 = fresh(fake, clock)
        with pytest.raises(NotFound):
            c2.keys(http2, bad)


# ---- identities ----------------------------------------------------------------------------------


def test_identities_are_enabled_members_of_a_verified_domain_and_never_a_guest(env):
    fake, c, http = env
    got = c.identities(http)
    assert (U["1"], "email", "alice@contoso.com") in got
    assert (U["2"], "email", "bob@contoso.com") in got  # no mail: the UPN
    assert all(e not in (U["4"], U["5"]) for e, _, _ in got)  # guest, disabled
    assert all(how == "email" and conn.EXT_RE.fullmatch(e) for e, how, _ in got)


# ---- no secret in a log, an error or a result ----------------------------------------------------


def test_no_key_or_token_reaches_a_log_an_error_or_a_result(env, caplog, clock):
    fake, c, http = env
    caplog.set_level(logging.DEBUG)
    seen = [
        repr(c.scopes(http)),
        repr(c.acl(http, S_PRIV, None)),
        repr(c.text(http, K_GEN1)),
        repr(c.members(http)),
        repr(c.keys(http, S_GEN)),
        repr(drain(fake, clock)),
    ]
    for path in (f"/v1.0/teams/{T1}/channels/{PRIV}/allMembers", f"/v1.0/teams/{T1}/members"):
        fake.status[path] = 502
        c2, http2 = fresh(fake, clock)
        for call in (
            lambda c=c2, h=http2: c.acl(h, S_PRIV, None),
            lambda c=c2, h=http2: c.members(h),
        ):
            try:
                call()
            except Exception as e:  # noqa: BLE001
                seen.append(f"{type(e).__name__} {e} {getattr(e, 'reason', '')}")
    text = caplog.text + " ".join(seen)
    assert not any(t in text for t in fake.issued)
    assert "upstream said" not in text and SECRET not in text
    assert "MII" not in text and KEY[:30].hex() not in text
