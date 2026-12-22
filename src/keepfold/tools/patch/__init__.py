"""keepfold_patch and the claim operations it and the app's Review clicks run (settle, supersede,
dismiss, decide, keep both, resume). A mixin of `keepfold.tools.keepfold.Keepfold`.

`PatchTools` is the mixins put together; each lives in the module named for its job. The names
the old single module had (`ASK_TICK_NEXT`, `CORE_LINE`) stay importable from here.
"""

from keepfold.tools.patch.claim_lines import ClaimLines
from keepfold.tools.patch.gates import PatchGates
from keepfold.tools.patch.reconsolidation import Reconsolidation
from keepfold.tools.patch.review_clicks import ReviewClicks
from keepfold.tools.patch.tool import ASK_TICK_NEXT, CORE_LINE, PatchTool

__all__ = ["ASK_TICK_NEXT", "CORE_LINE", "PatchTools"]


class PatchTools(PatchTool, PatchGates, Reconsolidation, ClaimLines, ReviewClicks):
    """keepfold_patch and the claim operations behind it."""
