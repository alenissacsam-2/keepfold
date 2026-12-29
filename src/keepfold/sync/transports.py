"""One entry point for every way the same encrypted files travel: `sync_all(vault)`.

The order is: each way pulls into this computer's own relay (a USB drive, a git remote), one
engine round runs on that relay, then each way is pushed to. A way that cannot be used right now
(no drive, a git host that does not answer, a full drive) is an info or warning line: the round
still runs and succeeds. Only a refusal of what a way carried (a damaged or foreign device list,
a file that fails its checks), a bad setting or an engine problem is an error, and fails the run.

The relay is `sync.folder`: a plain folder this computer owns (`ensure_local_relay` makes one under
`~/.keepfold/sync/relay/<family>`), or a shared folder a sync tool carries. The ways only mirror
it (`keepfold.sync.mirror`); they never open a bundle.

To add a way: write a `_<name>(ctx)` that returns a `Way` or None, and put
it in `WAY_BUILDERS`. Its `pull` and `push` return a `Done` or raise `VaultError`."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import NamedTuple

from keepfold import atomic, egress, taint
from keepfold import devicekeys as dk
from keepfold.sync import drives, engine, gitrelay, mirror, pairing, relay
from keepfold.vault import Vault, VaultError, invalid

# Every switch that opens a socket or calls out is off until the person sets it up.
DEFAULTS: dict[str, dict] = {
    "lan": {
        "listen": False,
        "port": 47616,
        "discover": False,
        "overlay": False,
        "allow": [],
        "pair_overlay": False,
    },
    "git": {"remote": "", "branch": "main"},
    "usb": {"auto": True},  # only matters once a drive carries our marker
}
GIT_MODULE = "sync/gitrelay.py"
UNAVAILABLE = ("git_failed", "git_missing")  # VaultError codes for a host that does not answer
_REMOTE_HOST = re.compile(r"(?:[a-z]+://)?(?:[^/@\s]*@)?(\[[^\]]+\]|[^/:\s]*)")


# -- configuration -------------------------------------------------------------------------------


def settings() -> dict[str, dict]:
    """`sync:` of config.yaml with every default filled in (a wrong type falls back)."""
    raw = taint.config().get("sync")
    raw = raw if isinstance(raw, dict) else {}
    out: dict[str, dict] = {}
    for section, defaults in DEFAULTS.items():
        got = raw.get(section)
        got = got if isinstance(got, dict) else {}
        out[section] = {
            k: got[k] if type(got.get(k)) is type(d) else d for k, d in defaults.items()
        }
    return out


def remote_host(remote: str) -> str:
    """The host of a git address, for show: never the user, a password or a path."""
    if remote.startswith("file://"):
        return "a folder on this computer"
    m = _REMOTE_HOST.match(remote)
    return m[1] if m and m[1] else "(unknown host)"


def default_relay(family: str) -> Path:
    return Path.home() / ".keepfold" / "sync" / "relay" / family


def ensure_local_relay(vault: Vault, name: str) -> tuple[Path, str]:
    """(the relay folder, the family id), after making this computer the vault's first device and
    pointing `sync.folder` at a local relay when no folder is set yet."""
    devs = dk.devices(vault)
    family = devs[0]["kid"] if devs else dk.my_kid()
    folder = relay.configured()
    if folder is None or not devs:
        folder = folder or default_relay(family)
        pairing.setup(vault, folder, name)
        taint.write_config(lambda cfg: {"sync": {**(cfg.get("sync") or {}), "folder": str(folder)}})
        engine.schedule(vault)
    return Path(folder), family


def set_up_usb(vault: Vault, drive: Path, name: str) -> Path:
    """Make this computer's first USB sync drive: a Keepfold Sync folder on `drive` (the drive or a
    folder on it), and `sync.usb.set_up` marked so the Devices page reads "Not plugged in" once it
    is out. The Devices route and `keepfold sync usb setup` both call this. Returns the folder."""
    where = relay.check_folder(drive, vault.root)
    _, family = ensure_local_relay(vault, name)
    try:
        folder = drives.setup_drive(where, family)
    except ValueError as e:
        raise invalid(str(e)) from None

    def mark(cfg: dict) -> dict:
        sync = cfg.get("sync") if isinstance(cfg.get("sync"), dict) else {}
        usb = sync.get("usb") if isinstance(sync.get("usb"), dict) else {}
        return {"sync": {**sync, "usb": {**usb, "set_up": True}}}

    taint.write_config(mark)
    return folder


# -- the report ----------------------------------------------------------------------------------


class Level(StrEnum):
    INFO = "info"  # nothing wrong (a drive of another vault was left alone)
    WARN = "warn"  # the way could not be used now (offline, drive full); the run still succeeds
    ERROR = "error"  # a refusal of what the way carried, or a bad setting; the run fails


class Line(NamedTuple):
    way: str  # "usb", "git", ...
    level: Level
    text: str  # plain words; never a credential
    code: str = ""  # a machine code for the Devices page: "lan_unreachable", or ""

    @property
    def ok(self) -> bool:
        return self.level is not Level.ERROR


@dataclass
class AllReport:
    lines: list[Line] = field(default_factory=list)
    round: engine.Report = field(default_factory=engine.Report)

    @property
    def problems(self) -> list[str]:
        """What fails the run: error lines and the engine's problems."""
        errors = [f"{ln.way}: {ln.text}" for ln in self.lines if ln.level is Level.ERROR]
        return errors + self.round.problems

    @property
    def warnings(self) -> list[str]:
        return [f"{ln.way}: {ln.text}" for ln in self.lines if ln.level is Level.WARN]


