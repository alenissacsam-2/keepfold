"""The receipt a forget returns: what went from each store, the notes on what else was redacted
and, named plainly, what Keepfold cannot remove (git history, backups, watched folders, other
apps). `lines` formats it for the CLI."""

from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path

from keepfold.vault import Vault, VaultError

from . import matching, scope, sweep

log = logging.getLogger(__package__)  # keepfold.forget, whichever submodule logs

__all__ = (
    "dry_lines",
    "TOMBSTONED",
    "REMOVED",
    "RAW_EXPORTS",
    "APPS_KEEP",
    "STUCK_INDEX",
    "_quoted_list",
    "_redaction_notes",
    "_git_left",
    "_backup_left",
    "_watch_left",
    "_claude_code_left",
    "_rules_files_left",
    "_sync_left",
    "_relay_left",
    "_short_left",
    "_mentions_left",
    "_receipt",
    "_SYNC",
    "SYNC_TTL_S",
    "_sync_service",
    "_rule_files",
    "_refresh_rules",
    "_rules_left",
    "_sweep_rule_backups",
    "_mentions",
    "lines",
)


TOMBSTONED = (
    "Future imports skip it: importing the same chat export, notes, calendar or "
    "browsing history again leaves it out. "
)
REMOVED = (
    ("page", "the page"),
    ("lines", "claim lines"),
    ("samples", "voice samples"),
    ("drafts", "voice drafts"),
    ("events", "events redacted (their ids, kinds, days and grades kept)"),
    ("pages", "of Keepfold's own pages swept (sessions, logs, chat pages)"),
    ("caches", "cache files swept"),
    ("orphans", "interrupted-write temp files deleted"),
    ("chats", "chat transcripts swept or deleted"),
    ("chat_state", "chat import records"),
    ("vectors", "search vectors"),
    ("index_store", "search index scrubbed"),
    ("compacted", "databases compacted"),
    ("damaged", "files of damaged database copies deleted"),
    ("rules", "AI apps' rules files rewritten (the Keepfold block)"),
    ("rule_backups", "older backups of those rules files deleted (they held it)"),
    ("flagged", "derived items that rested on it flagged for your review"),
)


RAW_EXPORTS = (
    "Raw exports under raw/ and the export files you imported (in Downloads or "
    "wherever you saved them) still hold what they held."
)
APPS_KEEP = (
    "AI apps keep what they were already sent: chats in Claude, ChatGPT and other "
    "apps, and any memory they keep of their own."
)
STUCK_INDEX = (
    "The search index (.keepfold/index.db) could not be cleaned: another "
    "program holds it open, so it may still hold the text. Close Keepfold's "
    "other windows and AI apps, then run `keepfold index rebuild`."
)


def _quoted_list(items, limit: int = 10) -> str:
    """The first `limit` of `items`, each in quotes, comma separated."""
    return ", ".join(f'"{p}"' for p in items[:limit])


def _redaction_notes(target: scope.Forgotten, held: int) -> list[str]:
    """What else the sweep redacted, so the person sees what left other chats too."""
    notes = [
        f'Every mention of "{n}" was redacted, including other people with that name.'
        for n in sorted(matching._texts((), target.names)[0])
    ]
    short = sorted(
        {p for t in target.texts for p in matching._phrases(str(t))}
        | {p for t in target.more for p in matching._phrases(str(t), pairs=False)}
    )
    if short:
        notes.append(
            f"Short names from it were redacted wherever they appear, chats included: "
            f"{_quoted_list(short)}"
            + (f" and {len(short) - 10} more" if len(short) > 10 else "")
            + ". A chat that used them for something else lost them there too."
        )
    if loose := sorted(matching._seen([*target.texts, *target.more], target.known)):
        notes.append(
            "Names Keepfold already knew were redacted in any case or script, chats "
            "included, so a lowercase or caseless mention (" + _quoted_list(loose) + ") may have "
            "removed an unrelated mention of someone with that name."
        )
    if held:
        notes.append(
            TOMBSTONED + "Restoring an older backup beside this vault, or syncing "
            "another of your devices, forgets it again. Keepfold keeps fingerprints of "
            "it, never its text, locked with a key kept outside the vault."
        )
    return notes


