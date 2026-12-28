"""One page per website and the browsing profile.

`record` folds a run's filtered items into per-day, per-site counts, rows of the browsing
store's `site_days` table (the browser forgets old history; these counts do not; the older
`.keepfold/browse/site-days.json` is read in once by `keepfold.browse.legacy`), keyed
`site|category|private-domain`, so who may see a site is decided when the pages are written,
from the settings of that moment. `write` makes, through `keepfold.vault` only:
- a visible page per site, `browse/sites/<category>/browse-<site>.md`, from the items of no
  hidden category only; a hidden page, `<private>/sites/<category>/browse-private-<site>.md`
  (`private: true`), from the rest. A site with both gets both pages;
- `browse/sites/browse-sites.md`, `browse/sites.csv` and `browse/browse-profile.md` from the
  visible pages only, and their private twins from every page plus the hidden categories;
- with `browse.visible_to_claude: false` every page is a hidden one.
Once `keepfold.browse.store.migrate` moved the site pages out of the vault, `write` saves them as
rows in the browsing store instead (`store.site_rows` reads them), a live read only the rows
of the sites its days hold, and makes only the CSVs and the profiles (from the rows), whose
site lines then carry no link.
A visible file never holds a host, title, search term, count or link that came from a hidden
item: led-by searches and co-visited sites are filtered by the same rule. Ids carry the
`browse-` prefix (ids are unique across kinds). Unchanged pages are never rewritten (a content
hash in `.keepfold/browse/sites.json`, next to the local LLM's cached output).
`deepen` is the local LLM's long, resumable pass: per site, most visits first, a category for
sites the table does not know, a one-line description, related sites and topic hubs; it can
move a site INTO a sensitive category, never out of one.

The code lives in the submodules: `site_keys` (which site a host is, keys and ids), `browse_lock`,
`day_counts` (the stored counts and caches), `recording` (`record`), `page_model` (`pages`: what
each page holds), `page_text` (the files' text), `page_write` (`write`) and `llm_pass` (`deepen`).
Callers and tests keep using `keepfold.browse.sites.X`: reading X gives the owner module's value,
and setting or deleting X changes the owner module (`keepfold.pkgforward`), so a patch on the
package reaches the code that reads the name.
"""

from typing import TYPE_CHECKING

from keepfold import pkgforward
from keepfold.browse.sites import (
    browse_lock,
    day_counts,
    llm_pass,
    page_model,
    page_text,
    page_write,
    recording,
    site_keys,
)

if TYPE_CHECKING:
    # Static view only: pkgforward.install copies these names in at run time.
    from .browse_lock import BUSY, LOCK, WAIT_S, busy, held  # noqa: F401
    from .day_counts import (  # noqa: F401
        _LEAN,
        CACHE,
        DAYS,
        VERDICTS,
        _days_store,
        _json_days,
        _lean,
        _load,
        _put_days,
        _rows,
        _save,
        days_gen,
        lean_days,
        load_cache,
        load_days,
        load_verdicts,
        stored_days,
    )
    from .llm_pass import (  # noqa: F401
        DESC_PROMPT,
        LLM_CANDIDATES,
        LLM_TITLES,
        SAVE_EVERY,
        VECTOR_BUDGET_S,
        _clean,
        _hubs,
        deepen,
        update_vectors,
    )
    from .page_model import Page, _deep, _shown, _sides, _valid_desc, pages  # noqa: F401
    from .page_text import (  # noqa: F401
        _OURS,
        CSV_PATH,
        DIR,
        HIDDEN,
        HIDDEN_CSV,
        HIDDEN_INDEX_ID,
        HIDDEN_PROFILE_ID,
        HIDDEN_SITES_DIR,
        INDEX_ID,
        PER_CATEGORY,
        PROFILE_ID,
        SITES_DIR,
        TOP_PAGES,
        TOP_RELATED,
        TOP_SEARCHES,
        TOP_SITES,
        WEEKDAYS,
        _csv,
        _day,
        _dur,
        _fm,
        _index_text,
        _ours,
        _page_text,
        _profile_text,
        on_disk,
    )
    from .page_write import PROGRESS_S, WRITE_CHUNK, write  # noqa: F401
    from .recording import CO_KEYS, LED_S, SESSION_GAP, record, save_days  # noqa: F401
    from .site_keys import (  # noqa: F401
        _HOSTS,
        _IP,
        LABELS,
        _h,
        _host_category,
        _key,
        _key_site,
        _split,
        _urls,
        host_of,
        page_id,
        site_category,
        site_of,
        url_host,
    )

pkgforward.install(
    __name__,
    (site_keys, browse_lock, day_counts, recording, page_model, page_text, page_write, llm_pass),
)
