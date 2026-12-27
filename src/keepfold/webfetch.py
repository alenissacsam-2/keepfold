"""The one place Keepfold fetches a web page. Only `keepfold clip`, and `keepfold_clip` when
`web.agent_fetch` is on, call it; a URL somebody typed or an AI app chose is untrusted, so every
request goes through the pinned opener of egress.py with Policy(public_only=True), never a second
set of address rules.

Each hop (the first request and every redirect, at most 5) is its own request: the URL is checked
again (http or https, no user info, port 80 or 443), then the name is resolved once, every address
is checked and the connection goes to a checked address (egress `_pin`). A redirect is never
followed by urllib (egress.NoRedirect); Location is read from the error and checked as a new URL.

Caps: 10 MB on the wire and 10 MB after gzip or deflate (a bomb fails), 10 s to connect, 30 s in
all (a watchdog cuts the sockets, so a slow drip ends too), 1 request a second per host in this
process (a longer robots.txt Crawl-delay, at most 30 s, replaces the second). Before every hop the
site's robots.txt is asked (webrobots; it is fetched through the same hops, with no check of
its own, and a refusal is a plain sentence). Only text/html, application/xhtml+xml, text/plain
and text/markdown come back, and application/pdf (20 MB caps) when the caller asks (`pdf=True`).
No proxy: pinning needs a direct connection (docs/NETWORK.md).
The name lookup runs in a worker thread and is given up on after 5 s (egress `dns_timeout`).
Every error is a `WebFetchError` whose text is a plain sentence and never holds the URL.
"""

from __future__ import annotations

import codecs
import contextlib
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

from keepfold import egress, taint, webrobots

MAX_BYTES = 10 * 1024 * 1024  # on the wire, and again after decompression
PDF_BYTES = 20 * 1024 * 1024  # the same two caps for a PDF (`pdf=True`)
CONNECT_SECONDS = 10.0
TOTAL_SECONDS = 30.0
MAX_HOPS = 5  # redirects followed
DNS_SECONDS = 5.0  # one name lookup
PER_HOST_SECONDS = 1.0  # at least this long between two requests to one host
MAX_URL = 2048  # characters
PORTS = (None, 80, 443)  # None: no port written in the address
# content types that come back as text (a PDF only when the caller asks)
TYPES = ("text/html", "application/xhtml+xml", "text/plain", "text/markdown")
PDF = "application/pdf"
REDIRECTS = (301, 302, 303, 307, 308)  # statuses whose Location is followed
# Content-Encoding values Keepfold can undo (it asks for gzip and deflate)
ENCODINGS = ("identity", "gzip", "x-gzip", "deflate")
PATH_SAFE = "/%:@!$&'()*+,;=-._~"  # kept as typed in an address's path; `<`, `>` and `"` are not
_CHUNK = 64 * 1024
_ROBOTS = True  # the tests of the bare fetcher turn this off; nothing else does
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
    data: bytes = b""  # a PDF's raw bytes (`text` is then empty); never decoded here


def agent_fetch_on() -> bool:
    """Is `web.agent_fetch` on (default off)? `keepfold_clip` asks before it fetches; the
    person's own `keepfold clip` does not."""
    web = taint.config().get("web")  # the literal key keeps `unknown_keys` from calling it a typo
    return isinstance(web, dict) and egress.allowed("webfetch.py")


def _agent() -> str:
    """The User-Agent: Keepfold, its version and where it lives."""
    try:
        version = _dist_version("keepfold")
    except PackageNotFoundError:
        version = "0"
    return f"Keepfold/{version} (+https://github.com/alenissacsam-2/keepfold)"


# ---- the URL rules ---------------------------------------------------------------------------

_HOST = re.compile(r"[a-z0-9_]([a-z0-9_.-]*[a-z0-9_])?")
_META = re.compile(rb"<meta[^>]+?charset\s*=\s*[\"']?\s*([-\w.:]+)", re.IGNORECASE)
_REFUSE = {"link_local", "loopback", "not_public", "multicast"}
_TOO_LONG = "The page took too long, so Keepfold stopped."


