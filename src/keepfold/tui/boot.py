"""The shell's start-up work, run on a daemon thread while the intro plays.

`Boot` runs its steps in order and appends one `Step` record as each starts; the draw loop only
reads the list (appends and attribute swaps, atomic under the GIL, so no lock). A step is a
function `fn(ctx) -> Outcome | str | None`: a raised error marks it failed with the error's type
name as the detail (never its text, which may hold a path or note text). Details are short data
keys (`not_set_up`, `vault_busy`...) the frame turns into words through i18n, not prose.

The intro ends (`intro_may_end`) when it has played INTRO_MIN seconds and every critical step is
finished, or at a hard cap (CAP_LOCAL, CAP_JOINED) with the rest carried on as spinners. Steps
past the critical ones (index, model, brain) never hold it. A joined computer reads the hub
and never opens a local vault: remote.json never falls back to one.

Stdlib at import; each step imports what it needs when it runs."""

from __future__ import annotations

import contextlib
import os
import sys
import threading
import time
from collections.abc import Callable, Generator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

if TYPE_CHECKING:
    from keepfold.index import Index
    from keepfold.remote.config import Remote
    from keepfold.vault import Vault

INTRO_MIN = 1.6  # seconds the intro plays at least
CAP_LOCAL, CAP_JOINED = 6.0, 12.0  # the intro's hard ends
HUB_CAP_S = 8.0  # one ssh probe (join.PROBE_S is 20)
VAULT_TRIES, VAULT_WAIT_S = 3, 1.0
SWITCH_INTERVAL = 0.002  # so a thread importing does not starve the frames

PENDING, RUNNING, OK, WARN, FAIL, SKIPPED = "pending", "running", "ok", "warn", "fail", "skipped"
FINISHED = (OK, WARN, FAIL, SKIPPED)


class Outcome(NamedTuple):
    state: str
    detail: str = ""


@dataclass
class Step:
    label: str
    detail: str = ""
    state: str = PENDING
    ms: int = 0
    started: float = 0.0

    def elapsed_ms(self, now: float) -> int:
        """Milliseconds so far while it runs (the hub's live "1.2 s"), else its total."""
        return round((now - self.started) * 1000) if self.state == RUNNING else self.ms


class Planned(NamedTuple):
    label: str
    fn: Callable[[Ctx], Outcome | str | None]
    critical: bool = True  # holds the intro until it finishes
    hold: bool = False  # quitting waits for it (a vault upgrade must not be cut)


@dataclass
class Ctx:
    """What the steps share. `vault_arg`: an explicit vault folder (else KEEPFOLD_VAULT, else the
    config's)."""

    joined: bool = False
    vault_arg: Path | None = None
    now: Callable[[], datetime] = lambda: datetime.now(UTC)
    cfg: dict = field(default_factory=dict)
    root: Path | None = None
    vault: Vault | None = None
    hub_cfg: Remote | None = None  # the joined server, read once by `step_hub`; None if unusable
    hub: dict | None = None  # {"server": {...}, "error": {...} | None, "ms": int}
    home: dict | None = None
    index: Index | None = None
    lines: list[str] = field(default_factory=list)  # a migration's say lines, for the boot log


class Boot:
    def __init__(
        self, plan: Sequence[Planned], ctx: Ctx | None = None, clock=time.monotonic
    ) -> None:
        self.plan, self.ctx, self.clock = list(plan), ctx or Ctx(), clock
        self.steps: list[Step] = []
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="keepfold-boot", daemon=True)
        self._holding = False

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        """Skip the steps that have not started (the step running goes on)."""
        self._stop.set()

    def join(self, timeout: float | None = None) -> None:
        self._thread.join(timeout)

    @property
    def finished(self) -> bool:
        return self._started() and not self._thread.is_alive()

    def _started(self) -> bool:
        return self._thread.ident is not None

    def must_finish(self) -> bool:
        """A step that must not be cut (a vault upgrade) is running: quit joins the thread."""
        return self._holding

    def _run(self) -> None:
        for p in self.plan:
            step = Step(p.label)
            self.steps.append(step)
            if self._stop.is_set():
                step.state = SKIPPED
                continue
            self._holding = p.hold
            step.started, step.state = self.clock(), RUNNING
            try:
                out = p.fn(self.ctx)
            except Exception as e:  # a step never ends the shell; the detail is the type only
                out = Outcome(FAIL, type(e).__name__)
            self._holding = False
            out = out if isinstance(out, Outcome) else Outcome(OK, out or "")
            step.ms = round((self.clock() - step.started) * 1000)
            step.detail = out.detail
            step.state = out.state  # last: a reader seeing a finished state sees its detail

    def critical_done(self) -> bool:
        """Every critical step finished (skipped ones count)."""
        done = {s.label for s in self.steps if s.state in FINISHED}
        return all(p.label in done for p in self.plan if p.critical)

    def unfinished(self) -> list[Step]:
        """The steps still pending or running: what the header carries on as spinners."""
        return [s for s in self.steps if s.state not in FINISHED]


def intro_may_end(t: float, boot: Boot, *, joined: bool) -> bool:
    """The fold may start: INTRO_MIN played and the critical steps done, or the hard cap."""
    if t >= (CAP_JOINED if joined else CAP_LOCAL):
        return True
    return t >= INTRO_MIN and boot.critical_done()


@contextlib.contextmanager
def fast_switch() -> Generator[None]:
    """A short thread switch interval for the intro, restored after."""
    old = sys.getswitchinterval()
    sys.setswitchinterval(SWITCH_INTERVAL)
    try:
        yield
    finally:
        sys.setswitchinterval(old)


# ---- the real steps -------------------------------------------------------------------------


