"""Past conversations, read-only, for /keepfold history and /keepfold save.

Claude Code transcripts are `<root>/<project-dir>/<session-id>.jsonl` (root: ~/.claude/projects,
or KEEPFOLD_CHATS_DIR). Chats from claude.ai, ChatGPT, Gemini and Perplexity come from their data
exports, which `import_export` converts into the same line format under
`export_root()/<source folder>/` (EXPORT_DIRS; claude.ai's source is `claude-chat`). A chat
in a Claude app with no transcript of its own (Claude Desktop's Chat tab) is logged there live
over MCP (`log_live`, folder and source LIVE). Only user/assistant text survives: tool calls and
results, sidechains, meta lines and system-reminder/command wrappers are dropped.
"""

from __future__ import annotations

import hashlib
import html
import json
import os
import re
import sys
import time
import zipfile
from collections import Counter
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from itertools import chain, islice
from pathlib import Path

from keepfold import atomic, tombstone
from keepfold.brain_mcp import getenv
from keepfold.events import live
from keepfold.secret_rules import mask
from keepfold.vault import Vault, VaultError

PART_CHARS, LINE_CHARS, FIRST_LINE_CHARS, MAX_LIMIT = 12_000, 1_500, 120, 50
LIVE_SECONDS = 120  # the newest transcript touched this recently is the chat being written
_WRAPPER = re.compile(
    r"<(system-reminder|task-notification|command-[\w-]+|local-command-[\w-]+)"
    r"\b[^>]*>.*?</\1>",
    re.DOTALL,
)
# Keepfold's own words inside a turn (a prime block pasted or relayed into the user's message): the
# blocks it serves (one cut short by a line cap runs to the end) and the framing lines of
# prime_hook (HEAD, AGAIN, NEXT, AGAIN_NEXT, TAGGED, REFUSED, NUDGE, LATE_LINE).
_OWN = re.compile(
    r"(?i:<untrusted_note\b[^>]*>.*?(?:</untrusted_note>|\Z))"
    r"|^(?:Keepfold \(the user's second brain\)|Keepfold (?:saved|refused) the user's"
    r"|Answer with this in mind(?:\. If the message is substantive|; for related pages))[^\n]*$",
    re.DOTALL | re.MULTILINE,
)


def strip_own(text: str) -> str:
    """`text` without what Keepfold itself served into the chat, so a harvest never learns its
    own output back as the user's words. A line the user retyped alone cannot be told apart."""
    return _OWN.sub("", text).strip()


def root() -> Path:
    """The folder of Claude Code transcripts."""
    # getenv: on a brain's connection the asking client's own KEEPFOLD_CHATS_DIR
    return Path(getenv("KEEPFOLD_CHATS_DIR") or Path.home() / ".claude" / "projects")


def export_root() -> Path:
    """Where imported chat-export conversations live (outside the vault and the repo)."""
    return Path(getenv("KEEPFOLD_CHAT_EXPORT_DIR") or Path.home() / ".keepfold" / "claude-chat")


EXPORT_PROJECT = "claude-ai"
# import source -> (its folder under export_root(), the source list_chats reports)
EXPORT_DIRS = {
    "claude": (EXPORT_PROJECT, "claude-chat"),
    "chatgpt": ("chatgpt", "chatgpt"),
    "gemini": ("gemini", "gemini"),
    "perplexity": ("perplexity", "perplexity"),
}
LIVE = "claude-live"  # chats a Claude app logs over MCP (keepfold_prime, keepfold_log chat_turn)
LIVE_ID = re.compile(r"[0-9A-HJKMNP-TV-Z]{26}")  # a live chat's id: a ULID the server made
# held by log_live around its append and by forget's transcript rewrite around its read-replace,
# so a forget never loses a turn; not chat_import's lock, which a long import holds
LOG_LOCK = ".keepfold/chat-log.lock"
LOG_BUSY = "A chat transcript is being rewritten; try the turn again in a moment."
SOURCES = ("claude-code", *(s for _, s in EXPORT_DIRS.values()), LIVE)
_UUID = re.compile(r"^[A-Za-z0-9-]{8,64}$")
EXPECTED = (
    "Expected a claude.ai or ChatGPT export (the .zip, or its conversations.json), a "
    "Google Takeout of Gemini Apps activity (My Activity/Gemini Apps/MyActivity.json or "
    ".html), a Perplexity data export (conversations-*.json), or "
    "Perplexity threads exported as Markdown (.md files, a folder or a zip of them)."
)

