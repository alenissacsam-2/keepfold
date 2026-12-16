"""The per-day site counts and the browse caches, read and written: `load_days` (from the
browsing store), `lean_days` (the cached lean copy Chat reads), the local model's cache
(`sites.json`) and verdicts, and the older site-days.json that only `legacy.migrate` reads."""

from __future__ import annotations

import json
import logging
from contextlib import closing
from datetime import UTC, datetime

from keepfold.vault import Vault

from .site_keys import _key_site, _urls, url_host

log = logging.getLogger(__name__)

__all__ = [
    "CACHE",
    "DAYS",
    "VERDICTS",
    "_LEAN",
    "_days_store",
    "_json_days",
    "_lean",
    "_load",
    "_put_days",
    "_rows",
    "_save",
    "days_gen",
    "lean_days",
    "load_cache",
    "load_days",
    "load_verdicts",
    "stored_days",
]


CACHE = ".keepfold/browse/sites.json"  # the local LLM's output and the page hashes


DAYS = ".keepfold/browse/site-days.json"  # the counts before the store: `legacy.migrate` only


VERDICTS = ".keepfold/browse/verdicts.json"  # the labels before the store: `legacy.migrate` only


def _load(vault: Vault, rel: str) -> dict:
    """The JSON object stored at `rel` in the vault; {} when missing or unreadable."""
    try:
        d = json.loads((vault.root / rel).read_text(encoding="utf-8"))
    except OSError, ValueError:
        return {}
    return d if isinstance(d, dict) else {}


def _save(vault: Vault, rel: str, data: dict) -> None:
    """Write `data` as JSON to `rel` through the vault, unless the file already holds it."""
    text = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    p = vault.root / rel
    if not (p.is_file() and p.read_text(encoding="utf-8") == text):
        vault.write_text(p, text)


def load_days(
    vault: Vault, only_days: set[str] | None = None, only_sites: set[str] | None = None
) -> tuple[dict, str | None]:
    """The per-day counts {day: {key: counts}}: all of them, those of the days `only_days` or
    of the sites `only_sites`, from the browsing store ({} without one); and None (a torn
    site-days.json is set aside by `legacy.migrate` now, never here)."""
    from keepfold.browse import store

    con = _days_store(vault)
    if con is None:
        return {}, None

    with closing(con):
        rows = store.day_rows(con, "counts", only_days, only_sites)
    out: dict = {}
    for d, k, c in rows:
        out.setdefault(d, {})[k] = json.loads(c)
    return out, None


def stored_days(vault: Vault) -> set[str]:
    """Every day the site counts hold."""
    con = _days_store(vault)
    if con is None:
        return set()
    with closing(con):
        return {d for (d,) in con.execute("SELECT DISTINCT day FROM site_days")}


def days_gen(vault: Vault) -> int:
    """A count that moves whenever the stored site counts change; 0 without a store."""
    from keepfold.browse import store

    con = _days_store(vault)
    if con is None:
        return 0
    with closing(con):
        return int(store.get_meta(con, "days_gen", 0) or 0)


def _days_store(vault: Vault, create: bool = False):
    """The browsing store, or None when there is none and `create` is False."""
    from keepfold.browse import store

    return store.connect(vault) if create or store.exists(vault) else None


def _lean(a: dict) -> dict:
    """What `lean_days` keeps of a key's counts: its visits, visits per browser ("w") and its
    page URLs' hosts ("h", in place of the page map "p": all `_sides` reads of it)."""
    return {
        **{f: a[f] for f in ("n", "w") if f in a},
        **({"h": sorted({url_host(u) for u in _urls(a["p"])})} if a.get("p") else {}),
    }


def _rows(days: dict) -> list:
    """The store rows (day, key, site, lean, counts) of `days`; a malformed day or entry is
    left out (`record` drops it too)."""

    def dump(x):
        return json.dumps(x, ensure_ascii=False, separators=(",", ":"))

    return [
        (d, k, _key_site(k), dump(_lean(a)), dump(a))
        for d, keys in days.items()
        if isinstance(keys, dict)
        for k, a in keys.items()
        if isinstance(k, str) and isinstance(a, dict)
    ]


def _put_days(vault: Vault, days: dict, checkpoint: bool = False) -> None:
    """Replace the stored counts of every day in `days` (an empty day's go). `checkpoint`
    (a forget): the old rows' page images leave the WAL too."""
    from keepfold.browse import store

    con = _days_store(vault, create=True)
    with closing(con):
        store.put_days(con, days, _rows(days))
        if checkpoint:
            con.execute("PRAGMA wal_checkpoint(TRUNCATE)")


def _json_days(vault: Vault) -> tuple[dict, str | None]:
    """site-days.json's counts, and the name an unreadable file was set aside as: a
    torn file is never read as empty, since it holds the days the browsers forgot. Only
    `legacy.migrate` reads it."""
    p = vault.root / DAYS
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return {}, None
    try:
        days = json.loads(text)
    except ValueError:
        days = None
    if isinstance(days, dict):
        return days, None
    bad = f"{p.name}.bad-{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}"
    with vault.lock():
        vault.write_text(p.with_name(bad), text)
        vault.remove(p)
    log.warning("browse: an unreadable %s was set aside as %s", p.name, bad)
    return {}, bad


_LEAN: dict = {}  # vault root -> (the counts' version, their lean counts)


def lean_days(vault: Vault) -> dict:
    """{day: {key: {"n", "w", "h"}}}: `load_days` with only the visit and browser counts and
    the page URLs' hosts ("h", in place of the page map "p": all `_sides` reads of it), read
    once per version of the store (the store's own column: the page maps are never parsed)
    and shared, so callers must not change it. Chat's answers read this."""
    from keepfold.browse import store

    if not store.exists(vault):
        return {}
    stamp = store.version(vault)  # before the read: a change after it misses the cache next time
    hit = _LEAN.get(vault.root)
    if hit is None or hit[0] != stamp:
        lean: dict = {}
        with closing(store.connect(vault)) as con:
            for d, k, a in store.day_rows(con, "lean"):
                lean.setdefault(d, {})[k] = json.loads(a)
        hit = _LEAN[vault.root] = (stamp, lean)
    return hit[1]


def load_verdicts(vault: Vault) -> dict[str, str]:
    """{privacy.text_key(text): label}: the local model's verdicts on titles and search terms
    (a sensitive category or "ordinary"); hashes only, never the text. From the store
    (`keepfold.browse.store`; the older verdicts.json is read in by `legacy.migrate`)."""
    from keepfold.browse import store

    return store.verdicts(vault)


def load_cache(vault: Vault) -> dict:
    """The local model's cache: {"llm": its output per site, "hashes": the file hashes of the last
    write}."""
    c = _load(vault, CACHE)
    return {
        "llm": c.get("llm") if isinstance(c.get("llm"), dict) else {},
        "hashes": c.get("hashes") if isinstance(c.get("hashes"), dict) else {},
    }
