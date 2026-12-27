"""Hidden pages: markers for what `planner.hidden` names, and lifting them again."""

from __future__ import annotations

import json
import logging
from pathlib import Path

from keepfold.vault import Note, is_private

from . import consts, dbutil
from .consts import FLAGGING_KINDS, HIDDEN, OPEN, PRIVATE
from .host import HiddenHost

log = logging.getLogger(__name__)


class _HiddenMixin(HiddenHost):
    """Keep the marker rows level with `planner.hidden`."""

    def _hidden_with(self, catalog, preps, replaced: set[str]) -> set[str]:
        """planner.hidden over the stored pages (but those at `replaced` rels) and the `preps`
        about to be written: private domains, areas and concepts, what hangs under them, and
        mistakes about them."""
        from keepfold import planner  # lazy: planner imports catalog, which imports index

        db = self.db
        flagged = {
            i
            for i, rel in db.execute(  # `flags <> 0` is what the partial index serves
                "SELECT id, rel FROM pages WHERE flags <> 0 AND flags & 1"
            )
            if rel not in replaced
        }
        mistakes = [
            Note(
                Path(rel),
                "mistake",
                id,
                {
                    "concepts": json.loads(mc or "[]"),
                    **({"private": True} if st == PRIVATE else {}),
                },
                "",
            )
            for rel, id, mc, st in db.execute(
                "SELECT rel, id, mconcepts, state FROM pages WHERE kind = 'mistake'"
            )
            if rel not in replaced
        ]
        for prep, _ in preps:
            if prep is None:
                continue
            n = prep.note
            if is_private(n) and n.kind in FLAGGING_KINDS:
                flagged.add(n.id)
            if n.kind == "mistake":
                mistakes.append(n)
        return planner.hidden(self.vault, catalog, flagged, mistakes)

    def _settle_hidden(self, catalog) -> set[str]:
        """Make the markers agree with planner.hidden: an open page that became hidden turns into
        a marker from its stored row; a marker that was lifted is read from its file again."""
        hidden = self._hidden_with(catalog, [], set())
        state = dict(self.db.execute("SELECT id, state FROM pages WHERE state <> 0"))
        hide = [i for i in hidden if i not in state]  # open now, hidden by planner.hidden
        lift = [i for i, s in state.items() if s == HIDDEN and i not in hidden]
        changed: set[str] = set()
        start = dbutil._now_ns()
        for i in range(0, len(hide), consts.BATCH):
            self._hide_batch(hide[i : i + consts.BATCH], changed)
        for i in range(0, len(lift), consts.BATCH):
            self._lift_batch(lift[i : i + consts.BATCH], start, changed)
        return changed

    def _hide_batch(self, ids: list[str], changed: set[str]) -> None:
        """Turn these open pages into hidden markers, from their stored rows."""
        with self._tx():
            for r in self.db.execute(
                "SELECT rel, kind, mtime_ns, size, confirmed, hash, id, fields, body "
                f"FROM pages WHERE state = 0 AND id IN ({','.join('?' * len(ids))})",
                ids,
            ).fetchall():
                note = Note(Path(r[0]), r[1], r[6], json.loads(r[7]), r[8])
                self._put_page(
                    r[0], r[1], r[2], r[3], note, state=HIDDEN, confirmed=r[4], hash=r[5]
                )
                changed.add(r[6])

    def _lift_batch(self, ids: list[str], start: int, changed: set[str]) -> None:
        """Read these markers' files again: an open page, a private one, or gone."""
        rows = self.db.execute(
            f"SELECT rel, kind, mtime_ns, size FROM pages WHERE id IN ({','.join('?' * len(ids))})",
            ids,
        ).fetchall()
        errors: list[str] = []
        preps = [
            (
                self._prepare(
                    rel,
                    kind,
                    self.vault.root / rel,
                    (mt, sz),
                    start=start,
                    force=True,
                    snap=None,
                    errors=errors,
                ),
                (rel,),
            )
            for rel, kind, mt, sz in rows
        ]
        with self._tx():
            for prep, (rel,) in preps:
                if prep is None:
                    if (id := self._drop_page(rel)) is not None:
                        changed.add(id)
                    continue
                self._put_page(
                    rel,
                    prep.kind,
                    prep.mtime_ns,
                    prep.size,
                    prep.note,
                    state=PRIVATE if is_private(prep.note) else OPEN,
                    confirmed=prep.confirmed,
                    hash=prep.hash,
                    derived=prep.derived,
                )
                changed.add(prep.note.id)