def check_url(url) -> str:
    """The URL cleaned for sending (no fragment, a host in ASCII), or WebFetchError. Only http
    and https, no user info, port 80 or 443, a host that is a name or an address literal."""
    url = _sendable(url)
    try:
        parts = urlsplit(url)
        port = parts.port
        host = parts.hostname
    except ValueError:
        raise WebFetchError("That web address is not valid.") from None
    if parts.scheme not in ("http", "https"):
        raise WebFetchError("Keepfold fetches only http and https pages.")
    if "@" in parts.netloc:
        raise WebFetchError(
            "Keepfold will not fetch an address with a user name or password in it."
        )
    if port not in PORTS:
        raise WebFetchError("Keepfold fetches only from port 80 or 443.")
    if not host:
        raise WebFetchError("That web address has no site name.")
    netloc = _ascii_host(host) + (f":{port}" if port is not None else "")
    path = quote(parts.path, safe=PATH_SAFE) or "/"
    query = quote(parts.query, safe=PATH_SAFE + "?")
    return urlunsplit((parts.scheme, netloc, path, query, ""))


def _sendable(url) -> str:
    """`url` stripped, or WebFetchError when it is not text, is empty, is too long or holds a
    space, control character or backslash."""
    if not isinstance(url, str):
        raise WebFetchError("That is not a web address.")
    url = url.strip()
    if not url or len(url) > MAX_URL or any(c <= " " or c in "\\\x7f" for c in url):
        raise WebFetchError(
            "That web address is empty, too long or has characters Keepfold will not send."
        )
    return url


def _ascii_host(host: str) -> str:
    """The host as written into the address: an IP literal (a v6 one in brackets) or a name in
    ASCII (IDNA); WebFetchError for a name that is not valid."""
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        return f"[{host}]" if ":" in host else host
    try:
        host = host.encode("idna").decode("ascii")
    except UnicodeError:
        raise WebFetchError("That site name is not valid.") from None
    if not _HOST.fullmatch(host):
        raise WebFetchError("That site name is not valid.")
    return host


# ---- one request per hop ---------------------------------------------------------------------


def _wait(host: str, deadline: float, gap: float = PER_HOST_SECONDS) -> None:
    """At most one request a second to `host` from this process (`gap` seconds when its
    robots.txt asks for a longer Crawl-delay): take the next free slot. A robots.txt request
    takes no slot, so a long Crawl-delay never makes the first page of a fetch time out."""
    with _rate:
        now = _clock()
        slot_at = max(now, _last.get(host, -gap) + gap)
        if len(_last) > 256:  # a slot older than a second is free
            # shortcut: a Crawl-delay host is forgotten too, once 256 other hosts were fetched
            stale = [name for name, taken in _last.items() if taken < now - PER_HOST_SECONDS]
            for name in stale:
                del _last[name]
        _last[host] = slot_at
    if slot_at > now:
        if slot_at >= deadline:
            raise WebFetchError(_TOO_LONG)
        _sleep(slot_at - now)


def _cut(sockets: list, expired: threading.Event) -> None:
    """The watchdog: the total time is up, so end every open connection (a read blocked on a
    slow server then fails at once)."""
    expired.set()
    for sock in list(sockets):
        # touch the TLS state mid-read
        with contextlib.suppress(OSError):
            socket.socket.shutdown(sock, socket.SHUT_RDWR)  # not SSLSocket's own: it must not


def _explain(e: BaseException, expired: bool) -> WebFetchError:
    """The plain sentence for a failed request."""
    if expired:
        return WebFetchError(_TOO_LONG)
    cause = e.reason if isinstance(e, urllib.error.URLError) else e
    if isinstance(cause, egress.EgressDenied):
        return WebFetchError(_refusal(cause.reason))
    if isinstance(cause, TimeoutError):
        return WebFetchError("The site took too long to answer.")
    if isinstance(cause, ssl.SSLError):
        return WebFetchError("The site's certificate could not be checked, so Keepfold stopped.")
    if isinstance(e, http.client.HTTPException | zlib.error):
        return WebFetchError("The site sent a reply Keepfold could not read.")
    return WebFetchError("Keepfold could not reach the site.")


