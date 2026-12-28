"""The topic tree behind `keepfold topics`.

A hub is a `kind: note` page tagged `topic`; its parent is the first hub in its `related`, and
the root is `my-topic-map`. A resource's or note's topics are the hub ids in its `related`,
mirrored by its body `Topics:` line (frontmatter wins). `attach` files a page under the hub
nearest its chunk-0 vector, backing off to the lowest common ancestor of the hubs within
`margin` of the best. `build` rewrites only the generated hub parts (the `Part of` line under
the first heading, `## Sub-topics` / `## Subtopics` / `## Areas` and `## Conversations` / `## Other
conversations`) and the month pages' `## Links`; everything else on a hub belongs to the user or
the assistant. Private pages are never members, never listed and never edited. Every write goes
through `keepfold.vault`.

Split proposals: `propose_split` clusters a big hub's direct pages (spherical k-means, k by mean
cosine silhouette) and labels each cluster by c-TF-IDF over member titles; the assistant names
the clusters and `apply_split` creates the child hubs and moves the pages.

The package keeps the old `keepfold.topics` import path: its modules are named for their jobs and
`pkgforward` copies their names here, so a patch on `keepfold.topics` reaches the module that
reads the name. `_PRIMED` is rebound by `prompt_hub` and cleared by the vector cache, so the
package reads and writes the owner's value.
"""

from typing import TYPE_CHECKING

from keepfold import pkgforward

from . import (
    consts,
    hub_attach,
    hub_build,
    hub_place,
    hub_split,
    hub_split_eval,
    hub_tree,
    page_facts,
    page_text,
)

if TYPE_CHECKING:
    # Static view only: pkgforward.install copies these names in at run time.
    from .consts import (  # noqa: F401
        CHATS,
        CODING,
        CONV,
        DAY_RE,
        FILING,
        FLOOR,
        ITERS,
        LABEL_STOP,
        MARGIN,
        MAX_DEPTH,
        MAX_HUBS,
        MAX_K,
        MAX_SHARE,
        MIN_CHILD,
        MIN_MEMBERS,
        MONTH_RE,
        PAGE_KINDS,
        RESTARTS,
        ROOT,
        SIL_MIN,
        SPLIT_N,
        TL_RE,
        TOP_RE,
        TOPIC_KINDS,
        TOUCH_FLOOR,
        WATCHED,
    )
    from .hub_attach import (  # noqa: F401
        _PRIMED,
        Attach,
        attach,
        attach_text,
        attach_unfiled,
        centroids,
        evaluate,
        head_stack,
        heads,
        prompt_hub,
    )
    from .hub_build import _maybe_lock, _month_jobs, _Rollup, _Unsafe, _watched, build  # noqa: F401
    from .hub_place import _hub_add, _hub_drop, _hub_page, _page_change, page_kind, place  # noqa: F401
    from .hub_split import (  # noqa: F401
        _check_children,
        _child_ids,
        _child_spec,
        _cluster,
        _id_taken,
        _kmeans,
        _moves,
        _proposal,
        _silhouette,
        _terms,
        _write_split,
        apply_split,
        auto_children,
        proposal_path,
        propose_split,
        split_candidates,
        write_proposal,
    )
    from .hub_split_eval import (  # noqa: F401
        _ari,
        _auto_columns,
        _browse,
        _cohesion,
        _compare_hub,
        _hand_labels,
        _hand_row,
        _median,
        evaluate_splits,
    )
    from .hub_tree import (  # noqa: F401
        Tree,
        _edge_targets,
        _pages,
        is_hub,
        members,
        page_hubs,
        status,
        tree,
        unfiled,
    )
    from .page_facts import (  # noqa: F401
        _links,
        _timeline,
        alias,
        chat_app,
        conv_line,
        filing,
        page_date,
        page_source,
    )
    from .page_text import (  # noqa: F401
        _blank_tail,
        _find,
        _insert_section,
        _insert_topics_line,
        _owned,
        _parts,
        _replace_section,
        _set_partof,
        _set_section,
        _topics_line,
    )

pkgforward.install(
    __name__,
    (
        consts,
        hub_tree,
        hub_attach,
        page_facts,
        page_text,
        hub_place,
        hub_build,
        hub_split,
        hub_split_eval,
    ),
    live={"_PRIMED": hub_attach},
)
