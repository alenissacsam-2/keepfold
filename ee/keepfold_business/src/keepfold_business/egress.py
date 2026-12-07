"""Every way the business package reaches out (design §1.7), in one place. The team server makes
two kinds of outbound call: to the firm's own OIDC provider, at a web sign-in, and, with zero
egress off, to an AI app's client metadata document when it signs in by browser. Every such
request goes through `fetch` here; `kbt/test_egress_kb.py` fails when another module under kb/
reaches the network.

`fetch` sends https only, never through a proxy, never follows a redirect, caps the answer at
1 MB and, under zero egress (the default), refuses a host that does not resolve to private
addresses only, before any connection (`serve`'s socket guard would refuse it again). Errors
name the type only: a URL or an answer can carry a code or a token."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import NamedTuple
from urllib.parse import urlencode, urlsplit

from keepfold import egress as core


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
    Egress("egress.py", "an AI app's client metadata document (its https client id, oauth.py)",
           "a GET of that one document; nothing about the person or the team",
           "only when an AI app signs in by browser, and never while zero_egress is on"),
    Egress("egress.py", "the firm's own SIEM or webhook endpoints (`webhooks:` in team.yaml)",
           "a signed POST of one audit record (page ids hashed, no page text) or the daily "
           "chain head (seq and hash)",
           "only to endpoints an admin listed; under zero_egress only a private-network host"),
)

MAX_BYTES = 1_000_000
TIMEOUT = 10.0
_OPENER = core.opener()


class EgressError(Exception):
    """A refused or failed outbound call; the text is a reason word, never the URL or answer."""


def _private(url: str) -> bool:
    from keepfold_business.server import issuer_is_private
    return issuer_is_private(url)


def fetch(url: str, *, data: dict | None = None, headers: dict | None = None,
          zero_egress: bool = True, private: Callable[[str], bool] | None = None,
          public_only: bool = False, max_bytes: int = MAX_BYTES, body: bytes | None = None,
          expect_json: bool = True) -> dict:
    """GET `url` (or POST `data` form-encoded) and return its JSON object. `public_only` (a URL an
    outsider chose: SSRF) refuses a host with any loopback, private or reserved address. The
    opener pins each connection to an address that passed `core.denied` (a NAT64 or IPv4-mapped
    address counts as the IPv4 inside), so a DNS rebind cannot slip between check and connect;
    link-local (cloud metadata) is refused for every fetch, public_only or not. `body` (bytes) is
    POSTed as is instead of `data`; `expect_json=False` (webhooks) takes any 2xx answer and
    returns {} (a non-2xx answer raises)."""
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise EgressError("https_only")
    if zero_egress and not (private or _private)(url):
        raise EgressError("zero_egress")
    if body is None and data is not None:
        body = urlencode(data).encode()
    req = urllib.request.Request(url, data=body, headers={"Accept": "application/json",
                                                         **(headers or {})})
    req.policy = core.Policy(public_only=public_only)
    # TIMEOUT bounds each socket wait; the deadline bounds the whole answer, so a server that
    # trickles a byte every few seconds cannot hold the thread (read1: one socket read at most)
    deadline, raw = time.monotonic() + TIMEOUT, b""
    try:
        with _OPENER.open(req, timeout=TIMEOUT) as r:
            while len(raw) <= max_bytes:
                if time.monotonic() > deadline:
                    raise EgressError("timeout")
                if not (chunk := r.read1(max_bytes + 1 - len(raw))):
                    break
                raw += chunk
    except (urllib.error.URLError, OSError, ValueError) as e:
        # a refused address names its reason word (not_public, link_local ...)
        why = e if isinstance(e, core.EgressDenied) else getattr(e, "reason", None)
        raise EgressError(why.reason if isinstance(why, core.EgressDenied)
                          else type(e).__name__) from None
    if len(raw) > max_bytes:
        raise EgressError("too_large")
    if not expect_json:
        return {}
    try:
        out = json.loads(raw)
    except ValueError:
        raise EgressError("not_json") from None
    if not isinstance(out, dict):
        raise EgressError("not_json")
    return out
