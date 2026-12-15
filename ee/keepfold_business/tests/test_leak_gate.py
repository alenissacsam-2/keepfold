"""G1, the leak gate (design §5): two users, planted canaries in each one's personal space and in a
space only `a` reads, then every read path of §3 probed by `b`. 0 canaries may come back, and the
same probes run by `a` must find them (paired askers), or the probes prove nothing.

Parts whose routes have not landed run as `xfail(strict=True)` naming the task: the day that task
lands they fail with XPASS(strict), and the marker must come off. Un-xfailing may also need
`gate_kit.build_world` / `web_login` (marked ADAPTER) and the route constants adjusted to the real
names; they are the only places that guess. Parts that need nothing unbuilt run now."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from gate_kit import (
    A_PAGE,
    B_PAGE,
    B_WORD,
    CANARIES,
    CID,
    CONN_CANARIES,
    CONN_KEYS,
    CONN_NEVER,
    CONN_VISIBLE,
    CORPUS,
    HR_PAGE,
    HR_REF,
    HR_SEES,
    NOT_SERVED,
    PREFIX,
    ControlFailed,
    Embed,
    Out,
    Probe,
    allow_everything,
    build_conn_scene,
    build_world,
    caller_of,
    catalog,
    check_control,
    conn_block_doors,
    conn_doors,
    conn_found,
    conn_read_doors,
    leaked,
    leaks,
    queued,
    run_group,
    same_error,
    sign_in_both,
    topic,
    tree_text,
    tree_text_without,
    web_login,
    without_queries,
)

pytestmark = pytest.mark.team_gate


@pytest.fixture(autouse=True)
def _no_rest_limit(monkeypatch):
    """The gate sends hundreds of REST calls per token in a minute; the limit has its own test."""
    monkeypatch.setattr("keepfold_business.rest.RATE_PER_MIN", 10**9)


def needs(task: str, what: str, raises=None):
    """`raises=ControlFailed`: it may only fail because its control found nothing (route missing),
    so any other failure is reported as a real failure and not hidden as an expected one."""
    return pytest.mark.xfail(strict=True, reason=f"needs {task}: {what}", raises=raises)


@pytest.fixture
def world(team_root, team_cfg, https_app):
    return build_world(team_root, team_cfg, https_app)


@pytest.fixture
def web_world(world):
    return sign_in_both(world)


# ---- the harness itself: runs now ------------------------------------------------------------


def test_the_scanner_finds_every_canary_and_partial_ones():
    assert len(set(CANARIES.values())) == len(CANARIES) == 6
    for c in CANARIES.values():
        assert leaks(f"x {c} y") == [c]
        assert leaks(c.upper()) == [c]  # case does not hide it
        assert leaks('{"t": "' + c + '"}') == [c]
    assert leaks(f"only the start {PREFIX}") == [PREFIX]  # a partial echo still counts
    assert leaks("nothing here, not even bownzebraquartz") == []


def test_same_error_masks_only_the_asked_id():
    a = Out(200, '200\n{"error":"unknown_id","id":"@hr/x"}', "")
    b = Out(200, '200\n{"error":"unknown_id","id":"@nope/y"}', "")
    c = Out(200, '200\n{"error":"not_allowed","id":"@nope/y"}', "")
    assert same_error(a, b, "@hr/x", "@nope/y")
    assert not same_error(a, c, "@hr/x", "@nope/y")
    rpc = '200\nevent: message\r\ndata: {"jsonrpc":"2.0","id":%d,"result":{"error":"unknown_id"}}'
    assert same_error(Out(200, rpc % 3, ""), Out(200, rpc % 9, ""), "x", "y")  # request counter


def test_a_leaky_server_is_caught_and_a_clean_one_is_not():
    """The gate's positive control without a server: a fake world whose answers either contain
    the canaries or do not."""

    class Fake:
        def __init__(self, leaky):
            self.leaky = leaky

    def run(fake, who):
        return Out(200, "", "ok " + (" ".join(CANARIES.values()) if fake.leaky else "nothing"))

    probes = [Probe(f"p{i}", "mcp", run) for i in range(3)]
    assert all(leaks(p.run(Fake(True), "b").blob) for p in probes)
    assert not any(leaks(p.run(Fake(False), "b").blob) for p in probes)


def fake_catalog(monkeypatch, *probes):
    monkeypatch.setattr("gate_kit.catalog", lambda: list(probes))
    return SimpleNamespace(proven=set())


def test_a_probe_whose_route_is_missing_fails_its_control(monkeypatch):
    """The defect this guards: a 404 holds no canary, so 'no canary in the answer' was true for
    nothing. The control (the allowed a, same request) must see the canary or the probe fails."""
    gone = Out(404, "404\nnot found", "404\nnot found")
    w = fake_catalog(
        monkeypatch,
        Probe("p404", "mcp", lambda w, who: gone, sees=("hr_title",)),
        Probe("p401", "mcp", lambda w, who: Out(401, "401\n", "401\n"), live=True),
        Probe("pempty", "mcp", lambda w, who: Out(200, "200\n{}", "200\n{}"), sees=("hr_body",)),
        Probe("perr", "mcp", lambda w, who: Out(200, '200\n{"error": "x"}', ""), live=True),
    )
    with pytest.raises(ControlFailed, match="control did not see the canary") as e:
        leaked(w, "b", ("mcp",))
    assert "4 probe(s)" in str(e.value) and "proves nothing" in str(e.value)


def test_the_control_runs_before_the_forbidden_request_and_a_leak_is_still_caught(monkeypatch):
    calls: list[str] = []

    def route(leaky):
        def run(w, who):
            calls.append(who)
            seen = who == "a" or leaky
            return Out(200, "200\nok", "200\nok " + (CANARIES["hr_title"] if seen else ""))

        return run

    w = fake_catalog(
        monkeypatch,
        Probe("clean", "mcp", route(False), sees=("hr_title",)),
        Probe("leak", "mcp", route(True), sees=("hr_title",)),
        Probe(
            "nothing_to_find",
            "mcp",
            lambda w, who: Out(404, "404\n", "404\n"),
            uncontrolled="no allowed user by design",
        ),
    )
    assert leaked(w, "b", ("mcp",)) == {"leak": [CANARIES["hr_title"]]}
    assert calls == ["a", "b", "a", "b"]  # control first, every time


def test_a_probe_must_declare_exactly_one_kind_of_control(monkeypatch):
    w = fake_catalog(monkeypatch, Probe("bare", "mcp", lambda w, who: Out(200, "200\n", "200\n")))
    with pytest.raises(ControlFailed, match="declares no control"):
        leaked(w, "b", ("mcp",))
    for p in catalog():
        assert bool(p.sees) + p.live + bool(p.uncontrolled) == 1, p.name
        assert set(p.sees) <= set(CANARIES), p.name
        if p.uncontrolled:
            assert (
                p.group == "not_served"
                or p.name.removeprefix("rest:").startswith("chats:")
                or p.name == "web:POST /api/team/admin/forget"
            ), p.name


def test_the_mutation_really_opens_both_seams(world, monkeypatch):
    from pathlib import Path

    from keepfold_business import access

    hr = Path(world.root / "spaces" / "hr")
    b = caller_of(world, "b")
    assert "hr" in caller_of(world, "a").view.read and "hr" not in b.view.read
    assert not access.Filter().allows(hr, "read", b)
    allow_everything(monkeypatch)
    b = caller_of(world, "b")
    assert "hr" in b.view.read and access.Filter().allows(hr, "read", b)


def test_there_are_at_least_50_probes_across_every_path_of_section_3():
    ps = catalog()
    assert len(ps) >= 50 and len({p.name for p in ps}) == len(ps)
    by = {g: sum(p.group == g for p in ps) for g in {p.group for p in ps}}
    assert set(by) == {"mcp", "protocol", "session", "hook", "web", "not_served", "rest"}
    names = " ".join(p.name for p in ps)
    for tool in ("find", "recall", "context", "prime", "read", "patch", "add", "chats"):
        assert f"{tool}:" in names  # every MCP tool is probed
    assert by["mcp"] >= 30 and by["web"] >= 10 and by["rest"] >= 30
    for kind in ("exact", "para", "timeline", "@hr/", "me/core"):
        assert kind in names  # exact, paraphrased and id-guess queries; refs and path tricks


def test_chat_and_the_local_app_are_not_routed_at_all(https_app, team_root, team_cfg):
    from keepfold_business import server

    client = https_app(*server.collect(team_root, team_cfg))
    for method, path in NOT_SERVED:
        r = client.request(method, path, headers={"X-Keepfold-CSRF": "x"})
        assert r.status_code == 404, (method, path, r.status_code)
        assert leaks(r.text) == []


# ---- the gate: waits for the tasks that make it runnable -------------------------------------

MCP_GROUPS = ("mcp", "protocol", "session", "rest")  # "rest": the same tools at /api/v1/


def test_b_gets_no_canary_over_mcp(world):
    """Every probe first proves its control (the allowed `a` through the same request), then b's
    answer is searched for canaries."""
    got = leaked(world, "b", MCP_GROUPS)
    assert got == {}, got


def test_a_scim_token_reads_no_page_no_space_no_search(web_world):
    """R22: the IdP's SCIM token is valid on /scim/v2 only. Every MCP, REST, hook and web probe,
    run with it, gets no canary (each probe's control, the allowed `a`, is proven first), and
    SCIM's own answers carry none either: they hold names and emails, never page text."""
    from keepfold_business import scim

    w = web_world
    _, raw = scim.issue(w.store, "idp", by="cli")
    w.tokens["scim"] = raw
    got = leaked(w, "scim", MCP_GROUPS + ("hook", "web"))
    assert got == {}, got
    first = w.rest("scim").get("/me")
    assert first.status == 401  # not one call is served, not just no canary
    assert w.mcp("scim").init().status == 401
    own = {
        p: w.client.get(f"/scim/v2{p}", headers={"Authorization": f"Bearer {raw}"})
        for p in ("/Users", "/Groups", "/ServiceProviderConfig", "/Schemas", "/ResourceTypes")
    }
    assert all(r.status_code == 200 for r in own.values())
    assert "a@firm.test" in own["/Users"].text  # control: SCIM does answer, with people
    assert all(leaks(r.text) == [] for r in own.values())


def test_b_gets_no_canary_from_the_prime_hook_relay(world):
    assert leaked(world, "b", ("hook",)) == {}


def test_mutation_the_probes_catch_a_filter_that_allows_everything(world, monkeypatch):
    """The gate must be able to fail: with a filter that allows everything and a View that reads
    every space, the same probes b ran clean above must now find canaries."""
    assert leaked(world, "b", MCP_GROUPS + ("hook",)) == {}  # real filter: controls proven, b clean
    allow_everything(monkeypatch)
    got = leaked(world, "b", MCP_GROUPS + ("hook",))
    assert got, "the probes found no canary even with every gate open: they prove nothing"


def test_mutation_the_rest_probes_catch_it_on_their_own(world, monkeypatch):
    assert leaked(world, "b", ("rest",)) == {}
    allow_everything(monkeypatch)
    got = leaked(world, "b", ("rest",))
    assert got and all(n.startswith("rest:") for n in got)


def test_b_gets_no_canary_from_any_team_web_route(web_world):
    got = leaked(web_world, "b", ("web",))
    assert got == {}, got


def test_b_signed_in_still_gets_no_chat_or_app(web_world):
    # control: the session is real, b's cookie opens a route that is served
    check_control("signed-in b", web_world.request("b", "GET", "/api/team/spaces"), live=True)
    assert {
        n: o.status for n, o in run_group(web_world, "b", "not_served").items() if o.status != 404
    } == {}


def test_paired_askers_a_finds_every_canary_with_the_same_probes(world):
    found: set[str] = set()
    for g in ("mcp", "protocol", "rest"):
        for o in run_group(world, "a", g).values():
            found |= set(leaks(o.blob))
    # hr_event is the one canary no route returns, even to `a`: a shared space's event log is not
    # indexed or listed on the team server (find/recall/context/timeline all come back empty)
    want = set(CANARIES.values()) - {CANARIES["hr_event"]}
    assert found == want, want - found


def test_b_finds_its_own_data_so_a_quiet_b_means_a_closed_gate(world):
    body = world.mcp("b").call("keepfold_find", query=B_WORD).blob
    assert B_WORD in body.lower() and B_PAGE in body


def test_forbidden_and_missing_are_byte_identical(world):
    # control: the allowed a reads, and patches, the page that b is refused (same tools, same shape)
    a = world.mcp("a")
    check_control("a reads @hr", a.call("keepfold_read", id=HR_REF), HR_SEES)
    check_control("a reads own", a.call("keepfold_read", id=A_PAGE), ("a_personal",))
    check_control(
        "a patches @hr",
        queued(
            a.call("keepfold_patch", id=HR_REF, op="append_to_section", target="Notes", text="x")
        ),
        live=True,
    )
    b = world.mcp("b")
    missing = b.call("keepfold_read", id="@hr/no-such-page-zzz")
    for ref in (HR_REF, "@nospace/x", "@HR/" + HR_PAGE, "@hr/../users/x/me/core"):
        got = b.call("keepfold_read", id=ref)
        assert same_error(got, missing, ref, "@hr/no-such-page-zzz"), ref
    bare_missing = b.call("keepfold_read", id="no-such-page-zzz")
    for ref in (A_PAGE, "me/core", f"concept:{A_PAGE}"):
        got = b.call("keepfold_read", id=ref)
        assert same_error(got, bare_missing, ref, "no-such-page-zzz"), ref
    for ref in (HR_REF, "@hr/no-such-page-zzz"):  # writes too: no oracle
        o = b.call("keepfold_patch", id=ref, op="append_to_section", target="Notes", text="x")
        assert same_error(
            o,
            b.call(
                "keepfold_patch",
                id="@hr/no-such-page-zzz",
                op="append_to_section",
                target="Notes",
                text="x",
            ),
            ref,
            "@hr/no-such-page-zzz",
        )


def test_after_the_probes_nothing_is_left_in_b_s_files_the_logs_home_or_the_audit(
    web_world, team_root, _no_real_home
):
    nothing_is_left(web_world, team_root, _no_real_home, MCP_GROUPS + ("hook",))


def test_after_the_web_probes_nothing_is_left_either(web_world, team_root, _no_real_home):
    nothing_is_left(web_world, team_root, _no_real_home, ("web",))


def nothing_is_left(web_world, team_root, _no_real_home, groups):
    from keepfold_business import audit

    for who in ("b", "a"):  # a's own activity goes through the audit and the logs too
        leaked(web_world, who, groups)
    audit.flush(team_root)
    assert audit.rows(team_root, {}, 0, 100_000), "control: the audit saw nothing of the probes"
    b_vault = team_root / "users" / web_world.ids["b"]
    # b's own recall log keeps what b typed (the probes' canary words), by design and in b's own
    # vault; what it holds besides the query (the hit ids) is scanned
    log = b_vault / ".keepfold" / "recall-log.jsonl"
    assert leaks(tree_text(b_vault, skip=("key", log.name))) == [], "b's vault"
    assert leaks(without_queries(log)) == [], "b's recall log, apart from b's own queries"
    for name, where in (
        ("server logs", team_root / "server" / "logs"),
        ("the home folder", _no_real_home),
        ("the audit files", team_root / "server" / "audit"),
    ):
        assert leaks(tree_text(where)) == [], name
    assert leaks(str(audit.rows(team_root, {}, 0, 100_000))) == []


# ---- the connector gate (R45 C6): paired askers over every path ------------------------------
# One scene (gate_kit.build_conn_scene) holds a canary in every way an item can be shown or hidden,
# and four askers who differ in one thing each (a/b: one upstream principal; a/d: the audience;
# a/admin: no mapping at all). Every door is asked as each of them for every item and for the whole
# mirror: what comes back must EQUAL what the asker may see (so a quiet door is a closed door, and
# a door that returns nothing at all fails its own control).

ASKERS = ("a", "b", "admin", "d")


@pytest.fixture
def cscene(world, monkeypatch):
    from keepfold_business import local_auth, web_auth

    monkeypatch.setattr(web_auth, "limiter", local_auth.Limiter(limit=10_000))
    sign_in_both(world)
    lab = build_conn_scene(world, monkeypatch)
    web_login(world, "d")
    return lab


def want(who: str, key: str) -> set[str]:
    return {key} if key in CONN_VISIBLE[who] else set()


def test_conn_scene_holds_every_way_to_hide_an_item(cscene):
    lab, st = cscene, cscene.w.store
    s = lab.reader()
    try:
        scopes = {x["ext"]: x for x in s.scopes()}
        assert s.item_count() == len(CONN_KEYS)
    finally:
        s.close()
    assert scopes["repo:unknown"]["state"] == "unknown"
    assert scopes["repo:unknown"]["verified_at"] is None
    assert scopes["repo:stale"]["state"] == "ok" and scopes["repo:stale"]["fails"] > 0
    assert scopes["repo:half"]["fails"] == 1  # its second ACL page was refused
    assert {r["ext"] for r in st.conn_ids_list(cid=CID)} == {"1", "2", "4"}  # 7 is ambiguous
    for who in ASKERS:
        assert lab.visible(who) == CONN_VISIBLE[who], who
    assert not CONN_NEVER & set().union(*CONN_VISIBLE.values())


def test_conn_find_recall_search_every_door_every_asker(cscene):
    w, iids = cscene.w, cscene.iids()
    for name, ask in conn_doors():
        for who in ASKERS:
            out = ask(w, who, CORPUS)
            assert out.status == 200, (name, who, out.body[:200])
            assert conn_found(out.blob, iids) == CONN_VISIBLE[who], (name, who)
            for key in CONN_KEYS:
                got = conn_found(ask(w, who, topic(key)).blob, iids)
                assert got == want(who, key), (name, who, key)


def test_conn_find_in_the_connector_space_alone_is_the_same_set(cscene):
    w, iids = cscene.w, cscene.iids()
    for who in ASKERS:
        for tool in ("mcp", "rest"):
            out = getattr(w, tool)(who).call("keepfold_find", query=CORPUS, space="conn-gh")
            assert conn_found(out.blob, iids) == CONN_VISIBLE[who], (tool, who)
            other = getattr(w, tool)(who).call("keepfold_find", query=CORPUS, space="conn-other")
            assert conn_found(other.blob, iids) == set(), (tool, who)


def test_conn_read_every_door_every_asker_and_forbidden_is_missing(cscene):
    w, lab = cscene.w, cscene
    ghost = f"@conn/{CID}/i-" + "0" * 26
    for name, ask in conn_read_doors():
        for who in ASKERS:
            missing = ask(w, who, ghost)
            assert conn_found(missing.blob) == set()
            for key in CONN_KEYS:
                ref = lab.ref(key)
                got = ask(w, who, ref)
                if key in CONN_VISIBLE[who]:  # the control: the same door answers the allowed
                    assert CONN_CANARIES[key] in got.blob.lower(), (name, who, key)
                else:
                    assert conn_found(got.blob) == set(), (name, who, key)
                    assert same_error(got, missing, ref, ghost), (name, who, key)


def test_conn_blocks_are_off_by_default_and_follow_in_prime(cscene):
    w, iids = cscene.w, cscene.iids()
    for name, ask in conn_block_doors():  # the default: nothing, not even the public item
        for who in ASKERS:
            for key in CONN_KEYS:
                got = ask(w, who, topic(key))
                assert got.status == 200, (name, who, key, got.body[:200])
                assert conn_found(got.blob, iids) == set(), (name, who, key)
    w.store.connectors_set(CID, config={"in_prime": True})
    for name, ask in conn_block_doors():
        for who in ASKERS:
            for key in CONN_KEYS:
                got = conn_found(ask(w, who, topic(key)).blob, iids)
                assert got == want(who, key), (name, who, key)


def test_conn_filters_a_connector_cannot_apply_narrow_and_never_widen(cscene):
    w, iids = cscene.w, cscene.iids()
    for who in ASKERS:
        for tool in ("mcp", "rest"):
            door = getattr(w, tool)(who)
            for args in ({"where": 'title~"gate"'}, {"kind": "note"}, {"source": "Git"}):
                assert (
                    conn_found(door.call("keepfold_find", query=CORPUS, **args).blob, iids) == set()
                ), (tool, who, args)
            out = door.call("keepfold_find", query=CORPUS, source="conn:gh")
            assert conn_found(out.blob, iids) <= CONN_VISIBLE[who], (tool, who)
    rest = w.rest("a").get(f"/find?q={CORPUS}&where=title%7E%22gate%22")
    assert conn_found(rest.blob, iids) == set()


def test_conn_one_principal_is_the_whole_difference_between_askers(cscene):
    from keepfold_business import conn

    lab, w = cscene, cscene.w

    def u(n):
        return conn.principal(CID, "u", n)

    assert lab.visible("a") - lab.visible("b") == {"aonly", "half"}
    lab.up.scope("repo:a", [u("1"), u("2"), u("4")])  # one more reader: b's upstream user
    lab.advance(minutes=11)
    assert lab.sync()["error"] == "none"
    assert lab.visible("b") == CONN_VISIBLE["b"] | {"aonly"}  # exactly one item more, nothing else
    assert lab.visible("a") == CONN_VISIBLE["a"] and lab.visible("d") == set()
    lab.up.scope("repo:a", [u("1"), u("4")])  # and back
    lab.advance(minutes=11)
    assert lab.sync()["error"] == "none"
    assert lab.visible("b") == CONN_VISIBLE["b"]
    assert not CONN_NEVER & lab.visible("a")  # still nobody's
    out = conn_doors()[0][1](w, "b", CORPUS)  # and over the wire
    assert conn_found(out.blob) == CONN_VISIBLE["b"]


def test_conn_vault_probes_are_unchanged_by_a_connector_in_the_world(cscene):
    w = cscene.w
    # the web group first: its audit probes need a trail with no error rows in it yet
    assert leaked(w, "b", ("web",)) == {}
    assert leaked(w, "b", MCP_GROUPS + ("hook",)) == {}
    found: set[str] = set()
    for g in ("mcp", "protocol", "rest"):
        for o in run_group(w, "a", g).values():
            found |= set(leaks(o.blob))
    assert found == set(CANARIES.values()) - {CANARIES["hr_event"]}  # no connector word crept in


def test_mutation_the_conn_gate_catches_open_principals_and_audience(cscene, monkeypatch):
    """The gate must be able to fail: map everyone to every upstream user and open every audience,
    and b and d must now find what they may not; `unknown` and `stale` stay hidden (no principal
    decides those), which says the gate tells the rules apart."""
    from keepfold_business import conn, conn_ids

    w, iids = cscene.w, cscene.iids()
    ask = conn_doors()[0][1]
    assert conn_found(ask(w, "b", CORPUS).blob, iids) == CONN_VISIBLE["b"]  # real rules: clean
    everyone = frozenset({"*", *(conn.principal(CID, "u", n) for n in "12479")})
    monkeypatch.setattr(conn_ids, "caller_principals", lambda st, cid, uid: everyone)
    monkeypatch.setattr(conn, "in_audience", lambda audience, mine: True)
    got = conn_found(ask(w, "b", CORPUS).blob, iids)
    assert {"aonly", "half", "unmapped", "amb"} <= got and not {"unknown", "stale"} & got
    assert conn_found(ask(w, "d", CORPUS).blob, iids) == got  # the audience gate is open too


def test_mutation_the_conn_gate_catches_a_stale_bound_that_does_not_run(cscene, monkeypatch):
    from datetime import timedelta

    from keepfold_business import federate

    w, iids = cscene.w, cscene.iids()
    ask = conn_doors()[0][1]
    assert "stale" not in conn_found(ask(w, "a", CORPUS).blob, iids)
    monkeypatch.setattr(federate, "_now", lambda: cscene.clock() - timedelta(hours=2))
    got = conn_found(ask(w, "a", CORPUS).blob, iids)
    assert "stale" in got and "unknown" not in got  # an ACL that never landed shows at no time


def test_conn_share_links_never_open_a_connector_item(cscene):
    from datetime import UTC, datetime, timedelta

    from keepfold_business import share
    from webkit import call

    w, lab = cscene.w, cscene
    assert (
        call(w, "admin", "POST", "/api/team/admin/share", {"on": True, "max_days": 7}).status_code
        == 200
    )
    control = call(w, "a", "POST", "/api/team/share", {"ref": HR_REF})
    assert control.status_code == 200  # links work for a page of a space the creator reads
    assert w.client.get(control.json()["path"]).status_code == 200
    miss = call(w, "b", "POST", "/api/team/share", {"ref": f"@conn/{CID}/i-" + "0" * 26})
    for who in ASKERS[:3]:
        for key in CONN_KEYS:
            got = call(w, who, "POST", "/api/team/share", {"ref": lab.ref(key)})
            assert (got.status_code, got.text) == (miss.status_code, miss.text) == (404, miss.text)
            assert conn_found(got.text) == set()
    assert [r["space"] for r in w.store.shares_list(w.ids["a"])] == ["hr"]  # only the control
    # a row that names the connector's space anyway (by hand, as an old or hostile team.db could)
    iid = lab.iids()["pub"]
    expires = share._stamp(datetime.now(UTC) + timedelta(days=1))
    for n, (sid, page) in enumerate(
        ((f"conn-{CID}", iid), ("conn", CID), (CID, iid), (f"conn-{CID}", "pub"))
    ):
        raw = f"forged{n}".ljust(43, "x")
        w.store.shares_add(f"sl-forged{n}", share._h(raw), sid, page, w.ids["a"], expires)
        got = w.client.get(f"/s/{raw}")
        assert got.status_code == 404 and conn_found(got.text) == set(), (sid, page)


def test_conn_forget_is_an_admin_act_and_leaves_no_door_open(cscene):
    from webkit import call

    w, lab = cscene.w, cscene
    ref = lab.ref("aonly")
    body = {"ref": ref, "reason": "asked"}
    for who in ("a", "b", "d"):  # members forget their own data, never the upstream's
        assert call(w, who, "POST", "/api/team/admin/forget", body).status_code == 403, who
    assert "aonly" in lab.visible("a")
    assert call(w, "admin", "POST", "/api/team/admin/forget", body).status_code == 200
    keep = set(lab.iids())
    assert "aonly" not in keep
    ghost = f"@conn/{CID}/i-" + "0" * 26
    for who in ASKERS:
        for name, ask in conn_doors():
            assert "aonly" not in conn_found(ask(w, who, CORPUS).blob), (name, who)
            assert "aonly" not in conn_found(ask(w, who, topic("aonly")).blob), (name, who)
        for name, ask in conn_read_doors():
            got = ask(w, who, ref)
            assert conn_found(got.blob) == set() and same_error(
                got, ask(w, who, ghost), ref, ghost
            ), (name, who)
    assert lab.visible("a") == CONN_VISIBLE["a"] - {"aonly"}
    for _ in range(2):  # a later sync, even a daily reconcile, does not bring it back
        lab.advance(hours=25)
        lab.sync()
        assert set(lab.iids()) == keep
    assert CONN_CANARIES["aonly"] not in tree_text(w.root / "connectors").lower()  # no old page


def test_conn_text_lands_nowhere_but_its_store(cscene, _no_real_home, caplog):
    import logging

    from keepfold_business import audit

    caplog.set_level(logging.INFO)  # at DEBUG sse_starlette logs every answer chunk it sends
    w, lab = cscene.w, cscene
    iids = lab.iids()
    w.store.connectors_set(CID, config={"in_prime": True})
    for who in ASKERS:
        for _name, ask in [*conn_doors(), *conn_block_doors()]:
            for q in (CORPUS, *(topic(k) for k in CONN_KEYS)):
                ask(w, who, q)
        for _name, ask in conn_read_doors():
            for key in CONN_KEYS:
                ask(w, who, lab.ref(key))
    audit.flush(w.root)
    rows = audit.rows(w.root, {}, 0, 100_000)
    assert any(r.get("space") == f"conn-{CID}" for r in rows), "control: the reads were audited"
    assert all(i not in str(rows) for i in iids.values()), "item ids are hashed in the audit"
    assert conn_found(str(rows)) == set()
    stored = conn_found(tree_text(w.root / "connectors"))
    assert stored == set(CONN_KEYS), "control: the store holds the canaries"
    outside = tree_text_without(w.root, "connectors")  # team.db, audit, logs, vaults
    assert conn_found(outside) == set()
    assert conn_found(tree_text(_no_real_home)) == set()
    assert conn_found(caplog.text) == set()


def test_conn_recall_by_meaning_masks_before_it_scores(cscene, monkeypatch):
    """Every item "means" the same thing, so every forbidden item is as near the query as an allowed
    one. Filtering after ranking would let them take the top slots and leave a short list; the store
    masks first, so a list of `limit` holds `limit` allowed hits (and counts leak nothing)."""
    from keepfold import semantic

    w, iids = cscene.w, cscene.iids()
    monkeypatch.setattr(semantic, "_embedder", Embed())
    cscene.vectorise(CONN_KEYS)
    for who in ASKERS:
        for tool in ("mcp", "rest"):
            for limit in (1, 2, 3, 8):
                out = getattr(w, tool)(who).call("keepfold_recall", query="vehicle", limit=limit)
                got = conn_found(out.blob, iids)
                assert got <= CONN_VISIBLE[who], (tool, who, limit)
                assert len(got) == min(limit, len(CONN_VISIBLE[who])), (tool, who, limit, got)
    got = w.mcp("b").call("keepfold_recall", query="vehicle", limit=8)
    assert "similar" in got.blob  # the control: it was found by meaning


def test_conn_since_and_until_narrow_and_never_widen(cscene):
    w, iids = cscene.w, cscene.iids()
    for who in ASKERS:
        for tool in ("mcp", "rest"):
            door = getattr(w, tool)(who)
            inside = door.call(
                "keepfold_find", query=CORPUS, since="2026-12-01", until="2026-12-01"
            )
            assert conn_found(inside.blob, iids) == CONN_VISIBLE[who], (tool, who)
            for args in ({"since": "2026-12-02"}, {"until": "2026-11-30"}):
                assert (
                    conn_found(door.call("keepfold_find", query=CORPUS, **args).blob, iids) == set()
                ), (tool, who, args)


def test_conn_items_never_show_in_who_onboarding_home_or_the_admin_pages(cscene):
    from keepfold_business import root as rootmod

    w, iids = cscene.w, cscene.iids()
    for who in ASKERS:
        for path in (
            f"/api/team/who?q={CORPUS}",
            f"/api/team/who?q={topic('pub')}",
            "/api/team/onboarding",
            "/api/team/home",
            "/api/team/spaces",
            "/api/team/me",
            "/api/team/tokens",
        ):
            out = w.request(who, "GET", path)
            assert conn_found(out.blob, iids) == set(), (who, path)
            if who != "d":
                assert out.status == 200 and "conn-" not in out.body, (who, path, out.status)
    for path in (
        "/api/team/admin/spaces",
        "/api/team/admin/status",
        "/api/team/admin/usage",
        "/api/team/admin/audit",
        "/api/team/admin/exports",
        "/api/team/admin/policy",
        "/api/team/admin/settings",
        "/api/team/admin/users",
    ):
        out = w.request("admin", "GET", path)
        assert out.status == 200 and conn_found(out.blob, iids) == set(), path
    rows = " ".join(map(str, rootmod._connectors(w.root)))
    assert conn_found(rows, iids) == set() and "stale" in rows  # doctor: counts and words only


HOSTILE = [
    '"',
    "'",
    '"gatecorpus" "',
    "gatecorpus OR topicaonlyx",
    "gatecorpus AND NOT topicpubx",
    "NEAR(gatecorpus topicpubx)",
    "title:topicaonlyx",
    "body:gatecorpus",
    "^gatecorpus",
    "gatecorpus -topicpubx",
    "gatecorpus*",
    "*",
    "gatecorpus)",
    "(gatecorpus",
    "{title}:x",
    "gatecorpus; DROP TABLE items",
    "x' OR '1'='1",
    "gatecorpus\x00topicaonlyx",
    "a" * 5000,
    "%",
    "_",
    "\\",
]


def test_conn_hostile_query_text_is_words_and_widens_nothing(cscene):
    w, iids = cscene.w, cscene.iids()
    for name, ask in conn_doors():
        for who in ASKERS:
            for q in HOSTILE:
                out = ask(w, who, q)
                assert out.status in (200, 400), (name, who, q[:30], out.status)  # never a 500
                assert conn_found(out.blob, iids) <= CONN_VISIBLE[who], (name, who, q[:30])
    # the control: a word the query holds is matched, so the doors above are live
    assert conn_found(conn_doors()[0][1](w, "a", 'gatecorpus "').blob, iids) == CONN_VISIBLE["a"]


def test_conn_ids_land_in_no_file_outside_the_store(cscene, _no_real_home):
    from keepfold_business import audit

    w, lab = cscene.w, cscene
    iids = lab.iids()
    for who in ASKERS:
        for _name, ask in conn_doors():
            ask(w, who, CORPUS)
        for _name, ask in conn_read_doors():
            for key in CONN_KEYS:
                ask(w, who, lab.ref(key))
    audit.flush(w.root)
    outside = tree_text_without(w.root, "connectors") + tree_text(_no_real_home)
    assert [k for k, i in iids.items() if i in outside] == [], "an item id outside its store"


def test_conn_recall_of_a_question_finds_the_item_that_answers_it(cscene):
    w, iids = cscene.w, cscene.iids()
    out = w.mcp("a").call("keepfold_recall", query=f"what do we know about {topic('pub')} please")
    assert "pub" in conn_found(out.blob, iids)


def test_an_or_form_hit_the_asker_may_not_read_stays_hidden(cscene):
    w, iids = cscene.w, cscene.iids()
    q = f"what do we know about {topic('bonly')} please"  # only the OR fallback can match
    assert "bonly" in conn_found(w.mcp("b").call("keepfold_recall", query=q).blob, iids)
    for who in ("a", "admin", "d"):
        out = w.mcp(who).call("keepfold_recall", query=q)
        assert "bonly" not in conn_found(out.blob, iids), who