def _git_left(root: Path, paths: list[str]) -> list[str]:
    if not (root / ".git").exists():
        return []
    spec = " ".join(f'--path "{p}"' for p in paths)
    return [
        f"The vault's git history still holds the old versions. Keepfold never "
        f"rewrites it; to remove them for good, run git filter-repo yourself: "
        f'git -C "{root}" filter-repo --invert-paths {spec} for a page, or '
        "--replace-text <file> (one `literal:<text>==>[forgotten]` line each) for "
        "a line, then delete any remote or cloned copy too."
    ]


def _backup_left(root: Path) -> list[str]:
    """One line for each backup folder that holds zips of the vault as it was."""
    from keepfold import backup

    try:
        bdir = backup.folder(root)
    except VaultError:  # backup.folder is inside the vault, where no backup is made
        bdir = None
    dirs = list(dict.fromkeys(filter(None, (bdir, root / ".keepfold" / "backups"))))  # + 0.x's
    out = []
    for d in dirs:
        if (n := len(backup.zips(d))) or d == dirs[0]:
            k = backup.kinds(d)
            if k["portable"] or k["shreddable"]:  # encrypted backups
                out.append(
                    f"Backups: {n} files in {d} hold the vault as it was: {k['plain']} plain "
                    f"zip{'s' * (k['plain'] != 1)}, {k['portable']} encrypted and portable (the "
                    f"file carries its own key: delete the file), {k['shreddable']} encrypted "
                    "and shreddable (`keepfold backup shred --before <date>` makes those "
                    "unreadable; it is not erasure: a copy of keyring.age or of the file made "
                    "earlier still opens). So does any file made with `keepfold backup --to`; "
                    "delete them to remove it."
                )
                continue
            out.append(
                f"Backups: {n} zip{'s' * (n != 1)} in {d} {'hold' if n != 1 else 'holds'} "
                "the vault as it was, as does any zip made with `keepfold backup --to`; "
                "delete them to remove it."
            )
    return out


def _watch_left(vault: Vault) -> list[str]:
    from keepfold import watch

    if not watch.watched(vault):
        return []
    return [
        "Watched folders and Zotero keep their files, and Keepfold keeps their paths "
        "(.keepfold/watch-files.json) so an unchanged file is not read again; a file "
        "that changes comes in again without the forgotten text (the page, file path "
        "and phrases are in the tombstone); delete it there, or stop watching its "
        "folder."
    ]


def _claude_code_left(chats) -> list[str]:
    return [
        f"Claude Code keeps its own transcript of chat {c.get('chat_id')} in "
        "~/.claude/projects; Keepfold will not import it again."
        for c in chats
        if c.get("source") == "claude-code"
    ]


def _rules_files_left(pat) -> list[str]:
    if not (held := _rules_left(pat)):
        return []
    return [
        "AI apps' rules files, or backups Keepfold made beside them "
        "(*.keepfold-<date>.bak) that it could not delete, that still hold it; delete "
        f"the backups (and check the rules files) yourself: {', '.join(held)}."
    ]


def _sync_left(root: Path) -> list[str]:
    if not (sync := _sync_service(root)):
        return []
    return [
        f"The vault is in a {sync} folder: its version history and recycle bin may keep old copies."
    ]


def _relay_left() -> list[str]:
    """Device sync: a bundle in the sync folder that another device has not applied yet is
    encrypted, but it still holds the text until that device applies it and it is deleted."""
    from keepfold.sync import relay

    if relay.configured() is None:
        return []
    return [
        "Your sync folder may hold encrypted bundles with this text until your other devices have "
        "applied them (each is deleted once they all have). Those devices get the forget with them."
    ]


def _short_left(texts, own: set[str], chat: set[str]) -> list[str]:
    """The free texts too short or common to sweep safely, and the ones too short for chats."""

    def quoted(ts):  # case variants once
        return ", ".join(
            f'"{t}"' for t in sorted({t.casefold(): t for t in sorted(ts, reverse=True)}.values())
        )

    out = []
    free = {" ".join(t.split()) for t in texts} - {""}
    if short := free - own:
        out.append(f"Too short or common to sweep safely: {quoted(short)}.")
    if short := own - chat:
        out.append(f"Too short to sweep from chats safely: {quoted(short)}.")
    return out


def _mentions_left(vault: Vault, pat, idx, own: set[str], refs) -> list[str]:
    if not (mine := _mentions(vault, pat, idx, own, refs)):
        return []
    return [
        "Your own pages that still mention it (Keepfold leaves them as you wrote "
        f"them): {', '.join(mine[:5])}"
        + (f" and {len(mine) - 5} more" if len(mine) > 5 else "")
        + "."
    ]


