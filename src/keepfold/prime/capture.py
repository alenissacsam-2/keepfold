"""The Chat capture line: a notice once per stall when an AI app's chats stopped saving."""

from __future__ import annotations

import json
from datetime import datetime, timedelta

from keepfold.events import View, local_day, parse_ts
from keepfold.vault import (
    Vault,
)

__all__ = [
    "CAPTURE_FILE",
    "CAPTURE_DAYS",
    "CAPTURE_APPS",
    "CAPTURE_HEAD",
    "_capture_files",
    "_capture_live",
    "capture_line",
]


# CAPTURE: one line when an AI app's chats stopped saving, once per stall. Stalled: the app's
# newest automatic chat_saved is older than CAPTURE_DAYS while one of its transcripts changed
# inside that time (still in use, so the import is what broke, not the habit). The shown stall
# is its newest save's time, kept in a small file under .keepfold/ (vault.write_text); the line
# shows again only after the app saves again and then stalls again.
CAPTURE_FILE, CAPTURE_DAYS = ".keepfold/capture_notice.json", 3
CAPTURE_APPS = {
    "claude-code": "Claude Code",
    "codex": "Codex",
    "gemini-cli": "Gemini CLI",
    "copilot-cli": "Copilot CLI",
}
CAPTURE_HEAD = "Chat capture"


def _capture_files(src: str):
    """The transcript files of one stall-checked app, never the export or live folders."""
    from keepfold import chats

    if src == "claude-code":
        yield from chats.root().glob("*/*.jsonl")
        yield from chats.cowork_files()
    else:
        yield from {
            "codex": chats.codex_files,
            "gemini-cli": chats.gemini_files,
            "copilot-cli": chats.copilot_files,
        }[src]()


def _capture_live(src: str, since: float) -> bool:
    for p in _capture_files(src):
        try:
            if p.stat().st_mtime >= since:
                return True
        except OSError:
            continue
    return False


def capture_line(vault: Vault, events, now: datetime, room: int, mark: bool = True) -> str:
    """The prime's last block ("" when none), only when it fits in `room` chars; `mark` records
    that this stall was shown, or that an idle app was scanned today (a dry run passes False).
    The app's name and a date only. Off when automatic chat import is off. Cost: events, then
    only a stalled app not yet shown has its own files listed, at most once a local day unless
    it is live, and the walk ends at the first live file."""
    from keepfold import chat_import

    if not chat_import.enabled():
        return ""
    newest: dict[str, str] = {}
    # a View hands over only its chat_saved rows (indexed); a plain list is walked whole
    rows = events.of_kinds(("log:chat_saved",)) if isinstance(events, View) else events
    for e in rows:
        p = e.get("payload")
        if (
            e.get("kind") == "log"
            and isinstance(p, dict)
            and p.get("kind") == "chat_saved"
            and p.get("auto")
            and p.get("source") in CAPTURE_APPS
        ):
            newest[p["source"]] = max(newest.get(p["source"], ""), str(e.get("ts")))
    cut = now - timedelta(days=CAPTURE_DAYS)
    try:
        state = json.loads((vault.root / CAPTURE_FILE).read_text("utf-8"))
    except OSError, ValueError:
        state = {}
    state = state if isinstance(state, dict) else {}
    shown, checked = (
        d if isinstance(d := state.get(k), dict) else {} for k in ("shown", "checked")
    )
    due, today = [], local_day(now)
    for src, ts in sorted(newest.items(), key=lambda x: x[1]):
        try:
            if parse_ts(ts) < cut and shown.get(src) != ts:
                due.append((src, ts))
        except TypeError, ValueError:
            continue
    for src, ts in due:
        if checked.get(src) == f"{today}|{ts}":
            continue  # idle when last looked, today: not again before tomorrow
        if _capture_live(src, cut.timestamp()):
            block = (
                f"## {CAPTURE_HEAD}\nChats from {CAPTURE_APPS[src]} stopped saving on "
                f"{local_day(parse_ts(ts))}; run `keepfold doctor` to check."
            )
            if len(block) + 2 > room:
                return ""
            if mark:
                vault.write_text(
                    vault.root / CAPTURE_FILE,
                    json.dumps({"shown": {**shown, src: ts}, "checked": checked}),
                )
            return block
        if mark:
            checked[src] = f"{today}|{ts}"
            vault.write_text(
                vault.root / CAPTURE_FILE, json.dumps({"shown": shown, "checked": checked})
            )
    return ""
