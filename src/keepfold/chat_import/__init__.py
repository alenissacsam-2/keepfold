"""Automatic chat import (the app every EVERY_S, `keepfold import-chats --auto`): one chat page
per past conversation, written with no model.

Claude Code transcripts (chats.root(), the desktop app's Code tab included, and its Cowork
sessions: chats.cowork_files()), Codex, Gemini CLI and Copilot CLI sessions (chats.codex_files,
gemini_files, copilot_files; one reader each turns them into the same Chat), VS Code Copilot Chat
sessions (chats.vscode_files; chat_import.vscode) and Cursor's databases (chats.cursor_dbs; the
user's turns of each chat, chat_import.cursor), both only once the owner turned them on
(transcripts.OPT_IN), imported chat
exports (chats.export_root()) and the chats a Claude app logged live over MCP (chats.LIVE) not
saved yet, or changed since their page was written, become `resource` pages whose `Timeline:`
line names their `Source:` app (semantic.is_chat), new ones in the git-ignored archive/chats/
(keepfold.chat_archive). An ordinary chat keeps the user's own turns, redacted and capped
(chats.LINE_CHARS a turn, its last TAIL characters kept; chats.PART_CHARS a page, then only
the first-person sentences of later turns, up to LATE more), and, after a question the user
asked, at most PER_REPLY sentences of the assistant's reply that answer it (Chat.reply; at most
ANSWERS a page, under `### AI answers` as `**AI:**` lines); the rest of a reply is never copied,
and nothing of it reaches the //tag reader. A coding session (file edits or shell commands)
becomes a short summary: project, dates, the user's requests (first lines), their first-person
sentences ("In my words", `**Me:**` lines the safety net and the fact harvest read), files
touched (relative paths) and commit subjects, never code, diffs, tool output or file contents,
and no AI answer.

Each page written gets a `chat_saved` log event (payload `auto: true` and the body's `hash`);
a chat whose latest one was voided (`keepfold undo`) is never imported again.
A page is rewritten only while its body (less a `Topics:` line) is still what was written: an
owner's edit or deletion and a chat saved by hand are left alone. A chat in a category the
owner set to skip (browse privacy settings) is never written; a local-only one is written
private. Sidechains, transcripts with no user text, transcripts touched in the last
chats.LIVE_SECONDS and sessions run in an `exclude:` folder are skipped.

Transcripts are append-only, and some are tens of MB. STATE (SQLite under `.keepfold/`, a
git-ignored cache) keeps per transcript its (mtime, size), the byte offset read so far, a hash of
its first line and the bounded running summary (Chat): a pass with nothing new only lists and
stats files, a grown transcript is read from its offset only, and one that shrank or whose first
line changed is read again from the start. Newest transcripts go first; work runs in short
slices (SLICE_S) with a rest between them so the app stays responsive. Nothing here embeds:
pages are bounded and the index embeds them later.

A Chat-tab chat logged live and the same conversation in a claude.ai export are one chat
(Ctx.partner: the same first message, started within SAME_CHAT, and no other candidate either
way). They share one page and both ledger keys: the export's turns (complete; a model can forget
a chat_turn) plus the live turns after its last message (_merged), whichever came first.
"""

from __future__ import annotations

import logging
import time
from collections import Counter
from collections.abc import Callable
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from keepfold import chat_archive, chats, taint
from keepfold.browse import privacy

