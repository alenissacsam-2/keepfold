"""What each Index mixin may assume `self` is, for the type checker only.

`Index` is `_ReadMixin`, `_FindMixin`, `_GraphMixin`, `_RankingMixin` and `_ViewMixin` side by
side. The mixins lean on each other in one direction only (read -> find -> graph, ranking ->
view), so each is typed as the ones below it. At run time every name here is `object`: the
mixins' bases and attributes do not change.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .find import _FindMixin
    from .graph import _GraphMixin
    from .ranking import _RankingMixin
    from .view import _ViewMixin

    class _GraphAndRanking(_GraphMixin, _RankingMixin):
        """Find uses both."""

    ViewHost = _ViewMixin
    FindHost = _GraphAndRanking
    ReadHost = _FindMixin
else:
    ViewHost = FindHost = ReadHost = object

__all__ = ["FindHost", "ReadHost", "ViewHost"]
