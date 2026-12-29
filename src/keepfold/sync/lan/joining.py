"""A new computer joining over the network: the steps `keepfold devices pair --lan` and the app's
Add this computer share. The screens differ (a prompt, a page), the rules do not: the session code
shown on both computers, the second "joined" code typed here from the first computer, MAX_TRIES
wrong ones, and no join on a timeout, a cancel or a wrong code.

`Join` is what the page polls: one join's state, code and tries, and its worker (`Join.run`)."""

from __future__ import annotations

import hmac
import shutil
import threading
import time
from pathlib import Path

from keepfold import devicekeys as dk
from keepfold import taint
from keepfold.secret_rules import log_exc
from keepfold.sync import pairing, transports
from keepfold.sync.lan import client
from keepfold.sync.lan import server as srv
from keepfold.sync.lan.channel import ChannelError
from keepfold.vault import Vault, VaultError, invalid

MODULE = "sync/lan/joining.py"
POLL = 15  # seconds between a new computer's looks for its approval ...
LOOKS = 17  # ... and how many it makes: a window lets a guest in 20 times, one went to the ask
JOINED_WAIT = 600  # seconds the page waits for the joined code, then gives up (never a join)
TIMED_OUT = (
    "The joined code was not typed in time (or the join was stopped), so this computer did not "
    "join. Start again."
)


def stage_dir() -> Path:
    return Path.home() / ".keepfold" / "sync" / "lan-join"


def set_lan(**values: bool) -> None:
    """Set keys of `sync.lan` in config.yaml, its other keys kept (under the config lock)."""
    taint.write_config(
        lambda cfg: {
            "sync": {
                **(cfg.get("sync") or {}),
                "lan": {**((cfg.get("sync") or {}).get("lan") or {}), **values},
            }
        }
    )


def refuse_if_off() -> None:
    """Local model only (or an unreadable config) forbids every network step, as `sync_peers`."""
    if taint.config_error() or taint.local_model_only():
        raise invalid("Network features are off (Local model only), so this cannot pair.")


def turn_on_discover() -> bool:
    """A probe on the network is gated by `sync.lan.discover`: the person pressed a button, so turn
    it on. True when it was off (the caller says so)."""
    if srv.settings().discover:
        return False
    set_lan(discover=True)
    return True


def ask(address: str, port: int, key, name: str, stage: Path) -> dict:
    """`client.guest_pair` with a closed connection told in plain words:
    `{code, approver, entry, joined}`."""
    shutil.rmtree(stage, ignore_errors=True)
    try:
        return client.guest_pair(address, port, key, name, stage)
    except ChannelError as e:
        raise invalid(
            f"The other computer closed the connection ({e.code}). Its pairing window may be "
            "shut, or someone else is pairing; wait a few seconds and try again."
        ) from None


def look(address: str, port: int, key, stage: Path, kid: str) -> bool:
    """One look at the first computer: has it put this computer's snapshot out (it approved)? Not
    reachable this time (a gap of 3 s between looks, a window that shut) is a no."""
    try:
        return f"{kid}/snapshot.sig" in client.guest_fetch(address, port, key, stage)
    except ChannelError, OSError:
        return False


def joined_ok(expected: str, typed: str | None) -> bool:
    """Is `typed` the code the first computer shows after it approved? Compared in constant time."""
    return hmac.compare_digest((typed or "").strip().encode(), expected.encode())


def finish(stage: Path, into: Path, address: str, port: int, host_kid: str) -> Path:
    """Restore the approved vault into `into` (what `devices join` does for a folder), then keep
    the first computer's address and the relay folder this computer syncs through from now on."""
    dest = pairing.join(stage, into)
    shutil.rmtree(stage, ignore_errors=True)
    where = transports.default_relay(dk.devices(Vault(dest))[0]["kid"])
    where.mkdir(parents=True, exist_ok=True)
    taint.write_config(lambda cfg: {"sync": {**(cfg.get("sync") or {}), "folder": str(where)}})
    client.remember_peer(host_kid, client.format_hostport(address, port))
    set_lan(discover=True)
    return dest


class Join:
    """One join as the page sees it. `state`: asking (connecting), code (the session code is shown,
    the first computer has not approved yet), approved (type the joined code), joined, failed.
    The page reads `view()`; `submit` takes what the person typed."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.state, self.error = "asking", ""
        self.code = self.short = self.host_name = ""
        self.tries = 0
        self.expected = ""
        self.typed_ok = threading.Event()
        self.over = threading.Event()  # set when the join cannot go on (too many tries, an error)

    def view(self) -> dict:
        with self.lock:
            return {
                "state": self.state,
                "code": self.code,
                "short": self.short,
                "host_name": self.host_name,
                "tries_left": pairing.MAX_TRIES - self.tries,
                "error": self.error,
            }

    def _fail(self, text: str) -> None:
        with self.lock:
            self.state, self.error = "failed", text
        self.over.set()

    def submit(self, typed: str) -> None:
        """The joined code the person typed. A wrong one counts; MAX_TRIES of them end the join.
        ValueError (the page shows it under the row) for a wrong one or one out of turn."""
        with self.lock:
            if self.state != "approved":
                raise ValueError("The first computer has not approved this one yet.")
            if joined_ok(self.expected, typed):
                self.typed_ok.set()
                return
            self.tries += 1
            left = pairing.MAX_TRIES - self.tries
        if left > 0:
            raise ValueError(
                f"That is not the code on the first computer. {left} "
                f"{'try' if left == 1 else 'tries'} left."
            )
        self._fail(
            "The joined code did not match, so this computer did not join. If the first computer "
            "shows no code, something other than your computer answered: do not join."
        )
        raise ValueError(self.error)

    def run(
        self,
        address: str,
        port: int,
        name: str,
        into: Path,
        cancelled: threading.Event,
    ) -> dict:
        """The worker: ask, show the code, wait for the approval, wait for the joined code, join
        into `into`. Raises with the reason (the job fails with it); never joins on a timeout, a
        cancel or a wrong code."""
        key, stage = dk.own_sign_key(), stage_dir()
        try:
            asked = ask(address, port, key, name, stage)
            who, kid = asked["approver"], asked["entry"]["kid"]
            with self.lock:
                self.code, self.short = asked["code"], dk.short_kid(kid)
                self.host_name = who["name"]  # the first computer by its list label
                self.expected, self.state = asked["joined"], "code"
            made = 1
            while not look(address, port, key, stage, kid):
                made += 1
                if cancelled.is_set() or made > LOOKS:
                    raise invalid(
                        f"{who['name']} has not approved this computer yet. Start again when it "
                        "is ready."
                    )
                cancelled.wait(POLL)
            with self.lock:
                self.state = "approved"
            end = time.monotonic() + JOINED_WAIT
            while not self.typed_ok.is_set():  # a wrong code is counted in `submit`
                if self.over.is_set():
                    raise invalid(self.error)
                if cancelled.is_set() or time.monotonic() >= end:
                    raise invalid(TIMED_OUT)
                self.typed_ok.wait(0.2)
            dest = finish(stage, into, address, port, who["kid"])
            with self.lock:
                self.state = "joined"
            return {"ok": True, "vault": str(dest), "name": who["name"]}
        except Exception as e:  # noqa: BLE001  (the page shows why; the job fails with it)
            if not isinstance(e, VaultError):  # its text may hold a path: type only, log the rest
                log_exc()
                e = invalid(
                    f"The join stopped on an unexpected error ({type(e).__name__}). Start again."
                )
            if not self.over.is_set():
                self._fail(str(e))
            raise e from None
        finally:
            shutil.rmtree(stage, ignore_errors=True)
