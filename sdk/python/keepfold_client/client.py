"""The client. Standard library only. The token goes into one header and nowhere else: it is not in
`repr`, `str`, an exception, or a log line, and a redirect is never followed (urllib would resend
the Authorization header to the new host)."""

from __future__ import annotations

import json
import ssl
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")
MAX_BODY = 32 * 1024 * 1024  # a reply larger than this is refused, not read into memory


class KeepfoldError(Exception):
    """A failed call: `code` (the server's error code), `message`, HTTP `status` (0: no answer)."""

    def __init__(self, code: str, message: str, status: int):
        super().__init__(f"{code} ({status}): {message}")
        self.code, self.message, self.status = code, message, status


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse every redirect, so the Authorization header never goes to another host."""

    def redirect_request(self, *a, **k):
        return None  # the 3xx then surfaces as an HTTPError


class Client:
    """A connection to one team server: `call`, `find`, `read`, `add`, `log` and `me`.

    `base_url` is https (http only for localhost); `token` is a bearer token the server issued.
    """

    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        ca_file: str | None = None,
        timeout: float = 30,
        client_name: str | None = None,
    ):
        parts = urllib.parse.urlsplit(base_url)
        local = (parts.hostname or "") in LOCAL_HOSTS
        if (
            parts.scheme not in ("https", "http")
            or not parts.hostname
            or (parts.scheme == "http" and not local)
        ):
            raise ValueError("base_url must be https (http only for localhost, 127.0.0.1 or ::1).")
        if not token or not token.isascii() or not token.isprintable() or " " in token:
            raise ValueError("token is not a valid bearer token.")  # never quotes the token
        self._base = base_url.rstrip("/") + "/api/v1"
        self._token = token
        self._timeout = timeout
        self._client_name = client_name
        handlers: list[Any] = [_NoRedirect()]
        if parts.scheme == "https":
            handlers.append(
                urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=ca_file))
            )
        self._opener = urllib.request.build_opener(*handlers)

    def __repr__(self) -> str:
        return f"Client({self._base!r})"

    __str__ = __repr__

    def __getstate__(self):
        raise TypeError("Client holds a token and cannot be pickled.")

    # ---- calls -----------------------------------------------------------------------------------

    def call(self, tool: str, **args: Any) -> dict[str, Any]:
        """Run a tool by name; returns its result object."""
        path = "/tools/" + urllib.parse.quote(tool, safe="")
        return self._send("POST", path, body=args)["result"]

    def find(
        self,
        q: str,
        *,
        limit: int | None = None,
        where: str | None = None,
        since: str | None = None,
        until: str | None = None,
        source: str | None = None,
        space: str | None = None,
    ) -> dict[str, Any]:
        """Search the pages you may read; the filters narrow by date, source and space."""
        params = {
            "q": q,
            "limit": limit,
            "where": where,
            "since": since,
            "until": until,
            "source": source,
            "space": space,
        }
        query = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
        return self._send("GET", f"/find?{query}")["result"]

    def read(self, ref: str) -> dict[str, Any]:
        """A page by id or `@space/id`."""
        return self._send("GET", "/pages/" + urllib.parse.quote(ref, safe="@/"))["result"]

    def add(self, kind: str, title: str, **more: Any) -> dict[str, Any]:
        """Add a page (`keepfold_add`); `more` carries the tool's other fields."""
        return self.call("keepfold_add", kind=kind, title=title, **more)

    def log(self, kind: str, payload: dict[str, Any], **more: Any) -> dict[str, Any]:
        """Record an event (`keepfold_log`); the server stamps its id, time and source."""
        return self.call("keepfold_log", kind=kind, payload=payload, **more)

    def me(self) -> dict[str, Any]:
        """Your user id, role, and the spaces you may read and write."""
        return self._send("GET", "/me")

    # ---- transport -------------------------------------------------------------------------------

    def _send(self, method: str, path: str, body: dict | None = None) -> dict[str, Any]:
        """One request; the decoded JSON object, or a `KeepfoldError` for any failure."""
        headers = {"Authorization": f"Bearer {self._token}", "Accept": "application/json"}
        if self._client_name:
            headers["X-Keepfold-Client"] = self._client_name
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self._base + path, data=data, headers=headers, method=method)
        try:
            with self._opener.open(req, timeout=self._timeout) as resp:
                status, raw = resp.status, resp.read(MAX_BODY + 1)
        except urllib.error.HTTPError as e:
            status, raw = e.code, e.read(MAX_BODY + 1)
        # A body over the server cap gets a 413 and a closed socket; the reset can drop the 413, so
        # an oversized upload may read as connection_failed (status 0). Keep bodies under 1 MB.
        except (OSError, ValueError) as e:  # the type only: no URL or header in the message
            raise KeepfoldError(
                "connection_failed", f"No answer from the server ({type(e).__name__}).", 0
            ) from None
        if len(raw) > MAX_BODY:
            raise KeepfoldError("bad_response", "The reply is too large.", status)
        try:
            out = json.loads(raw)
        except ValueError:
            out = None
        if status >= 300 or not isinstance(out, dict):
            err = out.get("error") if isinstance(out, dict) else None
            if isinstance(err, dict):
                raise KeepfoldError(
                    str(err.get("code", "error")), str(err.get("message", "")), status
                )
            raise KeepfoldError("bad_response", "The server sent no usable answer.", status)
        return out
