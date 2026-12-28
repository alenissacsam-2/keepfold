"""Levels as pure folds over events.

Nothing here is stored: every state is recomputed from the event log on demand. The package keeps
the old `keepfold.levels` import path: its modules are named for their jobs and `pkgforward`
copies their names here, so a patch on `keepfold.levels` reaches the module that reads the name.
"""

from typing import TYPE_CHECKING

from keepfold import pkgforward

from . import accumulator, cached, cells, facts, folds, items, rating, states

if TYPE_CHECKING:
    # Static view only: pkgforward.install copies these names in at run time.
    from .accumulator import _Acc, _AsOf  # noqa: F401
    from .cached import (  # noqa: F401
        _LAST,
        SOURCES,
        SPEC,
        _AnyLog,
        _Ctx,
        _folded,
        _Levels,
        _own,
        last_questions,
        problem_concepts,
        replay,
    )
    from .cells import _MEMO, _MEMO_MAX, _Cell, _chain, _item_of, _per_day, _record  # noqa: F401
    from .facts import _BACK_KINDS, _FACT_KINDS, _FACTS, _Facts, _facts, _matters  # noqa: F401
    from .folds import calibration, fold, fold_last_questions, mistakes_as_of, predicted_p  # noqa: F401
    from .items import (  # noqa: F401
        _ASK_KEYS,
        _PLAN,
        _ask_fields,
        _Item,
        _Items,
        _items,
        _prefixed,
        _remap_map,
        _share,
        _stream,
        _with_ask_fields,
        placed,
        shared,
        sharing,
        verified_grades,
    )
    from .rating import (  # noqa: F401
        _CURVE,
        _cold_block,
        _credit,
        _day_rating,
        _import_offset,
        _is_gap_pass,
        _jitter,
        _new_scheduler,
        _pass_day,
        _rating,
        _retrievability,
        _review_at,
        _scan_items,
        _schedule,
        _score,
        _summarise,
        recall_at,
    )
    from .states import (  # noqa: F401
        AI_NOTE,
        APP_CLIENT,
        CONFIDENT_MISS_DAYS,
        DEPTH,
        EVIDENCE_LOG_KINDS,
        FOLD_KINDS,
        FOLD_VERSION,
        GLYPH,
        HIGH_RETENTION,
        IMPORT_SPREAD_DAYS,
        JITTER,
        LABEL,
        LEECH_LAPSES,
        PROBE_NOTE,
        REMEDIATION_MAX_STABILITY,
        RESOLVE_DAYS,
        RESOLVE_EXPOSURES,
        RETENTION,
        SOLID_GAP_DAYS,
        SOLID_PASS_DAYS,
        SOLID_REST_DAYS,
        SOLID_STABILITY,
        STATES,
        ConceptState,
        MistakeState,
        gap_note,
        is_leech,
        label,
        state_name,
    )

pkgforward.install(__name__, (states, items, rating, facts, cells, accumulator, folds, cached))
