"""The dashboard's data and its offline snapshot, as a package.

`build_data` folds the vault into the blob the app's home (keepfold.home) and the snapshot read;
`render_dash_snapshot` turns that blob into one self-contained page. Every name the old
single-file module had is re-exported here, so `from keepfold import dashboard` code is unchanged.

- `data`: the blob (`build_data`, `build`, `open_ids`) and its sections.
- `rows`: each shown note as a page row, and the brain lobe it sits in.
- `boards`: Home's boards (study, build, research) and a new vault's first steps.
- `mirror`: the Mind Mirror's chains of replaced lines and decisions.
- `guide`: the Help tab's text from the shipped files.
- `export`: the offline page (`render_dash_snapshot`), under a hash-only CSP.
- `files`: `index.md` and the backup of an old `dashboard.html`.
"""

from keepfold.dashboard.boards import (
    BUILD_KINDS,
    CODING_CLIENTS,
    CODING_LABELS,
    HOME_GROUPS,
    NEW_PAGES,
    RECENT_DAYS,
    RESEARCH_LABELS,
    STUDY_EVENTS,
    STUDY_KINDS,
    _label,
    get_started,
    home_layout,
    signals,
    studies,
)
from keepfold.dashboard.data import (
    ANSWER_CUT,
    ANSWER_LAST,
    ANSWER_MIN,
    EVIDENCE_SHOWN,
    ITEM_TYPE,
    MISTAKE_DAYS,
    SUGGEST_DAYS,
    SUGGESTED,
    WEEKS,
    YOU,
    _snapshot_parses,
    build,
    build_data,
    exam_suggestions,
    open_ids,
)
from keepfold.dashboard.export import (
    ASSETS,
    WEB,
    _escape_script,
    _inline_fonts,
    _render_snapshot,
    render_dash_snapshot,
    snapshot,
)
from keepfold.dashboard.files import retire_old, write_index
from keepfold.dashboard.guide import GLOSSARY, REPO, _help
from keepfold.dashboard.mirror import _file_day, changes
from keepfold.dashboard.rows import (
    BODY_MAX,
    CHATS,
    GROUP_TITLES,
    GROUPS,
    MEDIA,
    NO_HUB,
    SHOWN_PROPS,
    TRUNCATED,
    UNFILED,
    _facts,
    _mtime,
    _row,
    _title,
)

__all__ = [
    "ANSWER_CUT",
    "ANSWER_LAST",
    "ANSWER_MIN",
    "ASSETS",
    "BODY_MAX",
    "BUILD_KINDS",
    "CHATS",
    "CODING_CLIENTS",
    "CODING_LABELS",
    "EVIDENCE_SHOWN",
    "GLOSSARY",
    "GROUPS",
    "GROUP_TITLES",
    "HOME_GROUPS",
    "ITEM_TYPE",
    "MEDIA",
    "MISTAKE_DAYS",
    "NEW_PAGES",
    "NO_HUB",
    "RECENT_DAYS",
    "REPO",
    "RESEARCH_LABELS",
    "SHOWN_PROPS",
    "STUDY_EVENTS",
    "STUDY_KINDS",
    "SUGGESTED",
    "SUGGEST_DAYS",
    "TRUNCATED",
    "UNFILED",
    "WEB",
    "WEEKS",
    "YOU",
    "_escape_script",
    "_facts",
    "_file_day",
    "_help",
    "_inline_fonts",
    "_label",
    "_mtime",
    "_render_snapshot",
    "_row",
    "_snapshot_parses",
    "_title",
    "build",
    "build_data",
    "changes",
    "exam_suggestions",
    "get_started",
    "home_layout",
    "open_ids",
    "render_dash_snapshot",
    "retire_old",
    "signals",
    "snapshot",
    "studies",
    "write_index",
]
