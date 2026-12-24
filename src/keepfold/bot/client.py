"""The only code that talks to Telegram: one Bot API call over keepfold.egress's pinned opener.

The call is refused before any socket opens unless the bot's switch (`bot.enabled`) is on, so
"off" means no request at all. Only api.telegram.org may be reached (`POLICY`). The token sits in
the URL path, so no error here carries the URL or the server's text: `BotError.reason` is one
word. Tests point BASE and POLICY at a fake server on loopback."""

from __future__ import annotations

import json
import urllib.error
import urllib.request

from keepfold import egress

MODULE = "bot/client.py"  # its key in egress.REGISTRY
BASE = "https://api.telegram.org"
POLICY = egress.Policy(hosts=("api.telegram.org",))
MAX_REPLY = 1 << 20  # bytes of a reply we read


class BotError(Exception):
    """A call that did not work. `reason`: off, token, busy, rate, network or reply."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def call(token: str, method: str, params: dict | None = None, *, wait: int = 0):
    """The `result` of one Bot API method. `wait`: seconds the server may hold a getUpdates open."""
    if not egress.allowed(MODULE, stamp=True):
        raise BotError("off")
    req = urllib.request.Request(
        f"{BASE}/bot{token}/{method}",
        json.dumps(params or {}).encode(),
        {"Content-Type": "application/json"},
    )
    req.policy = POLICY  # type: ignore[attr-defined]
    try:
        with egress.opener().open(req, timeout=wait + 10) as r:
            body = json.loads(r.read(MAX_REPLY))
    except urllib.error.HTTPError as e:
        raise BotError(_WHY.get(e.code, "network")) from None
    except OSError, ValueError:  # a refused connection, a timeout, a reply that is not JSON
        raise BotError("network") from None
    if not isinstance(body, dict) or body.get("ok") is not True:
        raise BotError("reply")
    return body.get("result")


# 401 and 404: Telegram does not know the token; 409: another getUpdates is open; 429: slow down
_WHY = {401: "token", 404: "token", 409: "busy", 429: "rate"}
