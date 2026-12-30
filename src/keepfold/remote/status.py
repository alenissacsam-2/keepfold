"""`keepfold remote status` and `test` without the terminal: one probe of the server, the local
facts (config, hook stamps, app entries, this folder's label) and the two round trips. The CLI
(cli/remote.py) prints; nothing here prompts or writes. Exit codes: 3 not joined, 75 the network
or a timeout, 1 anything else wrong, 0 all good."""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import asdict
from pathlib import Path

from keepfold.remote import HOOK_CAP_S, REMOTE_PROTOCOL, config, join, label, state_dir, transport
from keepfold.remote.config import Remote

MCP_S = 60  # the first connect may load the SDK in a new brain
HOOK_WARN_S = 2.0
NOT_JOINED, UNREACHABLE = 3, 75
NETWORK_CLASSES = ("network", "timeout")
# `"args": ["remote", "mcp"]` in JSON or TOML, `- remote` then `- mcp` in YAML
POINTS_HERE = re.compile(r"""remote["']?[\s,\-]*["']?mcp\b""")
SECRET_KEYS = frozenset({"label_salt"})  # never shown


def _ms(start: float) -> int:
    return round((time.monotonic() - start) * 1000)


def _error(cls: str, cfg: Remote | None, **kw) -> dict:
    return {"class": cls, "line": transport.message(cls, cfg, **kw)}


def _config() -> tuple[Remote | None, dict]:
    """(the joined server or None, the `config` block). Never the salt."""
    block = {"ok": False, "error": None, "transport": None, "host": None, "user": None}
    block |= {"port": None, "vault": None, "keepfold_path": None, "label_mode": None}
    block |= {"ssh_path": None, "multiplex": None, "owner_only": None}
    try:
        cfg = config.load()
    except config.RemoteConfigError as e:
        return None, block | {"error": e.reason}
    if cfg is None:
        return None, block
    shown = {k: v for k, v in asdict(cfg).items() if k in block}
    return cfg, block | shown | {"ok": True, "owner_only": _owner_only()}


def _owner_only() -> bool | None:
    """remote.json is readable by its owner alone (POSIX modes; None on Windows, where an ACL
    decides and this module does not read it)."""
    if os.name != "posix":
        return None
    return _path().stat().st_mode & 0o077 == 0


def _path() -> Path:
    from keepfold.remote import remote_json_path

    return remote_json_path()


def probe(cfg: Remote, cap_s: float | None = None) -> tuple[dict, dict | None, int]:
    """(the `server` block, the error or None, ms) from one `keepfold status --json`, over ssh
    for at most `cap_s` seconds (default join.PROBE_S, read at the call; the shell passes less)."""
    cap_s = join.PROBE_S if cap_s is None else cap_s
    vault = ["--vault", cfg.vault] if cfg.vault else []
    start = time.monotonic()
    res = transport.run(cfg, [cfg.keepfold_path, "status", "--json", *vault], None, cap_s)
    ms = _ms(start)
    cls = transport.classify(res.code, res.stderr_tail, res.stdout[:200])
    if res.code == 3 and cls != "protocol":  # no vault there yet
        return {"vault_ok": False}, {"class": "no_vault", "line": join.NO_VAULT}, ms
    if cls != "ok":
        err = _error(cls, cfg, code=res.code, tail=res.stderr_tail, seconds=cap_s)
        return {}, err, ms
    try:
        data = json.loads(res.stdout.decode("utf-8"))
        guard = data["ssh_guard"]["would_refuse"]
        return (
            {
                "version": str(data["version"]),
                "remote_protocol": data["remote_protocol"],
                "vault_ok": bool(data["vault"]["exists"]),
                "brain": "running" if data["brain"]["running"] else "off",
                "index": data["index"]["state"],
                "disk_encryption": data["disk_encryption"]["state"],
                "ssh_guard": "refuse" if guard else "ok",
            },
            None,
            ms,
        )
    except ValueError, KeyError, TypeError:
        return {}, _error("noise", cfg), ms