def _refusal(reason: str) -> str:
    """What egress's refusal `reason` means for the person."""
    if reason in _REFUSE:
        return "That site is on a private or internal address, so Keepfold will not fetch it."
    if reason == "dns_timeout":
        return "Keepfold could not look up that site in time."
    if reason == "unresolved":
        return "Keepfold could not find that site."
    return "Keepfold will not fetch that address."


def _charset(raw: bytes, header: str | None, html: bool) -> str:
    """`raw` as text: in the header's charset, else the one a `meta` tag names (HTML only), else
    UTF-8. UTF-7 is never used, and a name Python does not know is skipped."""
    found = [header] if header else []
    if html and (meta := _META.search(raw[:4096])):
        found.append(meta[1].decode("ascii", "replace"))
    for charset in found:
        try:
            if codecs.lookup(charset).name != "utf-7":
                return raw.decode(charset, "replace")
        except LookupError, ValueError:
            continue
    return raw.decode("utf-8", "replace").lstrip("﻿")


def _body(resp, deadline: float, limit: int = 0, cap: int = MAX_BYTES) -> bytes:
    """The body, at most `cap` on the wire and `cap` after gzip or deflate. With `limit`
    (robots.txt) the first `limit` bytes are returned and the rest is not read."""
    enc = _encoding(resp, cap)
    inflate = None
    out = bytearray()
    wire = 0
    while chunk := resp.read(_CHUNK):
        wire += len(chunk)
        if wire > cap:
            raise WebFetchError(f"That page is larger than {_megabytes(cap)}, so Keepfold stopped.")
        if _clock() > deadline:
            raise WebFetchError(_TOO_LONG)
        if enc == "identity":
            out += chunk
        else:
            if inflate is None:
                inflate = _inflater(enc, chunk)
            _unpack(inflate, chunk, out, cap)
        if limit and len(out) >= limit:
            return bytes(out[:limit])
    if _cut_off(inflate):
        raise WebFetchError("The site sent a reply Keepfold could not read.")
    return bytes(out)


def _cut_off(inflate) -> bool:
    """A compressed body whose stream ended before its last byte: the page was cut off."""
    return inflate is not None and not inflate.eof


def _megabytes(cap: int) -> str:
    """A size cap as it is written in the messages."""
    return f"{cap // 2**20} MB"


def _encoding(resp, cap: int) -> str:
    """The Content-Encoding to undo, or WebFetchError for one Keepfold cannot read or a
    Content-Length already over `cap`."""
    enc = (resp.headers.get("Content-Encoding") or "identity").strip().lower()
    if enc not in ENCODINGS:
        raise WebFetchError("The site sent the page in a form Keepfold cannot read.")
    size = resp.headers.get("Content-Length", "")
    if size.isdigit() and int(size) > cap:
        raise WebFetchError(
            f"That page is larger than {_megabytes(cap)}, so Keepfold did not fetch it."
        )
    return enc


def _inflater(enc: str, first_chunk: bytes):
    """A decompressor for `enc`. gzip has its own header; deflate is a zlib stream, or a bare
    one, which the first two bytes (CMF and FLG) tell apart."""
    head = first_chunk[0] * 256 + first_chunk[1] if len(first_chunk) > 1 else 0
    wrapped = head & 0x0F00 == 0x0800 and head % 31 == 0  # a zlib header, else bare deflate
    return zlib.decompressobj(31 if enc != "deflate" else 15 if wrapped else -15)


