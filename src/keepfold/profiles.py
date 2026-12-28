"""Per-agent profiles: which context scopes (keepfold.access.SCOPES) each MCP
client may get. Owner settings in `.keepfold/profiles.json`, written only by the Keepfold app
(`/api/profiles`), never from MCP input; tools.keepfold.Keepfold._scopes reads them and the gate in
keepfold.access enforces them. A client matches the first profile whose `match` is in its name
(letters and digits only, any case); a client no profile matches gets `unknown`. A profile's
optional `tools` (TOOLS) picks the MCP tools that client lists, over the `mcp.tools` config, and
its optional `prime_chars` the character budget of its keepfold_prime.
"""

from __future__ import annotations

import copy
import json
import logging
import re

from keepfold import access, taint
from keepfold.access import SCOPES
from keepfold.vault import Vault, is_private

PATH = ".keepfold/profiles.json"
CODING = ["core", "coding", "projects", "environment"]  # SCOPES order, as check() stores it
DEFAULT = {
    "profiles": [
        {"match": "claude", "scopes": ["all"]},  # Claude Desktop, Claude Code: as before
        # the Claude desktop app's agent mode names its MCP client after the config's server key
        # (local-agent-mode-keepfold), with no "claude" in it
        {"match": "local-agent-mode", "scopes": ["all"]},
        # a local model may see everything; its small context gets a smaller prime
        {"match": "lmstudio", "scopes": ["all"], "prime_chars": 1500},
        {"match": "cursor", "scopes": CODING},
        {"match": "visualstudiocode", "scopes": CODING},  # VS Code (Copilot)'s client name
        {"match": "copilot", "scopes": CODING},
        {"match": "codex", "scopes": CODING},
        # Gemini CLI names itself gemini-cli-mcp-client (prime_hook.CLIENTS)
        {"match": "gemini-cli", "scopes": CODING},
        # coding apps' MCP client names, from github.com/apify/mcp-client-capabilities (24 Nov):
        # windsurf-client or Windsurf, antigravity-client, Cline, opencode, JetBrains-*-intellij
        # (Zed's "Zed" is left out: a substring that short would match other apps' names)
        {"match": "windsurf", "scopes": CODING},
        {"match": "antigravity", "scopes": CODING},
        {"match": "cline", "scopes": CODING},
        {"match": "opencode", "scopes": CODING},
        # UNCONFIRMED client names (from memory of their sources, none checked offline): Roo Code
        # "Roo Code", Cherry Studio "Cherry Studio", Trae
        {"match": "roocode", "scopes": CODING},
        {"match": "cherrystudio", "scopes": CODING},
        {"match": "trae", "scopes": CODING},
        # OpenClaw's MCP client names itself openclaw-bundle-mcp (openclaw/openclaw
        # src/agents/agent-bundle-mcp-runtime.ts)
        {"match": "openclaw", "scopes": CODING},
        {"match": "jetbrains", "scopes": CODING},
    ],
    "unknown": ["core"],  # fail closed: an app no profile names gets the pinned core only
}
# MCP clients that run a model on this PC (normed names): all that local-model-only mode serves
LOCAL_CLIENTS = ("lmstudio", "ollama", "openwebui", "anythingllm")  # one with a profile keeps it
MAX_PROFILES = 30
PRIME_CHARS = (500, 8000)  # the range a profile's `prime_chars` may take
# every tool; "five": keepfold_prime, _recall, _read, _write, _log and _start (_ask, _grade, _end,
# _reflect only while a study session is open: needs a host that honours list_changed); or
# "student": those five plus the five study tools, always listed (no list_changed)
TOOLS = ("all", "five", "student")
FIVE_LIKE = ("five", "student")  # the sets that list keepfold_write and rewrite old tool names


def norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


def _scopes(v, where: str) -> list[str]:
    if not isinstance(v, list) or not all(isinstance(s, str) and s in SCOPES for s in v):
        raise ValueError(f"{where}: scopes must be a list of {', '.join(SCOPES)}")
    return [s for s in SCOPES if s in v]  # SCOPES order, no duplicates


def _prime_chars(n, where: str) -> int:
    low, high = PRIME_CHARS
    if type(n) is not int or not low <= n <= high:
        raise ValueError(f"{where}: prime_chars must be a whole number from {low} to {high}")
    return n


def check(data) -> dict:
    """`data` as stored: {"profiles": [{"match", "scopes", "tools"?, "prime_chars"?}], "unknown":
    scopes}; ValueError when it is not that shape."""
    if (
        not isinstance(data, dict)
        or not isinstance(data.get("profiles"), list)
        or len(data["profiles"]) > MAX_PROFILES
    ):
        raise ValueError(f"profiles must be a list of at most {MAX_PROFILES}")
    out = []
    for p in data["profiles"]:
        m = p.get("match") if isinstance(p, dict) else None
        if not isinstance(m, str) or not norm(m) or len(m) > 60:
            raise ValueError("each profile needs a client name to match (letters or digits)")
        out.append({"match": m.strip(), "scopes": _scopes(p.get("scopes"), m)})
        if "tools" in p:
            if p["tools"] not in TOOLS:
                raise ValueError(f"{m}: tools must be one of {', '.join(TOOLS)}")
            out[-1]["tools"] = p["tools"]
        if "prime_chars" in p:
            out[-1]["prime_chars"] = _prime_chars(p["prime_chars"], m)
    return {"profiles": out, "unknown": _scopes(data.get("unknown"), "unknown")}


