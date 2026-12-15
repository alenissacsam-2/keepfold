"""`keepfold business hook`: the prompt hook of a member whose computer joined a team (design
§1.5). The AI app runs it with the hook JSON on stdin; it checks the member's own `exclude:`
folders (an excluded folder's prompts never leave the computer), POSTs the JSON to the team
server's `/api/team/hook` with the bearer token over the pinned CA, and prints the answer. When the
server does not answer in `BUDGET` seconds, refuses, or anything else fails, it prints the plain
nudge the local prime hook prints when it cannot prime (`prime_hook.NUDGE`). It never fails (exit
0) and never prints the token.

The nudge is said once per chat, as the local hook says it: `~/.keepfold/team-hook.json` holds the
last `KEEP` chat ids, each "ok" (the server answered it) or "nudged" (the nudge was printed), and a
chat in either state gets no nudge again. A chat the server already primed is never nudged."""

from __future__ import annotations

import json
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote, urlsplit

from keepfold import egress as core

BUDGET = 3.0  # seconds, as the core hook's
HOOK_PATH = "/api/team/hook"
STATE = (".keepfold", "team-hook.json")
KEEP = 200  # chats remembered


def post(
    mcp_url: str, token: str, ca: str | None, path: str, body: str, timeout: float = BUDGET
) -> tuple[int, str]:
    """(status, text) of a POST to `path` on the team server `mcp_url` names (https://host:port),
    TLS 1.3 against the pinned CA, with the bearer token. Raises OSError (a refused connection, a
    certificate that does not match, a timeout) or http.client.HTTPException."""
    from keepfold_business import bridge

    u = urlsplit(mcp_url)
    # the core opener: https only, no proxy, no redirect, the connect pinned to a checked address
    # (a team server is inside the network, so not public_only; link-local stays refused)
    req = urllib.request.Request(
        f"https://{u.netloc.rpartition('@')[2]}{path}",
        body.encode("utf-8"),
        {"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="POST",
    )
    req.policy = core.Policy(public_only=False)
    try:
        with core.opener(context=bridge._tls(ca)).open(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:  # a 401 or 403 is an answer, as with http.client
        with e:
            return e.code, e.read().decode("utf-8", "replace")
    except urllib.error.URLError as e:  # a refused or failed connect: an OSError, as before
        raise (e.reason if isinstance(e.reason, OSError) else e) from None


def _state() -> dict:
    try:
        got = json.loads(Path.home().joinpath(*STATE).read_text("utf-8"))
        return got if isinstance(got, dict) else {}
    except OSError, ValueError:
        return {}


def _remember(key: str, value: str) -> None:
    """`key` is `value` from now on, unless it already is; only the last KEEP keys stay."""
    from keepfold import atomic

    state = _state()
    if state.get(key) == value:
        return
    state.pop(key, None)
    state[key] = value
    path = Path.home().joinpath(*STATE)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic.replace(path, json.dumps(dict(list(state.items())[-KEEP:])), fsync=False)
    except OSError:  # no state: the nudge may be said again, which is harmless
        pass


def _chat(raw: str) -> str | None:
    """The chat's id in the payload, when it is a valid one."""
    from keepfold import prime_hook as ph

    try:
        sid = json.loads(raw).get("session_id")
    except ValueError, AttributeError:
        return None
    return sid if isinstance(sid, str) and ph.SID_RE.fullmatch(sid) else None


def nudge(raw: str, client: str) -> str:
    """The core hook's fallback for this payload: its plain nudge as the hook's JSON output (a
    substantive prompt, or the SessionStart after a compaction, resume or clear), else "". Once
    per chat (and once per start of a chat); a chat the server primed gets none."""
    from keepfold import delta
    from keepfold import prime_hook as ph

    try:
        _, ask = ph.CLIENTS[client]
        hook, sid = json.loads(raw), _chat(raw)
        if sid is None:
            return ""
        event, prompt = hook.get("hook_event_name"), hook.get("prompt")
        key, out = sid, ""
        if event == ask:
            if (
                isinstance(prompt, str)
                and prompt.strip()
                and not ph.MACHINE.match(prompt)
                and not delta.trivial(prompt)
            ):
                out = ph._out(ask, ph.NUDGE)
        elif event == "SessionStart" and hook.get("source") in ph.AGAIN_SOURCES:
            key = sid + "/start"
            out = ph._out(
                "SessionStart", ph.AGAIN_NUDGE.format(source=ph.AGAIN_SOURCES[hook["source"]])
            )
        if not out or key in _state():
            return ""
        _remember(key, "nudged")
        return out
    except Exception:  # noqa: BLE001  (garbage in: nothing out)
        return ""


def answer(
    raw: str, client: str = "claude-code", *, budget: float = BUDGET, settings_path=None
) -> str:
    """The hook's stdout for the payload `raw`: "" in an excluded folder, the server's answer, or
    the nudge."""
    from keepfold import taint
    from keepfold_business import bridge

    try:
        cwd = json.loads(raw).get("cwd")
        if taint.excluded(*taint.session_dirs(cwd if isinstance(cwd, str) else None)):
            return ""  # an excluded folder: nothing is sent, nothing is primed
    except Exception:  # noqa: BLE001  (not JSON: the server will not answer either)
        return nudge(raw, client)
    box: list[str | None] = []

    def ask() -> None:
        try:
            url, token, ca = bridge.settings(None, settings_path)
            status, text = post(
                url, token, ca, f"{HOOK_PATH}?client={quote(client, safe='')}", raw, budget
            )
            box.append(text if status == 200 else None)
            if status == 200 and (sid := _chat(raw)):
                _remember(sid, "ok")  # the team served this chat: a later outage needs no nudge
        except Exception:  # noqa: BLE001  (refused, timed out, no team.json: the nudge)
            box.append(None)

    t = threading.Thread(target=ask, daemon=True)  # the budget is the whole call, not one read
    t.start()
    t.join(budget)
    got = box[0] if box else None
    return got if got is not None else nudge(raw, client)


def run(client: str = "claude-code") -> int:
    """The CLI's `hook`: stdin in, the answer out, always exit 0."""
    try:
        raw = sys.stdin.buffer.read().decode("utf-8", "replace")
        out = answer(raw, client)
    except Exception:  # noqa: BLE001  (a hook never breaks the chat)
        out = ""
    if out:
        sys.stdout.write(out)
        sys.stdout.flush()
    return 0
