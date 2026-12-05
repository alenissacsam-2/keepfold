"""Every way data can leave Keepfold, in one place (E1). tests/test_egress.py fails when code under
src/keepfold reaches the network from a module that has no entry here, and when an entry's module
no longer does; `keepfold doctor --privacy` and the app's Status print `summary()`.

`loopback` is True when nothing leaves this PC (127.0.0.1 only, or nothing sent at all).
`switch` (G19) is the config key that turns an automatic call on, or "click" for calls made only
when the person clicks or says yes; a loopback entry has none. `allowed` gates every automatic
call; its last run on this machine is kept in ~/.keepfold/egress-runs.json, never in the vault."""

from __future__ import annotations

import ipaddress
import json
import logging
import sys
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import NamedTuple

log = logging.getLogger(__name__)


class Egress(NamedTuple):
    module: str  # path under src/keepfold
    dest: str  # host, or a plain name for one the person chooses
    what: str  # what is sent or fetched, in plain words
    when: str  # who starts it
    loopback: bool = False
    switch: str | None = None  # "section.key" in config.yaml, or "click"; None when loopback


REGISTRY: tuple[Egress, ...] = (
    Egress("update.py", "github.com",
           "a request for the newest Keepfold version (nothing about you, not even your version) "
           "and, when there is a newer one, the installer and its checksum",
           "a minute after the app starts and every 6 hours while it runs, unless Status → "
           "Updates → Check for updates automatically is off, and when you click Check for "
           "updates or Update now", switch="app.update_check"),
    Egress("app/wizard.py", "ollama.com, git-scm.com and LM Studio's catalogue",
           "the name of a local model to look up its size, and the downloads of Ollama, Git "
           "or a local model (through winget, Homebrew, ollama pull or lms get)",
           "only when you click Install, Download or Get in Setup or Local model", switch="click"),
    Egress("voice_memos.py", "pypi.org and huggingface.co",
           "the faster-whisper package and the speech model for voice memos",
           "only when you run `keepfold model download --voice` or click its Download button",
           switch="click"),
    Egress("semantic.py", "huggingface.co",
           "the search model you choose (Fast about 65 MB, Best for meaning about 200 MB, "
           "once, into ~/.keepfold/models)",
           "only when you run `keepfold model download` or click Use this model in Setup; "
           "searches never download", switch="click"),
    Egress("cloudllm.py", "your cloud model's address",
           "titles of browsed pages and their sites, for pages in categories you set to cloud, "
           "with your API key",
           "only when you turn on cloud processing and set a cloud model",
           switch="browse.cloud_processing"),
    Egress("cli.py", "github.com (through Claude Code)",
           "Claude Code's download of the Keepfold plugin",
           "only when `keepfold setup` asks to install the Claude Code plugin and you say yes",
           switch="click"),
    Egress("app/targets.py", "github.com (through Claude Code)",
           "Claude Code's download of the Keepfold plugin",
           "when you connect Claude Code in Connect AI apps", switch="click"),
    Egress("localllm.py", "localhost (Ollama or LM Studio)",
           "your question and the notes it needs, to the local model on this PC",
           "when you use Chat or a local-model feature", loopback=True),
    Egress("app/server.py", "localhost",
           "the app's own page, and a check whether an app is already running",
           "while the app runs", loopback=True),
    Egress("app/brain.py", "localhost",
           "a port on this PC where Keepfold's hooks reach the running app",
           "while the app runs", loopback=True),
    Egress("_proc.py", "nothing (reads this PC's proxy setting)",
           "nothing: the system proxy is read and handed to the downloads above",
           "with those downloads", loopback=True),
)


_BY = {e.module: e for e in REGISTRY}
# on unless set to false (as `app/desktop.update_check`); every other switch is off unless true
_DEFAULT_ON = {"app.update_check"}
RUNS = "egress-runs.json"
_lock = threading.Lock()


def allowed(module: str, *, stamp: bool = False) -> bool:
    """May `module` reach outside by itself now (G19)? A loopback entry always may (nothing
    leaves); a "click" entry never does by itself; a config switch is read each call through
    taint.config(), and a config.yaml that cannot be read turns every switch off (fail closed).
    `stamp`: when allowed, record now as its last run. An unregistered module is a KeyError."""
    e = _BY[module]
    if e.loopback:
        return True
    if e.switch == "click":
        return False
    from keepfold import taint
    if taint.config_error():
        return False
    section, key = e.switch.split(".")
    s = taint.config().get(section)
    v = s.get(key) if isinstance(s, dict) else None
    on = v is not False if e.switch in _DEFAULT_ON else v is True
    if on and stamp:
        _stamp(module)
    return on


def _runs_file() -> Path:
    return Path.home() / ".keepfold" / RUNS


def last_runs() -> dict[str, str]:
    """module -> the UTC time of its last automatic run on this machine ({} when none)."""
    try:
        d = json.loads(_runs_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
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
    return [{"module": e.module, "dest": e.dest, "what": e.what, "when": e.when,
             "loopback": e.loopback, "switch": e.switch,
             "on": None if e.loopback else allowed(e.module), "last_run": runs.get(e.module)}
            for e in REGISTRY]


def summary() -> list[str]:
    """One plain line per destination off this PC and what goes there; two modules that start
    the same download share its line, their `when`s joined."""
    whens: dict[tuple[str, str], list[str]] = {}
    for e in REGISTRY:
        if not e.loopback:
            whens.setdefault((e.dest, e.what), []).append(e.when)
    return [f"{dest}: {what}. {(w := ', or '.join(ws))[0].upper()}{w[1:]}."
            for (dest, what), ws in whens.items()]


# ---- the zero-egress guard (Business edition, design §1.7) ---------------------------------
# A process that must never reach the internet (the team server) calls `guard()`: from then on a
# connect to an address outside the private ranges raises EgressBlocked. It watches the
# interpreter's `socket.connect` audit event, so it covers every library that connects through a
# Python socket; DNS goes to the OS resolver untouched. shortcut: asyncio's Windows default loop
# connects with ConnectEx, which raises no such event; the team server makes no outbound asyncio
# connections, and its one outbound call (OIDC) uses urllib.

PRIVATE = tuple(ipaddress.ip_network(n) for n in (
    "127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16",
    "::1/128", "fe80::/10", "fc00::/7"))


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
    return any(ip in n for n in PRIVATE)


_depth = 0
_hooked = False
_glock = threading.Lock()


def _audit(event: str, args: tuple) -> None:
    if _depth and event == "socket.connect":
        addr = args[1]
        host = str(addr[0]) if isinstance(addr, tuple) and addr else None  # not AF_UNIX
        if host is not None and host != "localhost" and not is_private(host):
            raise EgressBlocked(f"zero egress: a connection to {host} was blocked")


class _Guard:
    """What `guard()` returns: active from creation until `release()` (or the end of a `with`)."""

    def __init__(self) -> None:
        global _depth, _hooked
        with _glock:
            if not _hooked:  # an audit hook cannot be removed; `_depth` switches it
                sys.addaudithook(_audit)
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
