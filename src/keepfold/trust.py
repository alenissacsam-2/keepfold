"""Stop trusting an AI app: the owner's per-app switch (P2-081).

`.keepfold/untrusted.json` holds `{"apps": [client names]}`, written only by the Keepfold app and
`keepfold trust` (never from MCP input). A name is the one the server stamped (`grader.client`,
the `open` event's `payload.client`, the X-ray's client): never a tool argument.

While an app is listed, and nothing else changes (every note, event and level stays as written;
switching it back on restores all of it, since each effect is computed from this file at read
time):
- the pages its writes last touched are left out of prime, recall, find, read and context for
  every MCP app (`pages`; the app's own Review in the Keepfold app still shows them);
- a write it sends is refused with a plain message (`refusal`);
- its grades and asks do not count in the levels fold (`counted`: the fold runs over the log
  minus its events). `me/` pages are mixed-author, so they are not withheld as whole pages.
Stdlib and keepfold.vault only, so the levels fold and the prime hook may import it."""

from __future__ import annotations

import json
import logging

from keepfold import events as _events
from keepfold.vault import Vault, invalid

PATH = ".keepfold/untrusted.json"
APP_CLIENT = "keepfold-app"  # the owner's own clicks: never untrusted (levels.APP_CLIENT)
MAX_APPS, NAME_MAX = 30, 100  # NAME_MAX: what the session's open event keeps of a client name
# the change tools that are an AI app's write of a page (origin.AI_TOOLS)
PAGE_TOOLS = ("add", "patch", "propose", "journal")


def load(vault: Vault) -> frozenset[str]:
    """The untrusted client names; none when there is no file or it cannot be read."""
    p = vault.root / PATH
    try:
        apps = json.loads(p.read_bytes())["apps"] if p.is_file() else []
        if not isinstance(apps, list) or not all(isinstance(a, str) for a in apps):
            raise ValueError("apps must be a list of names")
        return frozenset(a[:NAME_MAX] for a in apps)
    except (OSError, ValueError, KeyError, TypeError) as e:
        logging.getLogger(__name__).warning("%s ignored, trusting every app: %s", PATH, e)
        return frozenset()


def set_trusted(vault: Vault, client: str, trusted: bool) -> list[str]:
    """Trust `client` again (True) or stop trusting it; returns the untrusted names, sorted."""
    client = " ".join(str(client).split())[:NAME_MAX]
    if not client:
        raise invalid("Name the app (the name its calls carry, as Connect lists it).")
    if client == APP_CLIENT:
        raise invalid("The Keepfold app is you: it cannot be untrusted.")
    with vault.lock():
        apps = set(load(vault))
        if not trusted and client not in apps and len(apps) >= MAX_APPS:
            raise invalid(f"At most {MAX_APPS} apps can be untrusted at once.")
        apps = apps - {client} if trusted else apps | {client}
        vault.write_text(vault.root / PATH, json.dumps({"apps": sorted(apps)}, indent=2) + "\n")
    return sorted(apps)


def blocked(vault: Vault, client: str | None) -> bool:
    """Is the app a call came from untrusted? A call with no client name is "unknown"."""
    return (client or "unknown")[:NAME_MAX] in load(vault)


def refusal(client: str | None) -> dict:
    """The result of a write from an untrusted app."""
    return {
        "error": "untrusted_app",
        "message": f"The user has stopped trusting {client or 'this app'}, so Keepfold does not "
        "save anything it sends. Reading still works.",
        "next": "Do not retry; tell the user their Keepfold app (Connect AI apps) or "
        "`keepfold trust on` lets this app write again.",
    }


def writers(events) -> dict[str, str]:
    """session id -> the client its `open` event names (the MCP handshake's, server-stamped)."""
    out = {}
    for e in events:
        p = e.get("payload")
        if e.get("kind") == "open" and isinstance(p, dict) and isinstance(p.get("client"), str):
            out[e.get("session")] = p["client"]
    return out


def client_of(ev: dict, sessions: dict[str, str]) -> str | None:
    """The app that wrote an event: its `grader.client`, else the client a `change` event
    stamps, else the client of its session. None for the CLI, an import and the night pass."""
    g, p = ev.get("grader"), ev.get("payload")
    for d in (g, p if ev.get("kind") in ("change", "open") else None):
        if isinstance(d, dict) and isinstance(d.get("client"), str):
            return d["client"][:NAME_MAX]
    return sessions.get(ev.get("session"))


def counted(vault: Vault, events: list[dict]) -> list[dict]:
    """`events` without the ones an untrusted app wrote: the log the levels fold reads. The same
    list when no app is untrusted."""
    bad = load(vault)
    if not bad:
        return events
    sessions = writers(events)
    return [e for e in events if client_of(e, sessions) not in bad]


_MEMO: dict = {}  # vault root -> (log token, names, pages)


def pages(vault: Vault, view) -> frozenset[str]:
    """Ids of the pages whose latest AI write (`change` event, as origin.ai_pages) was an
    untrusted app's. `view`: the shared event view. A trusted app's later write clears it, as
    does trusting the app again. `me/` pages are left out (one page, many authors)."""
    bad = load(vault)
    if not bad:
        return frozenset()
    key = (view.token, bad)
    hit = _MEMO.get(str(vault.root))
    if hit and hit[0] == key:
        return hit[1]
    sessions = writers(view.of_kinds(("open",)))
    latest: dict[str, bool] = {}
    for e in _events.live(view.of_kinds(("change", "void"))):
        c = (e.get("payload") or {}).get("change") if e.get("kind") == "change" else None
        if not isinstance(c, dict) or c.get("tool") not in PAGE_TOOLS or c.get("kind") == "me":
            continue
        pid = c.get("page") if c.get("tool") == "journal" else c.get("id")
        if isinstance(pid, str):
            latest[pid] = client_of(e, sessions) in bad
    out = frozenset(i for i, b in latest.items() if b)
    _MEMO[str(vault.root)] = (key, out)
    return out


def withheld(vault: Vault) -> frozenset[str]:
    """`pages` for a caller with no view of its own (the Claude Code prime hook)."""
    if not load(vault):
        return frozenset()
    return pages(vault, _events.EventLog(vault).view())
