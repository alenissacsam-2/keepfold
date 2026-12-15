"""Helpers for the team web page tests (B9): a signed-in request as a user of the gate world."""

from __future__ import annotations

import json

ORIGIN = "https://team.test"


def call(w, who: str | None, method: str, path: str, body=None):
    """`method path` as `who` (a user of `gate_kit.World` with a web session; None: anonymous).
    A POST sends JSON with the session's CSRF token and the server's Origin."""
    s = w.web.get(who, {}) if who else {}
    headers = {
        "Origin": ORIGIN,
        "Content-Type": "application/json",
        "X-Keepfold-CSRF": s.get("csrf", ""),
    }
    return w.client.request(
        method,
        path,
        headers=headers,
        cookies={"kf_session": s.get("cookie", "")},
        content=json.dumps({} if body is None else body) if method != "GET" else None,
    )