# the submodules too, so `chat_import.readers` and the others are reachable by name
from keepfold.chat_import import (
    context,
    cursor,
    landing,
    ledger,
    page,
    readers,
    summary,
    transcripts,
    vscode,
)
from keepfold.chat_import.context import (
    EXPORT,
    OPENING,
    SAME_CHAT,
    Ctx,
    _match,
    _merged,
    _opening,
    _said,
)
from keepfold.chat_import.landing import (
    Writer,
    _Edited,
    _land,
    _one,
    _rewrite,
    made_private,
    one,
    one_chat,
)
from keepfold.chat_import.ledger import (
    UNDONE,
    _event,
    _ledger,
    _pid,
)
from keepfold.chat_import.page import (
    _ABS,
    _DATE,
    _ESCAPE,
    _ME,
    _SOURCE,
    AGENTS,
    AI_LABEL,
    COMMITS,
    FILES,
    LABELS,
    MEMORY_TOOLS,
    MINE,
    REQUESTS,
    TITLE_CHARS,
    Page,
    _body,
    _core,
    _hash,
    _list,
    _n,
    _rel,
    build,
    page_id,
)
from keepfold.chat_import.readers import (
    _CODEX_CONTEXT,
    _COMMIT,
    _MSG,
    _PATCH_FILE,
    _READERS,
    CODING,
    HEAD,
    MAX_LINE,
    _add,
    _add_codex,
    _add_copilot,
    _edited,
    _gemini,
    _lines,
    _parts,
    _ran,
    _tool,
    commits,
    read,
)
from keepfold.chat_import.summary import (
    _BULLET,
    _GONE,
    _I,
    _INDENTED,
    _SENTENCE,
    _SPLIT,
    _SYMBOLS,
    _THINK,
    ANSWER_CHARS,
    ANSWERS,
    ASKED,
    ASKS,
    LATE,
    OWN,
    OWN_CHARS,
    PATHS,
    PER_REPLY,
    SUBJECTS,
    TAGS,
    TAIL,
    Chat,
    _asks,
    _first,
    _line,
    _own,
    _sentences,
    _when,
    strip_thinking,
)
from keepfold.chat_import.transcripts import (
    CAP_DAYS,
    EXPORTED,
    LOCK,
    OPT_IN,
    REST_S,
    SLICE_S,
    STATE,
    Pace,
    State,
    _key,
    _Stop,
    _transcripts,
    estimate,
    opted_in,
    pending,
    set_opt_in,
)
from keepfold.events import EventLog, local_day
from keepfold.vault import Vault, VaultError

__all__ = [
    "AGENTS",
    "AI_LABEL",
    "ANSWERS",
    "ANSWER_CHARS",
    "ASKED",
    "ASKS",
    "BUSY",
    "CODING",
    "COMMITS",
    "Chat",
    "Ctx",
    "EVERY_S",
    "EXPORT",
    "FEW",
    "FILES",
    "FIRST_S",
    "HEAD",
    "LABELS",
    "LATE",
    "LOCK",
    "MAX_LINE",
    "OPT_IN",
    "MEMORY_TOOLS",
    "MINE",
    "OPENING",
    "OWN",
    "OWN_CHARS",
    "PATHS",
    "PER_REPLY",
    "Pace",
    "Page",
    "REQUESTS",
    "REST_S",
    "SAME_CHAT",
    "SLICE_S",
    "STATE",
    "SUBJECTS",
    "State",
    "TAGS",
    "TAIL",
    "TITLE_CHARS",
    "TRANSIENT",
    "UNDONE",
    "Writer",
    "_ABS",
    "_BULLET",
    "_CODEX_CONTEXT",
    "_COMMIT",
    "_DATE",
    "_ESCAPE",
    "_Edited",
    "_GONE",
    "_I",
    "_INDENTED",
    "_ME",
    "_MSG",
    "_PATCH_FILE",
    "_READERS",
    "_SENTENCE",
    "_SOURCE",
    "_SPLIT",
    "_SYMBOLS",
    "_Stop",
    "_THINK",
    "_add",
    "_add_codex",
    "_add_copilot",
    "_asks",
    "_body",
    "_core",
    "_edited",
    "_event",
    "_first",
    "_gemini",
    "_hash",
    "_key",
    "_land",
    "_ledger",
    "_line",
    "_lines",
    "_list",
    "_match",
    "_merged",
    "_n",
    "_one",
    "_opening",
    "_own",
    "_parts",
    "_pid",
    "_ran",
    "_rel",
    "_rewrite",
    "_said",
    "_sentences",
    "_tool",
    "_transcripts",
    "_when",
    "build",
    "commits",
    "enabled",
    "eta",
    "log",
    "made_private",
    "one",
    "one_chat",
    "page_id",
    "pending",
    "opted_in",
    "set_opt_in",
    "estimate",
    "CAP_DAYS",
    "EXPORTED",
    "read",
    "run",
    "strip_thinking",
    "context",
    "cursor",
    "vscode",
    "landing",
    "ledger",
    "page",
    "readers",
    "summary",
    "transcripts",
]

log = logging.getLogger(__name__)