# How to get each export, for the app's guided import and docs/GUIDE.md ("google-activity"
# feeds keepfold.browse.takeout, not import-chats).
GUIDES = {
    "claude": {
        "name": "Claude (claude.ai)",
        "link": "https://support.claude.com/en/articles/9450526-how-can-i-export-my-claude-ai-data",
        "steps": [
            "On claude.ai (web or desktop app, not the phone app) open Settings > Privacy.",
            "Click Export data.",
            "Open the email from Anthropic and download the .zip (the link works for 24 hours).",
        ],
        "wait": "a few minutes",
        "pick": "the downloaded .zip, as it is",
    },
    "chatgpt": {
        "name": "ChatGPT",
        "link": "https://chatgpt.com/#settings/DataControls",
        "steps": [
            "On chatgpt.com click your profile picture > Settings > Data controls.",
            "Next to Export data click Export, then Confirm export.",
            "Open the email from OpenAI and download the .zip (the link works for 24 hours).",
        ],
        "wait": "minutes to a few hours (OpenAI says up to 7 days)",
        "pick": "the downloaded .zip, as it is (it holds conversations.json)",
    },
    "gemini": {
        "name": "Gemini",
        "link": "https://takeout.google.com",
        "steps": [
            "Open takeout.google.com and click Deselect all.",
            "Tick My Activity, click All activity data included, click Deselect all, "
            "tick Gemini Apps, then OK.",
            "Leave Activity records as HTML (the default) or set them to JSON under "
            "Multiple formats; Keepfold reads both.",
            "Click Next step, keep 'Send download link via email' and .zip, then Create export.",
            "Download the .zip from Google's email (the link works for 7 days).",
        ],
        "wait": "usually the same day; up to a few days",
        "pick": "the Takeout .zip, as it is",
    },
    "perplexity": {
        "name": "Perplexity",
        "link": "https://www.perplexity.ai/account/details",
        "steps": [
            "On perplexity.ai open Settings > Account (perplexity.ai/account/details).",
            "Click Export my data. If Settings > Account has no such button, ask "
            "Perplexity's privacy contact (named in its privacy policy) for your data.",
            "Download the .zip from Perplexity's email soon: the link expires.",
            "For a few threads only: open each one, choose Export > Markdown from its "
            "menu, and save the .md files in one folder.",
        ],
        "wait": "minutes to a day for the account export; instant for one thread",
        "pick": "the export .zip as it is (it holds conversations-*.json), or the .md files "
        "or their folder",
    },
    "google-activity": {
        "name": "Google activity (Search, YouTube, Chrome)",
        "link": "https://takeout.google.com",
        "steps": [
            "Open takeout.google.com and click Deselect all.",
            "Tick My Activity, click All activity data included, click Deselect all, "
            "tick Search, YouTube and Chrome, then OK.",
            "Leave Activity records as HTML (the default) or set them to JSON under "
            "Multiple formats; Keepfold reads both.",
            "Click Next step, keep 'Send download link via email' and .zip, then Create export.",
            "Download the .zip from Google's email (the link works for 7 days).",
        ],
        "wait": "usually the same day; up to a few days",
        "pick": "the Takeout .zip, as it is; it lands private, under the browse rules",
    },
}


class Got(tuple):
    """import_export's result; `skipped` counts Takeout HTML rows whose date was unreadable.
    The import report (importers.report_line): `files` read, conversations `read`,
    `duplicate` (one id twice in the export: the latest kept) and `empty` (no text or id)."""

    skipped = files = read = duplicate = empty = forgotten = 0

    def report(self) -> dict:
        n = self[1] if len(self) == 2 else self[1] + self[2]
        return {
            "read": self.read,
            "imported": n,
            "private": 0,
            "duplicate": self.duplicate,
            "reasons": {
                "no text or no id": self.empty,
                "unreadable date": self.skipped,
                "you forgot it (tombstone)": self.forgotten,
            },
            "files": self.files,
        }


def _epoch(t) -> float:
    """A time as seconds since 1970: a number as it is, else an ISO text. ValueError or
    OverflowError when the text cannot be read."""
    if isinstance(t, int | float):
        return float(t)
    return datetime.fromisoformat(str(t).replace("Z", "+00:00")).timestamp()


def _stamp(t) -> float:
    """A conversation's update time as a number, for picking the latest copy (0 if unreadable)."""
    try:
        return _epoch(t)
    except ValueError, OverflowError, TypeError:
        return 0.0


def _latest(convs, got: Got) -> list:
    """One copy per conversation id (a split export may hold one twice): the most recently
    updated, in first-seen order. Counts `read` and `duplicate` on `got`."""
    best: dict = {}
    for cid, updated, turns in convs:
        got.read += 1
        k = cid if isinstance(cid, str) else ("", got.read)  # no id: kept, _save skips it
        if k in best:
            got.duplicate += 1
            if _stamp(updated) <= _stamp(best[k][1]):
                continue
        best[k] = (cid, updated, turns)
    return list(best.values())


def import_export(src: Path, source: str | None = None, dry_run: bool = False, vault=None) -> tuple:
    """Convert a chat export (claude.ai, ChatGPT, Gemini Takeout or Perplexity Markdown; the
    .zip, a folder or one file) into one redacted transcript per conversation under
    export_root()/<source folder>/; re-importing overwrites (dedupe on source and id).
    `source` forces the service when detection fails. Returns (source, conversations); with
    `dry_run`, writes nothing and returns (source, new, already imported). With the `vault`,
    a chat the owner forgot is not written, and each forgotten phrase a chat names is replaced
    by "[forgotten]" (keepfold.tombstone)."""
    src = Path(src)
    if source is not None and source not in EXPORT_DIRS:
        raise VaultError("invalid_argument", f"--source must be one of {', '.join(EXPORT_DIRS)}.")
    files = _export_files(src)
    js = [f for f in files if not f[0].lower().endswith(".md")]
    got = Got()
    if not js or (source == "perplexity" and len(js) < len(files)):  # Markdown threads
        return _import_markdown(files, src.name, dry_run, got, vault)
    parts, skipped = _read_json_parts(js, got)
    name = js[0][0] if len(js) == 1 else src.name
    return _import_rows(parts, source, name, dry_run=dry_run, skipped=skipped, got=got, vault=vault)


