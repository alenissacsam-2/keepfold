"""What a session close writes besides its event and commit: the journal line, the session note,
Today.md and the log.md line. Every page text is escaped through `render`."""

from __future__ import annotations

import logging
import re
from datetime import datetime

from keepfold import levels, planner, relink, render
from keepfold.events import local_day
from keepfold.vault import Vault

from . import session_model

__all__ = (
    "_state_word",
    "_minutes",
    "_session_md",
    "SESSION_LINE",
    "AUTO_JOURNAL",
    "_record",
)


log = logging.getLogger("keepfold.session")  # one name for the whole package, as before the split


def _state_word(state: str | None) -> str:
    state = state or "not_started"
    return f"{levels.GLYPH[state]} {levels.LABEL[state]}"


def _minutes(started: datetime, ended: datetime) -> int:
    return max(0, round((ended - started).total_seconds() / 60))


def _session_md(
    *, sid, mode, started, ended, counts, rows, unchecked, summary, changes=(), left_out: int = 0
) -> str:
    """The session note's text. `left_out`: how many private or hidden topics `_end` kept off
    the page."""
    mins = _minutes(started, ended)
    lines = [
        f"# Session {sid}",
        "",
        f"- Mode: {mode}",
        f"- Started: {started.astimezone():%Y-%m-%d %H:%M}",
        f"- Duration: {mins} min",
        "- Counts: " + ", ".join(f"{k} {counts.get(k, 0)}" for k in session_model.COUNT_KINDS),
        "",
        "## Concepts",
    ]
    lines += [
        f"- {render.esc(r['title'])} ({r['id']}): {_state_word(r['before'])} → "
        f"{_state_word(r['after'])}"
        for r in rows
    ] or ([] if left_out else ["- none"])
    if left_out:
        lines.append(f"- {left_out} private topic{'s' if left_out > 1 else ''} not listed.")
    lines += ["", "## Taught, not yet checked"]
    lines += [f"- {render.esc(u['title'])} ({u['id']})" for u in unchecked] or ["- none"]
    if changes:
        lines += ["", "## Changed", *render.changed_lines(changes)]
    lines += [
        "",
        "## Summary",
        render.esc(summary, session_model.SUMMARY_MAX) if summary else "(none)",
        "",
    ]
    return "\n".join(lines)


# The journal line a session close writes. AUTO_JOURNAL matches it so the portrait gate
# (reflect.portrait) can tell Keepfold's own lines from the learner's; keep the two in sync.
SESSION_LINE = "session {mode}: {changes} changes, {graded} graded"
AUTO_JOURNAL = re.compile(r"session \w+: \d+ changes, \d+ graded")


def _record(
    vault: Vault,
    *,
    sid,
    mode,
    started,
    ended,
    counts,
    rows,
    unchecked,
    summary,
    changes,
    today,
    as_of,
    left_out: int = 0,
    next_q: dict | None = None,
    receipt: bool = True,
) -> None:
    """What a non-quiet close writes besides its event and commit: journal line, session
    note, Today.md (one planner pass, ~10 ms at 5k pages) and the log.md line. `receipt` False
    (the app's own clicks, no chat with an AI app) leaves out the journal line and the note."""
    if receipt:
        try:
            vault.append_journal(
                local_day(ended),
                f"{ended.astimezone():%H:%M}",
                SESSION_LINE.format(
                    mode=mode, changes=len(changes), graded=counts.get("graded", 0)
                ),
            )
        except Exception:  # the journal is a view of the day; it must never break close
            log.exception("journal line failed")
        name = f"{local_day(started)}-{mode}-{sid[-8:].lower()}"
        text = _session_md(
            sid=sid,
            mode=mode,
            started=started,
            ended=ended,
            counts=counts,
            rows=rows,
            unchecked=unchecked,
            summary=summary,
            changes=changes,
            left_out=left_out,
        )
        day = next(
            (
                d
                for d in (local_day(started), local_day(ended))
                if vault.path_for("journal", d).is_file()
            ),
            None,
        )
        vault.write_text(
            vault.path_for("session", name), relink.with_up(text, day) if day else text
        )  # Obsidian: session -> day
    vault.write_text(
        vault.root / "Today.md",
        render.today_md(
            today=today,
            assessments=planner.assessments(vault),
            as_of=as_of,
            cues=planner.last_questions(vault),
            deadlines=planner.deadlines(vault, as_of),
            overdue=planner.overdue_plans(vault, as_of),
            applications=planner.applications(vault, as_of),
            next_q=next_q,
        ),
    )
    try:  # log.md is a view too; it must never break close
        vault.append_log(local_day(ended), "session", f"{mode}, {len(changes)} changes")
    except Exception:
        log.exception("log.md line failed")
