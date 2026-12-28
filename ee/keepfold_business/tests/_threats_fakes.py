"""Shared fakes and fixtures for the threat tests, not collected by pytest."""

from __future__ import annotations

import json
import time

import home_scan
import pytest
from gate_kit import CID, PREFIX, Mcp, build_conn_scene, build_world, sign_in_both, web_login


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


# ---- t2: process-wide state shared by users -------------------------


def plant_home(home) -> None:
    c = f"{PREFIX}home"  # the secret; the words the tools are asked with (tool_args) never hold it
    for rel in (
        ".claude/projects/gate/session.jsonl",
        ".keepfold/config.yaml",
        ".keepfold/chats/live.jsonl",
        ".codex/sessions/s.jsonl",
    ):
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
        out[name] = (
            spec["enum"][0]
            if "enum" in spec
            else []
            if t == "array"
            else False
            if t == "boolean"
            else 1
            if t == "integer"
            else {}
            if t == "object"
            else "merger plan secret"
        )
    return out


MODULES_ON_THE_REQUEST_PATH = (
    "keepfold.mcp_server",
    "keepfold.mcp_text",
    "keepfold.mcp_resources",
    "keepfold.mcp_web_tools",
    "keepfold.prime_hook",
    "keepfold.mcp_adapter",
    "keepfold.chats",
    "keepfold.taint",
    "keepfold.semantic",
    # the package's submodules, so a home-folder call added to any of them is scanned too
    *(
        f"keepfold.semantic.{p.stem}"
        for p in (home_scan.PACKAGES["keepfold"] / "semantic").glob("*.py")
        if p.stem != "__init__"
    ),
    "keepfold.index",
    # the package's submodules, so a home-folder call added to any of them is scanned too
    *(
        f"keepfold.index.{p.stem}"
        for p in (home_scan.PACKAGES["keepfold"] / "index").glob("*.py")
        if p.stem != "__init__"
    ),
    "keepfold.vault",
    "keepfold.events",
    "keepfold.catalog",
    "keepfold.backup",
    # the package's submodules, so a home-folder call added to any of them is scanned too
    *(
        f"keepfold.backup.{p.stem}"
        for p in (home_scan.PACKAGES["keepfold"] / "backup").glob("*.py")
        if p.stem != "__init__"
    ),
    "keepfold.forget",
    # the package's submodules, so a home-folder call added to any of them is scanned too
    *(
        f"keepfold.forget.{p.stem}"
        for p in (home_scan.PACKAGES["keepfold"] / "forget").glob("*.py")
        if p.stem != "__init__"
    ),
    "keepfold.session",
    # the package's submodules, so a home-folder call added to any of them is scanned too
    *(
        f"keepfold.session.{p.stem}"
        for p in (home_scan.PACKAGES["keepfold"] / "session").glob("*.py")
        if p.stem != "__init__"
    ),
    "keepfold.secret_rules",
    "keepfold.prime",
    "keepfold.recall_log",
    "keepfold.receipts",
    "keepfold.tags",
    "keepfold.egress",
)


# Core code the server can import that reaches the service account's home folder. Each is made
# harmless in team mode (the pinned config, `home_reads=False`, a vault root that is always passed
# in) and test_t2_home_canary proves it. A NEW entry here is a new way to leak between users: it
# needs a review, not just an addition to this list.
CORE_HOME_CALLERS = {
    "keepfold.backup.paths:folder",
    # `folder` became `base`; SQLite snapshots wait in ~/.keepfold/tmp (backup, restore only)
    "keepfold.backup.paths:base",
    "keepfold.backup.paths:tmp_dir",
    "keepfold.backup.paths:sweep_snapshots",
    "keepfold.chats:_files",
    "keepfold.chats:_save",
    "keepfold.chats:codex_files",
    "keepfold.chats:copilot_files",
    "keepfold.chats:cowork_files",
    "keepfold.chats:export_root",
    "keepfold.chats:gemini_files",
    "keepfold.chats:log_live",
    "keepfold.chats:path_for",
    "keepfold.chats:root",
    "keepfold.chats:source_of",
    "keepfold.chats:user_data",  # editor chat folders: chat import only
    "keepfold.chats:user_turns",  # `_chat_turns` reads it, past the home_reads gate
    "keepfold.egress:_runs_file",
    "keepfold.forget.applied:_applied",
    "keepfold.forget.chat_stores:_drop_chats",
    "keepfold.forget.chat_stores:_chat_file",  # _drop_chats's path lookup, split out in a68de59f
    "keepfold.forget.chat_stores:_transcripts",
    "keepfold.tools.engine:Engine._chat_log",
    "keepfold.tools.log:LogTools._chat_turns",
    "keepfold.tools.log:LogTools._turn_chat",
    "keepfold.tools.patch.gates:PatchGates._user_turns",
    "keepfold.secret_rules:_tilde",
    "keepfold.semantic.presets:models_dir",
    "keepfold.session.git_run:extra_path",
    "keepfold.session.git_run:no_hooks",
    "keepfold.taint:_config_path",
    "keepfold.taint:_inside.norm",
    "keepfold.taint:_same_dir.norm",
    "keepfold.taint:_related.norm",  # expanduser on a marker folder, like _inside
    "keepfold.taint:excluded",
    "keepfold.taint:joined_team",
}  # the CLI's prime-hook goes quiet on a joined computer


