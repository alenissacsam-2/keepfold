"""The numbers and codes the index store reads: batch sizes, thresholds, page states.

Every tunable lives here and is read as `consts.NAME`, so a test (or `scripts/bench_scale.py`)
that sets `keepfold.index_store.NAME` reaches the code that reads it.
"""

FORMAT = 1
SQLITE_MIN = (3, 43, 0)  # contentless_delete
DB_FILE = "index.db"
RACY_NS = 2_000_000_000  # git's racily-clean rule: a stat this close to the scan may hide an edit
BATCH = 500  # pages a bulk sync commits at once (each page still lands whole)
PARALLEL_MIN = 500  # pages to (re)parse before a sync uses worker processes (tests lower it)
GONE_KEEP = 10_000  # tombstones kept for other processes
MMAP_BYTES = 1 << 30  # reads of the file map it (no copy per page): a broad match reads thousands
OPEN, PRIVATE, HIDDEN = 0, 1, 2  # pages.state: text kept, own `private: true`, hidden by a parent
DROPPED = -1  # a pending row-map change: the page is gone
FLAGGING_KINDS = ("domain", "area", "concept")  # with their own `private: true` they hide a subtree
HIDING_KINDS = ("domain", "area", "concept", "mistake")  # their pages decide planner.hidden
BG_SCAN_PAGES = 20_000  # open pages from which a thread, not a tool call, scans for outside edits
SCAN_IDLE_X = 10  # the thread waits this many times its last scan's time before the next one
SCAN_FLOOR_S = 0.05  # and never scans more often than this (tests set the server's RESCAN_S to 0)
CHECK_DELAY_S = 60  # quick_check starts this long after the file opened (never inside a first call)
CHECK_EVERY_S = 86_400  # and at most once a day per store (the `checked` stamp)
WAL_CAP = 64 << 20  # the scan thread's idle step truncates a WAL bigger than this
# Older `index_cols.FOLDS` stamps whose `derive` made the very same rows as the code now: a change
# to the source text (a formatter, a comment, `re.I` to `re.IGNORECASE`) moves the hash, not the
# rows, and a store stamped by one of these is current, not re-derived (a 200k-page vault takes
# minutes, and a find waits for each batch). Add the old hash here (not in index_cols, whose text
# is hashed) in the commit that makes such an edit; a change that alters a row never goes here.
FOLDS_SAME = frozenset(
    {
        "b7778e345880df32",  # main before the style pass
        "86964b19082f0f91",  # main before batch 2o (comment edits only, same AST)
        "0e7594f133972b33",  # train8 before language packs joined the hash (no reader yet)
        "93decce98abb6c80",  # main before E-TIME arm D and the Meitei range fix (same rows)
        "99ed268f9bc377b8",  # E-TIME arm code alone (same rows)
        "ec1544afe5be39ee",  # the Meitei range fix alone (same rows)
        "cf23b9d88780479c",  # before READ5 split textnorm.normalize_for_search (same rows)
        "6da4762de5b28765",  # E-TIME arms B-D (fb3382ea) reverted; arm A rows identical (same rows)
        "6a467bce86d79d05",  # before loanwords.py joined the hash (same rows, list unchanged)
        "232c7f4ed1a602b2",  # before langpack.py and pack markers/scripts joined (same rows)
    }
)
LAZY_ABOVE = 200_000  # pages above which `rows()` holds no body (config index.lazy_bodies_above)
BODY_MEMO_MAX = 32  # pages whose body the last find's winners left in `IndexStore.body`'s memo
BODY_MEMO_BYTES = 2 << 20  # and the text they may hold together


__all__ = (
    "FORMAT",
    "SQLITE_MIN",
    "DB_FILE",
    "RACY_NS",
    "BATCH",
    "PARALLEL_MIN",
    "GONE_KEEP",
    "MMAP_BYTES",
    "OPEN",
    "PRIVATE",
    "HIDDEN",
    "DROPPED",
    "FLAGGING_KINDS",
    "HIDING_KINDS",
    "BG_SCAN_PAGES",
    "SCAN_IDLE_X",
    "SCAN_FLOOR_S",
    "CHECK_DELAY_S",
    "CHECK_EVERY_S",
    "WAL_CAP",
    "FOLDS_SAME",
    "LAZY_ABOVE",
    "BODY_MEMO_MAX",
    "BODY_MEMO_BYTES",
)