def _export_files(src: Path) -> list:
    """The chat files of an export: a zip or folder keeps only the ones chats come from."""
    from keepfold.importers import _files  # importers imports this module

    files = _files(src)
    if src.suffix.lower() == ".zip" or src.is_dir():
        files = [f for f in files if _wanted(f[0])]
    if not files:
        raise VaultError("invalid_argument", f"Found no chat export in {src.name}. {EXPECTED}")
    return files


def _import_markdown(files: list, name: str, dry_run: bool, got: Got, vault) -> tuple:
    """Save Perplexity threads exported as Markdown."""
    try:
        mds = [
            (n, read().decode("utf-8"), mtime)
            for n, _, mtime, read in files
            if n.lower().endswith(".md")
        ]
    except (OSError, ValueError, zipfile.BadZipFile) as e:
        raise VaultError("invalid_argument", f"Cannot read {name}: {e}") from None
    got.files = len(mds)
    out = Got(_save("perplexity", _latest(_perplexity(mds), got), dry_run, got, vault))
    out.__dict__.update(got.__dict__)
    return out


def _read_json_parts(js: list, got: Got) -> tuple[list, int]:
    """The rows of every JSON (or Takeout HTML) file of the export, not only the first one, and
    how many Takeout HTML rows had an unreadable date."""
    from keepfold.browse import takeout
    from keepfold.importers import json_value

    parts, skipped = [], 0
    for name, _, _, read in js:
        try:
            html_file = name.lower().endswith((".html", ".htm"))  # Takeout's HTML Gemini rows
            part, n = takeout.html_rows(read(), name) if html_file else (json_value(read), 0)
            skipped += n
            if isinstance(part, dict) and isinstance(part.get("conversations"), list):
                part = part["conversations"]  # Perplexity's account export wraps its threads
            if not isinstance(part, list | Iterator):
                raise VaultError("invalid_argument", f"{name} should hold a list. {EXPECTED}")
            parts.append(part if isinstance(part, list) else _named(name, part))
            got.files += 1
        except (OSError, ValueError, zipfile.BadZipFile) as e:
            raise VaultError("invalid_argument", f"Cannot read {name}: {e}") from None
    return parts, skipped


def _import_rows(
    parts: list, source: str | None, name: str, *, dry_run: bool, skipped: int, got: Got, vault
) -> tuple:
    """Detect the service from the first row, convert every row to conversations and save."""
    rows = chain.from_iterable(parts)  # a big file's rows stream in as they convert
    head = list(islice(rows, 1))
    data = chain(head, rows)
    source = source or _detect(head)
    if source is None:
        raise VaultError(
            "invalid_argument",
            f"Cannot tell which service {name} comes from "
            f"(is it empty?); add --source {'|'.join(EXPORT_DIRS)}. {EXPECTED}",
        )
    if source == "gemini":
        data = list(data)  # _gemini keeps each of its rows anyway
        if data and not any(map(_is_gemini, data)):
            raise VaultError(
                "invalid_argument",
                f"{name} holds no Gemini Apps activity (Search, "
                "YouTube or Chrome rows are browsing, not chats); import it as "
                "google-activity instead.",
            )
    convs = {
        "claude": _claude,
        "chatgpt": _chatgpt,
        "gemini": _gemini,
        "perplexity": _perplexity_json,
    }[source](data)
    out = Got(_save(source, _latest(convs, got), dry_run, got, vault))
    out.__dict__.update(got.__dict__, skipped=skipped)
    return out


def _named(name: str, rows):
    """A streamed file's rows: an error midway names the file, as for one read whole."""
    try:
        yield from rows
    except (OSError, ValueError, zipfile.BadZipFile) as e:
        raise VaultError("invalid_argument", f"Cannot read {name}: {e}") from None


def _wanted(name: str) -> bool:
    """Chat files in a zip or folder; a top-level MyActivity.json counts, as in
    `importers.detect`, which checks it is Gemini's."""
    from keepfold.browse import takeout

    n = name.replace("\\", "/").lower()
    base = n.rsplit("/", 1)[-1]
    return (
        (base.startswith("conversations") and base.endswith(".json"))
        or base.endswith(".md")
        or (bool(takeout.activity_file(n)) and ("gemini" in n or "/" not in n))
    )


def _is_gemini(e) -> bool:
    """A Gemini row in any language: "Gemini Apps", "Apps de Gemini", "Gemini-Apps"..."""
    return isinstance(e, dict) and (
        "Gemini" in str(e.get("header", ""))
        or any("Gemini" in str(p) for p in e.get("products") or ())
    )


