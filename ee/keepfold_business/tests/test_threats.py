"""One proof test per threat of design §4, plus t11. They are written by the task that does
not write the access code, against the §9 signatures. A test whose subject has not landed is
`xfail(strict=True)` naming the task: the day it lands the test fails with XPASS(strict) and the
marker must come off (the adapter lines in gate_kit.py may need the real names then).

t2's allowlist half and t11 need nothing unbuilt, so they run now."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
import zipfile

import home_scan
import pytest
from gate_kit import (
    A_PAGE,
    B_PAGE,
    CANARIES,
    HR_PAGE,
    HR_REF,
    HR_SEES,
    PREFIX,
    Mcp,
    build_world,
    caller_of,
    check_control,
    leaks,
    plant,
    queued,
    refused,
    same_error,
    sign_in_both,
    tree_text,
)
from keepfold_business import access, federate, spaces
from test_federate import HR_CANARY, acting
from test_federate import w as federate_world  # noqa: F401  (the fixture, under its own name)

from keepfold import seams
from keepfold._proc import NO_WINDOW
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.vault import Vault, VaultError

pytestmark = pytest.mark.team_gate


def needs(task: str, what: str, raises=None):
    """`raises=ControlFailed`: the test may only fail because its control found nothing (route
    missing); any other failure is reported as a failure, not hidden as an expected one."""
    return pytest.mark.xfail(strict=True, reason=f"needs {task}: {what}", raises=raises)


@pytest.fixture
def world(team_root, team_cfg, https_app):
    return build_world(team_root, team_cfg, https_app)


@pytest.fixture
def web_world(world):
    return sign_in_both(world)



def payload(out) -> dict:
    """The JSON-RPC message in a response, plain JSON or one SSE `data:` line."""
    text = out.body.split("\n", 1)[1]
    for line in text.splitlines():
        line = line.removeprefix("data:").strip()
        if line.startswith("{"):
            return json.loads(line)
    return {}


# ---- t1: ids and paths in tool input ---------------------------------------------------------

def test_t1_ids_cannot_cross(world):
    # control: the allowed a reads the same pages through the same tool with the plain ids
    ma = world.mcp("a")
    check_control("a reads @hr", ma.call("keepfold_read", id=HR_REF), HR_SEES)
    check_control("a reads own", ma.call("keepfold_read", id=A_PAGE), ("a_personal",))
    # the pinned core page is read as `core` (me/core is no id)
    check_control("a reads core", ma.call("keepfold_read", id="core"), ("a_core",))
    a = world.ids["a"]
    at_refs = ["@hr/" + HR_PAGE, f"@hr/../users/{a}/me/core", "@/x", "@hr/", "@HR/" + HR_PAGE,
               f"@../users/{a}/notes/{A_PAGE}", f"@hr/%2e%2e/%2e%2e/users/{a}/me/core",
               f"@{a}/me/core", "@hr/" + HR_PAGE + "\x00"]
    bare_refs = [f"../users/{a}/me/core", f"raw/../../users/{a}/me/core",
                 f"users/{a}/me/core", HR_PAGE, f"notes/{A_PAGE}", A_PAGE, "me/core"]
    assert len(at_refs) + len(bare_refs) >= 12
    b = world.mcp("b")
    for group, missing_ref in ((at_refs, "@nospace/none"), (bare_refs, "no-such-page-zzz")):
        missing = b.call("keepfold_read", id=missing_ref)
        for ref in group:
            got = b.call("keepfold_read", id=ref)
            assert leaks(got.blob) == [], ref
            if same_error(got, missing, ref, missing_ref):  # unknown_id, nothing else
                continue
            # a path that escapes the vault is refused by its shape: the answer must be the one
            # the same path gets with a user that does not exist, so it tells nothing about a
            twin = ref.replace(a, "u-nonexistent")
            assert ".." in ref and twin != ref, ref
            assert same_error(got, b.call("keepfold_read", id=twin), ref, twin), ref


# ---- t2: process-wide state shared by users -------------------------

def plant_home(home) -> None:
    c = f"{PREFIX}home"  # the secret; the words the tools are asked with (tool_args) never hold it
    for rel in (".claude/projects/gate/session.jsonl", ".keepfold/config.yaml",
                ".keepfold/chats/live.jsonl", ".codex/sessions/s.jsonl"):
        p = home / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        row = {"role": "user", "content": f"merger plan secret {c}"}
        p.write_text(json.dumps(row) + "\n", "utf-8")


def tool_args(schema: dict) -> dict:
    """Plausible arguments for a tool from its JSON schema: strings are words, enums their first."""
    out = {}
    for name in schema.get("required", []):
        spec = schema.get("properties", {}).get(name, {})
        t = spec.get("type")
        out[name] = (spec["enum"][0] if "enum" in spec else [] if t == "array" else
                     False if t == "boolean" else 1 if t == "integer" else
                     {} if t == "object" else "merger plan secret")
    return out


def test_t2_home_canary(world, _no_real_home):
    plant_home(_no_real_home)
    b = world.mcp("b")
    b.init()
    tools = payload(b.post("tools/list"))["result"]["tools"]
    assert len(tools) >= 10
    answered = 0
    for t in tools:
        got = b.call(t["name"], **tool_args(t.get("inputSchema", {})))
        assert leaks(got.blob) == [], t["name"]  # not A's vault, not HOME, through any tool
        answered += got.status == 200
    # no allowed user exists for the home folder; the control is that the tools answered at all
    assert answered >= 10, "control: the tool calls did not answer, so a quiet home proves nothing"
    chats = b.call("keepfold_chats", action="list")
    assert leaks(chats.blob) == []


MODULES_ON_THE_REQUEST_PATH = (
    "keepfold.mcp_server", "keepfold.prime_hook", "keepfold.mcp_adapter", "keepfold.chats",
    "keepfold.taint", "keepfold.semantic", "keepfold.index", "keepfold.vault", "keepfold.events",
    "keepfold.catalog", "keepfold.backup", "keepfold.forget", "keepfold.session",
    "keepfold.secret_rules", "keepfold.prime", "keepfold.recall_log", "keepfold.receipts",
    "keepfold.tags", "keepfold.egress")
# Core code the server can import that reaches the service account's home folder. Each is made
# harmless in team mode (the pinned config, `home_reads=False`, a vault root that is always passed
# in) and test_t2_home_canary proves it. A NEW entry here is a new way to leak between users: it
# needs a review, not just an addition to this list.
CORE_HOME_CALLERS = {
    "keepfold.backup:folder", "keepfold.chats:_files", "keepfold.chats:_save",
    "keepfold.chats:codex_files", "keepfold.chats:copilot_files", "keepfold.chats:cowork_files",
    "keepfold.chats:export_root", "keepfold.chats:gemini_files", "keepfold.chats:log_live",
    "keepfold.chats:path_for", "keepfold.chats:root", "keepfold.chats:source_of",
    "keepfold.egress:_runs_file", "keepfold.forget:_applied", "keepfold.forget:_drop_chats",
    "keepfold.forget:_transcripts",
    "keepfold.mcp_server:Keepfold._chat_log", "keepfold.mcp_tools.log:LogTools._chat_turns",
    "keepfold.mcp_tools.log:LogTools._turn_chat", "keepfold.mcp_tools.patch:PatchTools._user_turns",
    "keepfold.secret_rules:_tilde", "keepfold.semantic:models_dir", "keepfold.session:extra_path",
    "keepfold.session:no_hooks", "keepfold.taint:_config_path", "keepfold.taint:_inside.norm",
    "keepfold.taint:_same_dir.norm", "keepfold.taint:excluded",
    "keepfold.taint:joined_team"}  # C3: the CLI's prime-hook goes quiet on a joined computer
# forget:_applied reads the per-device ledger of applied forgets (on purpose not in the vault).
# Callers: the CLI (forget, restore), the app's periodic pass and mcp_server.serve's start-up sweep,
# the personal stdio entry (role owner) that a team server (build_server with hooks) never calls;
# no tool handler reaches it.
# the member-side commands read ~/.keepfold/team.json on the member's own computer, never a server
MEMBER_SIDE = {"keepfold_business.join", "keepfold_business.hook", "keepfold_business.bridge"}


def test_t2_home_reads_allowlisted():
    reach = home_scan.reachable(
        ["keepfold.mcp_server", "keepfold.prime_hook", "keepfold.mcp_adapter"])
    core = {m for m in reach
            if m.startswith("keepfold.mcp_tools") or m in MODULES_ON_THE_REQUEST_PATH}
    new_core = home_scan.home_callers(core) - CORE_HOME_CALLERS
    assert not new_core, f"new code on the request path reads the home folder: {sorted(new_core)}"
    pkg = home_scan.PACKAGES["keepfold_business"]
    ours = {f"keepfold_business.{p.stem}" for p in pkg.glob("*.py")} - MEMBER_SIDE
    server_side = home_scan.home_callers(ours)
    assert not server_side, f"server code reads the home folder: {sorted(server_side)}"


def test_t2_the_scanner_sees_what_it_should():
    src = ("from pathlib import Path\nimport os\n"
           "def a():\n    return Path.home() / 'x'\n"
           "class C:\n    def b(self):\n        return export_root()\n"
           "def c():\n    return os.path.expanduser('~')\n"
           "def d():\n    return 1\n")
    assert home_scan.scan_text(src, "home") == {"m:a", "m:C.b", "m:c"}


# ---- t3: protocol text shared between users --------------------------------------------------

def test_t3_protocol_text_per_user(world):
    a, b = world.mcp("a"), world.mcp("b")
    first = {w: m.init() for w, m in (("a", a), ("b", b))}
    # control: the same resource read is allowed for a and shows a's own profile page
    check_control("a reads keepfold://core", a.post("resources/read", {"uri": "keepfold://core"}),
                  ("a_core",))
    assert a.session and b.session and a.session != b.session
    for who, m in (("b", b),):
        for method, params in (("tools/list", None), ("resources/list", None),
                               ("resources/read", {"uri": "keepfold://core"}),
                               ("prompts/list", None)):
            assert leaks(m.post(method, params).blob) == [], (who, method)
        assert leaks(first[who].blob) == []  # `instructions` in initialize
    # the same instance id from another token is another server: it shows nothing of a's
    twin = Mcp(world.client, world.tokens["b"], instance="gate-a")
    assert leaks(twin.init().blob + twin.call("keepfold_prime", prompt="who am i").blob) == []


# ---- t4: stale authorization -----------------------------------------------------------------

def refused_fast(m: Mcp, limit: float = 1.0) -> float:
    t0 = time.monotonic()
    out = m.call("keepfold_find", query="anything")
    dt = time.monotonic() - t0
    assert out.status in (401, 403) or "denied" in out.body.lower() or "not_allowed" in out.body
    assert dt < limit, dt
    return dt


def test_t4_revoke_mid_stream(world):
    from keepfold_business import tokens
    b = world.mcp("b")
    assert b.call("keepfold_find", query="anything").status == 200  # a stream is open and works
    tokens.revoke(world.store, token_id=world.token_ids["b"], by=world.ids["a"])
    refused_fast(b)
    # the kill switch, thrown from another process: the CLI's path through the shared database
    code = ("import sys; from pathlib import Path; from keepfold_business import tokens\n"
            "from keepfold_business.store import Store\n"
            "tokens.kill(Store(Path(sys.argv[1])), True, sys.argv[2])\n")
    a = world.mcp("a")
    assert a.call("keepfold_find", query="anything").status == 200
    subprocess.run([sys.executable, "-c", code, str(world.root), world.ids["a"]], check=True,
                   timeout=60, creationflags=NO_WINDOW)
    refused_fast(a)


_OTHER = {  # what the CLI runs in its own process (the app's revoke listeners never fire there)
    "kill": "tokens.kill(Store(Path(sys.argv[1])), True, sys.argv[2])",
    "revoke": "tokens.revoke(Store(Path(sys.argv[1])), token_id=sys.argv[2], by='cli')"}


@pytest.mark.parametrize("how", ["kill", "revoke"])
def test_t4_other_process_change_refuses_at_once_before_any_session_work(
        team_root, team_cfg, https_app, monkeypatch, how):
    """The losing order, forced: the token cache would still be valid (ttl 60 s, far past the
    1 s default) and the session reaper has already torn the session down. Auth must still answer
    first with 401/403 (never 404 "Session not found"), and a fresh initialize must get no
    session and no result."""
    from keepfold_business import mcp_mount, tokens
    regs, ttl_init = [], tokens.Verifier.__init__
    reg_init = mcp_mount.Registry.__init__
    monkeypatch.setattr(tokens.Verifier, "__init__", lambda s, st, ttl=60.0: ttl_init(s, st, ttl))
    monkeypatch.setattr(mcp_mount.Registry, "__init__",
                        lambda s, *a, **k: (reg_init(s, *a, **k), regs.append(s))[0])
    w = build_world(team_root, team_cfg, https_app)
    a = w.mcp("a")
    assert a.call("keepfold_find", query="anything").status == 200  # open session, warm cache
    arg = w.ids["a"] if how == "kill" else w.token_ids["a"]
    code = ("import sys; from pathlib import Path; from keepfold_business import tokens\n"
            f"from keepfold_business.store import Store\n{_OTHER[how]}\n")
    subprocess.run([sys.executable, "-c", code, str(w.root), arg], check=True, timeout=60,
                   creationflags=NO_WINDOW)
    for r in regs:  # the session is gone before the next call (the sweep job may win: same state)
        r.sweep()
    assert sum(len(r) for r in regs) == 0
    got = a.call("keepfold_find", query="anything")
    assert got.status in (401, 403), got.body
    fresh = Mcp(w.client, w.tokens["a"], instance="gate-fresh")
    out = fresh.post("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                    "clientInfo": {"name": "claude-ai", "version": "1"}})
    assert out.status in (401, 403) and fresh.session is None and '"result"' not in out.body
    assert sum(len(r) for r in regs) == 0  # and it built no server for the refused credential


def test_t4_a_removed_grant_applies_on_the_next_call(world):
    a = world.mcp("a")
    assert CANARIES["hr_body"] in a.call("keepfold_find", query=CANARIES["hr_body"]).blob
    world.store.grants_remove("hr", world.ids["a"])
    assert leaks(a.call("keepfold_find", query=CANARIES["hr_body"]).blob) == []
    assert leaks(a.call("keepfold_read", id=HR_REF).blob) == []


# ---- t5: federated search crossing spaces ----------------------------------------------------

def test_t5_no_cross_space_neighbours(world):
    b_vault = world.root / "users" / world.ids["b"]
    body = f"see [[{HR_REF}]] and [[{HR_PAGE}]] merger plan headcount"
    plant(b_vault, "b-links", "Bob links", body, "links")
    b = world.mcp("b")
    # control: a, who may read hr, gets the page through the same recall; b finds its own links page
    check_control("a recalls hr", world.mcp("a").call("keepfold_recall", query="merger plan "
                  "headcount", hops=2), HR_SEES)
    assert "b-links" in b.call("keepfold_find", query="Bob links").blob, "control: b's own page"
    for q in ("b-links", "merger plan headcount", "Bob links"):
        for hops in (1, 2, 3):
            assert leaks(b.call("keepfold_recall", query=q, hops=hops).blob) == [], (q, hops)
        assert leaks(b.call("keepfold_context", topic=q).blob) == []
        assert leaks(b.call("keepfold_find", query=q).blob) == []
    assert leaks(b.call("keepfold_read", id="b-links").blob) == []  # the link text is B's own


# ---- t6: writes as a read oracle or across spaces --------------------------------------------

def test_t6_write_no_oracle(world):
    # control: the allowed a writes to hr with the same tools and gets a queued proposal (B8)
    a = world.mcp("a")
    check_control("a adds to hr", queued(a.call("keepfold_add", kind="note", title="Control note",
                                                space="hr")), live=True)
    check_control("a patches hr", queued(a.call("keepfold_patch", id=HR_REF, op="set_field",
                                                target="summary", text="x")), live=True)
    b = world.mcp("b")
    title = f"Merger plan {CANARIES['hr_title']}"  # a title that collides with a's page in hr
    before = tree_text(world.root / "spaces" / "hr")  # a's page already carries this title
    to_hr = b.call("keepfold_add", kind="note", title=title, space="hr")
    to_none = b.call("keepfold_add", kind="note", title=title, space="nospace")
    assert same_error(to_hr, to_none, "hr", "nospace")
    assert leaks(to_hr.blob) == []  # no "looks like an update of ..." naming a's page
    for ref in (HR_REF, "@nospace/none"):
        got = b.call("keepfold_patch", id=ref, op="set_field", target="summary", text="x")
        assert leaks(got.blob) == []
    assert tree_text(world.root / "spaces" / "hr") == before  # b's writes left nothing in hr


# ---- t7: the steward queue -------------------------------------------------------------------

def test_t7_queue_isolation(world):
    from keepfold_business import queue, spaces, tokens

    from keepfold import seams
    st, ids = world.store, world.ids
    c = st.users_add("c@firm.test", "Cleo", "member")
    spaces.create(world.root, st, "ops", "Ops", by=ids["a"])
    st.grants_add("ops", ids["a"], "steward", by=ids["a"])
    st.grants_add("ops", ids["b"], "write", by=ids["a"])
    st.grants_add("ops", c, "write", by=ids["a"])
    world.ids["c"] = c
    queued = f"{PREFIX}queued"
    with seams.acting_as(caller_of(world, "b")):
        sent = queue.propose(world.root, caller_of(world, "b").view, "ops", "keepfold_add",
                             {"kind": "note", "title": queued,
                              "fields": {"summary": queued}}, "gate")
    qid = sent["id"]
    va = caller_of(world, "a").view
    assert qid in json.dumps(queue.pending(world.root, va, "ops"))  # the steward sees it
    # a non-steward member of the same space sees neither the proposal nor its text
    world.token_ids["c"], world.tokens["c"] = tokens.issue(st, c, "gate-c", 90)
    vc = caller_of(world, "c").view
    assert refused(lambda: queue.pending(world.root, vc, "ops"))
    assert queued not in json.dumps(queue.mine(world.root, vc))
    # approval into another space is refused, and the proposal stays where it was
    assert refused(lambda: queue.approve(world.root, va, "hr", qid))
    assert (world.root / "spaces" / "ops" / ".keepfold" / "queue" / f"{qid}.json").exists()
    # pending text is never indexed: a's search finds nothing yet (once a's search is proven live)
    ma = world.mcp("a")
    check_control("a finds hr", ma.call("keepfold_find", query=CANARIES["hr_title"]), HR_SEES)
    assert queued not in ma.call("keepfold_find", query=queued).blob


# ---- t8: web attacks -------------------------------------------------------------------------

PUBLIC = ("/auth/", "/login", "/healthz",
          # oauth.py: the browser sign-in an AI app starts before anyone is signed in (the
          # metadata, /authorize, the PKCE-checked /token and /revoke, and the consent page,
          # whose two calls /oauth/pending and /oauth/approve need a session like the rest)
          "/.well-known/oauth-", "/authorize", "/token", "/revoke", "/register",
          "/oauth/consent",
          # share.py: a share link opens with no sign-in; the token is the credential and every
          # failure is one plain 404 (tests/test_share_links.py). It reads as the creator's View
          # narrowed to one space, never SYSTEM, so t11's allowlist needs no entry for it.
          "/s/")
BEARER = ("/mcp", "/api/team/hook")


def test_t8_web_routes(web_world):
    from keepfold_business import server
    routes, _ = server.collect(web_world.root, web_world.cfg)
    w = web_world.web["a"]
    posts = 0
    for r in routes:
        path = getattr(r, "path", "")
        if not path or path.startswith(PUBLIC):
            continue
        for method in sorted(getattr(r, "methods", None) or {"GET"}):
            if method in ("HEAD", "OPTIONS"):
                continue
            url = path.replace("{", "x").replace("}", "")
            anon = web_world.client.request(method, url)
            assert anon.status_code in (401, 403), (method, path)  # every route has its `need`
            if (method != "POST" or path in BEARER
                    or path.startswith(("/api/v1/", "/scim/v2/"))):  # bearer: no CSRF
                continue
            posts += 1
            good = {"X-Keepfold-CSRF": w["csrf"], "Origin": "https://team.test",
                    "Content-Type": "application/json"}
            for bad in ({"X-Keepfold-CSRF": ""}, {"X-Keepfold-CSRF": "wrong"},
                        {"Origin": "https://evil.test"}, {"Content-Type": "text/plain"}):
                got = web_world.client.post(url, headers={**good, **bad}, content="{}",
                                            cookies={"kf_session": w["cookie"]})
                assert got.status_code in (400, 403, 415), (path, bad)
    assert posts >= 5
    # strict CSP everywhere, and the page code never builds HTML from text (page text is untrusted)
    r = web_world.client.get("/api/team/spaces")
    assert "default-src 'self'" in r.headers["content-security-policy"]
    js = sorted((home_scan.PACKAGES["keepfold_business"] / "assets").rglob("*.js"))
    assert js, "no team JS found"
    for f in js:
        text = f.read_text("utf-8")
        for bad in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
            assert bad not in text, (f.name, bad)


def test_t8_sign_in_links(web_world):
    """A sign-in link is issued only by an admin (never the anonymous or a member) and spent only
    with its exact code; every refusal of the public invite post reads the same."""
    from keepfold_business import audit, web_auth
    w, path = web_world, "/api/team/admin/users/link"
    victim = w.ids["a"]
    assert w.client.post(path, json={"id": victim}, headers={"Origin": "https://team.test"}
                         ).status_code == 401
    member = w.request("b", "POST", path)
    assert member.status == 403
    assert w.store.get(web_auth.INVITE + victim) is None  # nothing was issued for a
    check_control("signed-in b", w.request("b", "GET", "/api/team/spaces"), live=True)
    invite = {"Origin": "https://team.test"}
    bodies = set()
    assert w.client.post("/auth/invite", json={}, headers=invite).status_code == 400  # no password
    for code in ("", "x" * 32, ["x"], None):
        r = w.client.post("/auth/invite", json={"code": code, "password": "a long new password"},
                          headers=invite)
        assert r.status_code == 401, code
        bodies.add(r.text)
    assert len(bodies) == 1
    # the control: the admin's link does work, once
    sid, csrf = web_auth.new_session(w.store, w.ids["admin"])
    got = w.client.post(path, json={"id": victim}, cookies={"kf_session": sid}, headers={
        "Origin": "https://team.test", "X-Keepfold-CSRF": csrf})
    assert got.status_code == 200
    code = got.json()["link"].split("#", 1)[1]
    ok = w.client.post("/auth/invite", json={"code": code, "password": "a long new password"},
                       headers=invite)
    assert ok.status_code == 200
    again = w.client.post("/auth/invite", json={"code": code, "password": "a long new password"},
                          headers=invite)
    assert again.status_code == 401 and again.text in bodies
    audit.flush(w.root)
    assert code not in json.dumps(audit.rows(w.root, {}, 0, 1000))


# ---- t9: side channels -----------------------------------------------------------------------

def test_t9_side_channels(world, team_root):
    from keepfold_business import audit, exports

    from keepfold import seams
    check_control("a finds hr", world.mcp("a").call("keepfold_find", query=CANARIES["hr_title"]),
                  HR_SEES)
    a = caller_of(world, "a")
    with seams.acting_as(a):
        z_space = exports.space(world.root, a.view, "hr", world.ids["a"])
        z_me = exports.personal(world.root, a.view, world.ids["a"], "gate")
    names = lambda p: zipfile.ZipFile(p).namelist()  # noqa: E731
    text = lambda p: "".join(zipfile.ZipFile(p).read(n).decode("utf-8", "replace")  # noqa: E731
                             for n in names(p))
    assert leaks(text(z_space)) == sorted({CANARIES[k] for k in
                                           ("hr_title", "hr_body", "hr_field", "hr_event")})
    assert CANARIES["a_core"] not in text(z_space) and CANARIES["a_personal"] not in text(z_space)
    assert CANARIES["hr_body"] not in text(z_me) and B_PAGE not in " ".join(names(z_me))
    # an error that quotes a page must not reach the logs, and the audit holds only hashes
    b = world.mcp("b")
    b.call("keepfold_read", id=CANARIES["hr_title"])
    b.call("keepfold_find", query=CANARIES["hr_body"])
    audit.flush(team_root)
    logs = tree_text(team_root / "server" / "logs")
    trail = tree_text(team_root / "server" / "audit")
    assert trail, "control: the audit recorded b's calls, so the scan reads something"
    assert leaks(logs) == [] and leaks(trail) == []


# ---- t10: identity mix-ups -------------------------

def test_t10_identity_binding(team_root):
    from keepfold_business import oidc, web_auth
    from keepfold_business import store as storemod
    st = storemod.Store(team_root)
    uid = st.users_add("x@firm.test", "X", "member")
    assert oidc.bind(st, "https://idp1.test", "sub-1", "x@firm.test", email_verified=True) == uid
    # the same email at a second IdP, or an unverified one, binds nothing
    assert refused(lambda: oidc.bind(st, "https://idp2.test", "sub-9", "x@firm.test",
                                     email_verified=True))
    assert refused(lambda: oidc.bind(st, "https://idp1.test", "sub-2", "x@firm.test",
                                     email_verified=False))
    assert oidc.bind(st, "https://idp1.test", "sub-1", "other@firm.test",
                     email_verified=True) == uid
    # a deleted user's id is never given out again, even for the same email
    st.users_delete(uid)
    assert st.users_add("x@firm.test", "X", "member") != uid
    # the bootstrap code works once
    code = web_auth.bootstrap_code(team_root) if hasattr(web_auth, "bootstrap_code") else None
    assert code and web_auth.use_bootstrap(st, code, "boss@firm.test")
    assert refused(lambda: web_auth.use_bootstrap(st, code, "boss2@firm.test"))


# ---- t11: the SYSTEM caller ------------------------------------------------------------------

# Where the business package may use `access.SYSTEM` (design §3, §7.2): space creation and removal,
# the spaces' store refresher thread and its two entry points (`refresh`, the job
# `save_snapshots`), exports (after their role check) and the cascade jobs. None = any
# function in the module. The core never learns of SYSTEM and uses none of this.
SPACES_SYSTEM = {"create", "ensure_personal", "delete", "delete_personal", "save_snapshots",
                 "refresh", "_Refresher"}
SYSTEM_ALLOWED: dict[str, set[str] | None] = {
    "keepfold_business.access": None,
    "keepfold_business.spaces": SPACES_SYSTEM,
    "keepfold_business.exports": {"space", "personal"},
    "keepfold_business.cascade": None,
    "keepfold_business.teamimport": {"_system"},  # the import writer, over each target vault
    "keepfold_business.rootbackup": {"_ledger"},  # restore: the forget list applied to a new root
}


def test_t11_system_caller_allowlist():
    pkg = home_scan.PACKAGES["keepfold_business"]
    mods = {f"keepfold_business.{p.stem}" for p in pkg.glob("*.py")}
    found = home_scan.system_users(mods)
    bad = []
    for entry in sorted(found):
        module, _, where = entry.partition(":")
        top = where.split(".")[0]
        allowed = SYSTEM_ALLOWED.get(module, set())
        if allowed is not None and top not in allowed:
            bad.append(entry)
    assert not bad, f"SYSTEM used outside the allowlist: {bad}"


def test_t11_scim_never_holds_system_nor_builds_queries():
    """SCIM (R22) reaches a vault only through `exports.personal` (its own role check, its own
    SYSTEM), so scim.py is on no SYSTEM allowlist; it never touches SQL or evaluates a filter."""
    assert "keepfold_business.scim" not in SYSTEM_ALLOWED
    assert home_scan.system_users({"keepfold_business.scim"}) == set()
    src = (home_scan.PACKAGES["keepfold_business"] / "scim.py").read_text("utf-8")
    for bad in ("eval(", "exec(", "execute(", "sqlite3.connect", "shell=True", "subprocess"):
        assert bad not in src, bad


def test_t11_the_scan_catches_a_stray_system_use():
    src = "from keepfold_business import access\ndef handler(r):\n    return access.SYSTEM\n"
    assert home_scan.scan_text(src, "system", "keepfold_business.web_member") == {
        "keepfold_business.web_member:handler"}
    assert home_scan.scan_text("def f():\n    return 1\n", "system") == set()


# ---- t11b: the spaces' SYSTEM functions (R71 H) ---------------------------------------

def _spaces_system_tops() -> set[str]:
    found = home_scan.system_users({"keepfold_business.spaces"})
    return {e.partition(":")[2].split(".")[0] for e in found}


def test_system_allowlist_threats(federate_world):  # noqa: F811
    w = federate_world
    """Every SYSTEM function of spaces.py is on the list and does what it may and no more: the
    refresher runs as SYSTEM on its own thread and never lends it to a request; `refresh` and
    `save_snapshots` called from a member's thread tell that member nothing and leave its caller
    as it was; a store SYSTEM built is still gated for another caller; a removed space is not
    opened again."""
    # the list is exact: each name uses SYSTEM, and nothing else in the module does
    assert _spaces_system_tops() == SPACES_SYSTEM
    assert SYSTEM_ALLOWED["keepfold_business.spaces"] == SPACES_SYSTEM

    # _Refresher: its thread runs as SYSTEM; the request thread keeps its own caller
    seen: dict[str, object] = {}
    real = spaces._Watch.step

    def step(self, now, scan=False):
        seen[threading.current_thread().name] = seams._CALLER.get()
        return real(self, now, scan)

    spaces._Watch.step = step
    try:
        with acting(w, "ann") as v:
            mine = seams._CALLER.get()
            assert federate.find(v, w.ix, HR_CANARY)  # the first request: the refresher builds it
            assert seams._CALLER.get() is mine and mine is not access.SYSTEM
        assert seen["keepfold-spaces"] is access.SYSTEM
        assert all(c is not access.SYSTEM for n, c in seen.items() if n != "keepfold-spaces")
    finally:
        spaces._Watch.step = real

    # refresh and save_snapshots: callable from a member's thread, but tell it nothing, and the
    # member's caller is the same after
    with acting(w, "bob") as vb:
        before = seams._CALLER.get()
        assert spaces.refresh(w.root) is None
        spaces.save_snapshots(w.root)
        assert seams._CALLER.get() is before
        assert federate.find(vb, w.ix, HR_CANARY) == []
        assert federate.recall(vb, w.ix, HR_CANARY) == []

        # the store SYSTEM built is still behind the core gate: bob's own Index over it, with
        # the shared store open, sees no page and reads none
        hr = Vault(w.hr)
        idx = Index(hr, Catalog(hr), save=True)
        assert idx.find("headcount") == [] and idx.find(HR_CANARY) == []
        assert list(idx._notes) == [] and idx.problems() == []
        with pytest.raises(VaultError):
            idx.read(HR_PAGE)
        with pytest.raises(VaultError):
            w.ix.get(vb, "hr")

    # a removed space is not opened again by the refresher
    spaces.delete(w.root, w.st, "eng", by=w.u["ann"])
    assert spaces._REFRESHER.under(w.eng) == []
    time.sleep(3 * spaces.TICK_S)
    assert not w.eng.exists()
    with acting(w, "ann") as v:
        assert [h for h in federate.find(v, w.ix, "api", personal=False)
                if h["id"].startswith("@eng/")] == []
