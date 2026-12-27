"""A claim line of me/ is written after its change event, never before it (`Pending`).

A line the page has but no event names reads as typed by the user (`claims.tiers`), so a crash
between a page write and its event, in that order, made an AI's line read as the user's own words.
The order is therefore: `.keepfold/txn/pending-claim.json` names the claim ids, the `pending_sha`
of each new line, the page and the event id; the change event is appended and fsynced; the page
is replaced; the marker is deleted. While the marker names an event, `claims.tiers` lets it
decide only once its line is on the page with its `pending_sha`, so a line that never landed, or
an update that has not yet, changes no tier. After the marker is gone the event decides by claim
id, as every event does, whatever the line's text later becomes.

A crash leaves the marker, and the next vault lock (`TxnMixin._recover`) settles it: the line is
on the page, the event stands; it is not, the event is voided (reason `crashed_write`). Both ways
the marker goes, so running it again does nothing. An error that is not a crash settles it at
once (`_mutate`).
"""

from __future__ import annotations

import contextlib
import json
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from keepfold import atomic, vault_format

from .errors import VaultError
from .host import VaultHost
from .paths import relative_in
from .txn import TXN_DIR, set_aside

log = logging.getLogger(__package__)

__all__ = [
    "MARKER",
    "Pending",
    "PendingMixin",
]

MARKER = f"{TXN_DIR}/pending-claim.json"
VOID_REASON = "crashed_write"


@dataclass
class Pending:
    """One claim write to send its change event first (`Vault._mutate(pending=...)`).
    `event_id`: minted by `EventLog.new_id` before the write. `emit()`: appends that event, with
    the ids and hashes in `shas`, and raises when it cannot (then the page is not written).
    `shas`: claim id -> `claims.line_sha` of its new line; the edit fills it before it returns."""

    event_id: str
    emit: Callable[[], None]
    shas: dict[str, str] = field(default_factory=dict)
    sent: dict[str, str] | None = None  # `shas` as the event went out
    record: dict | None = None  # the change record `emit` sent, for the caller's `note`


def _strs(v: object) -> bool:
    return isinstance(v, list) and all(isinstance(x, str) for x in v)


class PendingMixin(VaultHost):
    """The marker, and the settling of one a crash (or an error) left."""

    @property
    def _marker(self) -> Path:
        return self.root / MARKER

    def _claim_first(self, path: Path, p: Pending | None) -> None:
        """The marker, then the event; the caller writes the page next. Nothing for no `p`."""
        if p is None:
            return
        if p.sent is not None:  # the file changed meanwhile and the edit ran again
            if p.shas != p.sent:
                raise VaultError("vault_locked", f"{path.name} keeps changing; try again.")
            return
        try:
            rel = path.relative_to(self.root).as_posix()
        except ValueError:
            rel = str(path)
        self._marker.parent.mkdir(parents=True, exist_ok=True)
        atomic.replace(
            self._marker,
            json.dumps(
                {
                    "claim_id": list(p.shas),
                    "pending_sha": list(p.shas.values()),
                    "page": rel,
                    "event_id": p.event_id,
                }
            ),
        )
        p.sent = dict(p.shas)
        p.emit()

    def _claim_landed(self, p: Pending | None) -> None:
        """The page took the line of `p`: its marker goes."""
        if p is not None:
            self._claim_done()

    def _claim_done(self) -> None:
        """The marker goes (and its folder, when nothing else is in it)."""
        self._marker.unlink(missing_ok=True)
        with contextlib.suppress(OSError):  # a transaction's journal is in it, or it is gone
            self._marker.parent.rmdir()

    def _claim_marker(self) -> dict | None:
        """The marker a crash left, or None. The marker travels with a synced vault, so it is
        checked: strings only, and a page that is a plain path inside the vault. A bad one is set
        aside (`<name>.damaged-<stamp>`, listed by doctor) and dropped, as is an unreadable one
        (its event, if any, is inactive without a line on the page)."""
        try:
            m = json.loads(self._marker.read_bytes())
        except FileNotFoundError:
            return None
        except ValueError, OSError:
            m = None
        ok = (
            isinstance(m, dict)
            and relative_in(self.root, m.get("page")) is not None
            and isinstance(m.get("event_id"), str)
            and _strs(m.get("claim_id"))
            and _strs(m.get("pending_sha"))
            and len(m["claim_id"]) == len(m["pending_sha"])
        )
        if not ok:
            set_aside(self.root, self._marker)
            self._claim_done()
        return m if ok else None

    def _claim_abort(self, p: Pending | None) -> None:
        """The page write of `p` failed with an error: settle its marker now, as the next lock
        would."""
        if p is not None and p.sent is not None and (m := self._claim_marker()) is not None:
            self._settle_claim(m)

    def _settle_claim(self, m: dict) -> None:
        """The page has the line(s) the marker names: the event stands. It has not: the event
        is voided. The marker goes either way, unless the void failed (it is tried again at the
        next lock; until then the event is inactive on its own). The caller holds the lock; a
        vault that refuses writes is left as it is."""
        if not vault_format.writable(self.root):
            return
        from keepfold import claims, events  # here: both import keepfold.vault

        try:
            text = (self.root / m["page"]).read_bytes().decode("utf-8")
        except OSError, UnicodeDecodeError:
            text = ""
        on_page = {
            (r["id"], claims.line_sha(r["text"])) for r in claims.parse(Path(m["page"]).stem, text)
        }
        if not all(pair in on_page for pair in zip(m["claim_id"], m["pending_sha"], strict=True)):
            try:
                self._void_claim_event(events, m["event_id"])
            except Exception as e:  # noqa: BLE001  (a lock must never fail on a leftover)
                log.warning("could not void the event of a claim write that did not land: %s", e)
                return
        self._claim_done()

    def _void_claim_event(self, events, event_id: str) -> None:
        """Append a void for the event, if it was written and is not voided yet."""
        log_ = events.EventLog(self)
        seen = list(log_.iter_events())
        target = next((e for e in seen if e["id"] == event_id), None)
        if target is None or any(
            e.get("kind") == "void" and e.get("ref") == event_id for e in seen
        ):
            return
        events.void_event(
            log_, session=target["session"], event_id=event_id, reason=VOID_REASON, source="tutor"
        )
