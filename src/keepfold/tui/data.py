"""The facts of the shell's Home page, as one dict of plain data: `home(root, now)`.

`keepfold tui-data --json` prints the same dict, so a joined computer gets its Home from the hub
over ssh with one call. Read-only: the store is opened `mode=ro` (keepfold.index_ro), the due
count is a fold over events, nothing is written under the vault. Private pages are not counted or
listed. Titles are note text (untrusted): `render.plain` leaves them one line with links, markup,
control and bidi characters stripped; the canvas filter in the shell's renderer is the second
gate, so this dict never carries an escape sequence."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

RECENT = 4  # pages listed under "recent"
TITLE_CHARS = 80
KIND_CHARS = 40
DAY_NS = 24 * 3600 * 10**9


def _recent(root: Path, now_ns: int) -> tuple[list[dict], int]:
    from keepfold import index_ro
    from keepfold.render import plain

    rows = [
        {
            "id": plain(i, 80),
            "kind": plain(k, KIND_CHARS),
            "title": plain(t, TITLE_CHARS),
            "mtime_ns": m,
        }
        for i, k, t, m in index_ro.recent(root, RECENT)
    ]
    return rows, index_ro.changed_since(root, now_ns - DAY_NS)


def _due(root: Path, now: datetime) -> int | None:
    """Cards the study review has now (None: the vault or its events cannot be read)."""
    from keepfold import study_review
    from keepfold.vault import Vault, VaultError

    try:
        return int(study_review.queue(Vault(root), now)["due"])
    except VaultError, OSError, ValueError:
        return None


def _status(root: Path) -> dict:
    """The dots under the header: the brain daemon, the search index, the AI-app plugin."""
    from keepfold import brain_proto, index_ro
    from keepfold.doctor import apps

    got = index_ro.summary(root)
    index = {"state": "absent", "pages": None}
    if got is not None:
        index = {"state": "ready" if got[1] else "building", "pages": got[0]}
    return {"brain": brain_proto.state(root), "index": index, "ai_apps": apps.plugin_enabled()}


def home(root: Path, now: datetime) -> dict:
    """{"counts": {kind: n}, "pages": n, "changed_since_yesterday": n,
    "recent": [{"id", "kind", "title", "mtime_ns"}], "due": n | None,
    "status": {"brain": {"running", "pid"}, "index": {"state", "pages"}, "ai_apps": bool}}.
    `now` is an aware time; an absent store gives empty counts and no recent pages."""
    from keepfold import index_ro
    from keepfold.render import plain

    counts = {plain(k, KIND_CHARS): n for k, n in sorted(index_ro.counts(root).items())}
    recent, changed = _recent(root, int(now.timestamp() * 10**9))
    return {
        "counts": counts,
        "pages": sum(counts.values()),
        "changed_since_yesterday": changed,
        "recent": recent,
        "due": _due(root, now),
        "status": _status(root),
    }
