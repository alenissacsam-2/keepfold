"""Every way the business package reaches out (design §1.7), in one place. The team server makes
exactly one kind of outbound call: to the firm's own OIDC provider, at a web sign-in. Every such
request goes through `fetch` here; `kbt/test_egress_kb.py` fails when another module under kb/
reaches the network.

`fetch` sends https only, never through a proxy, never follows a redirect, caps the answer at
1 MB and, under zero egress (the default), refuses a host that does not resolve to private
addresses only, before any connection (`serve`'s socket guard would refuse it again). Errors
name the type only: a URL or an answer can carry a code or a token."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import NamedTuple
from urllib.parse import urlencode, urlsplit

from keepfold.localllm import _NoRedirect


class Egress(NamedTuple):
    module: str  # path under kb/
    dest: str
    what: str
    when: str


REGISTRY: tuple[Egress, ...] = (
    Egress("egress.py", "the firm's OIDC provider (an `oidc:` issuer in team.yaml)",
           "a request for its discovery document and signing keys (JWKS), and the one-time "
           "sign-in code with its PKCE verifier and the client id (and secret, when set)",
           "only when someone signs in to the team web through that provider"),
)

MAX_BYTES = 1_000_000
TIMEOUT = 10.0
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


class EgressError(Exception):
    """A refused or failed outbound call; the text is a reason word, never the URL or answer."""


def _private(url: str) -> bool:
    from keepfold_business.server import issuer_is_private
    return issuer_is_private(url)


def fetch(url: str, *, data: dict | None = None, headers: dict | None = None,
          zero_egress: bool = True, private: Callable[[str], bool] | None = None) -> dict:
    """GET `url` (or POST `data` form-encoded) and return its JSON object."""
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise EgressError("https_only")
    if zero_egress and not (private or _private)(url):
        raise EgressError("zero_egress")
    body = urlencode(data).encode() if data is not None else None
    req = urllib.request.Request(url, data=body, headers={"Accept": "application/json",
                                                         **(headers or {})})
    try:
        with _OPENER.open(req, timeout=TIMEOUT) as r:
            raw = r.read(MAX_BYTES + 1)
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise EgressError(type(e).__name__) from None
    if len(raw) > MAX_BYTES:
        raise EgressError("too_large")
    try:
        out = json.loads(raw)
    except ValueError:
        raise EgressError("not_json") from None
    if not isinstance(out, dict):
        raise EgressError("not_json")
    return out