# forget.applied:_applied reads the per-device ledger of applied forgets (on purpose not in the
# vault).
# Callers: the CLI (forget, restore), the app's periodic pass and mcp_server.serve's start-up sweep,
# the personal stdio entry (role owner) that a team server (build_server with hooks) never calls;
# no tool handler reaches it.
# the member-side commands read ~/.keepfold/team.json on the member's own computer, never a server
MEMBER_SIDE = {"keepfold_business.join", "keepfold_business.hook", "keepfold_business.bridge"}


# ---- t4: stale authorization -----------------------------------------------------------------


# the refusal takes 10-35 ms on a quiet box; a loaded Windows runner took 1.06 s
def refused_fast(m: Mcp, limit: float = 3.0) -> float:
    t0 = time.monotonic()
    out = m.call("keepfold_find", query="anything")
    dt = time.monotonic() - t0
    assert out.status in (401, 403) or "denied" in out.body.lower() or "not_allowed" in out.body
    assert dt < limit, dt
    return dt


_OTHER = {  # what the CLI runs in its own process (the app's revoke listeners never fire there)
    "kill": "tokens.kill(Store(Path(sys.argv[1])), True, sys.argv[2])",
    "revoke": "tokens.revoke(Store(Path(sys.argv[1])), token_id=sys.argv[2], by='cli')",
}


# ---- t8: web attacks -------------------------------------------------------------------------

PUBLIC = (
    "/auth/",
    "/login",
    "/healthz",
    # oauth.py: the browser sign-in an AI app starts before anyone is signed in (the
    # metadata, /authorize, the PKCE-checked /token and /revoke, and the consent page,
    # whose two calls /oauth/pending and /oauth/approve need a session like the rest)
    "/.well-known/oauth-",
    "/authorize",
    "/token",
    "/revoke",
    "/register",
    "/oauth/consent",
    # share.py: a share link opens with no sign-in; the token is the credential and every
    # failure is one plain 404 (tests/test_share_links.py). It reads as the creator's View
    # narrowed to one space, never SYSTEM, so t11's allowlist needs no entry for it.
    "/s/",
)


BEARER = ("/mcp", "/api/team/hook")


# ---- t11: the SYSTEM caller ------------------------------------------------------------------

# Where the business package may use `access.SYSTEM`: space creation and removal,
# the spaces' store refresher thread and its two entry points (`refresh`, the job
# `save_snapshots`), exports (after their role check) and the cascade jobs. None = any
# function in the module. The core never learns of SYSTEM and uses none of this.
SPACES_SYSTEM = {
    "create",
    "ensure_personal",
    "delete",
    "delete_personal",
    "save_snapshots",
    "refresh",
    "_Refresher",
}


SYSTEM_ALLOWED: dict[str, set[str] | None] = {
    "keepfold_business.access": None,
    "keepfold_business.spaces": SPACES_SYSTEM,
    "keepfold_business.exports": {"space", "personal"},
    "keepfold_business.cascade": None,
    "keepfold_business.teamimport": {"_system"},  # the import writer, over each target vault
    "keepfold_business.rootbackup": {"_ledger"},  # restore: the forget list applied to a new root
}


# ---- t11b: the spaces' SYSTEM functions ---------------------------------------


def _spaces_system_tops() -> set[str]:
    found = home_scan.system_users({"keepfold_business.spaces"})
    return {e.partition(":")[2].split(".")[0] for e in found}


# ---- t12 to t22: connectors (§2 threat model) -------------------------------
# One proof per threat the plan lists. The scene and the askers are gate_kit's (a, b, admin, d: see
# its header). and the corrupt store also have their own tests in
# test_leak_gate.py, test_conn_revoke.py and test_conn_store.py; here each threat is tried as the
# attacker would try it. (caps, budgets) is test_conn_sync.py's and test_conn_store.py's.


@pytest.fixture
def cscene(world, monkeypatch):
    from keepfold_business import local_auth, web_auth

    monkeypatch.setattr(web_auth, "limiter", local_auth.Limiter(limit=10_000))
    monkeypatch.setattr("keepfold_business.rest.RATE_PER_MIN", 10**9)
    sign_in_both(world)
    lab = build_conn_scene(world, monkeypatch)
    web_login(world, "d")
    return lab


def ghost(cid: str = CID) -> str:
    return f"@conn/{cid}/i-" + "0" * 26
