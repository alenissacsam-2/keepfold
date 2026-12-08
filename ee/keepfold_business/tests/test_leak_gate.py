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
    HR_PAGE,
    HR_REF,
    HR_SEES,
    NOT_SERVED,
    PREFIX,
    ControlFailed,
    Out,
    Probe,
    allow_everything,
    build_world,
    caller_of,
    catalog,
    check_control,
    leaked,
    leaks,
    queued,
    run_group,
    same_error,
    sign_in_both,
    tree_text,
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
    w = fake_catalog(monkeypatch,
                     Probe("p404", "mcp", lambda w, who: gone, sees=("hr_title",)),
                     Probe("p401", "mcp", lambda w, who: Out(401, "401\n", "401\n"), live=True),
                     Probe("pempty", "mcp", lambda w, who: Out(200, "200\n{}", "200\n{}"),
                           sees=("hr_body",)),
                     Probe("perr", "mcp", lambda w, who: Out(200, '200\n{"error": "x"}', ""),
                           live=True))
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

    w = fake_catalog(monkeypatch,
                     Probe("clean", "mcp", route(False), sees=("hr_title",)),
                     Probe("leak", "mcp", route(True), sees=("hr_title",)),
                     Probe("nothing_to_find", "mcp", lambda w, who: Out(404, "404\n", "404\n"),
                           uncontrolled="no allowed user by design"))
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
            assert (p.group == "not_served" or p.name.removeprefix("rest:").startswith("chats:")
                    or p.name == "web:POST /api/team/admin/forget"), p.name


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
    own = {p: w.client.get(f"/scim/v2{p}", headers={"Authorization": f"Bearer {raw}"})
           for p in ("/Users", "/Groups", "/ServiceProviderConfig", "/Schemas", "/ResourceTypes")}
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
    assert {n: o.status for n, o in run_group(web_world, "b", "not_served").items()
            if o.status != 404} == {}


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
    check_control("a patches @hr", queued(a.call("keepfold_patch", id=HR_REF,
                                                op="append_to_section", target="Notes",
                                                text="x")), live=True)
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
        assert same_error(o, b.call("keepfold_patch", id="@hr/no-such-page-zzz",
                                    op="append_to_section", target="Notes", text="x"),
                          ref, "@hr/no-such-page-zzz")


def test_after_the_probes_nothing_is_left_in_b_s_files_the_logs_home_or_the_audit(
        web_world, team_root, _no_real_home):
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
    for name, where in (("server logs", team_root / "server" / "logs"),
                        ("the home folder", _no_real_home),
                        ("the audit files", team_root / "server" / "audit")):
        assert leaks(tree_text(where)) == [], name
    assert leaks(str(audit.rows(team_root, {}, 0, 100_000))) == []
