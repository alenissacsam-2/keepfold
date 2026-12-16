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
