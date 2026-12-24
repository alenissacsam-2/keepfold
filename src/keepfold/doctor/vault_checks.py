"""Checks of what the vault holds: the kill switch, the redaction key store, excluded folders,
sync conflict copies, damaged databases set aside, note ids, import shapes, claim tiers and
the teaching contract's size."""

from __future__ import annotations

import re
from pathlib import Path

from keepfold import claims, share
from keepfold.contract import MAX_CHARS as CONTRACT_MAX_CHARS
from keepfold.events import EventLog
from keepfold.vault import Vault

__all__ = (
    "check_kill",
    "check_key_store",
    "check_exclude",
    "check_file_guard",
    "check_me_pages",
    "check_layout",
    "check_leftover_tmp",
    "check_page_files",
    "SYNC_COPY_FIX",
    "check_sync_copies",
    "check_sync",
    "check_damaged_stores",
    "check_id_clashes",
    "_IMPORT_HEAD",
    "OTHER_SOURCE",
    "_quartiles",
    "check_import_shapes",
    "check_claims",
    "check_contract_size",
    "check_night_gap",
)


def check_kill(root: Path) -> tuple[str, str, str, str]:
    """Show the kill switch state (a state, not a fault)."""
    on = share.killed(Vault(root))
    return (
        "PASS",
        "Kill switch",
        ("on: act-as-me and the reader role are refused (`keepfold kill --off`)" if on else "off"),
        "",
    )


def check_key_store() -> tuple[str, str, str, str]:
    """Which store holds the redaction keys (a state, not a fault: the file is what a
    headless server uses). It asks the store nothing, so no keychain prompt opens."""
    from keepfold import credstore, tombstone

    if credstore.is_file():
        return (
            "PASS",
            "Redaction key store",
            f"the key file {tombstone.key_file()} ({credstore.why()})",
            "",
        )
    return "PASS", "Redaction key store", credstore.backend(), ""


def check_exclude() -> tuple[str, str, str, str]:
    """Folders where Claude Code gets no priming and no Keepfold tools (a state); FAIL while
    ~/.keepfold/config.yaml cannot be read, since every privacy choice then fails closed; WARN on
    a top-level key nothing in Keepfold reads (a misspelt `exclude:` excludes nothing)."""
    from keepfold.taint import CONFIG_FIX, config_error, exclude_list, unknown_keys

    if err := config_error():
        return "FAIL", "Settings file", err, CONFIG_FIX
    folders = "; ".join(exclude_list()) or "none"
    if odd := unknown_keys():
        return (
            "WARN",
            "Excluded folders",
            f"{folders}; the settings file has a key Keepfold does not read: {', '.join(odd)}",
            "Check the spelling in ~/.keepfold/config.yaml (a misspelt `exclude:` excludes "
            "nothing), or delete the line.",
        )
    return "PASS", "Excluded folders", folders, ""


def check_file_guard() -> tuple[str, str, str, str]:
    """Whether the opt-in guard that denies an agent's file tools on private vault files is on
    (`keepfold guard on`); a state, never a failure."""
    from keepfold.file_guard import enabled, marker
    from keepfold.taint import config

    on = enabled(config())
    if on != marker().is_file():  # the hook's fast gate is the marker file
        return (
            "WARN",
            "File guard",
            f"settings say {'on' if on else 'off'}, the hook's marker file says the opposite",
            "Run `keepfold guard on` or `keepfold guard off` again.",
        )
    return (
        "PASS",
        "File guard",
        "on (the plugin denies private paths to the agent)" if on else "off",
        "" if on else "Turn it on with `keepfold guard on` if coding agents work near your vault.",
    )


def check_me_pages(root: Path) -> tuple[str, str, str, str]:
    """Pages added by later versions (e.g. me/voice.md) on an older vault."""
    from keepfold.cli import ME_PAGES  # cli imports doctor at module level

    v = Vault(root)  # a `me/<page>.md` is the page of the vault's layout (1-me/ in the rooms one)
    missing = [rel for rel in ME_PAGES if not v.path_for("me", rel[3:-3]).exists()]
    if missing:
        return (
            "WARN",
            "me/ pages",
            "missing: " + ", ".join(missing),
            f"Run `keepfold init {root}`; it adds missing pages and changes nothing else.",
        )
    return "PASS", "me/ pages", f"{len(ME_PAGES)} present", ""