@dataclass
class Done:
    text: str  # what was carried; empty: nothing to say
    problems: list[str] = field(default_factory=list)  # errors
    warnings: list[str] = field(default_factory=list)  # the way was not usable
    code: str = ""  # the warning's machine code (`Line.code`)


@dataclass(frozen=True)
class Ctx:
    vault: Vault
    me: str
    family: str
    local: Path  # this computer's relay (`sync.folder`)
    cfg: dict


class Way(NamedTuple):
    name: str
    pull: Callable[[Ctx], Done]
    push: Callable[[Ctx], Done]


def _sorted(problems: list[str], soft: int, text: str = "") -> Done:
    """`problems` are warnings when every one of them is of the soft kind (`soft` counts them),
    else errors: a mixed report counts as a refusal."""
    if soft >= len(problems):
        return Done(text, [], list(problems))
    return Done(text, list(problems))


def _merged(mr: mirror.MergeReport, where: str) -> Done:
    return _sorted(
        mr.problems, mr.io_problems, f"{where}: {mr.copied} copied, {mr.deleted} removed"
    )


# -- USB drive -----------------------------------------------------------------------------------


def _usb(ctx: Ctx) -> Way | None:
    if not ctx.cfg["usb"]["auto"]:
        return None
    found = drives.find_relay_drives(ctx.family)
    mine = [d for d in found if not d.foreign and not _same(d.folder, ctx.local)]
    foreign = any(d.foreign for d in found)
    if not mine and not foreign:
        return None  # no drive plugged in is the usual case, not a line

    def pull(c: Ctx) -> Done:
        if not mine and foreign:
            return Done("a Keepfold drive of another vault was left alone")
        done = [
            _merged(
                mirror.merge(
                    c.vault, mirror.FolderSource(d.folder), c.local, me=c.me, dst_is_mine=True
                ),
                str(d.root),
            )
            for d in mine
        ]
        return _join(done)

    def push(c: Ctx) -> Done:
        done = []
        for d in mine:
            if refusal := drives.check_room(d.folder, _biggest_snapshot(c.local)):
                done.append(Done("", [], [f"{d.root}: {refusal}"]))
                continue
            report = mirror.merge(
                c.vault, mirror.FolderSource(c.local), d.folder, me=c.me, dst_is_mine=False
            )
            done.append(_merged(report, str(d.root)))
        return _join(done)

    return Way("usb", pull, push)


def _same(a: Path, b: Path) -> bool:
    return Path(a).resolve() == Path(b).resolve()


def _biggest_snapshot(local: Path) -> int:
    sizes = [p.stat().st_size for p in local.glob("*/snapshot.age") if p.is_file()]
    return max(sizes, default=0)


def _join(parts: list[Done]) -> Done:
    return Done(
        "; ".join(p.text for p in parts if p.text),
        [x for p in parts for x in p.problems],
        [x for p in parts for x in p.warnings],
    )


# -- git remote ----------------------------------------------------------------------------------


def _git(ctx: Ctx) -> Way | None:
    remote = ctx.cfg["git"]["remote"].strip()
    if not remote:
        return None
    if not egress.allowed(GIT_MODULE, stamp=True):
        note = Done("left off (Local model only is on, or settings cannot be read)")
        return Way("git", lambda c: note, lambda c: Done(""))
    rel = gitrelay.GitRelay(
        remote, gitrelay.repo_path(ctx.family), branch=ctx.cfg["git"]["branch"] or "main"
    )
    host = remote_host(remote)

    def pull(c: Ctx) -> Done:
        r = rel.pull(c.vault, c.local, c.me)
        m = r.merge
        text = (
            f"{host}: {m.copied} copied, {m.deleted} removed" if m else f"{host}: nothing there yet"
        )
        soft = r.unavailable + (m.io_problems if m else 0)
        return _sorted(r.problems + (m.problems if m else []), soft, text)

    def push(c: Ctx) -> Done:
        r = rel.push(c.vault, c.local, c.me)
        return _sorted(r.problems, r.unavailable, f"{host}: pushed" if r.pushed else "")

    return Way("git", pull, push)


_LAN_FAILED = ("could not be reached", "connection was refused", "got no answer", "not an address")


