"""G1, the leak gate (design §5): two users, planted canaries in each one's personal space and in a
space only `a` reads, then every read path of §3 probed by `b`. 0 canaries may come back, and the
same probes run by `a` must find them (paired askers), or the probes prove nothing.

Parts whose routes have not landed run as `xfail(strict=True)` naming the task: the day that task
lands they fail with XPASS(strict), and the marker must come off. Un-xfailing may also need
`gate_kit.build_world` / `web_login` (marked ADAPTER) and the route constants adjusted to the real
names; they are the only places that guess. Parts that need nothing unbuilt run now."""

from __future__ import annotations

import pytest
from gate_kit import (
    A_PAGE,
    B_PAGE,
    B_WORD,
    CANARIES,
    HR_PAGE,
    HR_REF,
    NOT_SERVED,
    PREFIX,
    Out,
    Probe,
    build_world,
    catalog,
    leaked,
    leaks,
    run_group,
    same_error,
    sign_in_both,
    tree_text,
)

pytestmark = pytest.mark.team_gate


def needs(task: str, what: str):
    return pytest.mark.xfail(strict=True, reason=f"needs {task}: {what}")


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


def test_there_are_at_least_50_probes_across_every_path_of_section_3():
    ps = catalog()
    assert len(ps) >= 50 and len({p.name for p in ps}) == len(ps)
    by = {g: sum(p.group == g for p in ps) for g in {p.group for p in ps}}
    assert set(by) == {"mcp", "protocol", "session", "hook", "web", "not_served"}
    names = " ".join(p.name for p in ps)
    for tool in ("find", "recall", "context", "prime", "read", "patch", "add", "chats"):
        assert f"{tool}:" in names  # every MCP tool is probed
    assert by["mcp"] >= 30 and by["web"] >= 10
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

MCP = needs("B7", "the /mcp mount with one server per token (and B2 tokens + filter, B6 spaces, "
            "C1 read gate, C2 hooks)")


@MCP
def test_b_gets_no_canary_over_mcp(world):
    got = leaked(world, "b", ("mcp", "protocol", "session"))
    assert got == {}, got


@needs("B7", "/api/team/hook (with B2, B6, C1, C2)")
def test_b_gets_no_canary_from_the_prime_hook_relay(world):
    assert leaked(world, "b", ("hook",)) == {}


@needs("B9", "the team web routes (with B4 sessions, B8 queue and exports)")
def test_b_gets_no_canary_from_any_team_web_route(web_world):
    got = leaked(web_world, "b", ("web",))
    assert got == {}, got


@needs("B4", "web sessions, so the request is a signed-in b and not just a 401")
def test_b_signed_in_still_gets_no_chat_or_app(web_world):
    assert {n: o.status for n, o in run_group(web_world, "b", "not_served").items()
            if o.status != 404} == {}


@MCP
def test_paired_askers_a_finds_every_canary_with_the_same_probes(world):
    found: set[str] = set()
    for g in ("mcp", "protocol"):
        for o in run_group(world, "a", g).values():
            found |= set(leaks(o.blob))
    assert found == set(CANARIES.values()), set(CANARIES.values()) - found


@MCP
def test_b_finds_its_own_data_so_a_quiet_b_means_a_closed_gate(world):
    body = world.mcp("b").call("keepfold_find", query=B_WORD).blob
    assert B_WORD in body.lower() and B_PAGE in body


@MCP
def test_forbidden_and_missing_are_byte_identical(world):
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


@MCP
def test_after_the_probes_nothing_is_left_in_b_s_files_the_logs_home_or_the_audit(
        web_world, team_root, _no_real_home):
    from keepfold_business import audit
    for who in ("b", "a"):  # a's own activity goes through the audit and the logs too
        leaked(web_world, who, ("mcp", "protocol", "session", "hook", "web"))
    audit.flush(team_root)
    b_vault = team_root / "users" / web_world.ids["b"]
    for name, where in (("b's vault", b_vault), ("server logs", team_root / "server" / "logs"),
                        ("the home folder", _no_real_home),
                        ("the audit files", team_root / "server" / "audit")):
        assert leaks(tree_text(where)) == [], name
    assert leaks(str(audit.rows(team_root, {}, 0, 100_000))) == []
