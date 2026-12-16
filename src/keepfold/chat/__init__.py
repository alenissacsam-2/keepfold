"""The app's local chat: multi-turn questions over the archive (notes, saved AI chats, mistakes
and browsing, private notes and browsing included under the `private` switch), answered by a
LOCAL model only (`localllm`, never cloudllm). Each turn retrieves afresh through
`ask._passages`, wrapped as untrusted data; the earlier turns go to the model as plain text only.

History is kept in `<vault>/.keepfold/browse/chat/<ulid>.jsonl`, one JSON line per message. That
folder is inside the private browse tree on purpose (an answer can quote private browsing):
never served over MCP, never on the dashboard, never logged.
The code lives in the submodules below. Callers and tests keep using `keepfold.chat.X`: reading
X gives the owner module's value, and setting or deleting X changes the owner module
(`keepfold.pkgforward`), so a patch on `keepfold.chat` reaches the code that reads the name.
"""

from keepfold import dates, pkgforward
from keepfold.chat_study import study_answer  # noqa: F401  chat.study_answer, beside site_list

# dates in a question: the rules live in keepfold.dates (`pin` shares them); chat._when and the
# rest are still read from here
from keepfold.dates import (  # noqa: F401
    _D,
    _DATE,
    _M,
    _MONTHS,
    _NUM,
    _PAD,
    _RULES,
    _UNIT,
    _WEEKDAYS,
    _WORDS,
    _ago,
    _day,
    _last,
    _monday,
    _month,
    _n,
    _weekday,
    _weekend,
    _when,
)

from . import (
    chat_settings,
    day_digest,
    evidence,
    finish_stage,
    follow_ups,
    liked_answers,
    model_stage,
    retrieve_stage,
    route_stage,
    routing,
    site_lists,
    storage,
    turn,
    turn_context,
    turn_words,
    watch_answers,
)

when = dates.when  # chat.when, as before the move

# Each module imports the siblings it reads, so import order does not matter.
_MODULES = (
    chat_settings,
    follow_ups,
    storage,
    site_lists,
    watch_answers,
    liked_answers,
    day_digest,
    turn_context,
    evidence,
    routing,
    turn_words,
    route_stage,
    retrieve_stage,
    model_stage,
    finish_stage,
    turn,
)
pkgforward.install(__name__, _MODULES)