def _stamps() -> dict:
    """Last taint forward and failure, from the stamps the hooks leave (file mtimes)."""
    from datetime import UTC, datetime

    def when(paths) -> str | None:
        times = []
        for p in paths:
            try:
                times.append(p.stat().st_mtime)
            except OSError:
                continue
        if not times:
            return None
        return datetime.fromtimestamp(max(times), UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

    folder = state_dir() / "taint"
    try:
        forwards = list(folder.iterdir())
    except OSError:
        forwards = []
    return {
        "last_taint_forward": when(forwards),
        "last_taint_failure": when([state_dir() / "taint-fail"]),
    }


def _apps() -> list[dict]:
    """The files `join` changed and whether each still holds the `remote mcp` entry."""
    try:
        files = json.loads(join.record_path().read_text(encoding="utf-8"))["files"]
        rows = [(str(f["app"]), str(f["file"])) for f in files]
    except OSError, ValueError, KeyError, TypeError:
        return []
    out = []
    for app, f in rows:
        try:
            text = Path(f).read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = ""
        out.append({"app": app, "file": f, "points_here": bool(POINTS_HERE.search(text))})
    return out


def _folder(cfg: Remote | None) -> dict:
    from keepfold import taint

    dirs = taint.session_dirs()
    block = {"excluded": taint.excluded(*dirs), "label": None}
    if cfg is None or block["excluded"] or (made := label.make(cfg, dirs)) is None:
        return block
    key, names = label.split(made)
    return block | {"label": {"key": key, "names": names}}


def collect() -> dict:
    """Everything `remote status` shows, as one dict with stable keys (see the CLI's --json)."""
    from keepfold import doctor, taint, update

    cfg, block = _config()
    out: dict = {"joined": cfg is not None or _path().is_file(), "config": block}
    out |= {"clash_team": taint.joined_team(), "reachable": None, "rtt_ms": None, "error": None}
    out |= {"server": {}, "compatible": None}
    if block["error"]:
        out["error"] = {"class": "config", "line": block["error"]}
    if cfg is not None:
        server, out["error"], out["rtt_ms"] = probe(cfg)
        out |= {"server": server, "reachable": out["error"] is None or "vault_ok" in server}
        if server.get("version"):
            info = {"version": server["version"], "remote_protocol": server["remote_protocol"]}
            out["compatible"] = join.compatible(update.current(), info) is None
    out["hooks"] = {"plugin_enabled": doctor.plugin_enabled()} | _stamps()
    out["apps"] = _apps()
    out["this_folder"] = _folder(cfg)
    return out


def exit_code(data: dict) -> int:
    """The process exit code for a `collect()` result."""
    if not data["joined"]:
        return NOT_JOINED
    err = data["error"]
    if err:
        return UNREACHABLE if err["class"] in NETWORK_CLASSES else 1
    return 1 if data["compatible"] is False or data["clash_team"] else 0


def _fix(data: dict) -> list[str]:
    """One plain line per problem `collect()` found, each with what to do."""
    out = []
    if not data["joined"]:
        return ["not joined: run `keepfold remote join [USER@]HOST`"]
    if data["error"]:
        out.append(data["error"]["line"])
    if data["compatible"] is False:
        out.append("versions differ: update the older one with `uv tool upgrade keepfold`")
    if data["clash_team"]:
        out.append("a team is joined too: run `keepfold business leave` or `keepfold remote leave`")
    return out


def render(data: dict) -> list[str]:
    """`collect()` as text lines: facts first, then one FAIL line per problem with its fix."""
    if not data["joined"]:
        return _fix(data)
    cfg, srv = data["config"], data["server"]
    rows = [f"server:  {cfg['host']} (label mode {cfg['label_mode']})"]
    if data["rtt_ms"] is not None:
        rows.append(f"answer:  {'ok' if data['reachable'] else 'none'} in {data['rtt_ms']} ms")
    if srv.get("version"):
        rows.append(f"version: {srv['version']}, protocol {srv['remote_protocol']}")
        rows.append(f"vault:   brain {srv['brain']}, index {srv['index']}")
        rows.append(f"disk:    encryption {srv['disk_encryption']}, guard {srv['ssh_guard']}")
    hooks = data["hooks"]
    rows.append(f"hooks:   last forward {hooks['last_taint_forward'] or 'never'}")
    lab = data["this_folder"]["label"]
    rows.append(
        f"folder:  {'sends key and ' + ', '.join(lab['names']) if lab else 'sends nothing'}"
    )
    drift = [a["app"] for a in data["apps"] if not a["points_here"]]
    if drift:
        rows.append(
            f"WARN {', '.join(drift)} no longer point at `keepfold remote mcp`: "
            "run `keepfold remote leave`, then `keepfold remote join`"
        )
    return rows + [f"FAIL {line}" for line in _fix(data)]


# ---- remote test -----------------------------------------------------------------------------


def _rpc(stream, method: str, ident: int | None = None, params: dict | None = None) -> None:
    msg = {"jsonrpc": "2.0", "method": method, "params": params or {}}
    if ident is not None:
        msg["id"] = ident
    stream.sendall(json.dumps(msg).encode("utf-8") + b"\n")


def _answer(stream, ident: int, deadline: float) -> dict:
    """The server's reply to request `ident`; TimeoutError past `deadline`, EOFError at its end."""
    while True:
        stream.settimeout(max(0.1, deadline - time.monotonic()))
        line = stream.readline()
        if not line:
            raise EOFError
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if isinstance(msg, dict) and msg.get("id") == ident:
            return msg


def mcp_round_trip(cfg: Remote) -> dict:
    """initialize then tools/list through a stream to the server's `keepfold mcp`; calls no tool.
    {"ok", "ms", "tools", "error"}."""
    start = time.monotonic()
    vault = ["--vault", cfg.vault] if cfg.vault else []
    tokens = [cfg.keepfold_path, "mcp", *vault, "--remote-protocol", str(REMOTE_PROTOCOL)]
    fail = {"ok": False, "ms": 0, "tools": 0}
    try:
        stream = transport.open_stream(cfg, tokens)
    except OSError, ValueError:
        return fail | {"error": _error("other", cfg, code=None, tail=["could not start ssh"])}
    try:
        deadline = start + MCP_S
        info = {"name": "keepfold-remote-test", "version": "1"}
        init = {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": info}
        _rpc(stream, "initialize", 1, init)
        _answer(stream, 1, deadline)
        _rpc(stream, "notifications/initialized")
        _rpc(stream, "tools/list", 2)
        tools = _answer(stream, 2, deadline).get("result", {}).get("tools")
    except (TimeoutError, EOFError, OSError) as e:
        tail = list(getattr(stream, "stderr_tail", []))
        code = stream.p.poll()
        # the read's own timeout can fire a clock tick before `deadline` (Windows): it is a timeout
        cls = (
            "timeout"
            if isinstance(e, TimeoutError) or time.monotonic() - start >= MCP_S
            else "other"
        )
        cls = transport.classify(code, tail) if code not in (None, 0) else cls
        return fail | {
            "ms": _ms(start),
            "error": _error(cls, cfg, code=code, tail=tail, seconds=MCP_S),
        }
    finally:
        stream.close()
    ok = isinstance(tools, list) and len(tools) > 0
    err = None if ok else {"class": "other", "line": "the server's tool list is empty"}
    return {"ok": ok, "ms": _ms(start), "tools": len(tools) if ok else 0, "error": err}


def hook_round_trip(cfg: Remote) -> dict:
    """`remote-hook ping` with the real hook cap. {"ok", "ms", "guard", "slow", "error"}."""
    tokens = [cfg.keepfold_path, "remote-hook", "ping", *label.RemoteArgs(None).to_args()]
    start = time.monotonic()
    res = transport.run(cfg, tokens, b"{}", HOOK_CAP_S)
    ms = _ms(start)
    cls = transport.classify(res.code, res.stderr_tail, res.stdout[:200])
    out = {"ok": False, "ms": ms, "guard": None, "slow": ms > HOOK_WARN_S * 1000, "error": None}
    if cls != "ok":
        return out | {"error": _error(cls, cfg, code=res.code, tail=res.stderr_tail)}
    try:
        answer = json.loads(res.stdout.decode("utf-8"))
        return out | {"ok": answer["ok"] is True, "guard": str(answer["guard"])}
    except ValueError, KeyError, TypeError:
        return out | {"error": _error("noise", cfg)}


def render_trip(name: str, trip: dict) -> str:
    """One PASS, WARN or FAIL line for a round trip's result, with the fix for a FAIL."""
    if trip["error"]:
        return f"FAIL {name} round trip: {trip['error']['line']}"
    if name == "mcp":
        return f"PASS mcp round trip: {trip['tools']} tools in {trip['ms']} ms"
    if trip["slow"]:
        return (
            f"WARN hook round trip took {trip['ms']} ms: prompts may fall back to the nudge; on "
            "Linux or macOS keep multiplex on, on Windows expect a full handshake per hook"
        )
    return f"PASS hook round trip: {trip['ms']} ms, guard {trip['guard']}"


def run_test() -> tuple[dict, int]:
    """(the `remote test` result, its exit code): status first, the round trips only when the
    server answered and fits."""
    data = collect()
    out = {"status": data, "mcp": None, "hook": None}
    code = exit_code(data)
    if code != 0 or not data["joined"]:
        return out, code
    cfg = config.load()
    if cfg is None:  # removed between the status read and now
        return out, 1
    out["mcp"], out["hook"] = mcp_round_trip(cfg), hook_round_trip(cfg)
    failed = [r["error"] for r in (out["mcp"], out["hook"]) if r["error"]]
    if failed:
        net = failed[0]["class"] in NETWORK_CLASSES
        return out, UNREACHABLE if net else 1
    return out, code
