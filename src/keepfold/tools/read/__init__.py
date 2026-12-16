"""keepfold_find, keepfold_recall, keepfold_read, keepfold_context and keepfold_chats: what the
vault holds, read back. A mixin of `keepfold.tools.keepfold.Keepfold`.

`ReadTools` is the five tools' mixins put together; each lives in the module named for it. The
names the old single module had (`page_day`, `build_keep`, ...) stay importable from here.
"""

from keepfold.tools.read.context import ContextTools
from keepfold.tools.read.filters import PageFilters, build_keep, page_day
from keepfold.tools.read.find import FindTools
from keepfold.tools.read.page import PageTools
from keepfold.tools.read.past_chats import ChatTools
from keepfold.tools.read.recall import AS_OF_MAX, VISITS_MAX, RecallTools, log

__all__ = [
    "AS_OF_MAX",
    "VISITS_MAX",
    "ReadTools",
    "build_keep",
    "log",
    "page_day",
]


class ReadTools(FindTools, RecallTools, PageTools, ContextTools, ChatTools, PageFilters):
    """keepfold_find, keepfold_recall, keepfold_read, keepfold_context and keepfold_chats."""
