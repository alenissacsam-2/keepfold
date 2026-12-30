"""Every way data can leave Keepfold, in one place. tests/test_egress.py fails when code under
src/keepfold reaches the network from a module that has no entry here, and when an entry's module
no longer does; `keepfold doctor --privacy` and the app's Status print `summary()`.

`loopback` is True when nothing leaves this PC (127.0.0.1 only, or nothing sent at all).
`switch` is the config key that turns an automatic call on, or "click" for calls made only
when the person clicks or says yes; a loopback entry has none. `allowed` gates every automatic
call; its last run on this machine is kept in ~/.keepfold/egress-runs.json, never in the vault."""

from __future__ import annotations

import http.client
import ipaddress
import json
import logging
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import NamedTuple

from keepfold import kfhome

log = logging.getLogger(__name__)


class Egress(NamedTuple):
    module: str  # path under src/keepfold
    dest: str  # host, or a plain name for one the person chooses
    what: str  # what is sent or fetched, in plain words
    when: str  # who starts it
    loopback: bool = False
    switch: str | None = None  # "section.key" in config.yaml, or "click"; None when loopback


REGISTRY: tuple[Egress, ...] = (
    Egress(
        "update.py",
        "api.github.com, github.com and its download hosts",
        "a request for the newest Keepfold version (nothing about you, not even your version) "
        "and, when there is a newer one, the installer and its checksum",
        "a minute after the app starts and every 6 hours while it runs, only when Status → "
        "Updates → Check for updates automatically is on (it starts off), and when you click "
        "Check for updates or Update now",
        switch="app.update_check",
    ),
    Egress(
        "app/wizard.py",
        "ollama.com, registry.ollama.ai, git-scm.com, github.com (Ollama's releases) and LM "
        "Studio's catalogue",
        "the name of a local model to look up its size, and the downloads of Ollama, Git "
        "or a local model (through winget, Homebrew, ollama pull or lms get)",
        "only when you click Install, Download or Get in Setup or Local model",
        switch="click",
    ),
    Egress(
        "voice_memos.py",
        "pypi.org, files.pythonhosted.org, huggingface.co and Hugging Face's file hosts (hf.co)",
        "the faster-whisper package and the speech model for voice memos",
        "only when you run `keepfold model download --voice` or click its Download button",
        switch="click",
    ),
    Egress(
        "ann_usearch.py",
        "pypi.org and files.pythonhosted.org",
        "the usearch package, which makes search fast in a very large vault",
        "only when you run `keepfold model download --ann`",
        switch="click",
    ),
    Egress(
        "gpu/pack.py",
        "pypi.org and files.pythonhosted.org",
        "onnxruntime-gpu and NVIDIA's CUDA and cuDNN libraries (about 1.2 GB, once, into "
        "~/.keepfold/gpu), for embedding on an NVIDIA graphics card",
        "only when you run `keepfold model download --gpu`",
        switch="click",
    ),
    Egress(
        "semantic/model_load.py",
        "huggingface.co and Hugging Face's file hosts (hf.co), or, only if you set "
        "models.mirror, the one https mirror host you name (for example hf-mirror.com)",
        "the search model you choose (Fast about 65 MB, Best for meaning about 200 MB, "
        "once, into ~/.keepfold/models; from a mirror too, which cannot change it: the pinned "
        "file hashes are checked) and, only if you force it with `keepfold model "
        "download nli --force`, the disagreement checker",
        "only when you run `keepfold model download` or click Use this model in Setup; "
        "searches never download",
        switch="click",
    ),
    Egress(
        "cli/connect.py",
        "github.com (through Claude Code)",
        "Claude Code's download of the Keepfold plugin",
        "only when `keepfold setup` asks to install the Claude Code plugin and you say yes",
        switch="click",
    ),
    Egress(
        "ai_apps/claude_code.py",
        "github.com (through Claude Code)",
        "Claude Code's download of the Keepfold plugin",
        "when you connect Claude Code in Connect AI apps",
        switch="click",
    ),
    Egress(
        "webfetch.py",
        "the site you ask for",
        "the address of a web page you ask Keepfold to save (public sites only, with a "
        "Keepfold user agent, and no cookies, sign in or notes)",
        "when you run `keepfold clip` or keep a pasted web address in the Home box, and when an "
        "AI app asks for a page if you turned on web.agent_fetch",
        switch="web.agent_fetch",
    ),
    Egress(
        "sync/gitrelay.py",
        "the git remote you set, through git",
        "encrypted, signed sync bundles, the public device list and signed acknowledgements; the "
        "host sees how many devices you have, file sizes and times, and your IP address, never "
        "note text; git uses your own sign-in, and Keepfold stores no password or token",
        "only after you set a remote (`keepfold sync git setup`); every 10 minutes and when you "
        "click Sync now",
        switch="sync.git.remote",
    ),
    Egress(
        "remote/transport.py",
        "your own server, through your ssh",
        "MCP tool calls and results, your prompt for the prime, a folder label (never the path)",
        "while an AI app runs on a computer that ran `keepfold remote join`",
        switch="click",
    ),
    Egress(
        "bot/client.py",
        "api.telegram.org",
        "a request for new messages to your Telegram bot and its replies: the notes titles and "
        "lines you ask for with /ask, the due list, the questions and answers of a review, the "
        "title of a due reminder; the bot's token is in every address, as Telegram requires",
        "only while the phone bot is on (Settings → Phone, or `keepfold bot on`), which it is "
        "not until you set it up; it asks with one request held open up to 25 s, again and "
        "again, while the bot is on, and when it is off nothing is sent",
        switch="bot.enabled",
    ),
    Egress(
        "sync/lan/server.py",
        "your paired devices on your own network",
        "encrypted sync bundles and the public device list, inside an encrypted connection",
        "only while Sync on this network is on, or while a pairing window you opened is open",
        switch="sync.lan.listen",
    ),
    Egress(
        "sync/lan/client.py",
        "your paired devices on your own network or overlay, and a broadcast on your network",
        "encrypted sync bundles and the public device list, inside an encrypted connection; "
        "the broadcast is a probe only your own devices can recognise",
        "every 10 minutes and when you click Sync now, only while looking for your devices "
        "on this network is on or you gave an address by hand",
        switch="sync.lan.discover",
    ),
    Egress(
        "sync/lan/discover.py",
        "your paired devices on your own network or overlay, and a broadcast on your network",
        "a broadcast probe only your own devices can recognise, and their short answer",
        "only while looking for your devices on this network is on, or while a pairing window you "
        "opened is open",
        switch="sync.lan.discover",
    ),
    Egress(
        "localllm.py",
        "localhost (Ollama or LM Studio)",
        "your question and the notes it needs, to the local model on this PC",
        "when you use Chat or a local-model feature",
        loopback=True,
    ),
    Egress(
        "app/server/lifecycle.py",
        "localhost",
        "the app's own page, and a check whether an app is already running",
        "while the app runs",
        loopback=True,
    ),
    Egress(
        "app_running.py",
        "localhost",
        "a check whether a Keepfold app is already running (it must answer with its own token)",
        "when Keepfold starts or moves this computer's state folder",
        loopback=True,
    ),
    Egress(
        "brain_host.py",
        "localhost",
        "a port on this PC where Keepfold's hooks reach the running app or the vault's brain",
        "while the app or `keepfold brain` runs",
        loopback=True,
    ),
    Egress(
        "_proc.py",
        "nothing (reads this PC's proxy setting)",
        "nothing: the system proxy is read and handed to the downloads above",
        "with those downloads",
        loopback=True,
    ),
)


