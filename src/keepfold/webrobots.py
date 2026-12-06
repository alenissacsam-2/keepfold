"""robots.txt rules for web clips (W3), RFC 9309. Standard library only; no network here: the
fetcher (webfetch) passes in a `load` function and decides what a failed request means.

The file is read as text (the caller reads at most 500 KiB). Groups are picked by `User-agent`:
our token `keepfold` (case-insensitive, whole token) wins over `*`; groups of the same name are
merged. `Allow` and `Disallow` take `*` and `$`; the longest pattern wins and `Allow` wins a tie;
an empty `Disallow` allows everything; percent-encoding is normalised on both sides before
matching. A pattern is matched by splitting at `*` and searching each piece in order, never by a
regex, so a hostile file of `*a*a*a...` costs time linear in the path, not exponential.

`Crawl-delay` of our group is kept, capped at 30 s. `Sitemap:` lines are kept (not used yet).

Cache: per scheme+host+port, in this process's memory only: 24 hours for a 2xx or 4xx answer, 5
minutes for a 5xx, a timeout or a refusal ("disallow all"). Never on disk: a file of the sites
you clipped would be a browsing trace outside the vault that Forget does not reach, so a new
process reads robots.txt again (one small request per site).
"""
from __future__ import annotations

import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import quote

PRODUCT = "keepfold"
MAX_BYTES = 500 * 1024  # of the file that is read
MAX_DELAY = 30.0
TTL = 24 * 3600
FAIL_TTL = 300  # a failed robots.txt: disallow all, in memory, this long
MAX_RULES = 5000
MAX_PATTERN = 4096
MAX_SITEMAPS = 50
MAX_HOSTS = 500  # sites kept in memory; the oldest go first
_UNRESERVED = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")
_ASCII = "".join(chr(c) for c in range(0x21, 0x7F))  # quote() leaves these alone
_HEX = re.compile(r"%([0-9a-fA-F]{2})")
_clock = time.time  # tests replace this
_lock = threading.Lock()
_mem: dict[str, tuple[float, Rules]] = {}


def _norm(s: str) -> str:
    """Percent-encoding in one form: %XX of an unreserved character decoded, other hex digits
    upper-case, a non-ASCII character as UTF-8 escapes."""
    s = _HEX.sub(lambda m: chr(int(m[1], 16)) if chr(int(m[1], 16)) in _UNRESERVED
                 else "%" + m[1].upper(), s)
    return quote(s, safe=_ASCII)


@dataclass(frozen=True)
class Rule:
    allow: bool
    pattern: str  # normalised, as written in the file (`*` and a final `$` included)

    @property
    def _parts(self) -> tuple[tuple[str, ...], bool]:
        p = self.pattern
        end = p.endswith("$")
        return tuple((p[:-1] if end else p).split("*")), end

    def hits(self, path: str) -> bool:
        parts, end = self._parts
        if not path.startswith(parts[0]):
            return False
        pos = len(parts[0])
        if len(parts) == 1:
            return not end or pos == len(path)
        for mid in parts[1:-1]:
            i = path.find(mid, pos)
            if i < 0:
                return False
            pos = i + len(mid)
        last = parts[-1]
        if end:
            return path.endswith(last) and len(path) - len(last) >= pos
        return path.find(last, pos) >= 0


@dataclass(frozen=True)
class Rules:
    rules: tuple[Rule, ...] = ()
    delay: float = 0.0  # Crawl-delay seconds, 0 to 30
    sitemaps: tuple[str, ...] = ()

    def allows(self, path: str) -> bool:
        """May a client with our token fetch `path` (path plus `?query`)? Longest matching
        pattern wins, Allow on a tie; no match means allowed."""
        path = _norm(path or "/")
        best = None  # (length, allow)
        for r in self.rules:
            if r.hits(path) and (best is None or (len(r.pattern), r.allow) > best):
                best = (len(r.pattern), r.allow)
        return best is None or best[1]


DENY_ALL = Rules((Rule(False, "/"),))


def parse(text: str) -> Rules:
    """The rules for our token from robots.txt text. Never raises."""
    groups: list[tuple[set[str], list[Rule], float | None]] = []
    sitemaps: list[str] = []
    agents: set[str] = set()
    rules: list[Rule] = []
    delay: float | None = None
    open_agents = False  # the last line was a User-agent: more of them join the group
    total = 0
    for raw in text.lstrip("﻿").splitlines():
        line = raw.split("#", 1)[0].strip()
        field, sep, value = line.partition(":")
        if not sep:
            continue
        field, value = field.strip().lower(), value.strip()
        if field == "user-agent":
            if not open_agents:
                if agents:
                    groups.append((agents, rules, delay))
                agents, rules, delay = set(), [], None
            agents.add(value.lower())
            open_agents = True
            continue
        if field == "sitemap":
            if value.lower().startswith(("http://", "https://")) and len(sitemaps) < MAX_SITEMAPS:
                sitemaps.append(value[:2048])
            continue
        if field not in ("allow", "disallow", "crawl-delay"):
            continue  # an unknown line neither opens nor closes a group
        open_agents = False
        if not agents:
            continue  # a rule before any User-agent belongs to nobody
        if field == "crawl-delay":
            try:
                d = float(value)
                if 0 <= d < float("inf"):
                    delay = d
            except ValueError:
                pass
        elif value and total < MAX_RULES and len(value) <= MAX_PATTERN and value[0] in "/*":
            rules.append(Rule(field == "allow", _norm(value)))
            total += 1
    if agents:
        groups.append((agents, rules, delay))
    mine = [g for g in groups if PRODUCT in g[0]] or [g for g in groups if "*" in g[0]]
    merged = tuple(r for g in mine for r in g[1])
    delays = [g[2] for g in mine if g[2] is not None]
    return Rules(merged, min(max(delays, default=0.0), MAX_DELAY), tuple(sitemaps))


# ---- the cache -------------------------------------------------------------------------------

def forget() -> None:
    """Empty the memory cache (a test, or a long-running server that wants a fresh read)."""
    with _lock:
        _mem.clear()


def _keep(origin: str, r: Rules) -> None:
    """Remember `r` (the caller holds _lock); past MAX_HOSTS sites the oldest are dropped."""
    _mem.pop(origin, None)
    _mem[origin] = (_clock(), r)
    while len(_mem) > MAX_HOSTS:
        del _mem[next(iter(_mem))]  # insertion order: the oldest first


def rules_for(origin: str, load: Callable[[], tuple[int, str]]) -> Rules:
    """The rules for `origin` (`https://host:443`). `load()` fetches robots.txt and returns
    (status, text); status 0 means the request failed. 2xx parses, 4xx allows all, anything
    else disallows all (for FAIL_TTL)."""
    with _lock:
        hit = _mem.get(origin)
        if hit and 0 <= _clock() - hit[0] < (FAIL_TTL if hit[1] is DENY_ALL else TTL):
            return hit[1]
    status, text = load()
    if 200 <= status < 300:
        r = parse(text)
    elif 400 <= status < 500:
        r = Rules()
    else:
        r = DENY_ALL
    with _lock:
        _keep(origin, r)
    return r