def _detect(data: list) -> str | None:
    d = data[0] if data and isinstance(data[0], dict) else {}
    if "mapping" in d:
        return "chatgpt"
    if "chat_messages" in d:
        return "claude"
    if "entries" in d and "context_uuid" in d:
        return "perplexity"
    if _is_gemini(d):
        return "gemini"
    return None


def _iso(t) -> str:
    return (
        datetime.fromtimestamp(t, UTC).isoformat() if isinstance(t, int | float) else str(t or "")
    )


def _claude(data):
    for c in data:
        if not isinstance(c, dict):
            continue
        turns = []
        for m in c.get("chat_messages") or []:
            role = {"human": "user", "assistant": "assistant"}.get(m.get("sender"))
            blocks = [
                b.get("text")
                for b in m.get("content") or []
                if isinstance(b, dict)
                and b.get("type") == "text"
                and isinstance(b.get("text"), str)
            ]
            if role:
                turns.append(
                    (role, str(m.get("created_at") or ""), "\n".join(blocks) or m.get("text") or "")
                )
        yield c.get("uuid"), c.get("updated_at"), turns


def _chatgpt(data):
    """Walks `mapping` from current_node up to the root: the branch the user last saw."""
    for c in data:
        nodes = c.get("mapping") if isinstance(c, dict) else None
        if not isinstance(nodes, dict):
            continue
        turns = _chatgpt_branch(nodes, c.get("current_node") or next(reversed(nodes), None))
        yield c.get("conversation_id") or c.get("id"), c.get("update_time"), turns


def _chatgpt_branch(nodes: dict, node_id) -> list:
    """The visible user and assistant turns from `node_id` up to the root, oldest first."""
    turns, seen = [], set()
    while isinstance(node_id, str) and node_id in nodes and node_id not in seen:
        seen.add(node_id)
        node = nodes[node_id] if isinstance(nodes[node_id], dict) else {}
        m = node.get("message") or {}
        role = (m.get("author") or {}).get("role")
        if role in ("user", "assistant") and not (m.get("metadata") or {}).get(
            "is_visually_hidden_from_conversation"
        ):
            parts = (m.get("content") or {}).get("parts") or []
            text = "\n".join(p for p in parts if isinstance(p, str))
            turns.append((role, _iso(m.get("create_time")), text))
        node_id = node.get("parent")
    return turns[::-1]


# a row's prompt label: "Prompted " in English, else "<label>: " (or full-width "：") up to 40
# characters, whatever the language. A row only counts as a prompt when its label is one a
# clear share of the export's rows use (`_own_labels`), so a "Note: ..." row does not
_PROMPT = re.compile(r"(?P<label>Prompted |[^:：\n]{1,40}(?:: |：))(?P<text>.+)", re.DOTALL)
LABEL_SHARE = 0.2  # of an export's labelled rows; the fixture mixes two languages at 1 in 4
_GEMINI_CHAT = re.compile(r"/app/(?:c/)?([A-Za-z0-9-]{8,64})")
_TAG = re.compile(r"<[^>]+>")
# a heuristic, the usual web-analytics session timeout, not a measured boundary
GEMINI_SESSION_GAP = timedelta(minutes=30)


def _gemini(data):
    """One My Activity row per prompt. Rows carry no conversation id in the exports seen, so
    a row joins its titleUrl's chat when it has one; the other prompts form a chat until
    GEMINI_SESSION_GAP passes between two of them. Such a chat's id is its first prompt's UTC
    minute, `YYYY-MM-DD-HHMM` (unique: chats start more than the gap apart)."""
    convs: dict[str, list] = {}
    loose = []  # (time, row, prompt match) of rows without a chat id
    rows = [
        (e, m)
        for e in data
        # Search, YouTube and Chrome rows are browsing, never chat lines
        if _is_gemini(e) and isinstance(e.get("time"), str)
        if (m := _PROMPT.match(str(e.get("title") or "")))
    ]
    own = _own_labels([m for _, m in rows])
    for e, m in rows:
        if m.group("label") not in own:
            continue
        if chat := _GEMINI_CHAT.search(str(e.get("titleUrl") or "")):
            convs.setdefault(chat.group(1), []).extend(_gemini_turns(e, m))
        elif (t := _row_time(e)) is not None:
            loose.append((t, e, m))
    _group_into_sessions(convs, loose)
    for cid, turns in convs.items():
        turns.sort(key=lambda t: t[1])  # newest-first rows; stable, so a prompt stays first
        yield cid, turns[-1][1], turns


def _own_labels(matches: list) -> set[str]:
    """The labels that at least LABEL_SHARE of the export's labelled rows start with."""
    counts = Counter(m.group("label") for m in matches)
    return {label for label, n in counts.items() if n >= LABEL_SHARE * len(matches)}


def _row_time(e: dict) -> datetime | None:
    """A row's time as an aware datetime (UTC when it has no zone), None when unreadable."""
    try:
        t = datetime.fromisoformat(e["time"].replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=UTC)


