"""The one place Keepfold fetches a web page (W1). Only `keepfold clip`, and `keepfold_clip` when
`web.agent_fetch` is on, call it; a URL somebody typed or an AI app chose is untrusted, so every
request goes through the pinned opener of egress.py with Policy(public_only=True), never a second
set of address rules.

Each hop (the first request and every redirect, at most 5) is its own request: the URL is checked
again (http or https, no user info, port 80 or 443), then the name is resolved once, every address
is checked and the connection goes to a checked address (egress `_pin`). A redirect is never
followed by urllib (egress.NoRedirect); Location is read from the error and checked as a new URL.

Caps: 10 MB on the wire and 10 MB after gzip or deflate (a bomb fails), 10 s to connect, 30 s in
all (a watchdog cuts the sockets, so a slow drip ends too), 1 request a second per host in this
process. Only text/html, application/xhtml+xml, text/plain and text/markdown come back. No proxy:
pinning needs a direct connection (docs/NETWORK.md). shortcut: the system resolver call has no
timeout of its own, so a DNS server that never answers is cut off only at the next hop or return.
Every error is a `WebFetchError` whose text is a plain sentence and never holds the URL.
"""
from __future__ import annotations

import codecs
import http.client
import ipaddress
import re
import socket
import ssl
import threading
import time
import urllib.error
import urllib.request
import zlib
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _dist_version
from urllib.parse import quote, urljoin, urlsplit, urlunsplit

from keepfold import egress, taint

MAX_BYTES = 10 * 1024 * 1024  # on the wire, and again after decompression
CONNECT_SECONDS = 10.0
TOTAL_SECONDS = 30.0
MAX_HOPS = 5  # redirects followed
PER_HOST_SECONDS = 1.0
MAX_URL = 2048
PORTS = (None, 80, 443)
TYPES = ("text/html", "application/xhtml+xml", "text/plain", "text/markdown")
REDIRECTS = (301, 302, 303, 307, 308)
ENCODINGS = ("identity", "gzip", "x-gzip", "deflate")
_CHUNK = 64 * 1024
_OPENER = egress.opener()
_clock = time.monotonic  # tests replace these two
_sleep = time.sleep
_last: dict[str, float] = {}
_rate = threading.Lock()


class WebFetchError(Exception):
    """A page that was refused or failed; `str()` is a plain sentence without the URL."""


@dataclass(frozen=True)
class Page:
    url: str  # the final address, without user info or fragment
    status: int
    content_type: str
    text: str
    encrypted: bool
    notice: str | None  # set when the page came over plain http


def agent_fetch_on() -> bool:
    """Is `web.agent_fetch` on (default off)? W7's `keepfold_clip` asks before it fetches; the
    person's own `keepfold clip` does not."""
    web = taint.config().get("web")  # the literal key keeps `unknown_keys` from calling it a typo
    return isinstance(web, dict) and egress.allowed("webfetch.py")


def _agent() -> str:
    try:
        v = _dist_version("keepfold")
    except PackageNotFoundError:
        v = "0"
    return f"Keepfold/{v} (+https://github.com/alenissacsam-2/keepfold)"


# ---- the URL rules ---------------------------------------------------------------------------

_HOST = re.compile(r"[a-z0-9_]([a-z0-9_.-]*[a-z0-9_])?")
_META = re.compile(rb"<meta[^>]+?charset\s*=\s*[\"']?\s*([-\w.:]+)", re.I)
_REFUSE = {"link_local", "loopback", "not_public", "multicast"}