def load(vault: Vault) -> dict:
    """The owner's profiles, else DEFAULT (no file yet, or one Keepfold cannot read)."""
    p = vault.root / PATH
    try:
        return (
            _renamed(check(json.loads(p.read_bytes()))) if p.is_file() else copy.deepcopy(DEFAULT)
        )
    except (OSError, ValueError) as e:
        logging.getLogger(__name__).warning("%s ignored, using the defaults: %s", PATH, e)
        return copy.deepcopy(DEFAULT)


# A rule made for the agent-mode client while the server key was still `cortex` (0.6.1 and older)
# reads as the rule for every agent-mode client: after the rename the client is named
# local-agent-mode-keepfold and matched nothing (29 Nov). Read-side only, as events.py's renames;
# the app's next save stores the new name.
_OLD_MATCH = "localagentmodecortex"


def _renamed(data: dict) -> dict:
    for p in data["profiles"]:
        if norm(p["match"]) == _OLD_MATCH:
            p["match"] = "local-agent-mode"
    return data


def save(vault: Vault, data) -> dict:
    """Check and store the profiles (the app's own click only); returns them as stored."""
    data = check(data)
    with vault.lock():
        vault.write_text(vault.root / PATH, json.dumps(data, indent=2) + "\n")
    return data


def match(data: dict, client: str) -> int | None:
    """The index of the profile whose match string is the longest one inside `client` (the
    first of equals), else None (it gets `unknown`): "claude-code" beats "claude"."""
    name = norm(client)
    hits = [
        (len(m), -i)
        for i, p in enumerate(data["profiles"])
        if name and (m := norm(p["match"])) in name
    ]
    return -max(hits)[1] if hits else None


def scopes_of(data: dict, client: str) -> list[str]:
    """The scopes as stored for `client`: its first matching profile's, else `unknown`. With
    `privacy.local_model_only` on, a client that is not a local model (LOCAL_CLIENTS) gets none
    at all, not even the core, whatever its profile says."""
    if taint.local_model_only() and not any(m in norm(client) for m in LOCAL_CLIENTS):
        return []
    i = match(data, client)
    return data["unknown"] if i is None else data["profiles"][i]["scopes"]


def tools_of(data: dict, client: str) -> str | None:
    """The `tools` of the first profile matching `client`; None when it sets none."""
    i = match(data, client)
    return None if i is None else data["profiles"][i].get("tools")


def prime_chars(vault: Vault, client: str) -> int:
    """The character budget of keepfold_prime for `client`: its first matching profile's
    `prime_chars`, else PRIME_MAX."""
    from keepfold.prime import PRIME_MAX

    data = load(vault)
    i = match(data, client)
    return PRIME_MAX if i is None else data["profiles"][i].get("prime_chars", PRIME_MAX)


def tools(vault: Vault, client: str, default: str | None = None) -> str:
    """Which MCP tools `client` gets (TOOLS): its profile's `tools`, else `default`, else the
    `mcp.tools` config (flags.mcp_tools); a value outside TOOLS reads as "all". A team server
    passes `default` so no home config decides what a team sees."""
    from keepfold import flags

    return tool_set(tools_of(load(vault), client) or default or flags.mcp_tools())


def tool_set(value: str) -> str:
    """`value` when it names a tool set (TOOLS), else "all"."""
    return value if value in TOOLS else "all"


STUDY_TOOLS = ("keepfold_start", "keepfold_ask", "keepfold_grade", "keepfold_end")


_EDITION: tuple = (None, "student")  # (config file stamp, edition) of the last read


def edition_now() -> str:
    """flags.edition(), re-parsed only when config.yaml changed (it runs on every MCP call)."""
    global _EDITION
    from keepfold import flags, taint

    try:
        st = taint._config_path().stat()
        key = (str(taint._config_path()), st.st_mtime_ns, st.st_size)
    except OSError:
        key = None  # no file: the default, read fresh (cheap)
    if key is None or _EDITION[0] != key:
        _EDITION = (key, flags.edition())
    return _EDITION[1]


def unlisted() -> tuple[str, ...]:
    """The tools tools/list leaves out for the edition: the study tools in Personal
    and Business, none in Student. Only the list changes: a call by name still runs, and no
    note or event changes shape."""
    return () if edition_now() == "student" else STUDY_TOOLS


def scopes_for(data: dict, client: str) -> frozenset[str] | None:
    """The scopes of the first profile matching `client`, else `unknown`; None for all."""
    scopes = scopes_of(data, client)
    return None if "all" in scopes else frozenset(scopes)


def withheld(vault: Vault, scopes) -> set[str]:
    """Bare ids of the pages an MCP client with `scopes` (None: everything) may not get from
    the me/ pages and the personal kinds: every private me/ page, always (Claude and cloud
    apps never see private notes); with a profile, also the me/ pages outside its scopes
    (access.scope_page) and journal and people pages unless it has `personal` (scope_kind).
    One rule for the MCP server and the Claude Code prime hook."""
    out = {n.id for n in vault.iter_notes("me") if is_private(n)}
    if scopes is not None:
        out |= {p.stem for p in vault.note_paths("me") if not access.scope_page(scopes, p.stem)}
        out |= {
            p.stem
            for k in access.KIND_SCOPE
            if not access.scope_kind(scopes, k)
            for p in vault.note_paths(k)
        }
    return out