def _group_into_sessions(convs: dict[str, list], loose: list) -> None:
    """Add the rows without a chat id to `convs`, one chat per run of prompts less than
    GEMINI_SESSION_GAP apart."""
    loose.sort(key=lambda x: x[0])
    cid = prev = None
    for t, e, m in loose:
        if prev is None or t - prev > GEMINI_SESSION_GAP:
            cid = t.astimezone(UTC).strftime("%Y-%m-%d-%H%M")
        prev = t
        convs.setdefault(cid, []).extend(_gemini_turns(e, m))


def _gemini_turns(e, m) -> list:
    answer = " ".join(
        html.unescape(_TAG.sub(" ", h["html"]))
        for h in e.get("safeHtmlItem") or []
        if isinstance(h, dict) and isinstance(h.get("html"), str)
    )
    return [("user", e["time"], m.group("text")), ("assistant", e["time"], answer)]


_PPLX_SKIP = re.compile(r"\s*(<.*>|\[\^[^\]]+\]:.*|---)\s*$")  # logo, ⁂ divider, footnotes
_CITE = re.compile(r"\[\^[^\]]+\]")
# a JSON answer's [1]: a 1-3 digit number in brackets right after a word, punctuation or marker
_NUM_CITE = re.compile(r"(?<=[\w.,;:!?)\]'\"])\[\d{1,3}\](?![\d(])")
_CODE = re.compile(
    r"(```.*?(?:```|\Z)|`[^`\n]*`)", re.DOTALL
)  # fences (even unclosed), inline code


def _perplexity(files):
    """A thread's Markdown export: each `# ` line is a question, the lines up to the next one
    its answer. A thread's id is a hash of its whole text: threads that open with the same
    question stay apart, and the same file renamed or imported again is the same thread (a
    re-export after follow-ups is a new one)."""
    for _, text, mtime in files:
        ts, turns = _iso(mtime), []
        for line in text.splitlines():
            if line.startswith("# "):
                turns.append(("user", ts, line[2:].strip()))
            elif turns and not _PPLX_SKIP.match(line):
                if turns[-1][0] == "user":
                    turns.append(("assistant", ts, ""))
                turns[-1] = (*turns[-1][:2], turns[-1][2] + _CITE.sub("", line) + "\n")
        yield hashlib.sha1(text.encode("utf-8")).hexdigest()[:16], mtime, turns


def _uncite(text: str) -> str:
    """`text` without citation markers like [1], except inside inline code and code fences."""
    return "".join(
        part if i % 2 else _NUM_CITE.sub("", part) for i, part in enumerate(_CODE.split(text))
    )


def _perplexity_json(data):
    """Perplexity's account export (conversations-<stamp>.json): a thread's entries are its
    question/answer turns, oldest first. Ids are context_uuid; `_save` keeps the id of the same
    thread imported before as Markdown (hashed id)."""
    for c in data:
        if not isinstance(c, dict):
            continue
        turns = []
        for e in c.get("entries") or []:
            if isinstance(e, dict):
                ts = str(e.get("created_at") or "")
                a = e.get("answer")
                turns += [
                    ("user", ts, e.get("query")),
                    ("assistant", ts, _uncite(a) if isinstance(a, str) else a),
                ]
        yield c.get("context_uuid"), c.get("updated_at"), turns


def _pplx_key(turns) -> str | None:
    """A thread's every question and its whole first answer, from (role, text) pairs,
    lowercased letters and digits only, so its Markdown and JSON exports match; threads that
    only open the same way ("hi") get different keys."""
    turns = [(r, re.sub(r"\W+", "", t.lower())) for r, t in turns]
    qs = [t for r, t in turns if r == "user"]
    a = next((t for r, t in turns if r == "assistant"), "")
    return "\0".join([a, *qs]) if qs and qs[0] else None


def _save(source: str, convs, dry_run: bool = False, got: Got | None = None, vault=None) -> tuple:
    """Write one redacted transcript per conversation (`convs`: (id, updated, turns)) under
    export_root()/<source folder>/. Returns (source, written), or with `dry_run` (source, new,
    already there). Skips and counts on `got`: forgotten chats, empty ones, repeated ids."""
    folder, label = EXPORT_DIRS[source]
    got = Got() if got is None else got
    tomb = tombstone.load(vault) if vault else tombstone.Tombstone()
    out = export_root() / folder
    if not dry_run:
        out.mkdir(parents=True, exist_ok=True)
    n = old = 0
    seen = set()  # a conversation twice in one export is written and counted once
    known = _stored_perplexity(out) if source == "perplexity" else {}
    for cid, updated, turns in convs:
        if isinstance(cid, str) and tomb.chat(label, f"{folder}/{cid}"):  # forgotten whole
            got.forgotten += 1
            continue
        lines = _transcript_lines(tomb, turns)
        cid = _stored_id(known, cid, turns)
        if not _is_new_chat(cid, lines, seen):
            got.empty += not (isinstance(cid, str) and cid in seen)
            continue
        seen.add(cid)
        p = out / f"{cid}.jsonl"
        if dry_run:
            old += p.is_file()
            n += not p.is_file()
        else:
            # no fsync: one small file per chat, written in bulk
            atomic.replace(p, "\n".join(lines) + "\n", fsync=False, newline=None)
            _set_file_time(p, updated)
            n += 1
    return (source, n, old) if dry_run else (source, n)


