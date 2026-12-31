"""`SessionManager`: opens, resumes and closes the sessions of one vault (one per MCP server or CLI
run), counts each write, and tracks whether the session has been shown outside text."""

from __future__ import annotations

import logging
import os
from datetime import UTC, datetime, timedelta

from ulid import ULID

from keepfold import planner, taint
from keepfold.events import MODES, EventLog, local_day
from keepfold.vault import Vault, VaultError

from . import ending, ownership, session_model

__all__ = ("SessionManager",)


log = logging.getLogger("keepfold.session")  # one name for the whole package, as before the split


class SessionManager:
    """Opens, resumes and closes the sessions of one vault (one per MCP server or CLI run)."""

    def __init__(
        self,
        vault: Vault,
        *,
        client: str | None = None,
        clock=datetime.now,
        cwd: str | None = None,
        remote_key: str | None = None,
    ):
        self.vault, self.client, self.clock = vault, client, clock
        self.cwd = cwd or os.getcwd()  # the folder the AI app started this server in
        # a `keepfold remote` client's folder key: its chats' taint markers match by it too (the
        # client's hooks forward the key, never a folder); None for a local client
        self.remote_key = remote_key
        self.log = EventLog(vault)  # share this one so idempotency keys stay cached
        self.current: session_model.Session | None = None
        # The latest outside read. Exposure follows time, not the session: any session
        # opening within IDLE_CLOSE of it starts exposed, so closing one never launders it.
        # shortcut: in memory only, so a server restart forgets a Keepfold-side read (a hook
        # marker still counts); persist it if restarts inside a chat turn out to matter.
        self._exposed_at: datetime | None = None
        self._taint_since = self._now()  # a taint marker older than this belongs to no chat here
        # Imported chat ids a harvest bundle served and the session that served them: the
        # harvest guards (`harvesting`) hold only while that session is current, and a new or
        # closed session clears them. shortcut: process state, so a server restart lifts the
        # guards; persist it if that bites.
        self.served: set[str] = set()
        self.served_sid: str | None = None
        # Fields the Keepfold app's Review click adds to each change it writes ({card}),
        # set by app/server.py around one click; never tool input
        self.stamp: dict = {}
        # False for the app's own clicks (Engine.app_clicks): no chat happened, so a close
        # writes no session note or journal line; the events and the commit stay
        self.receipts = True
        self._leased = -1  # vault.writes at the last lease
        # Called with the vault root after each close (the MCP server sets night.tick.queue);
        # it must return at once and never raise into the close
        self.after_close = None

    def lease(self) -> None:
        """Lease the files the current session wrote so far to it (`lease`), after any
        new write; the MCP server calls it after each tool call."""
        s = self.current
        if s is not None and self.vault.writes != self._leased:
            try:  # it must never fail the call whose writes it leases
                ownership.lease(self.vault, s.id, self.vault.wrote_since(s.mark))
            except (VaultError, OSError) as e:
                log.warning("session lease not written: %s", e)
                return
            self._leased = self.vault.writes

    def serve(self, ids) -> None:
        """A harvest bundle's chat ids, served in the current session (which must be open)."""
        self.served.update(ids)
        self.served_sid = self.current.id

    @property
    def harvesting(self) -> bool:
        """True while the session that served a harvest bundle is current and not idle-closed
        (the guards run before `require` would close an idle one)."""
        s = self.current
        return (
            bool(self.served)
            and s is not None
            and s.id == self.served_sid
            and self._now() - s.last_activity <= session_model.IDLE_CLOSE
        )

    def _now(self) -> datetime:
        return session_model._utc(self.clock())

    def expose(self, at: datetime | None = None) -> None:
        """External text was served (at `at`, default now). It marks the open session
        and every session that opens within IDLE_CLOSE after it."""
        at = at or self._now()
        self._exposed_at = max(self._exposed_at or at, at)
        if self.current is not None:
            self.current.exposed = True

    def _check_taint(self) -> None:
        """Hook exposure: `keepfold taint` (the plugin's PostToolUse hook) touches a marker when
        Claude reads outside text with a non-Keepfold tool. A marker newer than this server's
        start and under 2 h old exposes like a Keepfold read. Only the markers of chats in this
        server's folder (and the vault-wide one, written when a payload names no chat) count, so
        a web read in another project's chat leaves this one clean. A remote client's chats count
        by its folder key as well (marker_times: a union, so the key only adds).
        shortcut: two chats in one folder share exposure (the safe direction); the server cannot
        learn Claude Code's session id, so folder is the finest key."""
        if self.current is not None and self.current.exposed:
            return
        newest = max(taint.marker_times(self.vault.root, self.cwd, self.remote_key), default=None)
        if newest is None:
            return
        t = datetime.fromtimestamp(newest, UTC)
        if t > self._taint_since and self._now() - t < session_model.IDLE_CLOSE:
            self.expose(t)

    def start(
        self,
        mode: str = "learn",
        topic: str | None = None,
        model: str | None = None,
        *,
        adopt: bool = False,
    ) -> session_model.Session:
        """Open a session in `mode` (closing the current one first). `topic` and `model` are
        what the caller says it is about and which model runs it. `adopt` (keepfold_start): an
        open ambient session of this chat, opened by its first write, becomes the new mode's
        session instead of closing, so the end receipt counts the whole chat's work."""
        if mode not in MODES:
            raise VaultError("invalid_argument", f"mode must be one of {', '.join(sorted(MODES))}.")
        if adopt and self._adoptable(mode):
            s = self.current
            assert s is not None
            self.served.clear()
            s.mode, s.topic, s.model = mode, topic, model or s.model
            s.exposed = s.exposed or mode == "capture"
            # a second `open` marks the new mode (home boundary, sweep) in the same session
            self._append_open(s, self._now())
            return s
        if self.current is not None:
            self.close(summary="auto-closed: new session started")
        self.served.clear()  # a new session is never a harvest in progress
        now = self._now()
        before, _ = planner.current_states(self.vault, local_day(now))
        recent = self._exposed_at is not None and now - self._exposed_at < session_model.IDLE_CLOSE
        self.current = session_model.Session(
            id=f"s_{ULID.from_datetime(now)}",
            mode=mode,
            topic=topic,
            model=model,
            started=now,
            last_activity=now,
            before=before,
            mark=self.vault.writes,
            exposed=mode == "capture" or recent,
        )
        self._append_open(self.current, now)
        return self.current

    def _adoptable(self, mode: str) -> bool:
        """Is the open session this chat's own ambient one, which a keepfold_start continues?"""
        s = self.current
        return s is not None and s.mode == "ambient" and mode != "ambient" and self.receipts

    def _append_open(self, s: session_model.Session, now: datetime) -> None:
        """The `open` event: so a sweep can find (and close and commit) a session that wrote no
        others; the pid lets a sweep close it as soon as this server process has gone; `client`
        (the MCP handshake's name, never tool input) names the AI app for the app's Tonight tab."""
        self.log.append(
            session=s.id,
            kind="open",
            source="tutor",
            mode=s.mode,
            fields={
                "payload": {
                    "pid": os.getpid(),
                    **({"client": self.client[:100]} if self.client else {}),
                }
            },
            now=now,
        )

    def require(self, tool: str, label: str | None = None) -> session_model.Session | None:
        """The open session for `tool`. With none (or after an idle close), a read gets None
        and a write opens an ambient session; anything else is `no_session`. `label` names
        the call in the refusal message."""
        s = self.current
        now = self._now()
        if s is not None and now - s.last_activity > session_model.IDLE_CLOSE:
            # it ended at its last activity (+1 s: the close sorts after its last event)
            self.close(
                summary="auto-closed after 2 h idle", ended=s.last_activity + timedelta(seconds=1)
            )
            s = None
        self._check_taint()
        if (
            s is not None
            and tool in session_model.WRITES
            and session_model._closed_in(self.log.iter_events(session=s.id))
        ):
            # another process closed it (a sweep, `keepfold session close`); a write there
            # would miss its commit and `keepfold undo`, so it goes to a fresh session
            self._closed()
            new = self.start(s.mode, s.topic, s.model)
            new.exposed = new.exposed or s.exposed  # a reopen never launders exposure
            s = new
        if s is None:
            if tool in session_model.READS:
                return None
            if tool in session_model.WRITES:
                return self.start("ambient")
            raise session_model._no_session()
        idle = now - s.last_activity
        if idle > session_model.RESUME_AFTER:
            self.log.append(
                session=s.id, kind="resume", source="tutor", mode=s.mode, fields={}, now=now
            )
        if tool not in session_model.ALLOWED[s.mode]:
            raise VaultError(
                "read_only_mode",
                f"{label or 'keepfold_' + tool} is not available "
                f"in {s.mode} mode; call keepfold_end first, then retry.",
            )
        s.last_activity = now
        return s

    def note(
        self,
        kind: str,
        concept: str | None = None,
        change: dict | None = None,
        *,
        log_kind: str | None = None,
        written: bool = False,
    ) -> str:
        """Count a write; `change` is its record for the end card; `log_kind` is a logged
        write's keepfold_log kind; `written`: its event is already in the log (`persist_first`).
        Returns a soft hint the call that first pushes patches/adds over budget appends to its
        `next`, else ""."""
        s = self.current
        if s is None:
            raise session_model._no_session()
        if kind not in (*session_model.COUNT_KINDS, "voided", "journal"):
            raise ValueError(f"kind must be one of {session_model.COUNT_KINDS}")
        if kind in session_model.COUNT_KINDS:
            s.counts[kind] += 1
        if kind == "logged" and log_kind in session_model.LEDGER_LOG_KINDS:
            s.ledger += 1
        if concept:
            s.touched.add(concept)
        if change:
            change = {**change, **self.stamp}
            s.changes.append(change)
        if (change or kind in ("patched", "added")) and not written:
            self._persist(s, kind, concept, change)
        return self._budget_hint(s)

    def _budget_hint(self, s: session_model.Session) -> str:
        """The soft hint the call that first pushes the session's patches/adds or events over
        budget appends to its `next`, else ""."""
        c = s.counts
        events = c["asked"] + c["graded"] + c["logged"]
        crossed_ev = not s.over_events and events > session_model.EVENT_BUDGET
        s.over_events = s.over_events or crossed_ev
        writes = c["patched"] + c["added"]
        crossed = not s.over_patches and writes > session_model.PATCH_BUDGET
        s.over_patches = s.over_patches or crossed
        wrap = "; consider wrapping up with keepfold_end."
        return (f" This session has made {writes} changes{wrap}" if crossed else "") + (
            f" This session has recorded {events} events{wrap}" if crossed_ev else ""
        )

    def persist_first(self, change: dict, event_id: str, claim_ids: dict[str, str]) -> None:
        """Append the change event of a claim write before its page is written
        (keepfold.vault.pending); `claim_ids` is claim id -> `claims.line_sha` of its new line.
        `note(written=True)` then counts the write without appending it again. Unlike `note`, a
        failure raises: no event, no page. `claim_id` and `pending_sha` are set here, never by a
        tool, and decide whether the event counts (`claims.tiers`)."""
        if self.current is None:
            raise session_model._no_session()
        ids, shas = list(claim_ids), list(claim_ids.values())
        pending = {
            "claim_id": ids[0] if len(ids) == 1 else ids,
            "pending_sha": shas[0] if len(shas) == 1 else shas,
        }
        payload = self._payload(self.current, "patched", None, {**change, **self.stamp}, pending)
        self._append(self.current, payload, event_id)

    def _persist(
        self, s: session_model.Session, kind: str, concept: str | None, change: dict | None
    ) -> None:
        """A `change` event so a sweep-close rebuilds the counts and Changed list (levels and
        the planner ignore it). It must never fail the write it records."""
        try:
            self._append(s, self._payload(s, kind, concept, change))
        except VaultError as e:
            log.warning("change event not recorded: %s", e)

    def _payload(
        self,
        s: session_model.Session,
        kind: str,
        concept: str | None,
        change: dict | None,
        more: dict | None = None,
    ) -> dict:
        """The payload of a change event. `exposed` is stamped from the session, never from tool
        input."""
        return {
            "note": kind,
            # the app that wrote it, from the MCP handshake: one server can serve several apps
            **({"client": self.client[:100]} if self.client else {}),
            **({"concept": concept} if concept else {}),
            **({"change": change} if change else {}),
            **({"exposed": True} if s.exposed else {}),
            **(more or {}),
        }

    def _append(self, s: session_model.Session, payload: dict, event_id: str | None = None) -> None:
        self.log.append(
            session=s.id,
            kind="change",
            source="tutor",
            mode=s.mode,
            fields={"payload": payload},
            now=self._now(),
            event_id=event_id,
        )

    def close(self, summary: str = "", ended: datetime | None = None) -> dict:
        """Close the current session (the end pipeline) and return its end card as a dict.
        `ended`: when the session really ended (an idle close: its last activity)."""
        s = self.current
        if s is None:
            raise session_model._no_session()
        card = ending._end(
            self.vault,
            self.log,
            sid=s.id,
            mode=s.mode,
            started=s.started,
            ended=ended or self._now(),
            now=self._now(),
            counts=s.counts,
            touched=s.touched,
            before=s.before,
            summary=summary,
            changes=s.changes,
            mark=s.mark,
            ledger=s.ledger,
            receipt=self.receipts,
            on_closed=self._closed,
        )
        if self.after_close is not None:
            self.after_close(self.vault.root)
        return card

    def _closed(self) -> None:
        self.current = None
        self.served.clear()
