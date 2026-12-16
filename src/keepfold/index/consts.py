"""The numbers, kinds and SQL fragments the search index reads.

Tunables are read as `consts.NAME`, so a test that sets `keepfold.index.NAME` reaches the code
that reads it.
"""

from keepfold.levels import GLYPH

GLYPHS = GLYPH  # mcp_server imports this name
NOTE_KINDS = (
    "concept",
    "area",
    "domain",
    "mistake",
    "problem",
    "assessment",
    "application",
    "resource",
    "note",
    "project",
    "decision",
    "journal",
    "loop",
    "track",
)
STATE_KINDS = ("due", "weak", "ready")
SNAPSHOT = ".keepfold/index-snapshot.json"  # parsed notes keyed by (mtime_ns, size); JSON only
SNAPSHOT_SCHEMA = 1
SNAPSHOT_MIN = 50  # a refresh that parsed at least this many files saves the snapshot
MAX_HITS = 8
SNIPPET = 120
TIE_SPARE = 16  # rows a ranked query asks for beyond its limit, to settle a tie among them
TIE_WIDE = 4096  # matches `_tied` ranks without their text, to settle a wider tie
READ_CAP_CHARS = 1200 * 4  # ~1.2k tokens at chars/4
TRUNCATED = "\n[truncated]"
WINDOW_MIN = 200  # keepfold_read(window=): the smallest window, in characters
OUTLINE = 8  # headings a cut read lists of the rest
# BM25 column weights (id, kind, title, aliases, headings, body): an alias is a name like the
# title (R13d), so it weighs the same; then hnames and hbody, the Han bigrams of the names and of
# the rest (textnorm.han_text, empty for pages without Han), weighted like their twins; last the
# frontmatter `summary`, weighted like the body (3, like headings, lost a lifecycle question);
# its Han bigrams and phonetic shadow ride in hbody and phon's body
BM25 = "bm25(fts, 0, 0, 10, 10, 3, 1, 10, 1, 1)"
# SEARCH3b: the phonetic shadow of fts (translit.columns), its row sharing the fts rowid: the
# Latin skeletons of a page's Devanagari and Malayalam words in its names and body, and of its
# Latin names. A Latin query searches PHON_SCRIPT only, so English never counts twice.
# SEARCH5: `phw` holds the skeletons of its other Latin words, in a table of its own so phon's
# BM25 lengths stay as they were; a Latin word searches it (and `latin`) only when fts lacks it.
PHON_BM25 = "bm25(phon, 0, 10, 1, 10)"
PHW_BM25 = "bm25(phw)"
PHON_SCRIPT = "{names body}"
SNIP_MARK = "\x01"  # opens a matched word in a body snippet; none: the match was not in the body
SNIP = f"snippet(fts, 5, '{SNIP_MARK}', '\x02', '…', 16)"


__all__ = (
    "GLYPHS",
    "NOTE_KINDS",
    "STATE_KINDS",
    "SNAPSHOT",
    "SNAPSHOT_SCHEMA",
    "SNAPSHOT_MIN",
    "MAX_HITS",
    "SNIPPET",
    "TIE_SPARE",
    "TIE_WIDE",
    "READ_CAP_CHARS",
    "TRUNCATED",
    "WINDOW_MIN",
    "OUTLINE",
    "BM25",
    "PHON_BM25",
    "PHW_BM25",
    "PHON_SCRIPT",
    "SNIP_MARK",
    "SNIP",
)