def check_layout(root: Path) -> tuple[str, str, str, str]:
    """Where the pages live: a rooms vault with pages left in old kind folders gets a WARN (a
    synced device wrote them); a vault never moved gets a hint to move it."""
    from keepfold import layout, vault_format

    name, v = "Room folders", Vault(root)
    if vault_format.layout(root) != vault_format.ROOMS_LAYOUT:
        if not layout.leftover(v):
            return "PASS", name, "no notes yet", ""
        return (
            "PASS",
            name,
            "your notes are in the old kind folders; "
            "`keepfold vault move-to-rooms` moves them into room folders",
            "",
        )
    if left := layout.leftover(v):
        return (
            "WARN",
            name,
            f"{left} pages still in old folders",
            "Run `keepfold vault move-to-rooms --apply`; it moves them into their room folders.",
        )
    return "PASS", name, "all pages are in room folders", ""


SYNC_COPY_FIX = "Open both, keep what you want in the original, delete the copy."


def check_sync_copies(root: Path) -> tuple[str, str, str, str]:
    """WARN on a sync tool's conflict copies (sync_copies.find_visible): a copied page is not
    read (its edit lives only there); the event log reads each event once, copies included.
    Up to 5 are named; a private page's copies are only counted, as an agent may run doctor."""
    from keepfold import sync_copies, sync_resolve

    name = "Sync conflict copies"
    vault = Vault(root)
    shown, private = sync_copies.find_visible(vault)
    if not shown and not private:
        return "PASS", name, "none", ""
    try:  # how many `keepfold sync resolve` settles by itself; a count never fails doctor
        auto = sum(p["action"] in ("same", "merge") for p in sync_resolve.plan(vault, shown))
    except Exception:  # noqa: BLE001
        auto = 0
    hint = (
        f" `keepfold sync resolve` settles {auto} of the {len(shown)} automatically "
        "(a copy that only differs in Keepfold's own status lines, or that only adds lines "
        "the original lacks; a changed or removed line is left for you) and lists the rest."
        if auto
        else ""
    )
    parts = [", ".join(c for c, _ in shown[:5])] if shown else []
    if len(shown) > 5:
        parts.append(f"{len(shown) - 5} more")
    if private:
        parts.append(f"{private} cop{'y' if private == 1 else 'ies'} of private pages")
    return (
        "WARN",
        name,
        f"{len(shown) + private} found: {' and '.join(parts)}",
        f"{SYNC_COPY_FIX} Keepfold does not read a copied page, so an edit made on the "
        f"other device is only in the copy.{hint}",
    )


def check_sync(root: Path) -> list[tuple[str, str, str, str]]:
    """One row about sync between devices when `keepfold sync setup` ran: the sync folder is
    there, the last finished round and the bundles waiting to be applied here. None otherwise."""
    from datetime import datetime

    from keepfold.sync import engine, relay
    from keepfold.vault import VaultError

    name = "Device sync"
    if relay.configured() is None:
        return []
    try:
        s = engine.status(Vault(root))
    except VaultError as e:
        return [("WARN", name, f"sync cannot start ({e.code})", "Run `keepfold sync status`.")]
    if not s["folder_exists"]:
        fix = "Reconnect the drive or sync tool that holds it, or run `keepfold sync setup`."
        return [("WARN", name, f"the sync folder {s['folder']} is missing", fix)]
    last = (
        f"last sync {datetime.fromtimestamp(s['last_ok']).isoformat(' ', 'minutes')}"
        if s["last_ok"]
        else "no sync has finished yet"
    )
    detail = f"{last}; {s['waiting']} bundle(s) waiting to be applied here"
    if s["waiting"] or not s["last_ok"]:
        return [("WARN", name, detail, "Run `keepfold sync now`.")]
    return [("PASS", name, detail, "")]


