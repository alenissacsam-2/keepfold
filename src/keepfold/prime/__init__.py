"""The light part of keepfold_prime: the pinned Core, Profile, claim legend, Preferences and the
teaching-contract core, built from a Vault and the event log alone. It never imports the `mcp`
SDK, numpy or `keepfold.semantic` and never builds the Index, so the `keepfold prime-hook` process
stays fast on a large vault; the MCP server adds the Related block on top
(tools.keepfold.Keepfold.keepfold_prime). Preferences rank by meaning only with an embedder that
process already loaded.

The code lives in the submodules below. Callers and tests keep using `keepfold.prime.X`: reading
X gives the owner module's value, and setting or deleting X changes the owner module
(`keepfold.pkgforward`), so a patch on `keepfold.prime` reaches the code that reads the name.
"""

from typing import TYPE_CHECKING

from keepfold import pkgforward
from keepfold.index import _wrap  # noqa: F401  tests read prime._wrap

from . import (
    assemble,
    attempt,
    budget,
    capture,
    claimlines,
    donewhen,
    handoff,
    matching,
    memo,
    morning_letter,
    pages,
    playbook_block,
    preferences,
    profile,
    standing,
    teaching,
)

_MODULES = (
    matching,
    pages,
    budget,
    donewhen,
    claimlines,
    profile,
    teaching,
    playbook_block,
    attempt,
    standing,
    preferences,
    memo,
    morning_letter,
    handoff,
    capture,
    assemble,
)

if TYPE_CHECKING:
    # Static view only: pkgforward.install copies these names in at run time.
    from .assemble import core  # noqa: F401
    from .attempt import (  # noqa: F401
        _FRONT_FIELD,
        _LC_ID,
        _LC_URL,
        ATTEMPT,
        ATTEMPT_HEAD,
        attempt_line,
        named_problem,
    )
    from .budget import (  # noqa: F401
        CONTEXT_MAX,
        MORE,
        PRIME_CAPS,
        PRIME_COVERAGE_KEEP,
        PRIME_MAX,
        PRIME_PROMPT,
        PRIME_RELATED_MIN,
        fit,
        fit_tails,
        more,
        putter,
    )
    from .capture import (  # noqa: F401
        CAPTURE_APPS,
        CAPTURE_DAYS,
        CAPTURE_FILE,
        CAPTURE_HEAD,
        _capture_files,
        _capture_live,
        capture_line,
    )
    from .claimlines import (  # noqa: F401
        ASK_WEIGHT,
        LEGEND,
        _app,
        _guess_framed,
        claim_ids,
        claim_items,
        cross_app,
        held,
        implicit_fold,
        served_claims,
    )
    from .donewhen import _DONE_LINK, DONE_HEAD, DONE_ITEM, DONE_MAX, done_when  # noqa: F401
    from .handoff import (  # noqa: F401
        _TS,
        HANDOFF_DAYS,
        HANDOFF_DIR,
        HANDOFF_HEAD,
        HANDOFF_ID,
        HANDOFF_SAYS,
        HANDOFF_SERVE,
        HANDOFF_TEXT,
        HANDOFF_WAITING,
        _handoff_ok,
        _handoff_rows,
        handoff_block,
        handoff_save,
    )
    from .matching import ABBREVIATIONS, TASK_WORDS, content_words, owner_first, stems, terms  # noqa: F401
    from .memo import (  # noqa: F401
        _MEMO,
        MEMO,
        MEMO_VAULTS,
        _folds,
        _pages,
        _stat,
        _use,
        fold_ctx,
        log_view,
        stats,
        use_order,
        view_sig,
    )
    from .morning_letter import (  # noqa: F401
        LETTER_ID,
        LETTER_MAX,
        LETTER_ONLY,
        LETTER_SAYS,
        NIGHT_FACTS,
        NIGHT_SOURCE,
        letter_lines,
    )
    from .pages import NOT_RECORDED, WITHHELD, _sections, me  # noqa: F401
    from .playbook_block import (  # noqa: F401
        HOW_CHARS,
        HOW_HEAD,
        OWNER_EDIT_SLACK,
        PLAYBOOK_SAYS,
        PLAYBOOK_SUMMARY,
        PLAYBOOK_TAG,
        PRIME_PLAYBOOKS,
        How,
        how_block,
        playbooks,
        unconfirmed_notes,
        withheld_playbooks,
    )
    from .preferences import (  # noqa: F401
        _VECS,
        _VECS_OF,
        GENERAL_SECTIONS,
        PERSONALITY_HEADINGS,
        PREF_DROP,
        PREF_NEAR,
        VEC_CACHE,
        pref_rows,
        similarity,
        warm,
    )
    from .profile import _NAV_LINE, PROFILE_TEMPLATE, _first_paragraph, profile_summary  # noqa: F401
    from .standing import (  # noqa: F401
        _ALWAYS,
        ALWAYS_HEAD,
        ALWAYS_LINES,
        ALWAYS_MAX,
        ALWAYS_PAGES,
        CORE_HEAD,
        CORE_MAX,
        GOALS_HEAD,
        GOALS_LINES,
        GOALS_MAX,
        LEARNED_HEAD,
        LEARNED_MAX,
        LEARNED_PAGES,
        always_lines,
        always_match,
        core_lines,
        goal_lines,
        learned,
    )
    from .teaching import _CORE_HEAD, _RULE, _SENTENCE_END, contract, contract_core  # noqa: F401

pkgforward.install(__name__, _MODULES)