FIRST_S, EVERY_S = 60, 300  # the app's first pass a minute after start, then every 5 minutes
BUSY = "A chat import is already running."
FEW = 5  # more chats than this: the progress line shows a percent and the time left
TRANSIENT = ("vault_locked", "busy")  # retried next pass; other failures wait for a change


def enabled() -> bool:
    """`app.chat_import` in ~/.keepfold/config.yaml: on unless set to false, or off while the
    file cannot be read (`taint.config_error`)."""
    cfg, err = taint._read()
    a = cfg.get("app")
    return not err and not (isinstance(a, dict) and a.get("chat_import") is False)


def _import_one(
    writer: Writer,
    state: State,
    source: str,
    path: Path,
    pace: Pace,
) -> tuple[Counter, dict, bool]:
    """One transcript (or Cursor database) of a pass: (what happened as counts by name, its new
    STATE record, whether to look at it again next pass). A failure is logged and counted, never
    raised; _Stop is."""
    try:
        if pace.cancelled is not None and pace.cancelled():
            raise _Stop
        pace()
        if source == "cursor":  # many chats to a file, no byte offset to resume from
            return cursor.import_db(writer, path, pace), {}, False
        what, rec = one(writer, source, path, state.get(_key(source, path)), pace)
    except vscode.Unrecognised:  # a file of a shape this Keepfold does not know: skipped, counted
        return Counter(unrecognised=1), {}, False
    except (OSError, ValueError, VaultError) as e:
        log.warning(
            "chat import: %s not imported (%s)",
            chats._cid(path),
            getattr(e, "code", type(e).__name__),
        )
        # read from the start once it changes; a transient failure is tried again next pass
        failed = isinstance(e, OSError) or getattr(e, "code", None) in TRANSIENT
        return Counter(failed=1), {}, failed
    return Counter({what: 1}), rec, False


def run(
    vault: Vault,
    *,
    progress: Callable | None = None,
    cancelled: Callable[[], bool] | None = None,
    settings: privacy.Settings | None = None,
    now: float | None = None,
    everything: bool = True,
    dry_run: bool = False,
) -> dict:
    """One pass over pending() under LOCK (VaultError("busy") while another runs), newest
    first, STATE saved after each transcript. Returns counts: saved, updated, unchanged, failed
    and each kind of skip (`one_turn`: an exported chat with one question); `stopped` when
    cancelled. `progress(done, total, seconds)` follows each chat. Exported chats older than
    CAP_DAYS and one-turn ones are left out when not `everything` (the CLI passes that).
    `dry_run` reads everything and writes no page, event, log line or STATE record: the counts
    are what a real pass would do (the cache file itself is still opened)."""
    taint.check_config("the chat import")
    with vault.job_lock(LOCK, 0, BUSY), closing(State(vault)) as state:
        todo = pending(vault, now, state.sigs(), everything)
        if not todo:
            return {}
        counts: Counter = Counter()
        evlog = EventLog(vault)
        writer = Writer(
            vault,
            evlog,
            Ctx(vault, settings),
            _ledger(evlog.iter_events()),
            dry_run=dry_run,
            everything=everything,
        )
        started, pace = time.monotonic(), Pace(cancelled)
        if writer.ctx.folder and not dry_run:
            chat_archive.ensure_ignored(vault)  # an older vault: before a page lands there
        for k, (source, path, sig) in enumerate(todo, 1):
            try:
                got, rec, retry = _import_one(writer, state, source, path, pace)
            except _Stop:
                counts["stopped"] = 1
                break
            counts.update(got)
            if not retry and not dry_run:
                state.put(_key(source, path), sig, rec)
            if progress is not None:
                progress(k, len(todo), time.monotonic() - started)
        if (n := counts["saved"] + counts["updated"]) and not dry_run:
            vault.append_log(
                local_day(datetime.now(UTC)),
                "chat",
                f"{n} chat{'s' * (n != 1)} saved automatically",
            )
        return dict(counts)


def eta(done: int, total: int, seconds: float) -> str:
    """The progress line: "12 of 300 chats", plus a percent and the time left past FEW."""
    line = f"{done} of {total} chats"
    if total <= FEW:
        return line
    left = seconds / max(done, 1) * (total - done)
    when = f"{round(left)} s" if left < 90 else f"{round(left / 60)} min"
    return f"{line} ({done * 100 // total}%), about {when} left"
