"""The app's brain listener: a shim over keepfold.brain_host and
keepfold.brain_proto, where the handshake, the framing, the op table and the `prime` op live).

Two modes, one class:
- `Brain(token, root=...)`: the listener of a window with no vault. Protocol 1, keyed by the
  app's per-launch token (app.json), found through ~/.keepfold/brain.json {port, v, pid, hook}:
  discovery only, never the key; `hook` is true when this app can prime (a vault getter) and
  app.warm_hook is on.
- `Brain(token, root=..., vault=P)`: the app hosts its vault's brain, as `keepfold brain --vault
  P` does. It takes the vault's election (asking a running daemon to `yield` and waiting up to
  10 s for the lock; OSError when it cannot) and speaks protocol 2 with the per-vault files of
  brain_proto. Hooks find it through them; the `prime` and `ping` ops are served.

Ops (brain_host.prime_op): `prime` is the op keepfold.brain_client sends it for `keepfold
prime-hook`), answered {"ok": true, "out": prime_hook.run's stdout, "ms", "late", "rank"} and run
here on PRIME_LANES threads (so it gets this process's warm folds), the chat marked primed only
once it is served. `rank` is "meaning" when `prime.rank` says so and this process's
embedder is loaded; else "words" (a cold hook's order, byte for byte), and a first "meaning" prompt
starts the warm-up for the next one. Before anything runs it may be refused, and the hook then
takes the cold path: {"ok": false, "why": "not_ready" (no vault getter), "hook" (app.warm_hook
off), "vault" (the hook's vault is not this vault) or "op" (a malformed request)}.
Each answer adds an outcome row {"c": warm|late|lost|vault, "ms"} to `ring` (RING rows) and to the
vault's prime_hook.RING (through keepfold.vault), where cold hooks add theirs: no prompt text, no
ids, no paths. `outcomes` gives Status the rows.

Frames, payloads and the key are never logged: errors log their type name only."""

from __future__ import annotations

import json
import os
import sys
from collections import deque
from collections.abc import Callable
from importlib.metadata import version
from pathlib import Path

from keepfold import brain_host
from keepfold.brain_host import (  # noqa: F401  (the names this module has always had)
    BUDGET_MAX_MS,
    PRIME_LANES,
    RING,
    SLACK_MS,
    Host,
    keep,
    ping_op,
    prime,
    prime_op,
)
from keepfold.brain_proto import (  # noqa: F401
    CHALLENGE_S,
    CONN_MAX,
    HELLO_MAX,
    HOST,
    OP_MAX,
    OP_S,
    PRE_AUTH_MAX,
    mac,
)
from keepfold.brain_proto import V1 as V

LIVE: Brain | None = None  # the newest running Brain, for Status's ring (`outcomes`)


def brain_file() -> Path:
    return Path.home() / ".keepfold" / "brain.json"


class BrainHeld(OSError):
    """Another brain holds the vault and did not yield (an app of another install, a daemon that
    would not let go): this app runs without its own, and the hooks use that one."""


class Brain(Host):
    """The listener, serving on its own thread from construction until `close`."""

    def __init__(
        self,
        token: str,
        *,
        root: Callable[[], Path | None] | None = None,
        vault: Path | None = None,
        challenge_s: float = CHALLENGE_S,
        op_s: float = OP_S,
    ):
        """`root` gives the app's vault (app.root) at each prime; without it `prime` is not
        ready and brain.json says `hook: false`. `vault` makes this the vault's brain (above)."""
        self.root = root
        self.ring: deque[dict] = deque(maxlen=RING)  # outcome rows, newest last
        self.app_version = version("keepfold")
        self._election = None
        key, v = token.encode(), V
        if vault is not None:
            self._election = brain_host.take_over(vault)
            if self._election is None:
                raise BrainHeld("another Keepfold brain holds this vault")
            key, v = self._election.key, brain_host.proto.V
        try:
            super().__init__(
                key,
                {
                    "prime": prime_op(
                        lambda: self.root() if self.root else None,
                        self.ring,
                        run=lambda: prime,
                        keeper=lambda: keep,
                    ),
                    "ping": ping_op(),
                    **({"compact": brain_host.compact_op(vault)} if vault else {}),
                },
                v=v,
                challenge_s=challenge_s,
                op_s=op_s,
                pre_max=PRE_AUTH_MAX,
                conn_max=CONN_MAX,
                extra={"app": self.app_version},
            )
        except BaseException:
            if self._election is not None:
                self._election.release()
            raise
        self.start_thread()
        global LIVE
        LIVE = self
        try:
            if self._thread.is_alive():  # never point hooks at a listener that died at start
                self._save()
        except OSError:  # no discovery file: hooks take today's cold path
            print("keepfold brain: discovery file not written", file=sys.stderr)

    # -- discovery -------------------------------------------------------------------------

    def _save(self) -> None:
        from keepfold import atomic, flags

        if self._election is not None:
            self._election.publish(self.port, brain_host.code_id())
            return
        p = brain_file()
        p.parent.mkdir(parents=True, exist_ok=True)
        # port, pid and a flag, no secret (the key is app.json's wake token): the mkstemp
        # temp file is 0600 (POSIX); on Windows it keeps the profile's inherited ACL
        atomic.replace(
            p,
            json.dumps(
                {
                    "port": self.port,
                    "v": [V],
                    "pid": os.getpid(),
                    "hook": self.root is not None and flags.warm_hook(),
                }
            ),
            newline=None,
        )

    def _drop(self) -> None:
        try:
            s = json.loads(brain_file().read_text(encoding="utf-8"))
            if s.get("pid") == os.getpid() and s.get("port") == self.port:  # never another app's
                brain_file().unlink()
        except OSError, ValueError, AttributeError:
            pass

    def close(self) -> None:
        """Stop listening, cut every connection and remove the discovery files."""
        global LIVE
        if LIVE is self:
            LIVE = None
        if self._election is None:
            self._drop()
        super().close()
        if self._election is not None:  # the lock goes last: the next brain may start at once
            self._election.release()


def outcomes(root: Path) -> list[dict]:
    """The prompt hook's outcome rows for the vault `root`, oldest first: the running app's
    when it serves `root` and holds any, else the vault's ring file."""
    from keepfold import prime_hook, taint

    b = LIVE
    if (
        b is not None
        and b.ring
        and b.root is not None
        and (r := b.root()) is not None
        and taint._same_dir(r, root)
    ):
        return list(b.ring)
    return prime_hook.ring(root)
