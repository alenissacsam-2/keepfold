"""The end pipeline of one session: the `close` event, the tool props of the concepts it touched,
the private topics kept off the page, the notes, and the git commit. It returns the end card."""

from __future__ import annotations

from datetime import datetime

from keepfold import planner
from keepfold.catalog import Catalog
from keepfold.events import EventLog, local_day
from keepfold.vault import Vault, VaultError, is_private

from . import commits, notes, session_model

__all__ = (
    "_end_result",
    "_close_once",
    "_title",
    "_set_props",
    "_concept_rows",
    "_is_quiet",
    "_without_private",
    "_end",
    "_private_ids",
)


def _end_result(sid: str, mode: str, counts: dict, minutes: int, changes, **parts) -> dict:
    """The end card of a session; `parts` are its moved, unchecked, today and commit entries."""
    return {
        "session": sid,
        "mode": mode,
        "counts": dict(counts),
        "moved": parts["moved"],
        "unchecked": parts["unchecked"],
        "today": parts["today"],
        "minutes": minutes,
        "changes": list(changes),
        "commit": parts["commit"],
    }


def _close_once(
    vault: Vault, evlog: EventLog, *, sid: str, mode: str, ended: datetime, summary: str, on_closed
) -> bool:
    """Append the session's `close` event. False when a sweep in another process closed it
    meanwhile (the check and the append share the vault lock). `on_closed` runs either way: the
    session is closed from here on, whatever fails later."""
    fields = {"summary": summary[: session_model.SUMMARY_MAX]} if summary else {}
    with vault.lock():
        if session_model._closed_in(evlog.iter_events(session=sid)):
            if on_closed:
                on_closed()
            return False
        evlog.append(session=sid, kind="close", source="tutor", mode=mode, fields=fields, now=ended)
    if on_closed:
        on_closed()
    return True


def _title(catalog: Catalog, concept: str) -> str:
    entry = catalog.entries.get(concept)
    return entry.title if entry else concept


def _set_props(vault: Vault, concept: str, after) -> None:
    """Stamp the tool-owned props of `concept` from its state `after` the session."""
    try:
        vault.set_tool_props(
            "concept",
            concept,
            after.state if after else "not_started",
            after.next_due if after else None,
        )
    except VaultError as e:
        if e.code not in ("unknown_id", "invalid_id"):
            raise


def _concept_rows(vault: Vault, catalog: Catalog, touched: set[str], before: dict, after: dict):
    """One row per touched concept (state before and after) and the concept's props stamped."""
    rows = []
    for c in sorted(touched):
        b, a = before.get(c), after.get(c)
        rows.append(
            {
                "id": c,
                "title": _title(catalog, c),
                "before": b.state if b else "not_started",
                "after": a.state if a else "not_started",
            }
        )
        _set_props(vault, c, a)
    return rows


def _is_quiet(changes, counts: dict, ledger: int) -> bool:
    """A session whose only writes were ledger `log` kinds writes no journal, note or Today."""
    return (
        not changes
        and counts.get("logged", 0) == ledger
        and not any(counts.get(k) for k in session_model.COUNT_KINDS if k != "logged")
    )


def _without_private(vault: Vault, catalog: Catalog, rows, unchecked, changes):
    """`rows`, `unchecked` and `changes` less the private or hidden topics, and how many were left
    out. The page, Today/home and the end card never name one; events, levels and tool props
    still cover every touched concept."""
    hide = _private_ids(vault, catalog, changes)
    left_out = len(
        {r["id"] for r in rows if r["id"] in hide}
        | {c["id"] for c in changes if c.get("id") in hide}
    )
    return (
        [r for r in rows if r["id"] not in hide],
        [u for u in unchecked if u["id"] not in hide],
        [c for c in changes if c.get("id") not in hide],
        left_out,
    )


def _end(
    vault: Vault,
    evlog: EventLog,
    *,
    sid: str,
    mode: str,
    started: datetime,
    ended: datetime,
    counts: dict,
    touched: set[str],
    before: dict,
    summary: str,
    changes=(),
    on_closed=None,
    mark: int = 0,
    ledger: int = 0,
    receipt: bool = True,
    now: datetime | None = None,
) -> dict:
    """The end pipeline of one session: close event, concept props, note, Today.md, commit.
    `mark`: vault.writes when the session started in this process; files written since
    then belong to it. `ledger`: how many of counts["logged"] were LEDGER_LOG_KINDS; a session
    with nothing else is quiet. `ended` dates the close event, duration and journal line;
    `now` (default `ended`) the states, tool props and Today.md written at the close. `receipt`
    False: no session note or journal line (`notes._record`)."""
    now = now or ended
    minutes = notes._minutes(started, ended)
    if not _close_once(
        vault, evlog, sid=sid, mode=mode, ended=ended, summary=summary, on_closed=on_closed
    ):
        card = _end_result(
            sid, mode, counts, minutes, changes, moved=[], unchecked=[], today=[], commit=None
        )
        return {**card, "already_closed": True}
    as_of = local_day(now)
    catalog = Catalog.load(vault)
    after, _ = planner.current_states(vault, as_of, catalog)
    unchecked = [
        {"id": c, "title": _title(catalog, c)}
        for c in planner.fresh_unchecked({c: after[c] for c in touched if c in after}, as_of)
    ]
    rows = _concept_rows(vault, catalog, touched, before, after)
    today = planner.today(vault, catalog, after, now=now)
    quiet = _is_quiet(changes, counts, ledger)
    rows, unchecked, changes, left_out = _without_private(vault, catalog, rows, unchecked, changes)
    if not quiet:
        notes._record(
            vault,
            sid=sid,
            mode=mode,
            started=started,
            ended=ended,
            counts=counts,
            rows=rows,
            unchecked=unchecked,
            summary=summary,
            changes=changes,
            today=today,
            as_of=as_of,
            left_out=left_out,
            next_q=planner.next_question(vault, catalog, after, as_of),
            receipt=receipt,
        )
    withheld: list[str] = []
    commit = commits._commit_session(vault, evlog, sid, mode, mark=mark, withheld=withheld)
    moved = [r for r in rows if r["before"] != r["after"]]
    card = _end_result(
        sid,
        mode,
        counts,
        minutes,
        changes,
        moved=moved,
        unchecked=unchecked,
        today=today,
        commit=commit,
    )
    return {**card, "not_committed": withheld}


def _private_ids(vault: Vault, catalog: Catalog, changes) -> set[str]:
    """The ids a session page may not name: planner.hidden (private subjects, what sits under
    them, their mistakes) and the changed pages that are private themselves. People pages are
    left to render._change, which never names one."""
    hide = planner.hidden(vault, catalog)
    for c in changes:
        kind, id = c.get("kind"), c.get("id")
        if kind in Vault.KIND_DIRS and kind != "person" and isinstance(id, str) and id not in hide:
            try:
                if is_private(vault.read(kind, id)):
                    hide.add(id)
            except VaultError:  # gone or unreadable: nothing to hide
                pass
    return hide