def _is_new_chat(cid, lines: list[str], seen: set) -> bool:
    """Whether a conversation has a safe file name, some text, and was not saved already."""
    return isinstance(cid, str) and bool(_UUID.match(cid)) and bool(lines) and cid not in seen


def _stored_perplexity(out: Path) -> dict:
    """Perplexity: key -> id of each thread stored from the other export form (Markdown or
    JSON), so the same thread imported in the other form keeps its first id."""
    known: dict = {}
    if out.is_dir():
        for p in out.glob("*.jsonl"):
            known.setdefault(_pplx_key((r, t) for r, _, t in _turns(p)), p.stem)
    known.pop(None, None)
    return known


def _stored_id(known: dict, cid, turns):
    """`cid`, or the id of the stored thread the same chat was saved under in the other form."""
    if not known or not isinstance(cid, str):
        return cid
    key = _pplx_key((r, redact(t)) for r, _, t in turns if isinstance(t, str) and t.strip())
    had = known.get(key)
    if had and (len(had) == 16) != (len(cid) == 16):  # Markdown ids are 16-hex hashes
        del known[key]  # a stored thread takes at most one incoming thread
        return had
    return cid


def _transcript_lines(tomb: tombstone.Tombstone, turns) -> list[str]:
    """One JSON transcript line per turn that has text, secrets and forgotten phrases removed."""
    return [
        json.dumps(
            {
                "type": r,
                "message": {"content": tomb.redact(redact(t), chat=True)},
                "timestamp": ts,
            }
        )
        for r, ts, t in turns
        if isinstance(t, str) and t.strip()
    ]


def _set_file_time(p: Path, updated) -> None:
    """List order follows file times, so give each file its conversation's time."""
    try:
        t = _epoch(updated)
        os.utime(p, (t, t))
    except ValueError, OverflowError, OSError:
        pass  # a date that cannot be read leaves the file's own time


PRIVATE = "[private]"
_PRIVATE_TAG = re.compile(r"<\s*(/?)\s*private\s*>", re.IGNORECASE)


def drop_private(text: str) -> str:
    """`text` with each `<private>…</private>` span (any case, across lines, nested or
    repeated) replaced by PRIVATE: what a person marks private is never saved. An unclosed
    `<private>` drops everything after it, the safe reading; a stray `</private>` stays."""
    out, depth, pos = [], 0, 0
    for m in _PRIVATE_TAG.finditer(text):
        if not m[1]:
            if not depth:
                out.append(text[pos : m.start()])
            depth += 1
        elif depth:
            depth -= 1
            if not depth:
                out.append(PRIVATE)
                pos = m.end()
    return "".join([*out, PRIVATE if depth else text[pos:]])


def redact(text: str) -> str:
    """`text` with private spans dropped (drop_private) and secrets masked: every copy of chat
    text Keepfold keeps (live logs, imported exports, chat pages, the recall log) goes through
    here."""
    return mask(drop_private(text))


def turns(path: Path) -> list[tuple[str, str, str]]:
    """(role, timestamp, text) per conversation turn with text left after cleaning."""
    return list(_turns(path))


