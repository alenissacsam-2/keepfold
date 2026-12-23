"""The toolkit snapshot, kept as `.keepfold/toolkit.json` in the vault.

Why a machine file and not pages: the inventory is a cache of what is on disk (180 skills would be
180 pages in every search and Related list), any AI reads it through `keepfold_find` (kind
"skill"), `keepfold_prime`, `keepfold_recall` and `keepfold_context`, and it is cheap to rewrite
when a skill is added or dropped. It holds names, sources, plain-text descriptions and tags, never
a number that counts use: use counts are a fold over the `skill_use` events at serve time.

Shape: {"version", "scanned" (a day), "skills": [{name, desc, clients, source, kinds}],
"mcp": [{name, clients}], "tags": {skill: [kind ...]} (the owner's override of a skill's kinds),
"declined": {skill: [kind ...]} (never served for that kind)}. `tags` and `declined` are the
owner's and survive every rescan. Writes go through `keepfold.vault` (lock, temp file, replace).
"""

from __future__ import annotations

import json
from pathlib import Path

from keepfold.toolkit import kinds, scan
from keepfold.vault import Vault, invalid

PATH = ".keepfold/toolkit.json"
VERSION = 1
OVERRIDE_SCORE = 9  # an owner's tag outranks any tag the rules find

_cache: dict[Path, tuple[tuple[int, int], dict]] = {}


def empty() -> dict:
    return {"version": VERSION, "scanned": "", "skills": [], "mcp": [], "tags": {}, "declined": {}}


def load(vault: Vault) -> dict:
    """The snapshot, or an empty one when there is none or it is unreadable. Kept in memory while
    the file's size and time are unchanged; never mutate the result."""
    path = vault.root / PATH
    try:
        st = path.stat()
    except OSError:
        return empty()
    stamp = (st.st_mtime_ns, st.st_size)
    if (hit := _cache.get(path)) and hit[0] == stamp:
        return hit[1]
    try:
        data = json.loads(path.read_text("utf-8"))
    except OSError, ValueError:
        return empty()
    snap = {**empty(), **data} if isinstance(data, dict) else empty()
    _cache[path] = (stamp, snap)
    return snap


def save(vault: Vault, snap: dict) -> None:
    vault.write_text(vault.root / PATH, json.dumps(snap, indent=1, sort_keys=True) + "\n")


def kinds_of(snap: dict, skill: dict) -> dict[str, int]:
    """The kinds a skill serves: the owner's `tags` when they set some, else the rules'."""
    own = snap["tags"].get(skill["name"])
    return dict.fromkeys(own, OVERRIDE_SCORE) if own else dict(skill.get("kinds") or {})


def _same(a: dict, b: dict) -> bool:
    return all(a[k] == b[k] for k in ("skills", "mcp", "tags", "declined"))


def refresh(vault: Vault, home: Path, env: dict, today: str) -> dict:
    """Scan `home` and keep the snapshot current: a skill added on disk joins it, one removed
    leaves it, the owner's `tags` and `declined` stay. The file is written only when something
    changed. Returns {"added": [...], "removed": [...], "skills": n, "mcp": n, "written": bool}."""
    with vault.lock():
        old = load(vault)
        new = {**old, **scan.scan(home, env), "version": VERSION}
        before, after = {s["name"] for s in old["skills"]}, {s["name"] for s in new["skills"]}
        written = not _same(old, new)
        if written:
            save(vault, {**new, "scanned": today})
    return {
        "added": sorted(after - before),
        "removed": sorted(before - after),
        "skills": len(after),
        "mcp": len(new["mcp"]),
        "written": written,
    }


def _edit(vault: Vault, field: str, name: str, kind_list: list[str] | None) -> None:
    with vault.lock():
        snap = {**load(vault)}
        rows = {**snap[field]}
        if kind_list:
            rows[name] = sorted(set(kind_list))
        else:
            rows.pop(name, None)
        snap[field] = rows
        save(vault, snap)


def _checked(vault: Vault, name: str, kind_list: list[str] | None) -> None:
    if name not in {s["name"] for s in load(vault)["skills"]}:
        raise invalid(f"No skill called '{name}' in the toolkit; run `keepfold toolkit scan`.")
    if bad := [k for k in kind_list or () if k not in kinds.KINDS]:
        raise invalid(f"Unknown kind '{bad[0]}'; use one of {', '.join(kinds.KINDS)}.")


def set_tags(vault: Vault, name: str, kind_list: list[str]) -> None:
    """The owner's kinds for a skill (an empty list gives it back to the rules)."""
    _checked(vault, name, kind_list)
    _edit(vault, "tags", name, kind_list)


def decline(vault: Vault, name: str, kind_list: list[str]) -> None:
    """Never serve a skill for these kinds (an empty list lifts the decline)."""
    _checked(vault, name, kind_list)
    _edit(vault, "declined", name, kind_list)


def maintain(vault: Vault, home: Path, env: dict, today: str, embed=None) -> dict:
    """The cheap refresh the night pass and the CLI call: `refresh`, then (with `embed`, a model
    already in hand) the vectors of any skill that has none. Returns refresh's result plus
    "embedded": how many skills were embedded."""
    out = refresh(vault, home, env, today)
    embedded = 0
    if embed is not None:
        from keepfold.toolkit import vectors

        embedded = vectors.build(vault, load(vault), embed)
    return {**out, "embedded": embedded}