def _unpack(inflate, chunk: bytes, out: bytearray, cap: int) -> None:
    """Add what `chunk` unpacks to into `out`; a result over `cap` is a bomb and fails."""
    data = chunk
    while data:  # `max_length` keeps a bomb from filling memory in one step
        out += inflate.decompress(data, cap + 1 - len(out))
        if len(out) > cap:
            raise WebFetchError(
                f"That page is larger than {_megabytes(cap)} once unpacked, so Keepfold stopped."
            )
        data = inflate.unconsumed_tail


def _read(resp, url: str, deadline: float, robots: bool = False, pdf: bool = False) -> Page:
    raw_type = resp.headers.get("Content-Type")
    ctype = resp.headers.get_content_type() if raw_type else ""
    is_pdf = pdf and ctype == PDF
    if ctype not in TYPES and not robots and not is_pdf:  # robots.txt is text, whatever its type
        raise WebFetchError(
            "That is not a web page, text file or PDF, so Keepfold did not fetch it."
            if pdf
            else "That is not a web page or text file, so Keepfold did not fetch it."
        )
    raw = _body(
        resp, deadline, webrobots.MAX_BYTES if robots else 0, PDF_BYTES if is_pdf else MAX_BYTES
    )
    https = url.startswith("https:")
    notice = None if https else "This page came over plain http, without encryption."
    if is_pdf:
        return Page(url, resp.status, ctype, "", https, notice, raw)
    text = _charset(raw, resp.headers.get_content_charset(), ctype != "text/plain")
    return Page(url, resp.status, ctype, text, https, notice)


def _origin(url: str) -> tuple[str, str]:
    """(the cache key scheme://host:port, the robots.txt address) of a checked URL."""
    parts = urlsplit(url)
    port = parts.port or (443 if parts.scheme == "https" else 80)
    return (
        f"{parts.scheme}://{parts.hostname}:{port}",
        f"{parts.scheme}://{parts.netloc}/robots.txt",
    )


def _robots_text(url: str, deadline: float, sockets: list, expired) -> tuple[int, str]:
    """robots.txt through the same hops as a page (pin, policy, caps, at most 5 redirects) but
    with no robots check of its own. (status, text); status 0 is a failed request."""
    try:
        page = _follow(url, deadline, sockets, expired, robots=True)
        return page.status, page.text
    except (WebFetchError, OSError, http.client.HTTPException, zlib.error, ValueError) as e:
        if expired.is_set():
            raise _explain(TimeoutError(), True) from None
        r = e.reason if isinstance(e, urllib.error.URLError) else e
        if isinstance(r, egress.EgressDenied):  # the page would be refused the same way: say so
            raise _explain(e, False) from None
        return 0, ""


def _gap(url: str, deadline: float, sockets: list, expired) -> float:
    """Check robots.txt for `url`: WebFetchError if it asks us to stay away, else the wait
    between requests to this host (1 s, or its Crawl-delay if longer, at most 30 s)."""
    key, robots = _origin(url)
    parts = urlsplit(url)
    rules = webrobots.rules_for(key, lambda: _robots_text(robots, deadline, sockets, expired))
    if rules is webrobots.DENY_ALL:  # its robots.txt failed (a 5xx, a timeout): treated as closed
        raise WebFetchError(
            "Keepfold could not read this site's robots.txt, so it did not fetch the page."
        )
    if not rules.allows(parts.path + (f"?{parts.query}" if parts.query else "")):
        raise WebFetchError("This site's robots.txt asks automated tools not to fetch this page.")
    return max(PER_HOST_SECONDS, rules.delay)


def _follow(
    start: str, deadline: float, sockets: list, expired, *, robots: bool = False, pdf: bool = False
) -> Page:
    """Request `start` (already checked) and follow redirects, each hop checked again. A page
    hop first asks robots.txt; a robots hop (`robots=True`) does not, takes no per-host slot,
    accepts any content type and returns an error status as a Page instead of raising."""
    cur = start
    seen = {cur}
    for hop in range(MAX_HOPS + 1):
        _pace(cur, deadline, sockets, expired, robots)
        answer = _request(cur, deadline, sockets, expired, robots=robots, pdf=pdf)
        if isinstance(answer, Page):
            return answer
        if hop == MAX_HOPS:
            raise WebFetchError("The page redirected more than 5 times, so Keepfold stopped.")
        cur = _next_hop(cur, answer, seen)
    raise AssertionError("unreachable")