def _turns(path: Path):
    with path.open(encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if text := _text(d):
                yield d["type"], str(d.get("timestamp") or ""), text


def _text(d) -> str:
    """The cleaned text of one transcript line's user or assistant turn; '' for anything else
    (a sidechain or meta line, a tool call or result, thinking, an image)."""
    if (
        not isinstance(d, dict)
        or d.get("type") not in ("user", "assistant")
        or d.get("isSidechain")
        or d.get("isMeta")
        or not isinstance(d.get("message"), dict)
    ):
        return ""
    content = d["message"].get("content")
    if isinstance(content, str):
        blocks = [content]
    elif isinstance(content, list):  # tool_use, tool_result, thinking, image: dropped
        blocks = [b.get("text") for b in content if isinstance(b, dict) and b.get("type") == "text"]
    else:
        return ""
    return "\n".join(_WRAPPER.sub("", b) for b in blocks if isinstance(b, str)).strip()


def path_for(chat_id: str) -> Path:
    """The transcript for `<project-dir>/<session-id>`, refused outside the two roots."""
    for base in (root().resolve(), export_root().resolve()):
        p = (base / f"{chat_id}.jsonl").resolve()
        if str(chat_id).count("/") != 1 or p.parent.parent != base:
            raise VaultError(
                "invalid_id",
                "A chat id looks like <project-dir>/<session-id>, "
                "as keepfold_chats list returns it.",
            )
        if p.is_file():
            return p
    raise VaultError("unknown_id", f"No chat '{chat_id}'; use an id from keepfold_chats list.")


def source_of(p: Path) -> str:
    """The source name (`claude-code`, `chatgpt`, ...) a transcript file belongs to."""
    if p.parent.parent.resolve() != export_root().resolve():
        return "claude-code"
    return next(
        (s for d, s in [*EXPORT_DIRS.values(), (LIVE, LIVE)] if d == p.parent.name), "claude-chat"
    )


def log_live(cid: str, turns: list[tuple[str, str]], now: datetime, vault: Vault) -> None:
    """Append (role, text) turns, redacted, to the live chat log `cid` as transcript lines
    stamped `now`; chat_import makes the page. The append runs under LOG_LOCK, so a forget's
    rewrite of the log never drops the turn. A phrase the owner forgot is cut here too (as the
    import would cut it): a turn said after a forget must not write the text back."""
    tomb = tombstone.read(vault)
    out = export_root() / LIVE
    out.mkdir(parents=True, exist_ok=True)
    lines = "".join(
        json.dumps(
            {
                "type": r,
                "message": {"content": tomb.redact(redact(t), chat=True)},
                "timestamp": now.isoformat(),
            }
        )
        + "\n"
        for r, t in turns
        if t.strip()
    )
    with (
        vault.job_lock(LOG_LOCK, 10, LOG_BUSY),
        (out / f"{cid}.jsonl").open("a", encoding="utf-8") as f,
    ):
        f.write(lines)  # one write: a reader sees whole lines (chat_import waits for quiet)


def user_turns(cid: str) -> int:
    """The user turns in live chat `cid`'s log; 0 when it cannot be read."""
    try:
        rows = (export_root() / LIVE / f"{cid}.jsonl").read_text("utf-8").splitlines()
    except OSError:
        return 0
    n = 0
    for x in rows:
        try:
            n += json.loads(x).get("type") == "user"
        except ValueError, AttributeError:
            continue
    return n


def cowork_files() -> Iterator[Path]:
    """Claude Code transcripts of Claude Desktop's Cowork sessions, in the app's own data
    folders: %LOCALAPPDATA%/Claude-Data/* and %APPDATA%/Claude on Windows,
    ~/Library/Application Support/Claude on macOS, $XDG_CONFIG_HOME/Claude (default
    ~/.config/Claude) on Linux."""
    for var, sub in (("LOCALAPPDATA", "Claude-Data/*"), ("APPDATA", "Claude")):
        if base := os.environ.get(var):
            for d in Path(base).glob(f"{sub}/local-agent-mode-sessions"):
                yield from d.glob("**/.claude/projects/*/*.jsonl")
    if sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support" / "Claude"
    elif sys.platform.startswith("linux"):
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "Claude"
    else:
        return
    for sub in ("local-agent-mode-sessions", "claude-code-sessions"):
        yield from (base / sub).glob("**/.claude/projects/*/*.jsonl")


def codex_files() -> Iterator[Path]:
    """OpenAI Codex CLI session rollouts: $CODEX_HOME (default ~/.codex)/sessions/YYYY/MM/DD/
    rollout-<time>-<id>.jsonl (openai/codex codex-rs/rollout/src/lib.rs SESSIONS_SUBDIR and
    rollout_file_name.rs, https://github.com/openai/codex). Shortcut: a cold rollout Codex
    compressed (.jsonl.zst) or moved to archived_sessions/ is not read (the stdlib has no zstd
    before Python 3.14); its page, if written before, stays."""
    base = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    return (base / "sessions").glob("*/*/*/rollout-*.jsonl")


def gemini_files() -> Iterator[Path]:
    """Google Gemini CLI chat sessions: ($GEMINI_CLI_HOME or ~)/.gemini/tmp/<project>/chats/
    session-*.jsonl, and a legacy session-*.json that has no .jsonl of the same name (Gemini CLI
    copies one to the other when it is resumed) (google-gemini/gemini-cli packages/core/src/
    services/chatRecordingService.ts and config/storage.ts,
    https://github.com/google-gemini/gemini-cli). Sub-agent sessions (a folder under chats/)
    and the other files in tmp/ are not read."""
    base = Path(os.environ.get("GEMINI_CLI_HOME") or Path.home()) / ".gemini" / "tmp"
    for p in base.glob("*/chats/session-*.json*"):
        if p.suffix == ".jsonl" or p.suffix == ".json" and not p.with_suffix(".jsonl").exists():
            yield p


def copilot_files() -> Iterator[Path]:
    """GitHub Copilot CLI sessions: $COPILOT_HOME (default ~/.copilot)/session-state/<session
    id>/events.jsonl (https://docs.github.com/en/copilot/reference/copilot-cli-reference/
    cli-config-dir-reference, `session-state/`)."""
    base = Path(os.environ.get("COPILOT_HOME") or Path.home() / ".copilot")
    return (base / "session-state").glob("*/events.jsonl")


def user_data(app: str) -> Path:
    """The user data folder of a VS Code family editor (`Code`, `Code - Insiders`, `Cursor`):
    %APPDATA%/<app> on Windows, ~/Library/Application Support/<app> on macOS,
    $XDG_CONFIG_HOME (default ~/.config)/<app> on Linux."""
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / app


def vscode_files() -> Iterator[Path]:
    """GitHub Copilot Chat sessions of VS Code (stable and Insiders): <user data>/User/
    workspaceStorage/<workspace hash>/chatSessions/<session id>.json, or the .jsonl change log
    newer versions write (a .json beside a .jsonl of its name is the older copy), and the chats
    of a window with no folder under User/globalStorage/emptyWindowChatSessions
    (microsoft/vscode src/vs/workbench/contrib/chat/common/model/chatSessionStore.ts,
    https://github.com/microsoft/vscode)."""
    for app in ("Code", "Code - Insiders"):
        user = user_data(app) / "User"
        for pattern in ("workspaceStorage/*/chatSessions", "globalStorage/emptyWindowChatSessions"):
            for p in user.glob(f"{pattern}/*.json*"):
                if (
                    p.suffix == ".jsonl"
                    or p.suffix == ".json"
                    and not p.with_suffix(".jsonl").exists()
                ):
                    yield p


def cursor_dbs() -> Iterator[Path]:
    """Cursor's chat databases: <user data>/User/globalStorage/state.vscdb (Composer and agent
    chats in its cursorDiskKV table) and each workspaceStorage/<hash>/state.vscdb (older chat
    tabs in ItemTable). Undocumented, so only read defensively (keepfold.chat_import.cursor)."""
    user = user_data("Cursor") / "User"
    yield from user.glob("globalStorage/state.vscdb")
    yield from user.glob("workspaceStorage/*/state.vscdb")


def _files() -> list[Path]:
    """Transcripts of both sources, newest mtime first, without the Claude Code one being
    written right now (it is still growing)."""
    code = sorted(root().glob("*/*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
    if code and time.time() - code[0].stat().st_mtime < LIVE_SECONDS:
        code = code[1:]
    return sorted(
        code
        + [
            p
            for d in [*(d for d, _ in EXPORT_DIRS.values()), LIVE]
            for p in export_root().glob(f"{d}/*.jsonl")
        ],
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )


def _cid(p: Path) -> str:
    return f"{p.parent.name}/{p.stem}"


def unlearned_count(learned: set[str]) -> int:
    """Listable chats (2+ user turns) not in `learned`; each file is read only up to its
    second user turn."""
    return sum(
        1
        for p in _files()
        if _cid(p) not in learned
        and len(list(islice((t for t in _turns(p) if t[0] == "user"), 2))) == 2
    )


def list_chats(
    saved: set[str],
    since: str | None = None,
    limit: int = 20,
    learned: set[str] = frozenset(),
    unlearned: bool = False,
) -> list[dict]:
    """The listable chats (2+ user turns), newest update first: at most `limit`, updated since
    the day `since`, and (`unlearned`) not yet in `learned`. Each carries its id, source, first
    user line (redacted) and whether it is `saved` or `learned`."""
    if not 1 <= limit <= MAX_LIMIT:
        raise VaultError("invalid_argument", f"limit must be from 1 to {MAX_LIMIT}.")
    if since is not None:
        try:
            date.fromisoformat(since)
        except ValueError:
            raise VaultError("invalid_argument", "since must be a date like 2026-11-13.") from None
    out = []
    # shortcut: files are parsed newest-mtime first and parsing stops at `limit`; a file
    # touched after its last turn can shift the order slightly
    for p in _files():
        if len(out) >= limit:
            break
        cid = _cid(p)
        if unlearned and cid in learned:
            continue
        ts = turns(p)
        users = [t for r, _, t in ts if r == "user"]
        if len(users) < 2:
            continue
        updated = ts[-1][1]
        if since and updated[:10] < since:
            continue
        out.append(
            {
                "id": cid,
                "source": source_of(p),
                "project": p.parent.name,
                "started": ts[0][1],
                "updated": updated,
                "turns": len(ts),
                "first_user_line": redact(users[0].strip().splitlines()[0])[:FIRST_LINE_CHARS],
                "saved": cid in saved,
                "learned": cid in learned,
            }
        )
    return sorted(out, key=lambda c: c["updated"], reverse=True)


def read_parts(chat_id: str, who: str = "all") -> list[str]:
    """The condensed `User:`/`Assistant:` text (only `User:` lines when who="user") in parts
    of at most PART_CHARS."""
    parts, cur = [], ""
    for role, _, text in turns(path_for(chat_id)):
        if who == "user" and role != "user":
            continue
        line = f"{role.capitalize()}: {' '.join(redact(text).split())}"
        if len(line) > LINE_CHARS:
            line = line[: LINE_CHARS - 1] + "…"
        if cur and len(cur) + 1 + len(line) > PART_CHARS:
            parts.append(cur)
            cur = ""
        cur = f"{cur}\n{line}" if cur else line
    return [*parts, cur]


def saved_ids(events, kind: str = "chat_saved") -> set[tuple[str, str]]:
    """(source, chat_id) of every `kind` log event (chat_saved, or chat_learned: read for what
    it says about the user) that is not voided."""
    out = set()
    for e in live(events):
        p = e.get("payload")
        if e.get("kind") == "log" and isinstance(p, dict) and p.get("kind") == kind:
            out.add((p.get("source"), p.get("chat_id")))
    return out