def check_url(url) -> str:
    """The URL cleaned for sending (no fragment, a host in ASCII), or WebFetchError. Only http
    and https, no user info, port 80 or 443, a host that is a name or an address literal."""
    if not isinstance(url, str):
        raise WebFetchError("That is not a web address.")
    url = url.strip()
    if not url or len(url) > MAX_URL or any(c <= " " or c in "\\\x7f" for c in url):
        raise WebFetchError("That web address is empty, too long or has characters Keepfold "
                            "will not send.")
    try:
        parts = urlsplit(url)
        port = parts.port
        host = parts.hostname
    except ValueError:
        raise WebFetchError("That web address is not valid.") from None
    if parts.scheme not in ("http", "https"):
        raise WebFetchError("Keepfold fetches only http and https pages.")
    if "@" in parts.netloc:
        raise WebFetchError("Keepfold will not fetch an address with a user name or "
                            "password in it.")
    if port not in PORTS:
        raise WebFetchError("Keepfold fetches only from port 80 or 443.")
    if not host:
        raise WebFetchError("That web address has no site name.")
    try:
        ipaddress.ip_address(host)
        literal = True
    except ValueError:
        literal = False
    if literal:
        netloc = f"[{host}]" if ":" in host else host
    else:
        try:
            host = host.encode("idna").decode("ascii")
        except UnicodeError:
            raise WebFetchError("That site name is not valid.") from None
        if not _HOST.fullmatch(host):
            raise WebFetchError("That site name is not valid.")
        netloc = host
    if port is not None:
        netloc += f":{port}"
    path = quote(parts.path, safe="/%:@!$&'()*+,;=-._~") or "/"
    query = quote(parts.query, safe="/%:@!$&'()*+,;=-._~?")
    return urlunsplit((parts.scheme, netloc, path, query, ""))


# ---- one request per hop ---------------------------------------------------------------------

def _wait(host: str, deadline: float) -> None:
    """At most one request a second to `host` from this process: take the next free slot."""
    with _rate:
        now = _clock()
        at = max(now, _last.get(host, -PER_HOST_SECONDS) + PER_HOST_SECONDS)
        if len(_last) > 256:  # a slot older than a second is free anyway
            for h in [h for h, t in _last.items() if t < now - PER_HOST_SECONDS]:
                del _last[h]
        _last[host] = at
    if at > now:
        if at >= deadline:
            raise WebFetchError("The page took too long, so Keepfold stopped.")
        _sleep(at - now)


def _cut(socks: list, expired: threading.Event) -> None:
    """The watchdog: the total time is up, so end every open connection (a read blocked on a
    slow server then fails at once)."""
    expired.set()
    for s in list(socks):
        try:
            socket.socket.shutdown(s, socket.SHUT_RDWR)  # not SSLSocket's own: it must not
        except OSError:                                  # touch the TLS state mid-read
            pass


def _explain(e: BaseException, expired: bool) -> WebFetchError:
    if expired:
        return WebFetchError("The page took too long, so Keepfold stopped.")
    r = e.reason if isinstance(e, urllib.error.URLError) else e
    if isinstance(r, egress.EgressDenied):
        if r.reason in _REFUSE:
            return WebFetchError("That site is on a private or internal address, so Keepfold "
                                 "will not fetch it.")
        if r.reason == "unresolved":
            return WebFetchError("Keepfold could not find that site.")
        return WebFetchError("Keepfold will not fetch that address.")
    if isinstance(r, TimeoutError):
        return WebFetchError("The site took too long to answer.")
    if isinstance(r, ssl.SSLError):
        return WebFetchError("The site's certificate could not be checked, so Keepfold stopped.")
    if isinstance(e, http.client.HTTPException | zlib.error):
        return WebFetchError("The site sent a reply Keepfold could not read.")
    return WebFetchError("Keepfold could not reach the site.")


def _charset(raw: bytes, header: str | None, html: bool) -> str:
    found = [header] if header else []
    if html and (m := _META.search(raw[:4096])):
        found.append(m[1].decode("ascii", "replace"))
    for cs in found:
        try:
            if codecs.lookup(cs).name != "utf-7":
                return raw.decode(cs, "replace")
        except (LookupError, ValueError):
            continue
    return raw.decode("utf-8", "replace").lstrip("﻿")