def _lan(ctx: Ctx) -> Way | None:
    """Same network: reaches out only while `sync.lan.discover` is on (the remembered, typed and
    discovered peers). One visit pulls and pushes, so it all runs in the pull step; a peer that
    is away is a warning line."""
    if not ctx.cfg["lan"]["discover"]:
        return None
    from keepfold.sync.lan import client

    def pull(c: Ctx) -> Done:
        if not egress.allowed(client.MODULE, stamp=True):
            return Done("left off (Local model only is on, or settings cannot be read)")
        lines = client.sync_peers(c.vault, folder=c.local)
        gone = [ln for ln in lines if any(m in ln for m in _LAN_FAILED)]
        blocked = any(client.REFUSED_TEXT in ln for ln in gone)
        return Done(
            "; ".join(ln for ln in lines if ln not in gone),
            warnings=gone,
            code="lan_unreachable" if blocked else "",
        )

    return Way("lan", pull, lambda c: Done(""))


# one per way, in the order they run
WAY_BUILDERS: list[tuple[str, Callable[[Ctx], Way | None]]] = [
    ("usb", _usb),
    ("git", _git),
    ("lan", _lan),
]


# -- the round -----------------------------------------------------------------------------------


def _failure(way: str, e: Exception) -> Line:
    """A way that raised: a host or drive that does not answer is a warning, anything else (a
    refusal, a bad setting, a bug) an error. A non-VaultError shows only its type."""
    if isinstance(e, VaultError):
        return Line(way, Level.WARN if e.code in UNAVAILABLE else Level.ERROR, str(e))
    level = Level.WARN if isinstance(e, OSError) else Level.ERROR
    return Line(way, level, f"failed ({type(e).__name__})")


def _attempt(way: str, step: Callable[[], Done]) -> list[Line]:
    """A way's step as report lines; a failure is a line, never an exception."""
    try:
        done = step()
    except Exception as e:  # noqa: BLE001 - a bad drive or host never stops the round
        return [_failure(way, e)]
    lines = []
    if done.problems:
        lines.append(Line(way, Level.ERROR, "; ".join(done.problems)))
    if done.warnings:
        lines.append(Line(way, Level.WARN, "; ".join(done.warnings), done.code))
    if done.text and not lines:
        lines.append(Line(way, Level.INFO, done.text))
    return lines


def sync_all(vault: Vault) -> AllReport:
    """Pull every way, run one engine round, push every way. Raises what `engine.sync_now`
    raises (no folder set, `busy`); a way's own failure is a line in the report."""
    local = relay.folder_for(vault.root, None)
    me = dk.enrolled_kid(vault)
    ctx = Ctx(vault, me, dk.devices(vault)[0]["kid"], local, settings())
    report, ways = AllReport(), []
    for name, build in WAY_BUILDERS:
        try:
            if way := build(ctx):
                ways.append(way)
        except Exception as e:  # noqa: BLE001
            report.lines.append(_failure(name, e))
    for w in ways:
        report.lines += _attempt(w.name, lambda w=w: w.pull(ctx))
    report.round = engine.sync_now(vault)
    for w in ways:
        report.lines += _attempt(w.name, lambda w=w: w.push(ctx))
    _save_last(report.lines)
    return report


# -- the last result -----------------------------------------------------------------------------


def _last_path() -> Path:
    return Path.home() / ".keepfold" / "sync" / "last.json"


def _save_last(lines: list[Line]) -> None:
    doc = {"at": datetime.now(UTC).strftime(engine.TIME_FORMAT), "lines": [list(x) for x in lines]}
    try:
        p = _last_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        atomic.replace(p, json.dumps(doc), fsync=False, newline=None)
    except OSError:  # a lost note must never stop a round
        pass


def last_result() -> dict | None:
    """`{"at": UTC time, "lines": [Line, ...]}` of the last `sync_all` on this computer."""
    try:
        doc = json.loads(_last_path().read_text(encoding="utf-8"))
        return {
            "at": str(doc["at"]),
            "lines": [Line(w, Level(lv), t, *code[:1]) for w, lv, t, *code in doc["lines"]],
        }
    except OSError, ValueError, KeyError, TypeError:
        return None


def ways_status(vault: Vault) -> list[dict]:
    """What each way is, without running it: `[{way, state}]`, plain text, no credential."""
    cfg = settings()
    rows = []
    remote = cfg["git"]["remote"].strip()
    rows.append(
        {
            "way": "git",
            "state": f"{remote_host(remote)} (branch {cfg['git']['branch']})"
            if remote
            else "not set up",
        }
    )
    try:
        found = drives.find_relay_drives(dk.devices(vault)[0]["kid"])
    except VaultError, IndexError:
        found = []
    state = (
        ", ".join(f"{d.root}{' (another vault, left alone)' if d.foreign else ''}" for d in found)
        or "no drive plugged in"
    )
    rows.append({"way": "usb", "state": state + ("" if cfg["usb"]["auto"] else "  (auto off)")})
    return rows
