"""Whether a Keepfold app runs now, and its wake link. Core, not an interface: the state mover
(`localstate_move`) asks it before it trusts a live pid in app.json. `app/server/lifecycle.py`
re-exports `state_file` and `running_url`; the app's second launch and the install flow call them
there. The state file is the one an app leaves at `~/.keepfold/app.json`."""

from __future__ import annotations

import http.client
import json
from pathlib import Path

from keepfold import pids

HOST = "127.0.0.1"  # the app's loopback address; app/server/web.py re-exports it


def state_file() -> Path:
    """The file a running app leaves so a second launch can find it."""
    return Path.home() / ".keepfold" / "app.json"


def running_url() -> str | None:
    """The link of a Keepfold app that runs now (app.json names it, its pid is alive and it
    answers with its wake token), else None: a stale or unreadable file is ignored. The pid
    comes first: after a crash another user's program may hold the port, and the key goes to
    it. The link's `?t=` is the wake token: it can show, wake and ask for a browser tab (see
    show_window, show_capture, open_browser), never open the page's data."""
    try:
        s = json.loads(state_file().read_text(encoding="utf-8"))
        port, token, pid = int(s["port"]), str(s.get("wake_token") or s["token"]), s["pid"]
    except OSError, ValueError, KeyError, TypeError:
        return None
    if type(pid) is not int or not pids.alive(pid):
        return None
    c = http.client.HTTPConnection(HOST, port, timeout=2)
    try:
        c.request("GET", "/api/job", headers={"Host": f"{HOST}:{port}", "X-Keepfold-Token": token})
        ok = c.getresponse().status == 200
    except OSError:
        return None
    finally:
        c.close()
    return f"http://{HOST}:{port}/?t={token}" if ok else None
