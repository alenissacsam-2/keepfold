"""Which vault files a session wrote: the files its events show, the lease file in which a running
process lists what it wrote so far, and which pages were last changed in an exposed session. A
commit and a sweep close use these so each session's commit holds only its own files."""

from __future__ import annotations

import json
import re
from pathlib import Path

from keepfold.vault import Vault, VaultError

from . import session_model

__all__ = (
    "_DAY_RE",
    "_owned",
    "exposed_pages",
    "LEASES",
    "leases",
    "_write_leases",
    "lease",
)


_DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _owned(vault: Vault, events) -> dict[str, set[Path]]:
    """Files each session's events show it wrote: its event files and the notes its `change`
    records name (what a sweep can know of a session another process ran)."""
    out: dict[str, set[Path]] = {}
    for e in events:
        sid, day = e.get("session"), e.get("day")
        if not (
            session_model._is_session_id(sid) and isinstance(day, str) and _DAY_RE.fullmatch(day)
        ):
            continue
        paths = out.setdefault(sid, set())
        paths.add(vault.root / "events" / day[:4] / day[5:7] / f"{sid}.jsonl")
        p = e.get("payload") if e.get("kind") == "change" else None
        ch = p.get("change") if isinstance(p, dict) else None
        if isinstance(ch, dict):
            try:
                paths.add(vault.path_for(ch.get("kind"), ch.get("id")))
            except VaultError, TypeError:
                pass
    return out


def exposed_pages(events) -> set[str]:
    """Ids of pages whose latest `change` event was written in an exposed session.
    Events only, never file mtime: `_end` writes `keepfold_status` on concept pages and logs no
    change, so an mtime rule would clear every touched concept on close. `events` sorted."""
    latest: dict[str, bool] = {}
    for e in events:
        p = e.get("payload") if e.get("kind") == "change" else None
        ch = p.get("change") if isinstance(p, dict) else None
        if isinstance(ch, dict) and isinstance(ch.get("id"), str):
            latest[ch["id"]] = p.get("exposed") is True
    return {i for i, exposed in latest.items() if exposed}


LEASES = ".keepfold/open-sessions.json"


def leases(vault: Vault) -> dict[str, list[str]]:
    """Open session id -> the vault files (relative, posix) its process wrote, as that
    process last leased them ({} when there is no readable file)."""
    try:
        data = json.loads((vault.root / LEASES).read_text(encoding="utf-8"))
    except OSError, ValueError:
        return {}
    return (
        {s: [p for p in ps if isinstance(p, str)] for s, ps in data.items() if isinstance(ps, list)}
        if isinstance(data, dict)
        else {}
    )


def _write_leases(vault: Vault, data: dict[str, list[str]]) -> None:
    vault.write_text(vault.root / LEASES, json.dumps(data, sort_keys=True))


def lease(vault: Vault, sid: str, paths) -> None:
    """Lease `paths` (files open session `sid` wrote in this process) to `sid`. Events
    name only the pages a change record names, not a journal line or inbox.md, so without it
    another process's close swept those into its `other changes` commit and `undo sid` missed
    them; a sweep close of `sid` commits them as its own."""
    root = vault.root
    rels = sorted(
        p.relative_to(root).as_posix()
        for p in map(Path, paths)
        if p.is_relative_to(root) and not p.is_relative_to(root / ".keepfold")
    )
    with vault.lock():
        data = leases(vault)
        if data.get(sid, []) != rels:
            _write_leases(vault, {**data, sid: rels})