_BY = {e.module: e for e in REGISTRY}
RUNS = "egress-runs.json"
_lock = threading.Lock()


def allowed(module: str, *, stamp: bool = False) -> bool:
    """May `module` reach outside by itself now? A loopback entry always may (nothing
    leaves); a "click" entry never does by itself; a config switch is read each call through
    taint.config(), and a config.yaml that cannot be read turns every switch off (fail closed).
    `stamp`: when allowed, record now as its last run. An unregistered module is a KeyError."""
    e = _BY[module]
    if e.loopback:
        return True
    if e.switch == "click":
        return False
    from keepfold import taint

    if taint.config_error() or taint.local_model_only():  # local model only: loopback entries only
        return False
    *path, key = e.switch.split(".")  # "section.key" or nested ("sync.lan.listen")
    s = taint.config()
    for part in path:
        s = s.get(part) if isinstance(s, dict) else None
    v = s.get(key) if isinstance(s, dict) else None
    # every switch is off unless set to true (app.update_check too, since 28 Dec); a remote
    # address (sync.git.remote) is on while it is a non-empty string
    on = v is True or (key == "remote" and isinstance(v, str) and bool(v.strip()))
    if on and stamp:
        _stamp(module)
    return on


def _runs_file() -> Path:
    return kfhome.home() / RUNS


def last_runs() -> dict[str, str]:
    """module -> the UTC time of its last automatic run on this machine ({} when none)."""
    try:
        d = json.loads(_runs_file().read_text(encoding="utf-8"))
    except OSError, ValueError:
        return {}
    return {k: v for k, v in d.items() if isinstance(v, str)} if isinstance(d, dict) else {}


