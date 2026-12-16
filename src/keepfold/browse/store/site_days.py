"""The per-day site counts (`site_days` table): replacing a day's rows, the once-only read-in
of the older site-days.json (`migrate_days`) and reading the rows back (`day_rows`)."""

from __future__ import annotations

import sqlite3

from .database import get_meta, rows_in, set_meta

__all__ = ["_replace_days", "day_rows", "migrate_days", "put_days"]


def _replace_days(con: sqlite3.Connection, days_, rows: list) -> None:
    """Replace the rows of the days `days_` with `rows` and move the "days_gen" stamp; the caller
    holds the transaction."""
    con.executemany("DELETE FROM site_days WHERE day = ?", [(d,) for d in days_])
    con.executemany("INSERT OR REPLACE INTO site_days VALUES (?, ?, ?, ?, ?)", rows)
    set_meta(con, "days_gen", int(get_meta(con, "days_gen", 0) or 0) + 1)


def put_days(con: sqlite3.Connection, days_, rows: list) -> None:
    """Replace the site counts of the days `days_` with `rows` [(day, key, site, lean,
    counts)] in one transaction, and move the "days_gen" stamp."""
    with con:
        _replace_days(con, days_, rows)


def migrate_days(con: sqlite3.Connection, days_, rows: list) -> bool:
    """`put_days` of site-days.json's counts, once per store: False when another process read
    them in first (checked again under the write lock, so its newer rows are never undone)."""
    con.execute("BEGIN IMMEDIATE")
    try:
        if get_meta(con, "days_migrated"):
            con.rollback()
            return False
        _replace_days(con, days_, rows)
        set_meta(con, "days_migrated", True)
        con.commit()
    except BaseException:
        con.rollback()
        raise
    return True


def day_rows(con: sqlite3.Connection, col: str = "counts", days_=None, sites_=None) -> list:
    """(day, key, `col`) of the stored site counts: all, of the days `days_` or of the sites
    `sites_`."""
    q = f"SELECT day, key, {col} FROM site_days"  # col: "counts" or "lean", never input
    if days_ is None and sites_ is None:
        return con.execute(q).fetchall()
    by, vals = ("day", days_) if days_ is not None else ("site", sites_)
    return list(rows_in(con, f"{q} WHERE {by} IN ({{}})", sorted(vals)))
