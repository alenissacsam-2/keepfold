"""The extension's inbox files and their archive"""

from __future__ import annotations

import json
import re
from datetime import UTC, date, datetime, timedelta

from keepfold.browse import privacy, sources
from keepfold.browse.privacy import Settings
from keepfold.vault import Vault


def _inbox_time(v) -> datetime | None:
    try:
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return datetime.fromtimestamp(v / 1000, UTC)
        if isinstance(v, str):
            t = datetime.fromisoformat(v.replace("Z", "+00:00"))
            return t if t.tzinfo else t.replace(tzinfo=UTC)
    except ValueError, OverflowError, OSError:
        pass
    return None


ARCHIVE = ".keepfold/browse/inbox-archive"  # consumed inbox files, filtered (review C5)
# kept at least this long (Chrome keeps about this long): a browser not read this run (unticked,
# not chosen, not imported yet) or Takeout may bring back an older day, whose rebuild needs it
ARCHIVE_DAYS = 90


def read_inbox(
    vault: Vault, folder: str = ".keepfold/browse"
) -> tuple[list[sources.Visit], dict[str, list[int]]]:
    """The old extension's inbox records as visits (secs = active time), and each file's
    [size, mtime].
    `folder=ARCHIVE` reads the archive of consumed files instead."""
    out, stats = [], {}
    for p in sorted((vault.root / folder).glob("inbox-*.jsonl")):
        try:
            st = p.stat()
            lines = p.read_bytes().decode("utf-8", "replace").splitlines()
        except OSError:
            continue
        stats[p.name] = [st.st_size, st.st_mtime_ns]
        recs = []
        for line in lines:
            try:
                recs.append(json.loads(line))
            except ValueError:
                continue
        out += inbox_visits(recs)
    return out, stats


def inbox_stats(vault: Vault) -> dict[str, list[int]]:
    """read_inbox's [size, mtime] per inbox file, without reading them."""
    out = {}
    for p in sorted((vault.root / ".keepfold" / "browse").glob("inbox-*.jsonl")):
        try:
            st = p.stat()
        except OSError:
            continue
        out[p.name] = [st.st_size, st.st_mtime_ns]
    return out


def inbox_visits(records: list) -> list[sources.Visit]:
    """The old extension's inbox records as visits (secs = active time); a malformed one is
    skipped."""
    out = []
    for r in records:
        if not isinstance(r, dict) or not isinstance(r.get("url"), str):
            continue
        start = _inbox_time(r.get("start"))
        ms = r.get("active_ms")
        if start is None:
            continue
        out.append(
            sources.Visit(
                start,
                r["url"],
                str(r.get("title") or ""),
                ms / 1000
                if isinstance(ms, (int, float)) and not isinstance(ms, bool) and ms >= 0
                else 0.0,
                source="extension",
                excerpt=str(r.get("excerpt") or "")[:2000],
                channel=str(r.get("channel") or "")[:200],
            )
        )
    return out


def _archive_consumed(
    vault: Vault, stats: dict[str, list[int]], settings: Settings
) -> dict[str, list[int]]:
    """Move each inbox file this run read whole and that is unchanged since, whatever its
    date (C16), into ARCHIVE (C5), so a later rebuild of its day still has the visits only
    the extension saw. Its records are filtered again on the way (the settings of now): a
    dropped one goes, a private one keeps no excerpt. The stats of the files that stay."""
    left = dict(stats)
    with vault.lock():  # the receiver appended under the same lock (before 0.3.2)
        for name, st in stats.items():
            p = vault.root / ".keepfold" / "browse" / name
            try:
                same = [p.stat().st_size, p.stat().st_mtime_ns] == st
                lines = p.read_bytes().decode("utf-8", "replace").splitlines()
            except OSError:
                continue
            if not same:
                continue
            keep = []
            for line in lines:
                try:
                    r = json.loads(line)
                    k = privacy.filter_record(
                        str(r["url"]),
                        str(r.get("title") or ""),
                        settings=settings,
                        channel=str(r.get("channel") or ""),
                    )
                except ValueError, TypeError, KeyError:
                    continue
                if k is None:
                    continue
                if k.private and r.get("excerpt"):
                    r["excerpt"] = ""
                keep.append(json.dumps(r, ensure_ascii=False))
            if keep:
                a = vault.root / ARCHIVE / name
                old = a.read_bytes().decode("utf-8", "replace") if a.is_file() else ""
                vault.write_text(a, old + "".join(f"{ln}\n" for ln in keep))
            vault.remove(p)
            del left[name]
    return left


def _prune_archive(vault: Vault, horizon: str) -> int:
    """Delete the archived inbox files of days before `horizon` (the oldest day the browsers'
    History holds, or ARCHIVE_DAYS ago when that is older; a day of zone slack). How many
    went."""
    cut = (date.fromisoformat(horizon) - timedelta(days=1)).isoformat()
    gone = 0
    for p in sorted((vault.root / ARCHIVE).glob("inbox-*.jsonl")):
        m = re.search(r"\d{4}-\d{2}-\d{2}", p.name)
        if m and m.group(0) < cut:
            gone += vault.remove(p)
    return gone