def step_config(ctx: Ctx) -> Outcome:
    from keepfold import i18n, taint

    ctx.cfg = taint.config()
    lang = i18n.current(ctx.cfg)
    if taint.config_error():
        return Outcome(WARN, "config_unreadable")  # defaults are used
    return Outcome(OK, lang)


def step_hub(ctx: Ctx) -> Outcome:
    from keepfold.remote import config, status

    try:
        cfg = config.load()
    except config.RemoteConfigError:
        return Outcome(FAIL, "config_unreadable")
    if cfg is None:
        return Outcome(FAIL, "not_joined")
    ctx.hub_cfg = cfg  # the draw loop reads this, never remote.json
    server, error, ms = status.probe(cfg, HUB_CAP_S)
    ctx.hub = {"server": server, "error": error, "ms": ms}
    return Outcome(FAIL, error["class"]) if error else Outcome(OK, f"{ms} ms")


def step_hub_home(ctx: Ctx) -> Outcome:
    """The hub's Home facts in one ssh call (`remote-hook home`); not tried when the hub step
    found the hub down. A problem is noted in `ctx.hub["home_problem"]` for the Home page."""
    from keepfold.remote import config
    from keepfold.tui import hubcall

    if ctx.hub is None or ctx.hub.get("error"):
        return Outcome(SKIPPED, "hub_down")
    try:
        cfg = config.load()
    except config.RemoteConfigError:
        return Outcome(SKIPPED, "hub_down")
    got = hubcall.home(cfg)
    ctx.hub["home_problem"] = got.problem
    if got.problem or not isinstance(got.data, dict):
        return Outcome(WARN, got.problem or "bad_reply")
    ctx.home = got.data
    return Outcome(OK, str(got.data["pages"]))


def _upgrade(ctx: Ctx, root: Path) -> Outcome:
    """The format migrations, as `common.upgrade_vault_format` runs them (not in a source
    checkout, not while stamps are off); a busy lock is retried, then reported."""
    from keepfold import migrate, migrations, vault_format
    from keepfold.vault import Vault

    v = Vault(root)
    ctx.vault = v
    if not vault_format.AUTO_STAMP or migrate.source_checkout():
        return Outcome(OK, vault_format.state(root).status)
    st = vault_format.state(root)
    for i in range(VAULT_TRIES):
        st = migrations.ensure(v, say=ctx.lines.append, wait=VAULT_WAIT_S)
        if st.status != "upgrading":
            return Outcome(OK, st.status)
        if i + 1 < VAULT_TRIES:
            time.sleep(VAULT_WAIT_S)
    return Outcome(WARN, "vault_busy")


def step_vault(ctx: Ctx) -> Outcome:
    from keepfold.vault import VaultError, vault_dir

    env = os.environ.get("KEEPFOLD_VAULT")
    try:
        root = vault_dir(ctx.vault_arg or (Path(env) if env else None))
    except VaultError:
        return Outcome(FAIL, "not_set_up")
    ctx.root = root
    return _upgrade(ctx, root)


def step_home(ctx: Ctx) -> Outcome:
    from keepfold.tui import data

    if ctx.root is None:
        return Outcome(SKIPPED, "no_vault")
    ctx.home = data.home(ctx.root, ctx.now())
    return Outcome(OK, str(ctx.home["pages"]))


def step_index(ctx: Ctx) -> Outcome:
    from keepfold.catalog import Catalog
    from keepfold.index import Index

    if ctx.vault is None:
        return Outcome(SKIPPED, "no_vault")
    ctx.index = Index(ctx.vault, Catalog.load(ctx.vault))
    return Outcome(OK, "ready")


def step_model(ctx: Ctx) -> Outcome:
    """Loads the search model if it is already downloaded; never downloads."""
    from keepfold import semantic

    if ctx.root is None:
        return Outcome(SKIPPED, "no_vault")
    preset = semantic.active(ctx.root)
    if not semantic.downloaded(preset):
        return Outcome(WARN, "not_downloaded")  # search still works, on words
    semantic.warm_up(ctx.root)
    return Outcome(OK, preset)


def step_brain(ctx: Ctx) -> Outcome:
    from keepfold import brain_proto

    if ctx.root is None:
        return Outcome(SKIPPED, "no_vault")
    return Outcome(OK, "running" if brain_proto.state(ctx.root)["running"] else "off")


def plan(joined: bool) -> list[Planned]:
    """The steps of this boot, critical ones first. Joined: the hub is read and no local vault
    is opened. The model warm-up runs in its own `Boot` (see `start`), on a second thread."""
    if joined:
        return [
            Planned("config", step_config),
            Planned("hub", step_hub),
            Planned("home", step_hub_home),
        ]
    return [
        Planned("config", step_config),
        Planned("vault", step_vault, hold=True),
        Planned("home", step_home),
        Planned("index", step_index, critical=False),
        Planned("brain", step_brain, critical=False),
    ]


def start(joined: bool, ctx: Ctx | None = None) -> tuple[Boot, Boot | None]:
    """Both threads started: the steps, and the model warm-up (None when joined: the hub has the
    model). The model thread waits for the vault step, so it reads the same vault."""
    ctx = ctx or Ctx(joined=joined)
    main = Boot(plan(joined), ctx)
    main.start()
    if joined:
        return main, None
    warm = Boot([Planned("model", _after_vault(main))], ctx)
    warm.start()
    return main, warm


def _after_vault(main: Boot) -> Callable[[Ctx], Outcome]:
    def run(ctx: Ctx) -> Outcome:
        while ctx.root is None and not main.finished:
            time.sleep(0.02)
        return step_model(ctx)

    return run