def _unread_left(unread: int) -> list[str]:
    """The `left` line for the files a sweep could not read (none: nothing)."""
    if not unread:
        return []
    return [
        f"{unread} file{'s' * (unread != 1)} in .keepfold or your Keepfold pages could not be "
        "read (not UTF-8 text, or damaged JSON), so Keepfold could not check them; they may "
        "still hold it. Open them yourself, or delete the damaged ones."
    ]


def _receipt(removed: dict, vault: Vault, target: scope.Forgotten, rules=()) -> dict:
    """The receipt of a forget: {what, removed (counts), notes, left, rules}. Takes the index
    store, its unscrubbed count and the ledger count out of `removed` (`_finish` and the
    sweep put them there) and closes the index file."""
    root = vault.root
    idx = removed.pop("index", None)  # the IndexStore `_finish` scrubbed
    stuck = removed.pop("index_left", 0)
    held = removed.pop("tombstone", 0)
    fresh = removed.pop("orphans_left", 0)
    unread = removed.pop("unread", 0)
    removed = {**removed, "rules": len(rules)}
    own, chat = matching._texts(target.texts, target.names, target.more, target.known)
    pat = matching._pattern(own, target.refs)
    removed["rule_backups"] = _sweep_rule_backups(pat)
    notes = _redaction_notes(target, held)
    if target.flagged:
        notes.append(
            f"Flagged for your review, because they rested on it: {_quoted_list(target.flagged)}. "
            "Their words may still repeat it; Keepfold does not rewrite them."
        )
    left = [*target.extra, *_git_left(root, target.paths), *_backup_left(root)]
    left += [f"{r}: the raw file this page was made from; delete it yourself." for r in target.raws]
    left.append(RAW_EXPORTS)
    left += _watch_left(vault)
    left += _claude_code_left(target.chats.values())
    left.append(APPS_KEEP)
    left += _rules_files_left(pat)
    left += _sync_left(root)
    left += _relay_left()
    left += _short_left(target.texts, own, chat)
    left += _mentions_left(vault, pat, idx, own, target.refs)
    if fresh:
        left.append(
            f"{fresh} temp file{'s' * (fresh != 1)} of a write still running hold it; they are "
            "deleted by the next forget once they are over 10 minutes old."
        )
    left += _unread_left(unread)
    if stuck:
        left.append(STUCK_INDEX)
    if idx is not None:  # its file closed (opened again on use): a restore moves this folder
        idx.release()
    return {
        "what": target.what,
        "removed": {k: n for k, n in removed.items() if n},
        "notes": notes,
        "left": left,
        "rules": list(rules),
    }


_SYNC: dict[Path, tuple[float, str | None]] = {}
SYNC_TTL_S = 300.0


def _sync_service(root: Path) -> str | None:
    """`sync_copies.sync_service(root)` (its one list of sync services), kept for SYNC_TTL_S: it
    walks every file of the vault looking for conflict copies, a second at 50,000 pages, and a
    run of forgets would pay it each. shortcut: a conflict copy made within the last 5 minutes
    is not named; drop the cache entry (or lower the TTL) if that matters."""
    from keepfold import sync_copies

    now = time.monotonic()
    if (hit := _SYNC.get(root)) is None or now - hit[0] > SYNC_TTL_S:
        hit = _SYNC[root] = (now, sync_copies.sync_service(root))
    return hit[1]


def _rule_files() -> list[Path]:
    """Each AI app's rules file Keepfold keeps its block in (keepfold.ai_apps), then the
    backups Keepfold made beside it."""
    from keepfold import ai_apps

    out = []
    for t in ai_apps.targets():
        if isinstance(t, ai_apps.Rules):
            try:
                p = t.rule_path()
                out += [p, *sorted(p.parent.glob(f"{p.name}.keepfold-*.bak"))]
            except OSError, ValueError:
                continue
    return out


def _refresh_rules(vault: Vault) -> list[str]:
    """The AI apps' rules files whose Keepfold block (the pinned core) the forget changed,
    rewritten now through targets.refresh_rules: their paths."""
    from keepfold import ai_apps, clients

    before = set(_rule_files())
    try:
        rows = ai_apps.refresh_rules(clients.server_entry(clients.mcp_command(), vault.root))
    except Exception as e:  # noqa: BLE001  (the app's own pass tries again; the receipt says)
        log.warning("forget: rules files not refreshed: %s", e)
        return []
    for b in set(_rule_files()) - before:  # this rewrite's backup: the old block, the rest is
        if b.suffix == ".bak":  # still in the file, so it would only keep the text
            b.unlink(missing_ok=True)
    return [r["file"] for r in rows]