def _stamp(module: str) -> None:
    from keepfold import atomic

    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        with _lock:
            p = _runs_file()
            p.parent.mkdir(parents=True, exist_ok=True)
            atomic.replace(p, json.dumps({**last_runs(), module: now}), fsync=False, newline=None)
    except OSError as e:  # a lost time must never stop the call it records
        log.warning("egress: last run not saved (%s)", type(e).__name__)


def rows() -> list[dict]:
    """Every entry, for the "what can leave this PC" panel: `on` is whether it reaches outside
    by itself now (None for a loopback entry), `last_run` its last automatic run here."""
    runs = last_runs()
    return [
        {
            "module": e.module,
            "dest": e.dest,
            "what": e.what,
            "when": e.when,
            "loopback": e.loopback,
            "switch": e.switch,
            "on": None if e.loopback else allowed(e.module),
            "last_run": runs.get(e.module),
        }
        for e in REGISTRY
    ]


def summary() -> list[str]:
    """One plain line per destination off this PC and what goes there; two modules that start
    the same download share its line, their `when`s joined."""
    whens: dict[tuple[str, str], list[str]] = {}
    for e in REGISTRY:
        if not e.loopback:
            whens.setdefault((e.dest, e.what), []).append(e.when)
    from keepfold import taint

    head = (
        [
            "Local model only is on: nothing leaves this PC by itself, and only a local model "
            "gets your notes."
        ]
        if taint.local_model_only()
        else []
    )
    return head + [
        f"{dest}: {what}. {(w := ', or '.join(ws))[0].upper()}{w[1:]}."
        for (dest, what), ws in whens.items()
    ]


# ---- the zero-egress guard (Business edition) -------------------------------------------
# A process that must never reach the internet (the team server) calls `guard()`: from then on a
# connect to an address outside the private ranges raises EgressBlocked. It watches the
# interpreter's `socket.connect` audit event, so it covers every library that connects through a
# Python socket; DNS goes to the OS resolver untouched. shortcut: asyncio's Windows default loop
# connects with ConnectEx, which raises no such event, so `_patch_asyncio` checks asyncio's
# `sock_connect` too (tests/test_egress_pin.py); outbound calls use sync clients.

PRIVATE = tuple(
    ipaddress.ip_network(n)
    for n in (
        "127.0.0.0/8",
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "169.254.0.0/16",
        "::1/128",
        "fe80::/10",
        "fc00::/7",
    )
)


class EgressBlocked(OSError):
    """A connection outside loopback, RFC 1918, link-local and fc00::/7 while the guard is on."""


def is_private(host: str) -> bool:
    """Is the address literal `host` inside the private ranges? A name is not (resolve it first)."""
    try:
        ip = ipaddress.ip_address(host.split("%")[0].strip("[]"))
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    # a NAT64 address (64:ff9b::/96) is never private here: it leaves for the translator
    return any(ip in n for n in PRIVATE)


_depth = 0
_hooked = False
_glock = threading.Lock()


def _check_connect(addr) -> None:
    """Raise EgressBlocked for a connect to `addr` outside the private ranges (not AF_UNIX)."""
    host = str(addr[0]) if isinstance(addr, tuple) and addr else None
    if host is not None and host != "localhost" and not is_private(host):
        raise EgressBlocked(f"zero egress: a connection to {host} was blocked")


def _audit(event: str, args: tuple) -> None:
    if _depth and event == "socket.connect":
        _check_connect(args[1])


def _wrap_sock_connect(orig):
    async def sock_connect(self, sock, address):
        if _depth and sock.family != getattr(socket, "AF_UNIX", None):
            _check_connect(address)
        return await orig(self, sock, address)

    return sock_connect


def _patch_asyncio() -> None:
    """asyncio's Windows loop connects with ConnectEx, which raises no audit event, so an async
    client would walk past `_audit`. Every asyncio connect ends in `sock_connect` (create_connection
    and open_connection resolve first, then call it with the address), so check there while the
    guard is on. shortcut: UDP (`create_datagram_endpoint`) is not covered; nothing sends UDP."""
    from asyncio import proactor_events, selector_events

    for cls in (selector_events.BaseSelectorEventLoop, proactor_events.BaseProactorEventLoop):
        cls.sock_connect = _wrap_sock_connect(cls.sock_connect)


