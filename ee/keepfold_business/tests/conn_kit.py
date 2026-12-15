"""Test-only kit for the connector tests (R45 §3): an in-memory upstream, a fake connector that
implements `conn.Connector` over it, a fake credential store (the R74 seam), a scripted transport
for `egress.fetch_raw`, and a fake clock. No network, no model, no real credstore.

- `Upstream`: scopes (each public or with readers), items, ETags, deletions, and `fail_at`, a set
  of call numbers that raise `UpstreamError`; `calls` counts every connector call (a crash test
  fails call k of a full sync, then syncs clean).
- `FakeConnector(up)`: kind `fake`; every method is one counted call on the upstream.
- `register_fake_kind()`: puts kind `fake` in the registry (config key: `host`).
- `FakeCreds`: a credstore backend in a dict; `use_fake_creds()` installs it.
- `Opener`: replaces `egress._OPENER`; answers with scripted responses, records each request.
- `Clock`: a settable time, for the visibility rules a later task tests."""

from __future__ import annotations

import io
import urllib.error
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from email.message import Message

from keepfold_business import conn

from keepfold import credstore


class UpstreamError(Exception):
    """A failure injected at one call number."""


@dataclass
class Scope:
    public: bool = False
    readers: set[str] = field(default_factory=set)  # connector principals, as `conn.principal`
    etag: str | None = "e1"


@dataclass
class Upstream:
    scopes: dict[str, Scope] = field(default_factory=dict)
    items: dict[str, conn.ItemText] = field(default_factory=dict)
    gone: set[str] = field(default_factory=set)  # keys deleted upstream, for `changes`
    fail_at: set[int] = field(default_factory=set)
    calls: int = 0

    def call(self) -> None:
        self.calls += 1
        if self.calls in self.fail_at:
            raise UpstreamError(f"call {self.calls}")

    def put(
        self,
        key: str,
        scope: str,
        title: str = "t",
        body: str = "b",
        origin: str = "member",
        updated: str = "2026-12-01T00:00:00Z",
    ) -> conn.ItemText:
        self.items[key] = it = conn.ItemText(
            key, scope, "issue", title, body, f"https://x/{key}", "someone", origin, updated
        )
        return it


class FakeConnector:
    kind = "fake"

    def __init__(self, up: Upstream, host: str = "api.fake.test"):
        self.up, self.host = up, host

    def hosts(self) -> tuple[str, ...]:
        return (self.host,)

    def scopes(self, http) -> list[tuple[str, bool]]:
        self.up.call()
        return [(s, v.public) for s, v in sorted(self.up.scopes.items())]

    def changes(self, http, cursor, limit):
        self.up.call()
        out = [conn.Change(k, i.scope, updated=i.updated) for k, i in sorted(self.up.items.items())]
        out += [conn.Change(k, "", deleted=True) for k in sorted(self.up.gone)]
        return out[:limit], "c1", len(out) > limit

    def text(self, http, key):
        self.up.call()
        return self.up.items.get(key)

    def acl(self, http, scope, etag):
        self.up.call()
        s = self.up.scopes[scope]
        if etag is not None and etag == s.etag:
            raise conn.Unchanged
        return conn.Acl(scope, frozenset(s.readers), s.public, s.etag)

    def keys(self, http, scope):
        self.up.call()
        return sorted(k for k, i in self.up.items.items() if i.scope == scope)

    def identities(self, http):
        self.up.call()
        return []


def register_fake_kind(up: Upstream | None = None) -> None:
    """Kind `fake`: its own config key is `host`, checked like any connector host."""

    def check(rest: dict) -> dict:
        if set(rest) - {"host"}:
            raise ValueError("unknown setting")
        return {"host": conn.check_host(rest["host"])} if "host" in rest else {}

    conn.register(
        "fake", check, lambda cfg: FakeConnector(up or Upstream(), cfg.get("host", "api.fake.test"))
    )


class FakeCreds:
    """A credstore backend: the same four calls and two labels, in a dict."""

    label, reason = "fake", ""

    def __init__(self):
        self.data: dict[str, bytes] = {}

    def get(self, name):
        return self.data.get(name)

    def put(self, name, data):
        self.data[name] = data

    def delete(self, name):
        return self.data.pop(name, None) is not None


def use_fake_creds() -> FakeCreds:
    creds = FakeCreds()
    credstore.use(creds)
    return creds


# ---- a scripted transport for egress.fetch_raw ---------------------------------------------------


class Opener:
    """`egress._OPENER`. `script` is a list of (status, headers, body) answers, used in order (the
    last repeats); a status of 400 or more, and 304, is raised as the HTTPError urllib raises."""

    def __init__(self, *script):
        self.script, self.requests = list(script), []

    def open(self, req, timeout=None):
        self.requests.append(req)
        status, headers, body = self.script.pop(0) if len(self.script) > 1 else self.script[0]
        msg = Message()
        for k, v in headers.items():
            msg[k] = v
        if status >= 300:
            raise urllib.error.HTTPError(req.full_url, status, "x", msg, io.BytesIO(body))
        return _Response(status, msg, body)


class _Response(io.BytesIO):
    def __init__(self, status, headers, body):
        super().__init__(body)
        self.status, self.headers = status, headers

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass


class Clock:
    def __init__(self, now: str = "2026-12-08T12:00:00Z"):
        self.t = datetime.fromisoformat(now).astimezone(UTC)

    def __call__(self) -> datetime:
        return self.t

    def advance(self, **kw) -> None:
        self.t += timedelta(**kw)
