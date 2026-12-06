"""`keepfold business hook`: the prompt hook of a member whose computer joined a team (design
§1.5). The AI app runs it with the hook JSON on stdin; it checks the member's own `exclude:`
folders (an excluded folder's prompts never leave the computer), POSTs the JSON to the team
server's `/api/team/hook` with the bearer token over the pinned CA, and prints the answer. When the
server does not answer in `BUDGET` seconds, refuses, or anything else fails, it prints the plain
nudge the local prime hook prints when it cannot prime (`prime_hook.NUDGE`). It never fails (exit
0) and never prints the token.

shortcut: the nudge fallback keeps no state, so while the server is down every substantive prompt
gets it (the local hook says it once per chat); add a per-chat marker if that turns out noisy."""

from __future__ import annotations

import http.client
import json
import sys
import threading
from urllib.parse import quote, urlsplit

BUDGET = 3.0  # seconds, as the core hook's
HOOK_PATH = "/api/team/hook"


def post(mcp_url: str, token: str, ca: str | None, path: str, body: str,
         timeout: float = BUDGET) -> tuple[int, str]:
    """(status, text) of a POST to `path` on the team server `mcp_url` names (https://host:port),
    TLS 1.3 against the pinned CA, with the bearer token. Raises OSError (a refused connection, a
    certificate that does not match, a timeout) or http.client.HTTPException."""
    from keepfold_business import bridge
    u = urlsplit(mcp_url)
    conn = http.client.HTTPSConnection(u.hostname, u.port or 443, timeout=timeout,
                                       context=bridge._tls(ca))
    try:
        conn.request("POST", path, body.encode("utf-8"), {
            "Authorization": f"Bearer {token}", "Content-Type": "application/json"})
        r = conn.getresponse()
        return r.status, r.read().decode("utf-8", "replace")
    finally:
        conn.close()


def nudge(raw: str, client: str) -> str:
    """The core hook's fallback for this payload: its plain nudge as the hook's JSON output (a
    substantive prompt, or the SessionStart after a compaction, resume or clear), else ""."""
    from keepfold import delta
    from keepfold import prime_hook as ph
    try:
        _, ask = ph.CLIENTS[client]
        hook = json.loads(raw)
        if not (isinstance(sid := hook.get("session_id"), str) and ph.SID_RE.fullmatch(sid)):
            return ""
        event, prompt = hook.get("hook_event_name"), hook.get("prompt")
        if event == ask:
            if isinstance(prompt, str) and prompt.strip() and not ph.MACHINE.match(prompt) \
                    and not delta.trivial(prompt):
                return ph._out(ask, ph.NUDGE)
        elif event == "SessionStart" and hook.get("source") in ph.AGAIN_SOURCES:
            return ph._out("SessionStart", ph.AGAIN_NUDGE.format(
                source=ph.AGAIN_SOURCES[hook["source"]]))
    except Exception:  # noqa: BLE001  (garbage in: nothing out)
        pass
    return ""


def answer(raw: str, client: str = "claude-code", *, budget: float = BUDGET,
           settings_path=None) -> str:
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
            status, text = post(url, token, ca, f"{HOOK_PATH}?client={quote(client, safe='')}",
                                raw, budget)
            box.append(text if status == 200 else None)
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
