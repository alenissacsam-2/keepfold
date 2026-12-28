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

from typing import TYPE_CHECKING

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

if TYPE_CHECKING:
    # Static view only: pkgforward.install copies these names in at run time.
    from .chat_settings import DEFAULTS, LENGTH, _valid, get_settings, save_settings  # noqa: F401
    from .day_digest import (  # noqa: F401
        _DAYS,
        _HORIZON,
        _INDEX,
        _INDEX_LOCK,
        _JOURNAL_LINE,
        _NOTE_KINDS,
        _REFRESHED,
        DIGEST_SHOWN,
        FRESH,
        _capped,
        _horizon,
        _horizon_days,
        _index,
        _month_name,
        _nothing,
        _page_days,
        _pages_in,
        _plural,
        _private_names,
        digest,
        has_private,
        horizon,
    )
    from .evidence import (  # noqa: F401
        _HEADING,
        _MY,
        LOCKED_PASSAGE,
        PAGES_READ,
        PICK,
        PICKED,
        RELATIVES,
        _clean,
        _inert,
        _may_read,
        _page_passages,
        passage,
        pick_list,
        picked_pages,
        relatives,
    )
    from .finish_stage import _conflicts, _finish, certainty  # noqa: F401
    from .follow_ups import (  # noqa: F401
        _CITES,
        _GENERIC,
        _ITEM,
        _OPENS_FOLLOW_UP,
        _ORD,
        _ORDS,
        _PICK,
        _PICKS_ONE,
        _POINTS_BACK,
        _RELATIVE_THAT,
        _THIS_YEAR,
        follow_up,
        list_items,
        picked,
        topic,
    )
    from .liked_answers import (  # noqa: F401
        _LIKE_WORDS,
        _LIKED,
        _LIKED_LINE,
        _OTHER_MUSIC,
        _SONG,
        LIKED_SHOWN,
        NO_LIKES,
        asks_likes,
        liked_songs,
    )
    from .model_stage import _prompt, _stream  # noqa: F401
    from .retrieve_stage import _retrieve  # noqa: F401
    from .route_stage import _route_stage  # noqa: F401
    from .routing import (  # noqa: F401
        _AUX,
        _BY_CODE,
        _FALLS_THROUGH,
        _INTENT_MEMO,
        _NO_SPLIT,
        _SPLIT,
        _WH,
        FRONT_MAX,
        HALF_WORDS,
        INTENT_BAR,
        INTENT_BARS,
        INTENTS,
        Route,
        _asks,
        _best_page,
        _by_code,
        _by_meaning,
        _code_pages,
        _leads,
        _picked_named,
        _route,
        halves,
        intent,
        scaffold_route,
    )
    from .site_lists import (  # noqa: F401
        _BROWSER,
        _LIST_Q,
        _LIST_WORDS,
        _MD,
        _SITES_Q,
        _SUGGEST,
        NOTES_OFF,
        SITES_SHOWN,
        _count,
        _site_counts,
        asks_sites,
        site_list,
    )
    from .storage import (  # noqa: F401
        _LIVE_LOCK,
        _SUMMARIES,
        DIR,
        ID_RE,
        MAX_TEXT,
        TITLE,
        _live,
        _now,
        _path,
        _save,
        _summary,
        delete,
        delete_all,
        list,
        load,
        new,
    )
    from .turn import reply  # noqa: F401
    from .turn_context import (  # noqa: F401
        ABOUT,
        ABOUT_MAX,
        HISTORY_BUDGET,
        MODEL_DOWN,
        MODEL_OFF,
        TURNS,
        _facts_runner,
        _local,
        _looping,
        _made_with_off,
        _once,
        _sent,
        _span,
        _today,
        about,
        history,
        model_off,
        remembers,
    )
    from .turn_words import (  # noqa: F401
        _EMPTY,
        CITE,
        NO_ANSWER,
        NO_SEARCH_MODEL,
        PARTIAL,
        RESULTS,
        SAID_NOTHING,
        SEARCHED,
        SYSTEM,
    )
    from .watch_answers import (  # noqa: F401
        _EARLY,
        _HOW_MANY,
        _LANGS,
        _LATE,
        _NOT_WATCHED,
        _PLURAL,
        _SAW,
        _SERVICE_OF,
        _TAIL,
        _VIDEO_NOUN,
        _WATCH_ADVICE,
        _WATCH_ME,
        _WATCH_VERB,
        _WATCH_WORDS,
        SERVICES,
        WATCH_SHOWN,
        _day_page,
        _watched,
        _watched_item,
        asks_watch,
        watch_list,
    )

pkgforward.install(__name__, _MODULES)
