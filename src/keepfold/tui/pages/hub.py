"""Hub: the joined hub's facts and devices on the left, a big live latency chart on the right; or,
with no hub joined, the steps to join one.

Nothing here reads a disk or the network on the draw loop. `enter` reads `remote.json` and the
device list in a worker; `tick` (called only while this page shows) starts one latency sample at a
time, `keepfold remote-hook ping` over `remote.transport.run`, every second with a shared ssh
connection (`multiplex`) and every 4 s without (each sample would be a fresh handshake). Each
result carries the visit's number: an answer from an earlier visit is dropped. A failed ping is a
gap in the chart and the header says unreachable.

Only the fields named in `facts` are ever kept from `remote.json`: the folder-label salt and the
rest of `remote.status.SECRET_KEYS` never reach the screen. Device names are text a person typed
(untrusted): `render.plain` first, then `Canvas.put`.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path

from keepfold.tui.canvas import (
    AMBER,
    CREASE,
    DIM,
    EYE,
    FAINT,
    GHOST,
    GREEN,
    PAPER,
    VERM,
    Canvas,
    mix,
)
from keepfold.tui.cells import pad, text_width, truncate
from keepfold.tui.messages import say
from keepfold.tui.pages.base import Page
from keepfold.tui.pages.search import wrap

EVERY_SHARED_S = 1.0  # a sample's cadence with a shared ssh connection
EVERY_FRESH_S = 4.0  # and without: each one is a new ssh handshake
PING_CAP_S = 3.0  # the hook's own wall clock (remote.HOOK_CAP_S)
KEEP = 60  # samples kept
CHART_ROWS = 8
BLOCKS = "\u2581\u2582\u2583\u2584\u2585\u2586\u2587"
SCALES = (10, 20, 30, 50, 100, 200, 300, 500, 1000, 2000, 5000, 10000)
DEVICE_NAME_CHARS = 24


@dataclass
class State:
    """What the page shows. Lives in `shell.page_state["hub"]`."""

    visit: int = 0  # the number of the latest `enter`: results of earlier visits are dropped
    cfg: object | None = None  # the `remote.config.Remote`, for the pings only; never drawn
    facts: list[tuple[str, str]] = field(default_factory=list)  # (label key, value) to draw
    problem: str = ""  # "config" when remote.json cannot be read
    devices: list[tuple[str, bool, bool]] | None = None  # (name, active, this computer)
    devices_note: str = ""  # a message key when there is no list to show
    samples: list[int | None] = field(default_factory=list)  # ms; None is a failed ping
    in_flight: bool = False
    last_at: float | None = None


def state(shell) -> State:
    return shell.page_state.setdefault("hub", State())


# ---------- workers (they read the disk and the network) ----------


def ping(cfg) -> int | None:
    """One `remote-hook ping` round trip in whole milliseconds; None when it failed."""
    import json

    from keepfold.remote import label, transport

    tokens = [cfg.keepfold_path, "remote-hook", "ping", *label.RemoteArgs(None).to_args()]
    start = time.monotonic()
    res = transport.run(cfg, tokens, b"{}", PING_CAP_S)
    ms = round((time.monotonic() - start) * 1000)
    if transport.classify(res.code, res.stderr_tail, res.stdout[:200]) != "ok":
        return None
    try:
        answer = json.loads(res.stdout.decode("utf-8"))
    except ValueError:
        return None
    return ms if isinstance(answer, dict) and answer.get("ok") is True else None


def read_config() -> tuple[object | None, list[tuple[str, str]]]:
    """(the joined server, the facts to draw about it); (None, []) when it cannot be read.
    The facts are picked by name, so a field added to `remote.json` later is never shown."""
    from keepfold import remote
    from keepfold.remote import config

    try:
        cfg = config.load()
    except config.RemoteConfigError:
        return None, []
    if cfg is None:
        return None, []
    target = f"{cfg.user}@{cfg.host}" if cfg.user else cfg.host  # as ssh is told: user@host:port
    target += f":{cfg.port}" if cfg.port else ""
    facts = [("hub.f.host", target)]
    kind = say("hub.multiplex", transport=cfg.transport) if cfg.multiplex else cfg.transport
    facts += [("hub.f.transport", kind), ("hub.f.protocol", str(remote.REMOTE_PROTOCOL))]
    return cfg, facts


def read_devices(root: Path) -> list[tuple[str, bool, bool]] | None:
    """(name, active, this computer) for each enrolled device, read only; None when the list is
    damaged. `signer` is used for "this computer" because `my_kid` would make a key."""
    from keepfold import devicekeys
    from keepfold.render import plain
    from keepfold.vault import Vault, VaultError

    vault = Vault(root)
    try:
        listed = devicekeys.devices(vault)
        mine = devicekeys.signer(vault)
    except VaultError:
        return None
    kid = mine[1] if mine else ""
    return [
        (plain(d["name"], DEVICE_NAME_CHARS), d["revoked_at"] is None, d["kid"] == kid)
        for d in listed
    ]


class Read:
    """What `enter`'s worker found."""

    def __init__(self, cfg, facts, devices) -> None:
        self.cfg, self.facts, self.devices = cfg, facts, devices