def check_damaged_stores(root: Path) -> list[tuple[str, str, str, str]]:
    """One WARN naming the damaged stores Keepfold moved aside (keepfold.quarantine) and started
    again; no row when there are none."""
    from keepfold import quarantine

    names = [
        p.relative_to(root).as_posix()
        for p in quarantine.found(root)
        if quarantine.STORE.fullmatch(p.name)
    ]
    if not names:
        return []
    return [
        (
            "WARN",
            "Damaged databases moved aside",
            ", ".join(names),
            "Keepfold found these damaged (often a sync tool copying a database apart from its "
            "-wal file), set them aside and started fresh ones: search vectors are built "
            "again, chats are read again. Delete the copies (with their -wal and -shm files) "
            "once recall and chat import work again.",
        )
    ]


def check_id_clashes(root: Path) -> tuple[str, str, str, str]:
    """WARN when two notes of different kinds share an id (the index keeps one per id)."""
    name = "Note ids unique across kinds"
    seen: dict[str, list[str]] = {}
    for kind in Vault.KIND_DIRS:
        for path in sorted(p for d in Vault.dirs(kind) for p in (Path(root) / d).glob("*.md")):
            seen.setdefault(path.stem, []).append(kind)
    clashes = [f"{id} ({', '.join(kinds)})" for id, kinds in seen.items() if len(kinds) > 1]
    if clashes:
        return (
            "WARN",
            name,
            f"{len(clashes)} clash(es): {'; '.join(clashes)}",
            "Rename one note in each pair; the index keeps only one note per id.",
        )
    return "PASS", name, f"{len(seen)} ids", ""


# the import header (`Source: <label> · Date:`) or a chat page's Timeline line
_IMPORT_HEAD = re.compile(
    r"^(?:Timeline: [^\n]*?)?Source: ([^·\n]+?) · Date: [^\n]*$", re.MULTILINE
)
OTHER_SOURCE = "other"  # a label no Keepfold importer writes: never printed, it may be page text


def _quartiles(xs: list[int]) -> list[int]:
    s = sorted(xs)
    return [s[round(q * (len(s) - 1))] for q in (0.25, 0.5, 0.75)]


