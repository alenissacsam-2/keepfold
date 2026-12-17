"""The SQL of the store: tables, the FTS5 search tables, the view they read, their column names."""

from __future__ import annotations

import sqlite3

from keepfold import index_cols

_FTS_COLS = ("id", "kind", *index_cols.FTS_COLUMNS)
_VIEW_COLS = ("rowid", *_FTS_COLS)


def _derived_sql(s: str = "") -> str:
    """`derived` and the view `fts` reads, under the suffix `s` ("_new": the tables of a folds
    rebuild in batches, built beside the served ones)."""
    return f"""CREATE TABLE derived{s}(
  rowid INTEGER PRIMARY KEY,
  title TEXT, aliases TEXT, headings TEXT, body TEXT, summary TEXT, hnames TEXT, hbody TEXT);
CREATE VIEW fts_v{s}(rowid, id, kind, title, aliases, headings, body, hnames, hbody, summary) AS
  SELECT p.rowid, p.id, p.kind,
         coalesce(d.title, p.title), coalesce(d.aliases, p.aliases),
         coalesce(d.headings, p.headings), coalesce(d.body, p.body),
         d.hnames, d.hbody, coalesce(d.summary, p.summary)
  FROM pages p LEFT JOIN derived{s} d ON d.rowid = p.rowid WHERE p.state = 0;
"""


def _tables() -> str:
    return f"""
CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT NOT NULL);
CREATE TABLE pages(
  rowid INTEGER PRIMARY KEY, id TEXT NOT NULL UNIQUE, rel TEXT NOT NULL UNIQUE,
  kind TEXT NOT NULL, mtime_ns INTEGER NOT NULL, size INTEGER NOT NULL, hash BLOB,
  confirmed INTEGER NOT NULL, state INTEGER NOT NULL,
  title TEXT, aliases TEXT, headings TEXT, summary TEXT, body TEXT, fields TEXT,
  parent TEXT, domain TEXT, pscope TEXT, mconcepts TEXT,
  flags INTEGER NOT NULL, gen INTEGER NOT NULL);
CREATE INDEX pages_gen ON pages(gen);
CREATE INDEX pages_state ON pages(state) WHERE state <> 0;
CREATE INDEX pages_flags ON pages(flags) WHERE flags <> 0;
CREATE INDEX pages_mistake ON pages(kind) WHERE kind = 'mistake';
CREATE INDEX pages_pscope ON pages(pscope) WHERE pscope IS NOT NULL;
CREATE INDEX pages_stat ON pages(rel, id, mtime_ns, size, confirmed);
{_derived_sql()}CREATE TABLE nodes(id TEXT PRIMARY KEY, kind TEXT, title TEXT);
CREATE TABLE edges(src TEXT, dst TEXT, type TEXT);
CREATE INDEX edges_src ON edges(src);
CREATE INDEX edges_dst ON edges(dst);
CREATE TABLE gone(id TEXT NOT NULL, gen INTEGER NOT NULL);
CREATE INDEX gone_gen ON gone(gen);
"""


TABLES = _tables()
# The name keys of the graph (keepfold.graph). Apart from TABLES: a file made before it
# gets it at open (`_add_graph`), with no FORMAT bump, so no user's index is built again
GRAPH_TABLES = """
CREATE TABLE IF NOT EXISTS ment(key TEXT NOT NULL, src TEXT NOT NULL, PRIMARY KEY (key, src))
  WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS ment_src ON ment(src);
"""


def _fts_tables(s: str = "") -> str:
    """The three search tables under the suffix `s` (`content=` always names the served view
    `fts_v`, which a rebuild's new tables take over at the swap). No FTS5 secure-delete on the
    contentless_delete tables: SQLite never applied it there and 3.55 rejects it; `scrub`'s
    `optimize` clears their deleted rows."""
    return f"""
CREATE VIRTUAL TABLE fts{s} USING fts5(id UNINDEXED, kind UNINDEXED, title, aliases, headings,
  body, hnames, hbody, summary, content='fts_v', content_rowid='rowid',
  tokenize="{index_cols.FTS_TOKENIZE}");
INSERT INTO fts{s}(fts{s}, rank) VALUES('secure-delete', 1);
CREATE VIRTUAL TABLE phon{s} USING fts5(id UNINDEXED, names, body, latin,
  content='', contentless_delete=1, tokenize="{index_cols.PHON_TOKENIZE}");
CREATE VIRTUAL TABLE phw{s} USING fts5(id UNINDEXED, words,
  content='', contentless_delete=1, tokenize="{index_cols.PHW_TOKENIZE}");
"""


FTS_TABLES = _fts_tables()
DROP_FTS = "DROP TABLE IF EXISTS fts; DROP TABLE IF EXISTS phon; DROP TABLE IF EXISTS phw;"
NEW = "_new"  # the suffix of the tables a folds rebuild in batches builds beside the served ones

SHAPED = ("derived", "fts", "phon", "phw", "fts_v")  # what the queries read column by column


def _shape(db: sqlite3.Connection) -> dict[str, list[str]]:
    return {t: [r[1] for r in db.execute(f"PRAGMA table_info({t})")] for t in SHAPED}


def run_statements(db: sqlite3.Connection, sql: str) -> None:
    """Run a script one statement at a time: `;` at the end of a line ends one."""
    for stmt in sql.split(";\n"):
        if stmt.strip():
            db.execute(stmt)


def _code_shape() -> dict[str, list[str]]:
    """The column names this code's schema gives `SHAPED` (a scratch database in memory)."""
    db = sqlite3.connect(":memory:")
    try:
        for text in (_tables(), _fts_tables()):
            run_statements(db, text)
        return _shape(db)
    finally:
        db.close()


__all__ = (
    "_FTS_COLS",
    "_VIEW_COLS",
    "_derived_sql",
    "_tables",
    "TABLES",
    "GRAPH_TABLES",
    "_fts_tables",
    "FTS_TABLES",
    "DROP_FTS",
    "NEW",
    "SHAPED",
    "_shape",
    "run_statements",
    "_code_shape",
)