def _read(root: Path | None, *, joined: bool) -> Read:
    cfg, facts = read_config() if joined else (None, [])
    return Read(cfg, facts, read_devices(root) if joined and root is not None else None)


# ---------- the loop side ----------


def _start_ping(shell, st: State, now: float) -> None:
    st.in_flight, st.last_at, visit, cfg = True, now, st.visit, st.cfg

    def done(result: object) -> None:
        st.in_flight = False  # always: one sample at a time, even across visits
        if visit != st.visit:
            return
        ms = result if isinstance(result, int) else None
        st.samples = [*st.samples, ms][-KEEP:]

    shell.spawner.spawn(lambda: ping(cfg), done)


class Hub(Page):
    name, label, fkey = "hub", "Hub", "F5"

    def head(self, shell, now: float) -> tuple[str, str]:
        if not shell.joined:
            return self.title(), say("page.hub.none")
        st = state(shell)
        if st.problem:
            return self.title(), say("hub.state.down")
        if not st.samples:
            return self.title(), say(
                "hub.page.joined", who=shell.host, state=say("hub.state.checking")
            )
        last = st.samples[-1]
        word = say("hub.state.down") if last is None else say("hub.state.ok", ms=last)
        return self.title(), say("hub.page.joined", who=shell.host, state=word)

    def hints(self, shell) -> list[tuple[str, str]]:
        return [("/hub test", say("hub.hint.test"))] if shell.joined else []

    def enter(self, shell, now: float) -> None:
        st = state(shell)
        st.visit += 1
        st.samples, st.last_at, st.problem = [], None, ""
        if not shell.joined:
            return
        visit, root = st.visit, shell.root

        def done(result: object) -> None:
            if visit != st.visit:
                return
            if not isinstance(result, Read) or result.cfg is None:
                st.problem = "config"
                return
            st.cfg, st.facts, st.devices = result.cfg, result.facts, result.devices
            st.devices_note = "" if result.devices is not None else "hub.devices.hub"

        shell.spawner.spawn(lambda: _read(root, joined=True), done)

    def tick(self, shell, now: float) -> None:
        st = state(shell)
        if not shell.joined or st.cfg is None or st.in_flight:
            return
        every = EVERY_SHARED_S if getattr(st.cfg, "multiplex", False) else EVERY_FRESH_S
        if st.last_at is None or now - st.last_at >= every:
            _start_ping(shell, st, now)

    def draw(self, canvas: Canvas, shell, grid, now: float) -> None:
        if not shell.joined:
            _draw_local(canvas, grid)
            return
        st = state(shell)
        if st.problem:
            canvas.put(grid.x, grid.top, say("hub.config.bad"), fg=AMBER)
            return
        left = 36 if grid.w < 100 else 42
        split = grid.x + left + 4
        _facts(canvas, shell, st, (grid.x, grid.top, left, grid.bot))
        for y in range(grid.top, min(grid.bot, grid.top + 12) + 1):
            canvas.put(split - 3, y, "\u2502", fg=GHOST)
        _chart(canvas, st, (split, grid.top, min(60, grid.x + grid.w - split - 6)))


# ---------- drawing: joined ----------


def _row(canvas: Canvas, at: tuple, key: str, value: str) -> None:
    x, y, width = at
    canvas.put(x, y, pad(say(key), 11), fg=DIM)
    canvas.put(x + 11, y, truncate(value, max(0, width - 11)), fg=PAPER)


def _probe_rows(shell) -> list[tuple[str, str, tuple | None]]:
    """The boot's one probe of the hub: (label key, value, dot colour or None for no dot)."""
    hub = shell.hub or {}
    server = hub.get("server") or {}
    rows: list[tuple[str, str, tuple | None]] = []
    if server.get("version"):
        rows.append(("hub.f.version", str(server["version"]), None))
    if server.get("brain"):
        running = server["brain"] == "running"
        text = say("hub.brain.running" if running else "hub.brain.off")
        rows.append(("hub.f.brain", text, GREEN if running else FAINT))
    if server.get("index"):
        rows.append(("hub.f.index", str(server["index"]), None))
    if "ms" in hub and not hub.get("error"):
        rows.append(("hub.f.probe", say("hub.probe.ms", ms=hub["ms"]), None))
    return rows


def _facts(canvas: Canvas, shell, st: State, box: tuple) -> None:
    x, y, width, bottom = box
    canvas.put(x, y, say("hub.connection"), fg=PAPER, bold=True)
    y += 1
    for key, value in st.facts:
        _row(canvas, (x, y, width), key, value)
        y += 1
    for key, value, dot in _probe_rows(shell):
        if dot is None:
            _row(canvas, (x, y, width), key, value)
        else:
            canvas.put(x, y, pad(say(key), 11), fg=DIM)
            canvas.segs(x + 11, y, [("\u25cf ", dot), (truncate(value, width - 13), PAPER)])
        y += 1
    _devices(canvas, st, (x, y + 1, width, bottom))