class _Guard:
    """What `guard()` returns: active from creation until `release()` (or the end of a `with`)."""

    def __init__(self) -> None:
        global _depth, _hooked
        with _glock:
            if not _hooked:  # an audit hook cannot be removed; `_depth` switches it
                sys.addaudithook(_audit)
                _patch_asyncio()
                _hooked = True
            _depth += 1
        self.live = True

    def release(self) -> None:
        global _depth
        with _glock:
            if self.live:
                self.live = False
                _depth -= 1

    def __enter__(self) -> _Guard:
        return self

    def __exit__(self, *exc) -> None:
        self.release()


def guard() -> _Guard:
    """Turn the guard on for this process. Call it for good (the team server), or use it as a
    context manager (`with egress.guard():`) to switch it off again."""
    return _Guard()


# ---- the address check and the pinned connection ----------------------------------------
# A URL somebody else chose (an AI app's client id, a cloud base_url) can name a host whose DNS
# answers an inside address, or answers a public one now and an inside one a moment later (DNS
# rebinding). `opener()` closes both: its https handler resolves the name once, checks every
# address, then connects to a checked address itself, so the name is never resolved again between
# the check and the connect. TLS still runs against the host name (SNI and certificate).

NAT64 = ipaddress.ip_network("64:ff9b::/96")
SIX_TO_FOUR = ipaddress.ip_network("2002::/16")
GLOBAL_UNICAST_V6 = ipaddress.ip_network("2000::/3")
# cloud metadata addresses outside 169.254/16: AWS IPv6, Alibaba, Oracle
_METADATA = frozenset(
    ipaddress.ip_address(a) for a in ("fd00:ec2::254", "100.100.100.200", "192.0.0.192")
)