def _pace(url: str, deadline: float, sockets: list, expired, robots: bool) -> None:
    """Before a page hop: ask robots.txt and take the host's next request slot. A robots.txt
    hop does neither."""
    if robots:
        return
    gap = _gap(url, deadline, sockets, expired) if _ROBOTS else PER_HOST_SECONDS
    _wait(urlsplit(url).hostname, deadline, gap)


def _request(
    url: str, deadline: float, sockets: list, expired, *, robots: bool, pdf: bool
) -> Page | str:
    """One request through the pinned opener: the Page it answered, or the Location text when
    it redirected. Any other error status is a WebFetchError (a robots hop returns it as a Page)."""
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": _agent(),
            "Accept": ", ".join(TYPES + (PDF,) * pdf) + ";q=0.9, */*;q=0.1",
            "Accept-Encoding": "gzip, deflate",
        },
    )
    req.policy = egress.Policy(
        public_only=True,
        allow_http=True,
        deadline=deadline,
        track=sockets,
        lookup_seconds=DNS_SECONDS,
    )
    try:
        with _OPENER.open(req, timeout=CONNECT_SECONDS) as resp:
            page = _read(resp, url, deadline, robots, pdf)
        if expired.is_set():  # the watchdog cut the socket: a short read is not a page
            raise _explain(TimeoutError(), True)
        return page
    except urllib.error.HTTPError as e:
        where = e.headers.get("Location") if e.code in REDIRECTS else None
        code = e.code
        e.close()
        if robots and not where:
            return Page(url, code, "", "", url.startswith("https:"), None)
        if code in REDIRECTS and not where:
            raise WebFetchError("The site sent a redirect with no address.") from None
        if not where:
            raise WebFetchError(f"The site answered with an error ({code}).") from None
        return where


def _next_hop(cur: str, where: str, seen: set[str]) -> str:
    """The checked address a redirect from `cur` to `where` leads to; WebFetchError for a step
    from https down to http or back to an address already visited (`seen`, which grows)."""
    next_url = check_url(urljoin(cur, where.strip()) if len(where) <= MAX_URL else "")
    if cur.startswith("https:") and next_url.startswith("http:"):
        raise WebFetchError("A secure page sent Keepfold to plain http, so it stopped.")
    if next_url in seen:
        raise WebFetchError("The page redirects in a circle, so Keepfold stopped.")
    seen.add(next_url)
    return next_url


def fetch(url: str, pdf: bool = False) -> Page:
    """Fetch one page. WebFetchError, with a plain sentence, for every refusal and failure. With
    `pdf=True` an application/pdf answer is allowed too (up to 20 MiB, raw bytes in `Page.data`)."""
    deadline = _clock() + TOTAL_SECONDS
    sockets: list = []
    expired = threading.Event()
    watchdog = threading.Timer(TOTAL_SECONDS, _cut, (sockets, expired))
    watchdog.daemon = True
    watchdog.start()
    try:
        page = _follow(check_url(url), deadline, sockets, expired, pdf=pdf)
        if expired.is_set():  # the cut ended a read in time to look whole: it is not
            raise WebFetchError(_TOO_LONG)
        return page
    except WebFetchError:
        if expired.is_set():  # on POSIX the cut reads as a clean EOF, so a reply cut in its
            raise WebFetchError(_TOO_LONG) from None  # headers looks like one with no type
        raise
    except (OSError, http.client.HTTPException, zlib.error, ValueError) as e:
        raise _explain(e, expired.is_set()) from None
    finally:
        watchdog.cancel()