def _devices(canvas: Canvas, st: State, box: tuple) -> None:
    x, y, width, bottom = box
    if y + 1 > bottom:
        return
    canvas.put(x, y, say("hub.devices"), fg=PAPER, bold=True)
    y += 1
    if st.devices is None:
        note = say(st.devices_note) if st.devices_note else ""
        canvas.put(x, y, truncate(note, width), fg=DIM)
        return
    if not st.devices:
        canvas.put(x, y, say("hub.devices.none"), fg=DIM)
        return
    room = bottom - y + 1
    shown = st.devices if len(st.devices) <= room else st.devices[: max(0, room - 1)]
    for device in shown:
        _device_row(canvas, x, y, device)
        y += 1
    if len(shown) < len(st.devices):
        canvas.put(x, y, say("hub.device.more", n=len(st.devices) - len(shown)), fg=DIM)


def _device_row(canvas: Canvas, x: int, y: int, device: tuple[str, bool, bool]) -> None:
    name, active, me = device
    if me:
        tag = say("hub.device.me")
    else:
        tag = say("hub.device.active" if active else "hub.device.revoked")
    dot = ("\u25cf " if active else "\u25cb ", GREEN if active else FAINT)
    canvas.segs(x, y, [dot, (pad(truncate(name, 14), 15), CREASE if active else DIM), (tag, DIM)])


def _scale(top_ms: int) -> int:
    """The smallest round number of milliseconds at or above `top_ms` (the chart's ceiling)."""
    return next((s for s in SCALES if s >= top_ms), top_ms)


def _chart(canvas: Canvas, st: State, box: tuple) -> None:
    """The last samples as block bars, newest at the right; a failed ping is a gap with a dot."""
    x, y, width = box
    if width < 8:
        return
    shown = st.samples[-width:]
    good = [v for v in shown if v is not None]
    ceiling = _scale(max(good, default=1))
    canvas.put(x, y, say("hub.latency"), fg=PAPER, bold=True)
    if shown:
        _now(canvas, (x + width + 5, y), shown[-1])
    bars = y + 2
    first = width - len(shown)  # the columns left of the first sample stay empty
    for i, value in enumerate(shown, start=first):
        if value is None:
            canvas.put(x + 5 + i, bars + CHART_ROWS - 1, "\u00b7", fg=AMBER)
        else:
            _bar(canvas, x + 5 + i, bars, min(1.0, value / ceiling), last=i == width - 1)
    for row, label in ((0, ceiling), (CHART_ROWS // 2, ceiling // 2), (CHART_ROWS - 1, 0)):
        canvas.put(x, bars + row, f"{label:>4}", fg=DIM)
    canvas.put(x + 5, bars + CHART_ROWS, "\u2500" * width, fg=GHOST)
    if good:
        canvas.put(x + 5, bars + CHART_ROWS + 1, _stats(shown, good), fg=DIM)


def _now(canvas: Canvas, right: tuple, last: int | None) -> None:
    """The newest sample's words, ending at the `right` (x, y) edge."""
    word = say("hub.now.down") if last is None else say("hub.now", ms=last)
    canvas.put(right[0] - text_width(word), right[1], word, fg=AMBER if last is None else GREEN)


def _stats(shown: list, good: list) -> str:
    stats = say("hub.stats", lo=min(good), avg=sum(good) // len(good), hi=max(good))
    failed = len(shown) - len(good)
    return stats + (say("hub.stats.failed", n=failed) if failed else "")


def _bar(canvas: Canvas, x: int, top: int, share: float, *, last: bool) -> None:
    """One column of the chart: `share` (0 to 1) of CHART_ROWS rows, in eighths of a row."""
    eighths = max(1, round(share * CHART_ROWS * 8))
    colour = mix(GREEN, EYE, 0.45) if last else GREEN
    for r in range(CHART_ROWS):
        level = eighths - r * 8
        if level <= 0:
            break
        canvas.put(
            x, top + CHART_ROWS - 1 - r, "\u2588" if level >= 8 else BLOCKS[level - 1], fg=colour
        )


# ---------- drawing: not joined ----------


def _draw_local(canvas: Canvas, grid) -> None:
    width = min(grid.w, 76)
    canvas.put(grid.x, grid.top, "\u25cb", fg=FAINT)
    canvas.put(grid.x + 2, grid.top, say("hub.none.title"), fg=PAPER, bold=True)
    for i, line in enumerate(wrap(say("hub.none.about"), width)):
        canvas.put(grid.x, grid.top + 2 + i, line, fg=DIM)
    y = grid.top + 6
    for num, key in (("1", "hub.none.step1"), ("2", "hub.none.step2"), ("3", "hub.none.step3")):
        canvas.put(grid.x, y, num, fg=VERM, bold=True)
        lines = wrap(say(key), width - 4)
        for j, line in enumerate(lines):
            canvas.put(grid.x + 3, y + j, line, fg=CREASE)
        y += len(lines) + 1
    canvas.put(grid.x, y + 1, say("hub.none.foot"), fg=DIM)