class EgressDenied(OSError):
    """A refused outbound call. `reason` is a word (link_local, loopback, multicast, not_public,
    host_not_allowed, unresolved, dns_timeout, https_only); the text never holds the URL."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def inner_v4(ip):
    """The IPv4 address inside a NAT64 (64:ff9b::/96), IPv4-mapped (::ffff:0:0/96), 6to4
    (2002::/16, the IPv4 is bits 16 to 47) or IPv4-compatible (::a.b.c.d, all of ::/96 but ::
    and ::1) address, so a private or metadata address cannot hide in IPv6 clothes; any other
    address as it is. (Teredo, 2001::/32, hides its IPv4 xor-ed; Python counts the whole block
    as not global, so `public_only` refuses it.)"""
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped:
            return ip.ipv4_mapped
        if ip in NAT64:
            return ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
        if ip in SIX_TO_FOUR:
            return ipaddress.IPv4Address((int(ip) >> 80) & 0xFFFFFFFF)
        if int(ip) >> 32 == 0 and int(ip) > 1:  # :: and ::1 keep their own meaning
            return ipaddress.IPv4Address(int(ip))
    return ip


def denied(addr: str, *, public_only: bool) -> str | None:
    """Why a connection to the address literal `addr` must be refused, else None. Link-local
    (169.254/16, fe80::/10), the metadata addresses outside it (AWS IPv6, Alibaba, Oracle), the
    unspecified address and multicast are refused always; `public_only` (a URL somebody else
    chose) also refuses loopback, private and every other non-global address, and any IPv6
    address outside global unicast (2000::/3), which keeps out fec0::/10."""
    try:
        ip = inner_v4(ipaddress.ip_address(addr.split("%")[0].strip("[]")))
    except ValueError:
        return "unresolved"
    if ip.is_link_local or ip in _METADATA:
        return "link_local"
    if ip.is_unspecified or (public_only and ip.is_loopback):
        return "loopback"
    if ip.is_multicast:
        return "multicast"
    if public_only and not (ip.is_global and (ip.version == 4 or ip in GLOBAL_UNICAST_V6)):
        return "not_public"
    return None


def resolve(host: str, port: int) -> list[str]:
    """The addresses `host` resolves to, in order (tests replace this: no network in them)."""
    return list(dict.fromkeys(i[4][0] for i in socket.getaddrinfo(host, port)))


def _resolve_within(host: str, port: int, seconds: float) -> list[str]:
    """`resolve` in a daemon worker thread, given up on after `seconds` (EgressDenied
    "dns_timeout": the resolver call itself cannot be interrupted, the thread is left to end)."""
    out: list = []

    def work():
        try:
            out.append(resolve(host, port))
        except BaseException as e:  # handed to the caller below
            out.append(e)

    t = threading.Thread(target=work, daemon=True)
    t.start()
    t.join(seconds)
    if not out:
        raise EgressDenied("dns_timeout")
    if isinstance(out[0], BaseException):
        raise out[0]
    return out[0]


def check(
    host: str, port: int, *, public_only: bool, lookup_seconds: float | None = None
) -> list[str]:
    """Resolve `host` once and return its addresses when every one passes `denied`; raise
    EgressDenied for the first that does not, and for a name that gives none (fail closed)."""
    host = host.strip("[]")
    try:
        ipaddress.ip_address(host.split("%")[0])
        found = [host]
    except ValueError:
        try:
            found = (
                _resolve_within(host, port, lookup_seconds)
                if lookup_seconds
                else resolve(host, port)
            )
        except EgressDenied:
            raise
        except OSError:
            raise EgressDenied("unresolved") from None
    for a in found:
        if why := denied(a, public_only=public_only):
            raise EgressDenied(why)
    if not found:
        raise EgressDenied("unresolved")
    return found


def host_allowed(host: str, hosts: tuple[str, ...]) -> bool:
    """Is `host` one of `hosts`? An entry is a name, or `*.name` for any host below it."""
    h = host.lower().rstrip(".")
    pats = [p.lower().rstrip(".") for p in hosts]
    return any(h == p or (p.startswith("*.") and h.endswith(p[1:])) for p in pats)


@dataclass(frozen=True)
class Policy:
    """What one outbound request may reach. The default is the strict one: public addresses only,
    any host, https only. `hosts` is an allowlist of names (None: any name). `allow_http` lets a
    plain http request through the same pin (the web fetcher). `deadline` is a time.monotonic()
    value after which no connect is tried and a connect's timeout is cut to the time left;
    `track`, when a list, collects each socket connected so a watchdog can cut it off."""

    public_only: bool = True
    hosts: tuple[str, ...] | None = None
    allow_http: bool = False
    deadline: float | None = None
    track: list | None = None
    lookup_seconds: float | None = None  # a longer name lookup is given up on (dns_timeout)


def _pin(policy: Policy):
    def create(address, timeout, source_address=None):  # http.client always passes a timeout
        host, port = address
        if policy.hosts is not None and not host_allowed(host, policy.hosts):
            raise EgressDenied("host_not_allowed")
        last: OSError | None = None
        for a in check(
            host, port, public_only=policy.public_only, lookup_seconds=policy.lookup_seconds
        ):
            if policy.deadline is not None:
                left = policy.deadline - time.monotonic()
                if left <= 0:
                    raise TimeoutError("deadline")
                timeout = min(timeout, left) if isinstance(timeout, int | float) else left
            try:
                return socket.create_connection((a, port), timeout, source_address)
            except OSError as e:
                last = e
        raise last or EgressDenied("unresolved")

    return create


def _conn(cls, policy: Policy):
    class Conn(cls):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            self._create_connection = _pin(policy)

        def connect(self):
            super().connect()
            if policy.track is not None:  # urllib drops `self.sock` once the reply starts
                policy.track.append(self.sock)

    return Conn


class _PinnedHTTPSHandler(urllib.request.HTTPSHandler):
    """https only through `_pin`. A request carries its `Policy` as `req.policy` (none: strict)."""

    def https_open(self, req):
        policy = getattr(req, "policy", None) or Policy()
        return self.do_open(_conn(http.client.HTTPSConnection, policy), req, context=self._context)


class _PinnedHTTPHandler(urllib.request.HTTPHandler):
    """http is refused unless the request's `Policy` has `allow_http`; then it is pinned too."""

    def http_open(self, req):
        policy = getattr(req, "policy", None) or Policy()
        if not policy.allow_http:
            raise EgressDenied("https_only")
        return self.do_open(_conn(http.client.HTTPConnection, policy), req)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is an error (an HTTPError whose headers hold Location): following one would
    copy the Authorization header to another host and lose the request's `Policy`. A caller that
    must follow redirects reads Location from the error and checks each hop as a new request."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, "redirect refused", headers, fp)


class _NoFile(urllib.request.FileHandler):
    def file_open(self, req):
        raise EgressDenied("https_only")


class _NoFTP(urllib.request.FTPHandler):
    def ftp_open(self, req):
        raise EgressDenied("https_only")


class _NoData(urllib.request.DataHandler):
    def data_open(self, req):
        raise EgressDenied("https_only")


def opener(*handlers, context=None) -> urllib.request.OpenerDirector:
    """A sync urllib opener that sends https only (http is refused unless `req.policy.allow_http`;
    file, ftp, data and any other scheme always are), never through a proxy, never follows a
    redirect, with each connection pinned to the address that passed `Policy` (set `req.policy`;
    none means strict). `context`: the ssl context for https (a pinned CA); none: the default."""
    return urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        _PinnedHTTPHandler,
        _NoFile,
        _NoFTP,
        _NoData,
        NoRedirect,
        _PinnedHTTPSHandler(context=context),
        *handlers,
    )