def check_import_shapes(root: Path) -> list[tuple[str, str, str, str]]:
    """Per import source, its pages' length quartiles (characters below the header
    line) and the share of pages that are mostly links (sources.link_lines over 60% of the
    lines, the quality gate's rule) or numbers only (under 10% letters and at least 30% digits
    of their non-space characters). Numbers only: no page text, and a label Keepfold's importers
    do not write shows as OTHER_SOURCE."""
    from keepfold import chat_import, importers, sources

    known = {
        *chat_import.LABELS.values(),
        *importers.LABELS.values(),
        "Calendar",
        "Documents",
        "Git",
        "Highlights",
        "Pocket",
    }
    shapes: dict[str, list[tuple[int, bool, bool]]] = {}
    for p in Vault(root).note_paths("resource"):
        try:
            text = p.read_text("utf-8", errors="replace")
        except OSError:
            continue
        if not (m := _IMPORT_HEAD.search(text, text.find("\n---", 3) + 1)):
            continue
        body = text[m.end() :]
        lines = [ln.strip() for ln in body.splitlines() if ln.strip()]
        chars = [c for c in body if not c.isspace()]
        links = bool(lines) and sources.link_lines(lines) > 0.6 * len(lines)
        numbers = (
            bool(chars)
            and sum(c.isalpha() for c in chars) < 0.1 * len(chars)
            and sum(c.isdigit() for c in chars) >= 0.3 * len(chars)
        )
        label = m.group(1).strip() if m.group(1).strip() in known else OTHER_SOURCE
        shapes.setdefault(label, []).append((len(body.strip()), links, numbers))
    if not shapes:
        return [("PASS", "Import shapes", "no imported pages", "")]
    out = []
    for label, rows in sorted(shapes.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        q, n = _quartiles([r[0] for r in rows]), len(rows)
        out.append(
            (
                "PASS",
                f"Import shapes: {label}",
                (
                    f"{n:,} page{'s' * (n != 1)}, length quartiles {q[0]:,} / {q[1]:,} / {q[2]:,} "
                    f"characters, mostly links {sum(r[1] for r in rows) / n:.0%}, numbers only "
                    f"{sum(r[2] for r in rows) / n:.0%}"
                ),
                "",
            )
        )
    return out


def check_claims(root: Path) -> tuple[str, str, str, str]:
    """Live claims per authorship tier; a preview, so doctor records no baseline."""
    v = Vault(root)
    rows = claims.tiers(v, EventLog(v).iter_events())
    return (
        "PASS",
        "Claim tiers",
        ", ".join(f"{t} {sum(r['tier'] == t for r in rows)}" for t in claims.TIERS),
        "",
    )


def check_contract_size(root: Path) -> tuple[str, str, str, str]:
    """WARN when the teaching contract is longer than `keepfold_start` serves."""
    name = "Teaching contract size"
    p = Vault(root).path_for("me", "teaching-contract")
    n = len(p.read_bytes().decode("utf-8")) if p.is_file() else 0  # whole file, before scoping
    if n > CONTRACT_MAX_CHARS:
        return (
            "WARN",
            name,
            f"me/teaching-contract.md is {n} characters (whole file, before "
            f"domain scoping); keepfold_start cuts the contract at {CONTRACT_MAX_CHARS} "
            "(about 1,200 tokens)",
            "Trim the core rules or move domain-specific ones under `## Domain overrides`.",
        )
    return "PASS", name, f"{n} characters", ""


def check_leftover_tmp(root: Path) -> tuple[str, str, str, str]:
    """A killed writer leaves its temp file (`.<page>.<random>.tmp`) beside the page; the
    start of the app or the MCP server deletes those older than an hour."""
    name, n = "Leftover temp files", Vault(root).tmp_left()
    if not n:
        return "PASS", name, "none", ""
    return (
        "WARN",
        name,
        f"{n} temp file{'s' if n != 1 else ''} from an interrupted write, over an hour old",
        "They are deleted at the next start of Keepfold; no note is in them.",
    )


def check_night_gap(root: Path) -> tuple[str, str, str, str]:
    """WARN when the night passes are on but have not run for over 3 days while unfiled chats
    piled up (night.health.gap)."""
    from keepfold import flags
    from keepfold.night import health

    if (found := health.gap(root)) is None:
        return "PASS", "Night passes", "on" if flags.night() else "off", ""
    return (
        "WARN",
        "Night passes",
        health.gap_text(found),
        "Open the Keepfold app (it runs them while it is open), or run `keepfold night run --all`.",
    )


_GENERATED_KINDS = ("browse", "rollup")  # written by Keepfold under its own names


def _md_files(root: Path, kinds) -> list[tuple[str, Path]]:
    """(kind, path) of every `.md` file in the folders of `kinds`."""
    return [
        (kind, p)
        for kind in kinds
        for d in Vault.dirs(kind)
        for p in sorted((Path(root) / d).glob("*.md"))
    ]


def _unreadable(p: Path) -> bool:
    try:
        p.read_text(encoding="utf-8")
    except OSError, UnicodeError:
        return True
    return False


def check_page_files(root: Path) -> tuple[str, str, str, str]:
    """WARN on a page file Keepfold cannot use: a me/ page that does not read as UTF-8 text, or
    a hand-made `.md` whose name is not an id (the index skips it). Names, never contents."""
    from keepfold.vault.schema import ID_RE

    name, files = "Page files", _md_files(root, Vault.KIND_DIRS)
    unreadable = [p.name for k, p in files if k == "me" and _unreadable(p)]
    badly_named = [
        p.name for k, p in files if k not in _GENERATED_KINDS and not ID_RE.fullmatch(p.stem)
    ]
    if not (badly_named or unreadable):
        return "PASS", name, "every page file is readable and named like an id", ""
    found = [f"unreadable me/ page {n!r}" for n in unreadable[:3]]
    if badly_named:
        shown = ", ".join(repr(n[:40]) for n in badly_named[:3])
        found.append(f"{len(badly_named)} file(s) not named like an id (a-z, 0-9, . or -): {shown}")
    return (
        "WARN",
        name,
        "; ".join(found),
        "Rename each file to a lowercase id (keepfold skips it until then); re-save an "
        "unreadable me/ page as UTF-8.",
    )