def _body(resp, deadline: float) -> bytes:
    """The body, at most MAX_BYTES on the wire and MAX_BYTES after gzip or deflate."""
    enc = (resp.headers.get("Content-Encoding") or "identity").strip().lower()
    if enc not in ENCODINGS:
        raise WebFetchError("The site sent the page in a form Keepfold cannot read.")
    size = resp.headers.get("Content-Length", "")
    if size.isdigit() and int(size) > MAX_BYTES:
        raise WebFetchError("That page is larger than 10 MB, so Keepfold did not fetch it.")
    inflate = None
    out = bytearray()
    wire = 0
    while chunk := resp.read(_CHUNK):
        wire += len(chunk)
        if wire > MAX_BYTES:
            raise WebFetchError("That page is larger than 10 MB, so Keepfold stopped.")
        if _clock() > deadline:
            raise WebFetchError("The page took too long, so Keepfold stopped.")
        if enc == "identity":
            out += chunk
            continue
        if inflate is None:  # gzip has its own header; deflate is a zlib stream, or a bare one
            head = chunk[0] * 256 + chunk[1] if len(chunk) > 1 else 0  # CMF and FLG
            wrapped = head & 0x0F00 == 0x0800 and head % 31 == 0  # a zlib header, else bare deflate
            inflate = zlib.decompressobj(31 if enc != "deflate" else 15 if wrapped else -15)
        data = chunk
        while data:  # `max_length` keeps a bomb from filling memory in one step
            out += inflate.decompress(data, MAX_BYTES + 1 - len(out))
            if len(out) > MAX_BYTES:
                raise WebFetchError("That page is larger than 10 MB once unpacked, so Keepfold "
                                    "stopped.")
            data = inflate.unconsumed_tail
    return bytes(out)


def _read(resp, url: str, deadline: float) -> Page:
    raw_type = resp.headers.get("Content-Type")
    ctype = resp.headers.get_content_type() if raw_type else ""
    if ctype not in TYPES:
        raise WebFetchError("That is not a web page or text file, so Keepfold did not fetch it.")
    raw = _body(resp, deadline)
    https = url.startswith("https:")
    return Page(url, resp.status, ctype,
                _charset(raw, resp.headers.get_content_charset(), ctype != "text/plain"),
                https, None if https else "This page came over plain http, without encryption.")


def fetch(url: str) -> Page:
    """Fetch one page. WebFetchError, with a plain sentence, for every refusal and failure."""
    deadline = _clock() + TOTAL_SECONDS
    socks: list = []
    expired = threading.Event()
    dog = threading.Timer(TOTAL_SECONDS, _cut, (socks, expired))
    dog.daemon = True
    dog.start()
    try:
        cur = check_url(url)
        seen = {cur}
        for hop in range(MAX_HOPS + 1):
            host = urlsplit(cur).hostname
            _wait(host, deadline)
            req = urllib.request.Request(cur, headers={
                "User-Agent": _agent(), "Accept": ", ".join(TYPES) + ";q=0.9, */*;q=0.1",
                "Accept-Encoding": "gzip, deflate"})
            req.policy = egress.Policy(public_only=True, allow_http=True, deadline=deadline,
                                       track=socks)
            try:
                with _OPENER.open(req, timeout=CONNECT_SECONDS) as resp:
                    page = _read(resp, cur, deadline)
                if expired.is_set():  # the watchdog cut the socket: a short read is not a page
                    raise _explain(TimeoutError(), True)
                return page
            except urllib.error.HTTPError as e:
                where = e.headers.get("Location") if e.code in REDIRECTS else None
                code = e.code
                e.close()
                if code in REDIRECTS and not where:
                    raise WebFetchError("The site sent a redirect with no address.") from None
                if not where:
                    raise WebFetchError(f"The site answered with an error ({code}).") from None
            if hop == MAX_HOPS:
                raise WebFetchError("The page redirected more than 5 times, so Keepfold stopped.")
            nxt = check_url(urljoin(cur, where.strip()) if len(where) <= MAX_URL else "")
            if cur.startswith("https:") and nxt.startswith("http:"):
                raise WebFetchError("A secure page sent Keepfold to plain http, so it stopped.")
            if nxt in seen:
                raise WebFetchError("The page redirects in a circle, so Keepfold stopped.")
            seen.add(nxt)
            cur = nxt
    except WebFetchError:
        raise
    except (OSError, http.client.HTTPException, zlib.error, ValueError) as e:
        raise _explain(e, expired.is_set()) from None
    finally:
        dog.cancel()
