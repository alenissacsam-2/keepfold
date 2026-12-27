"""What the tool mixins may assume `self` is, for the type checker only.

The mixins (`LogTools`, `StudyTools`, ...) are combined with `Engine` and `Served` into
`Keepfold`, so their methods use `self.vault`, `self.index`, `self._now()` and the rest of
those two. `EngineHost` and `ToolHost` give the checker that view. At run time both are
`object`: the mixins' bases and attributes do not change. Mixins call each other too (for
example `FindTools` calls `PageFilters._keep`); those calls are not declared here.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from keepfold.tools.engine import Engine as EngineHost
    from keepfold.tools.served import Served as ToolHost
else:
    EngineHost = ToolHost = object

__all__ = ["EngineHost", "ToolHost"]