def _holds(f: Path, pat) -> bool:
    try:
        return f.is_file() and bool(pat.search(f.read_text(encoding="utf-8", errors="replace")))
    except OSError:
        return False


def _sweep_rule_backups(pat) -> int:
    """Delete the older backups Keepfold made beside the AI apps' rules files
    (`*.keepfold-<date>.bak`) that still hold a match of `pat`; how many. One that cannot be
    deleted stays, and `_rules_left` still names it."""
    if pat is None:
        return 0
    gone = 0
    for f in _rule_files():
        if f.suffix == ".bak" and ".keepfold-" in f.name and _holds(f, pat):
            try:
                f.unlink()
                gone += 1
            except OSError:
                continue
    return gone


def _rules_left(pat) -> list[str]:
    """The AI apps' rules files, and backups Keepfold made beside them that `_sweep_rule_backups`
    could not delete, still holding a match of `pat`."""
    return [str(f) for f in _rule_files() if pat is not None and _holds(f, pat)]


def _mentions(vault: Vault, pat, store, texts, refs) -> list[str]:
    """Pages Keepfold does not write that still hold a match of `pat`, from the index store
    `_finish` scrubbed (no second parse of every page). `texts` (the swept phrases) and `refs`
    (the forgotten pages') pick the candidates in the store (`IndexStore.mentioning`: a full-text
    phrase each, and the links to the ids, not a read of every page); `pat` decides, but one
    alternation of every phrase and link form costs ~20 ms a page at 100 pages forgotten, so each
    candidate is matched by a pattern of only the phrases and ids it holds (a casefolded substring
    test, whitespace folded; a non-ASCII one is always kept)."""
    if pat is None or store is None:
        return []
    skip = tuple(f"{d}/" for d in (*sweep.OWN_DIRS, *sweep.CHAT_DIRS, "browse"))
    refs = dict(refs or {})
    ids = [r.rpartition("/")[2] for r in refs]
    plain = [" ".join(t.split()).casefold() for t in texts]
    sub = [i.casefold() for i in ids]

    def holds(s: str) -> bool:
        low = " ".join(s.casefold().split())
        mine = matching._pattern(
            [t for t, p in zip(texts, plain, strict=True) if not p.isascii() or p in low],
            {
                r: k
                for (r, k), i in zip(refs.items(), sub, strict=True)
                if not i.isascii() or i in low
            },
        )
        return mine is not None and bool(mine.search(s))

    return sorted(
        rel
        for rel, body, fields in store.mentioning(
            [t for t in (*texts, *ids) if re.search(r"\w", t)], ids
        )
        if not rel.startswith(skip)
        and (holds(body) or holds(json.dumps(json.loads(fields), default=str, ensure_ascii=False)))
    )


def dry_lines(plan: dict) -> list[str]:
    """A dry run (`entry.dry_run`) as the CLI prints it: what the forget would change, and what
    it cannot remove. Nothing was changed."""
    out = [f"Dry run, nothing changed: forgetting {plan['what']} would change:"]
    for r in plan["rows"]:
        tag = "may change" if r["n"] is None else f"{r['n']} to change"
        where = f": {r['where']}" if r["where"] else ""
        out.append(f"- {r['store']}{where} ({tag})")
    if not plan["rows"]:
        out.append("- nothing")
    return out + (
        ["Keepfold cannot remove:"] + [f"- {x}" for x in plan["left"]] if plan["left"] else []
    )


def lines(receipt: dict) -> list[str]:
    """The receipt as the CLI prints it."""
    got = [
        f"{n if n != 1 or k not in ('page', 'index_store') else ''} {label}".strip()
        for k, label in REMOVED
        if (n := receipt["removed"].get(k))
    ]
    out = [f"forgot {receipt['what']}: removed " + ("; ".join(got) if got else "nothing")]
    out += [*(receipt.get("notes") or []), *(f"rewritten: {p}" for p in receipt.get("rules") or [])]
    return out + ["Keepfold cannot remove:"] + [f"- {x}" for x in receipt["left"]]
