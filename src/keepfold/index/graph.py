"""The graph and the phonetic arms, filtered by what the view withholds."""

from __future__ import annotations

from .consts import (
    PHON_BM25,
    PHW_BM25,
)
from .host import ViewHost


class _GraphMixin(ViewHost):
    """Edges and phonetic matches as this view may see them."""

    # ---- the graph and the phonetic arms, filtered ---------------------------------

    def edges_of(self, id: str) -> list[tuple[str, str]]:
        """(other id, link type) of the edges out of and into `id`, never to or from a page
        this view withholds (none at all for `id` if it is one)."""
        self._fresh()
        out = "SELECT dst, type FROM edges WHERE src = ?1" + (
            "{nw1}" if id not in self._withheld else " AND 0"
        )
        return self._q(
            out + " UNION SELECT src, type FROM edges WHERE dst = ?1{nw}", (id,), "src", "dst"
        )

    def _others(self, id: str) -> list[str]:
        """Ids one hop from `id` by any edge, in id order (`edges_of` without the types)."""
        out = "SELECT dst FROM edges WHERE src = ?1" + (
            "{nw1}" if id not in self._withheld else " AND 0"
        )
        return [
            r[0]
            for r in self._q(
                out + " UNION SELECT src FROM edges WHERE dst = ?1{nw}", (id,), "src", "dst"
            )
        ]

    def edges_into_kinds(self, kinds: tuple[str, ...]) -> list[tuple[str, str]]:
        """(src, dst) of the edges into a page of one of `kinds`, between pages this view shows."""
        self._fresh()
        marks = ",".join("?" * len(kinds))
        return self._q(
            "SELECT e.src, e.dst FROM edges e JOIN nodes n ON n.id = e.dst "
            f"WHERE n.kind IN ({marks}){{nw}}{{nw1}}",
            tuple(kinds),
            "e.src",
            "e.dst",
        )

    def edges_from_kind(self, kind: str) -> list[tuple[str, str]]:
        """(src, dst) of the edges out of a page of `kind`, between pages this view shows."""
        self._fresh()
        return self._q(
            "SELECT e.src, e.dst FROM edges e JOIN nodes n ON n.id = e.src "
            "WHERE n.kind = ?{nw}{nw1}",
            (kind,),
            "e.src",
            "e.dst",
        )

    def edge_pairs(self) -> list[tuple[str, str]]:
        """(src, dst) of every edge between pages this view does not withhold (a page it
        shows may still link a private one)."""
        self._fresh()
        return self._q("SELECT src, dst FROM edges WHERE 1{nw}{nw1}", (), "src", "dst")

    def typed_edges(self) -> list[tuple[str, str, str]]:
        """(src, dst, type) of every typed (non-`mentions`) edge to a page that is there and
        open (`nodes` holds open pages only; an edge's src is always open)."""
        return self._q(
            "SELECT e.src, e.dst, e.type FROM edges e JOIN nodes n ON n.id = e.dst "
            "WHERE e.type <> 'mentions'"
        )

    def _edge_dsts(self, id: str, type: str) -> list[str]:
        """Targets of the edges of `type` out of `id` (none when `id` is withheld)."""
        if id in self._withheld:
            return []
        return [
            r[0] for r in self._q("SELECT dst FROM edges WHERE src = ? AND type = ?", (id, type))
        ]

    def _edge_srcs(self, id: str, type: str, kind: str) -> list[str]:
        """Sources of the edges of `type` into `id`, from pages of `kind`, in id order."""
        return [
            r[0]
            for r in self._q(
                "SELECT e.src FROM edges e JOIN nodes n ON n.id = e.src "
                "WHERE e.dst = ? AND e.type = ? AND n.kind = ?{nw} ORDER BY e.src",
                (id, type, kind),
                "e.src",
            )
        ]  # sorted: insertion order follows the OS's directory order (Linux: unsorted)

    def phon_match(self, match: str) -> list[tuple[str, float]]:
        """(id, PHON_BM25) of the `phon` rows matching `match`, pages this view shows only."""
        self._fresh()
        return self._q(
            f"SELECT p.id, {PHON_BM25} FROM phon CROSS JOIN pages p "
            "ON p.rowid = phon.rowid WHERE phon MATCH ?{nw}",
            (match,),
            "p.id",
        )

    def phw(self, match: str) -> list[tuple[str, float]]:
        """(id, PHW_BM25) of the `phw` rows matching `match`, pages this view shows only."""
        self._fresh()
        return self._q(
            f"SELECT p.id, {PHW_BM25} FROM phw CROSS JOIN pages p "
            "ON p.rowid = phw.rowid WHERE phw MATCH ?{nw}",
            (match,),
            "p.id",
        )

    def phw_match(self, match: str) -> list[str]:
        """Ids of the pages this view shows that `match` finds in the `phw` table."""
        return [i for i, _ in self.phw(match)]
