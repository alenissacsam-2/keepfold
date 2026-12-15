"""R45 C2: the connector item store (D4 to D6). Unit tests; the property tests are in
test_conn_props.py. No network, no model (vectors are made up), a fake clock."""

from __future__ import annotations

import os
import random
import sqlite3
import time
from datetime import timedelta

import conn_kit
import numpy as np
import pytest
from keepfold_business import conn, conn_store
from keepfold_business.conn_store import ConnStore

CID = "gh"
STALE = timedelta(minutes=60)
U1, U2, U3 = (conn.principal(CID, "u", f"{n}") for n in (1, 2, 3))
G1 = conn.principal(CID, "g", "eng")


CLOCK = conn_kit.Clock()  # one fixed time for every test that does not move it


def make(tmp_path, kind="fake", clock=None) -> tuple[ConnStore, conn_kit.Clock]:
    clock = clock or conn_kit.Clock()
    return ConnStore.writer(tmp_path, CID, kind, clock), clock


def item(
    key,
    scope="repo:1",
    title="t",
    body="b",
    origin="member",
    kind="issue",
    url="https://x/1",
    updated="2026-12-01T00:00:00Z",
):
    return conn.ItemText(key, scope, kind, title, body, url, "someone", origin, updated)


def ids(hits):
    return [h["iid"] for h in hits]


def seen(s, mine, q="alpha", **kw):
    return set(ids(s.search(mine, q, stale_after=STALE, limit=200, **kw)))


def open_scope(s, scope="repo:1", readers=(U1,), public=False, at=None):
    s.set_acl(scope, readers, public, at=at)


# ---- shape, pragmas, folder --------------------------------------------------------------------


def test_schema_meta_and_pragmas(tmp_path):
    s, _ = make(tmp_path)
    meta = dict(s._db.execute("SELECT k, v FROM meta"))
    assert meta["format"] == conn_store.FORMAT and meta["cid"] == CID and meta["kind"] == "fake"
    assert meta["tokenizer"] == conn_store.index_cols.FTS_TOKENIZE
    assert s._db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert s._db.execute("PRAGMA secure_delete").fetchone()[0] == 1
    assert s._db.execute("PRAGMA synchronous").fetchone()[0] == 1  # NORMAL
    assert s._db.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
    tables = {r[0] for r in s._db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {
        "meta",
        "scopes",
        "acls",
        "readers",
        "items",
        "fts",
        "ext_members",
        "cursors",
        "runs",
        "gone",
    } <= tables
    assert s.check() == []


def test_folder_made_and_mode_700_where_supported(tmp_path):
    s, _ = make(tmp_path)
    assert s.dir == tmp_path / "connectors" / CID and s.path.is_file()
    if os.name == "posix":
        assert (s.dir.stat().st_mode & 0o777) == 0o700
        assert (s.dir.parent.stat().st_mode & 0o777) == 0o700


@pytest.mark.parametrize("cid", ["../x", "a/b", "", "A", "x" * 40, "-a"])
def test_a_bad_connector_id_never_makes_a_path(tmp_path, cid):
    with pytest.raises(ValueError):
        ConnStore.writer(tmp_path, cid, "fake")
    assert ConnStore.reader(tmp_path, cid) is None
    assert not (tmp_path / "connectors").exists() or not list((tmp_path / "connectors").glob("*"))


def test_reader_never_creates_and_cannot_write(tmp_path):
    assert ConnStore.reader(tmp_path, CID, clock=CLOCK) is None
    assert not (tmp_path / "connectors").exists()
    s, _ = make(tmp_path)
    r = ConnStore.reader(tmp_path, CID, clock=CLOCK)
    assert r is not None
    with pytest.raises(sqlite3.OperationalError):
        r._db.execute("DELETE FROM items")
    with pytest.raises(conn_store.StoreError):
        with r.batch():
            pass


def test_reader_refuses_another_connectors_file(tmp_path):
    make(tmp_path)
    (tmp_path / "connectors" / "other").mkdir()
    (tmp_path / "connectors" / "other" / "store.db").write_bytes(
        (tmp_path / "connectors" / CID / "store.db").read_bytes()
    )
    assert ConnStore.reader(tmp_path, "other") is None  # its meta says gh


# ---- visibility (D5, D6) -----------------------------------------------------------------------


def test_unknown_scope_is_invisible_until_an_acl_lands(tmp_path):
    s, _ = make(tmp_path)
    iid, how = s.put_item(item("k1", body="alpha beta"), 1)
    assert how == "new"
    assert s.scopes()[0]["state"] == "unknown"
    assert seen(s, [U1]) == set()
    assert s.read([U1], iid, stale_after=STALE) is None
    open_scope(s)
    assert seen(s, [U1]) == {iid}
    assert s.read([U1], iid, stale_after=STALE)["text"] == "alpha beta"


def test_only_a_reader_sees_it_and_public_is_for_everyone(tmp_path):
    s, _ = make(tmp_path)
    a, _ = s.put_item(item("k1", "repo:1", body="alpha"), 1)
    b, _ = s.put_item(item("k2", "repo:2", body="alpha"), 1)
    open_scope(s, "repo:1", [U1])
    open_scope(s, "repo:2", ["*"], public=True)
    assert seen(s, [U1]) == {a, b}
    assert seen(s, [U2]) == {b}
    assert seen(s, []) == {b}
    assert s.read([U2], a, stale_after=STALE) is None  # forbidden = missing
    assert s.read([U2], "i-" + "0" * 26, stale_after=STALE) is None


def test_foreign_and_keepfold_principals_in_the_caller_set_grant_nothing(tmp_path):
    s, _ = make(tmp_path)
    a, _ = s.put_item(item("k1", body="alpha"), 1)
    open_scope(s, "repo:1", [U1])
    mine = ["u-01ARZ3NDEKTSV4RRFFQ69G5FAV", "g-xyz", "c:other:u:1", "oidc:https://x|1", "*"]
    assert seen(s, mine) == set()
    assert seen(s, mine + [U1]) == {a}


def test_group_closure_gives_access_one_step(tmp_path):
    s, _ = make(tmp_path)
    a, _ = s.put_item(item("k1", body="alpha"), 1)
    open_scope(s, "repo:1", [G1])
    assert seen(s, [U1]) == set()
    s.set_members([(G1, U1)])
    assert seen(s, [U1]) == {a} and seen(s, [U2]) == set()
    s.set_members([])
    assert seen(s, [U1]) == set()


def test_set_members_refuses_foreign_or_misshapen_pairs_and_writes_nothing(tmp_path):
    s, _ = make(tmp_path)
    s.set_members([(G1, U1)])
    for bad in ([("c:other:g:x", U1)], [(G1, G1)], [(U1, U1)], [(G1, "*")], [("x", "y")]):
        with pytest.raises(ValueError):
            s.set_members([(G1, U2), *bad])
    assert s._db.execute("SELECT grp, member FROM ext_members").fetchall() == [(G1, U1)]


def test_stale_scope_is_invisible_and_a_failed_pass_keeps_the_acl_until_the_bound(tmp_path):
    s, clock = make(tmp_path)
    a, _ = s.put_item(item("k1", body="alpha"), 1)
    open_scope(s)
    clock.advance(minutes=59)
    s.fail_scope("repo:1", "http_502")
    assert seen(s, [U1]) == {a}  # a transient failure does not blank search
    clock.advance(minutes=2)
    s.fail_scope("repo:1", "http_502")
    assert seen(s, [U1]) == set()  # past the bound
    assert s.counts(STALE)["stale"] == 1
    assert s.confirm("repo:1")  # a later good pass (a 304) brings it back
    assert seen(s, [U1]) == {a}
    row = s.scopes()[0]
    assert row["fails"] == 0 and row["err"] is None


def test_bound_is_exact(tmp_path):
    s, clock = make(tmp_path)
    s.put_item(item("k1", body="alpha"), 1)
    open_scope(s)
    clock.advance(minutes=60)  # verified_at == fresh_after: still inside
    assert len(seen(s, [U1])) == 1
    clock.advance(microseconds=1)
    assert seen(s, [U1]) == set()


def test_confirm_does_nothing_for_unknown_or_gone(tmp_path):
    s, _ = make(tmp_path)
    s.ensure_scope("repo:1")
    assert not s.confirm("repo:1") and not s.confirm("repo:nope")
    open_scope(s)
    s.gone_scope("repo:1")
    assert not s.confirm("repo:1")


def test_fail_scope_takes_a_word_never_text(tmp_path):
    s, _ = make(tmp_path)
    s.ensure_scope("repo:1")
    s.fail_scope("repo:1", "secret token ghp_abc / text")
    assert s.scopes()[0]["err"] == "error"
    s.fail_scope("repo:1", "rate_limit")
    assert s.scopes()[0]["err"] == "rate_limit" and s.scopes()[0]["fails"] == 2


def test_gone_scope_deletes_items_hides_and_a_listing_reconciles(tmp_path):
    s, _ = make(tmp_path)
    a, _ = s.put_item(item("k1", "repo:1", body="alpha zebra"), 1)
    b, _ = s.put_item(item("k2", "repo:2", body="alpha"), 1)
    open_scope(s, "repo:1")
    open_scope(s, "repo:2")
    assert s.reconcile_scopes(["repo:2", "repo:3"]) == (1, 1)  # repo:3 new, repo:1 gone
    states = {r["ext"]: r["state"] for r in s.scopes()}
    assert states == {"repo:1": "gone", "repo:2": "ok", "repo:3": "unknown"}
    assert seen(s, [U1]) == {b}
    assert seen(s, [U1], "zebra") == set()
    assert s.key_of(a) is None and s.was_gone("k1")
    assert s.check() == []
    assert s.reconcile_scopes(["repo:2", "repo:3"]) == (0, 0)
    # listed again (access restored): back to unknown, due for a check, hidden until verified
    assert s.reconcile_scopes(["repo:1", "repo:2", "repo:3"]) == (1, 0)
    assert {r["ext"]: r["state"] for r in s.scopes()}["repo:1"] == "unknown"
    assert "repo:1" in s.scopes_due(timedelta(minutes=10))
    c, _ = s.put_item(item("k3", "repo:1", body="alpha zebra"), 2)
    assert seen(s, [U1], "zebra") == set()
    open_scope(s, "repo:1")
    assert seen(s, [U1], "zebra") == {c}


def test_acl_swap_is_whole_and_unused_acls_are_collected(tmp_path):
    s, _ = make(tmp_path)
    a, _ = s.put_item(item("k1", body="alpha"), 1)
    open_scope(s, readers=[U1, U2])
    open_scope(s, readers=[U3])
    assert seen(s, [U1]) == set() and seen(s, [U3]) == {a}
    assert s._db.execute("SELECT count(*) FROM acls").fetchone()[0] == 1
    assert s._db.execute("SELECT principal FROM readers").fetchall() == [(U3,)]
    open_scope(s, "repo:2", readers=[U3])  # the same set shares one acl row
    assert s._db.execute("SELECT count(*) FROM acls").fetchone()[0] == 1


def test_an_empty_acl_is_a_complete_acl_nobody_reads(tmp_path):
    s, _ = make(tmp_path)
    s.put_item(item("k1", body="alpha"), 1)
    open_scope(s, readers=[])
    assert seen(s, [U1, "*"]) == set() and s.scopes()[0]["state"] == "ok"


@pytest.mark.parametrize(
    "bad",
    [
        "*",
        "c:other:u:1",
        "u-01ARZ3NDEKTSV4RRFFQ69G5FAV",
        "",
        "c:gh:x:1",
        "c:gh:u:",
        "c:gh:u:a:b",
        "C:gh:u:1",
        7,
    ],
)
def test_writer_refuses_star_on_private_and_foreign_principals(tmp_path, bad):
    s, _ = make(tmp_path)
    a, _ = s.put_item(item("k1", body="alpha"), 1)
    open_scope(s, readers=[U1])
    before = s._db.execute("SELECT acl, verified_at FROM scopes").fetchall()
    with pytest.raises((ValueError, TypeError)):
        s.set_acl("repo:1", [U2, bad], False)
    assert s._db.execute("SELECT acl, verified_at FROM scopes").fetchall() == before
    assert seen(s, [U1]) == {a} and seen(s, [U2]) == set()


def test_star_is_accepted_only_for_a_public_scope(tmp_path):
    s, _ = make(tmp_path)
    a, _ = s.put_item(item("k1", body="alpha"), 1)
    s.set_acl("repo:1", ["*", U1], True)
    assert seen(s, []) == {a}


# ---- one statement, the join inside (D5) --------------------------------------------------------


class _Log(list):
    """The statements a connection ran, minus FTS5's own internal ones (its shadow tables, and the
    `PRAGMA 'main'.data_version` newer SQLite builds' FTS5 runs to check its cache)."""

    def add(self, sql):
        if (
            not sql.startswith("--")
            and "'main'.'fts_" not in sql
            and sql != "PRAGMA 'main'.data_version"
        ):
            self.append(sql)


def _trace(s):
    log = _Log()
    s._db.set_trace_callback(log.add)
    return log


def test_search_and_read_are_one_statement_with_the_principal_join(tmp_path):
    w, _ = make(tmp_path)
    a, _ = w.put_item(item("k1", body="alpha"), 1)
    open_scope(w)
    r = ConnStore.reader(tmp_path, CID, clock=CLOCK)
    log = _trace(r)
    assert ids(r.search([U1], "alpha", stale_after=STALE)) == [a]
    assert len(log) == 1
    for needle in (
        "json_each",
        "JOIN readers",
        "ext_members",
        "s.state = 'ok'",
        "s.verified_at >=",
        "s.acl IN (SELECT acl FROM ok)",
        "MATCH",
    ):
        assert needle in log[0] or needle.replace("JOIN readers", "FROM readers") in log[0]
    log.clear()
    assert r.read([U1], a, stale_after=STALE)["title"] == "t"
    assert len(log) == 1 and "readers" in log[0] and "json_each" in log[0]
    assert "s.state = 'ok'" in log[0] and "s.verified_at >=" in log[0]
    log.clear()
    assert r.read([U2], a, stale_after=STALE) is None
    assert len(log) == 1


def test_the_caller_set_is_bound_never_formatted_into_the_sql(tmp_path):
    w, _ = make(tmp_path)
    w.put_item(item("k1", body="alpha"), 1)
    open_scope(w)
    r = ConnStore.reader(tmp_path, CID, clock=CLOCK)
    evil = "c:gh:u:1'); DROP TABLE items;--"  # not a valid principal: dropped, never run
    assert r.search([evil], "alpha", stale_after=STALE) == []
    # words, never syntax: the AND form finds nothing, the any-word fallback finds only "alpha"
    assert len(r.search([U1], 'alpha" ; DROP "', stale_after=STALE)) == 1
    assert r._db.execute("SELECT count(*) FROM items").fetchone()[0] == 1


def test_recall_masks_before_scoring_and_fetches_through_the_join(tmp_path):
    w, _ = make(tmp_path)
    d = 8
    rng = np.random.default_rng(1)
    q = rng.normal(size=d).astype(np.float32)
    q /= np.linalg.norm(q)
    mine_ok, forbidden = [], []
    for i in range(40):  # forbidden items are the nearest of all
        scope = "repo:ok" if i % 2 else "repo:no"
        iid, _ = w.put_item(item(f"k{i}", scope, title=f"t{i}", body="alpha"), 1)
        v = q * (1.0 if scope == "repo:no" else 0.2) + rng.normal(size=d).astype(np.float32) * 0.05
        v = (v / np.linalg.norm(v)).astype(np.float32)
        (forbidden if scope == "repo:no" else mine_ok).append(iid)
        w.put_vectors(
            d,
            {
                iid: (
                    w._q("SELECT hash FROM items WHERE iid = ?", (iid,))[0][0].hex(),
                    True,
                    np.array([0], np.int32),
                    v[None, :],
                )
            },
        )
    open_scope(w, "repo:ok", [U1])
    open_scope(w, "repo:no", [U2])
    r = ConnStore.reader(tmp_path, CID, clock=CLOCK)
    log = _trace(r)
    got = ids(r.recall([U1], q, stale_after=STALE, limit=5))
    assert len(got) == 5 and set(got) <= set(mine_ok)  # no forbidden neighbour took a place
    sel = [x for x in log if "title" in x]
    assert sel and all("readers" in x and "s.verified_at" in x for x in sel)
    assert len([x for x in log if "readers" in x]) == 2  # sids, then the hits
    assert set(ids(r.recall([U2], q, stale_after=STALE, limit=100))) == set(forbidden)
    assert r.recall([], q, stale_after=STALE) == []
    assert "score" not in r.recall([U1], q, stale_after=STALE)[0]


def test_recall_drops_an_item_under_the_cosine_floor(tmp_path):
    w, _ = make(tmp_path)
    near, _ = w.put_item(item("k1", body="alpha"), 1)
    far, _ = w.put_item(item("k2", body="beta"), 1)
    for iid, v in ((near, [1, 0, 0, 0]), (far, [0.3, 0.954, 0, 0])):
        w.put_vectors(
            4,
            {
                iid: (
                    w._q("SELECT hash FROM items WHERE iid = ?", (iid,))[0][0].hex(),
                    True,
                    np.array([0], np.int32),
                    np.array([v], np.float32),
                )
            },
        )
    open_scope(w)
    q = np.array([1, 0, 0, 0], np.float32)
    assert ids(w.recall([U1], q, stale_after=STALE)) == [near, far]  # no floor: every item ranks
    assert ids(w.recall([U1], q, stale_after=STALE, floor=0.62)) == [near]
    assert w.recall([U1], -q, stale_after=STALE, floor=0.62) == []  # nothing near: nothing back


def test_recall_hides_a_stale_scope_and_a_deleted_item(tmp_path):
    w, clock = make(tmp_path)
    d = 4
    v = np.array([[1, 0, 0, 0]], np.float32)
    iid, _ = w.put_item(item("k1", body="alpha"), 1)
    w.put_vectors(
        d, {iid: (w._q("SELECT hash FROM items")[0][0].hex(), True, np.array([0], np.int32), v)}
    )
    open_scope(w)
    r = ConnStore.reader(tmp_path, CID, clock=clock)
    assert ids(r.recall([U1], v[0], stale_after=STALE)) == [iid]
    clock.advance(minutes=61)
    assert r.recall([U1], v[0], stale_after=STALE) == []
    w.confirm("repo:1")
    assert ids(r.recall([U1], v[0], stale_after=STALE)) == [iid]
    assert w.delete_item("k1")
    assert r.recall([U1], v[0], stale_after=STALE) == []
    assert w._vecs().execute("SELECT count(*) FROM vecs").fetchone()[0] == 0  # vector row went


def test_recall_with_no_vectors_or_a_wrong_dim_or_a_bad_query_is_empty(tmp_path):
    w, _ = make(tmp_path)
    iid, _ = w.put_item(item("k1", body="alpha"), 1)
    open_scope(w)
    q = np.ones(4, np.float32)
    assert w.recall([U1], q, stale_after=STALE) == []  # no vectors.db yet
    w.put_vectors(
        4,
        {
            iid: (
                w._q("SELECT hash FROM items")[0][0].hex(),
                True,
                np.array([0], np.int32),
                q[None, :],
            )
        },
    )
    assert len(w.recall([U1], q, stale_after=STALE)) == 1
    assert w.recall([U1], np.ones(5, np.float32), stale_after=STALE) == []
    for bad in (np.zeros(4), np.array([np.nan] * 4), np.ones((2, 2)), []):
        assert w.recall([U1], bad, stale_after=STALE) == []


def test_embed_queue_and_stale_vectors(tmp_path):
    w, _ = make(tmp_path)
    iid, _ = w.put_item(item("k1", title="T", body="alpha"), 1)
    ((i, man, text),) = w.embed_queue()
    assert i == iid and text == "T\nalpha"
    v = (man, True, np.array([0], np.int32), np.ones((1, 4), np.float32))
    assert w.put_vectors(4, {iid: v}) == 1
    assert w.embed_queue() == []
    w.put_item(item("k1", title="T", body="alpha two"), 2)  # edited: the vector is stale
    assert [x[0] for x in w.embed_queue()] == [iid]
    assert w.put_vectors(4, {iid: v}) == 0  # the old manifest is refused
    assert w.put_vectors(4, {"i-" + "1" * 26: v}) == 0  # an unknown id too
    open_scope(w)  # the old vector (of words edited out) is never scored, the new one is
    assert w.recall([U1], np.ones(4, np.float32), stale_after=STALE) == []
    ((_, man2, _),) = w.embed_queue()
    assert w.put_vectors(4, {iid: (man2, *v[1:])}) == 1
    assert ids(w.recall([U1], np.ones(4, np.float32), stale_after=STALE)) == [iid]


# ---- items --------------------------------------------------------------------------------------


def test_put_item_new_changed_same_and_stable_iid(tmp_path):
    s, _ = make(tmp_path)
    a, how = s.put_item(item("k1", body="alpha one"), 1)
    assert how == "new" and conn.IID_RE.fullmatch(a)
    assert s.put_item(item("k1", body="alpha one"), 2) == (a, "same")
    assert s._q("SELECT seen FROM items")[0][0] == 2
    assert s.put_item(item("k1", body="alpha two"), 3) == (a, "changed")
    open_scope(s)
    assert seen(s, [U1], "two") == {a} and seen(s, [U1], "one") == set()  # fts follows the edit
    assert s.check() == []


def test_an_item_moves_between_scopes_and_follows_the_new_acl(tmp_path):
    s, _ = make(tmp_path)
    a, _ = s.put_item(item("k1", "repo:1", body="alpha"), 1)
    open_scope(s, "repo:1", [U1])
    open_scope(s, "repo:2", [U2])
    s.put_item(item("k1", "repo:2", body="alpha"), 2)  # a transfer
    assert seen(s, [U1]) == set() and seen(s, [U2]) == {a}


def test_text_is_cleaned_and_capped(tmp_path):
    s, _ = make(tmp_path)
    nasty = "al\x00pha\x07 ‮gnirts‬\r\nline\tx é"
    a, _ = s.put_item(
        item(
            "k1",
            title=nasty + "T" * 600,
            body=nasty,
            url="javascript:alert(1)",
            origin="admin",
            updated="not a time",
        ),
        1,
    )
    open_scope(s)
    r = s.read([U1], a, stale_after=STALE)
    assert "\x00" not in r["title"] and "\x07" not in r["text"] and "‮" not in r["text"]
    assert len(r["title"]) <= conn_store.TITLE_CAP
    assert "\n" in r["text"] and "\t" in r["text"] and "é" in r["text"]  # NFC
    assert r["url"] is None and r["origin"] == "external"
    assert r["updated"].endswith("Z") and r["updated"] >= "2026"  # fell back to fetch time
    big = "word " * 80_000  # 400 KB
    b, _ = s.put_item(item("k2", body=big), 1)
    r = s.read([U1], b, stale_after=STALE)
    assert r["cut"] is True and len(r["text"].encode()) <= conn_store.BODY_CAP
    c, _ = s.put_item(item("k3", body="é" * 200_000), 1)  # 400 KB in 200 K characters
    r = s.read([U1], c, stale_after=STALE)
    assert r["cut"] is True and len(r["text"].encode()) <= conn_store.BODY_CAP
    r = s.read([U1], s.put_item(item("k4", body="short"), 1)[0], stale_after=STALE)
    assert r["cut"] is False


@pytest.mark.parametrize(
    "field,value",
    [
        ("key", "bad key"),
        ("key", ""),
        ("key", "a'b"),
        ("key", "x" * 300),
        ("scope", "re po"),
        ("scope", ""),
        ("kind", "Issue"),
        ("kind", ""),
        ("kind", "a b"),
        ("kind", None),
        ("key", None),
    ],
)
def test_put_item_checks_key_scope_and_kind_before_any_sql(tmp_path, field, value):
    s, _ = make(tmp_path)
    kw = {"key": "k1", "scope": "repo:1", "kind": "issue"}
    kw[field] = value
    with pytest.raises(ValueError):
        s.put_item(
            conn.ItemText(kw["key"], kw["scope"], kw["kind"], "t", "b", "", "", "member", ""), 1
        )
    assert s.item_count() == 0 and s.scopes() == []


def test_fts_metacharacters_in_text_are_just_text(tmp_path):
    s, _ = make(tmp_path)
    a, _ = s.put_item(item("k1", title='x" OR NEAR(', body='alpha "quoted" -dash * ^col:'), 1)
    open_scope(s)
    assert seen(s, [U1]) == {a} and s.check() == []


def test_batch_commits_items_and_cursor_together_or_not_at_all(tmp_path):
    s, _ = make(tmp_path)
    with pytest.raises(RuntimeError):
        with s.batch():
            s.put_item(item("k1", body="alpha"), 1)
            s.set_cursor("changes", "c1", 1)
            raise RuntimeError
    assert s.item_count() == 0 and s.get_cursor("changes") is None and s.scopes() == []
    with s.batch():
        s.put_item(item("k1", body="alpha"), 1)
        s.set_cursor("changes", "c1", 1)
    assert s.item_count() == 1 and s.get_cursor("changes") == "c1"
    r = ConnStore.reader(tmp_path, CID, clock=CLOCK)
    assert r.get_cursor("changes") == "c1"


def test_a_rolled_back_batch_does_not_delete_vectors(tmp_path):
    s, _ = make(tmp_path)
    iid, _ = s.put_item(item("k1", body="alpha"), 1)
    s.put_vectors(
        4,
        {
            iid: (
                s._q("SELECT hash FROM items")[0][0].hex(),
                True,
                np.array([0], np.int32),
                np.ones((1, 4), np.float32),
            )
        },
    )
    with pytest.raises(RuntimeError):
        with s.batch():
            s.delete_item("k1")
            raise RuntimeError
    assert s.item_count() == 1
    assert s._vecs().execute("SELECT count(*) FROM vecs").fetchone()[0] == 1


def test_delete_unseen_aged_forget_and_gone_memory(tmp_path):
    s, clock = make(tmp_path)
    a, _ = s.put_item(item("k1", body="alpha one", updated="2020-01-01T00:00:00Z"), 1)
    b, _ = s.put_item(item("k2", body="alpha two"), 1)
    c, _ = s.put_item(item("k3", body="alpha three"), 1)
    s.put_item(item("k2", body="alpha two"), 2)
    s.put_item(item("k3", "repo:other", body="alpha three"), 2)
    assert s.delete_unseen("repo:1", 2) == 1  # k1 was not seen in run 2
    assert s.key_of(a) is None and s.key_of(b) and s.key_of(c)  # k3 sits in another scope
    assert s.delete_aged(clock() - timedelta(days=60)) == 0
    s.put_item(item("k4", body="alpha four", updated="2019-01-01T00:00:00Z"), 3)
    assert s.delete_aged(clock() - timedelta(days=60)) == 1
    assert s.forget("not an id") is None and s.forget("i-" + "0" * 26) is None
    assert s.forget(b) == "k2" and s.key_of(b) is None
    assert not s.was_gone("k2")  # forget records nothing
    assert s.was_gone("k1") and s.was_gone("k4")
    clock.advance(days=31)
    assert not s.was_gone("k1")
    assert s.prune() == 2
    s.put_item(item("k3", "repo:other", body="alpha three"), 4)  # a late change revives nothing
    assert s.check() == []


def test_prune_drops_old_finished_runs_never_the_newest(tmp_path):
    s, clock = make(tmp_path)
    r1, r2, r3 = s.begin_run("changes"), s.begin_run("acl"), s.begin_run("changes")
    s.end_run(r1, True)
    s.end_run(r2, True)  # r3 never ends (a crash)
    clock.advance(days=31)
    s.prune()
    assert s._q("SELECT run FROM runs") == [(r3,)]
    s.end_run(r3, True)
    clock.advance(days=31)
    s.prune()
    assert s._q("SELECT run FROM runs") == [(r3,)]  # the newest stays: a run number is not reused
    assert s.begin_run("acl") > r3


def test_a_deleted_item_leaves_no_text_in_the_file(tmp_path):
    s, _ = make(tmp_path)
    marker = "qzxwvmarker" * 3
    iid, _ = s.put_item(item("k1", body=f"alpha {marker}"), 1)
    open_scope(s)
    s.delete_item("k1")
    s.compact()
    s.close()
    raw = b"".join(p.read_bytes() for p in s.dir.glob("store.db*"))
    assert marker.encode() not in raw
    assert iid


def test_search_since_until_limit_and_order(tmp_path):
    s, _ = make(tmp_path)
    for n, day in enumerate(("01", "02", "03", "04")):
        s.put_item(
            item(
                f"k{n}",
                title=f"alpha {n}",
                body="alpha" * (n + 1),
                updated=f"2026-12-{day}T12:00:00Z",
            ),
            1,
        )
    open_scope(s)
    got = s.search([U1], "alpha", stale_after=STALE, limit=10)
    assert len(got) == 4 and [h["id"] for h in got] == [f"@conn/gh/{h['iid']}" for h in got]
    assert len(s.search([U1], "alpha", stale_after=STALE, limit=2)) == 2
    assert s.search([U1], "alpha", stale_after=STALE, limit=0) == []
    since = conn_store.stamp(conn_kit.Clock("2026-12-02T12:00:00Z")())
    until = conn_store.stamp(conn_kit.Clock("2026-12-03T12:00:00Z")())
    got = s.search([U1], "alpha", stale_after=STALE, since=since, until=until)
    assert sorted(h["updated"][:10] for h in got) == ["2026-12-02", "2026-12-03"]
    assert s.search([U1], "alpha", stale_after=STALE) == s.search([U1], "alpha", stale_after=STALE)


def test_match_query_is_words_only(tmp_path):
    assert (
        conn_store.match_query('He said "hi" OR NEAR(a b) -x *')
        == '"He"* "said"* "hi"* "OR"* "NEAR"* "a"* "b"* "x"*'
    )
    assert conn_store.match_query("a A a") == '"a"*'
    assert conn_store.match_query("") == "" and conn_store.match_query(None) == ""
    assert conn_store.match_query('"" ** ^') == ""
    s, _ = make(tmp_path)
    s.put_item(item("k1", body="alpha"), 1)
    open_scope(s)
    for q in ('"', "*", "a" * 5000, "NEAR(", "-", "x OR", "\x00", "col:alpha", "{title}:alpha"):
        s.search([U1], q, stale_after=STALE)  # never an error


def test_hits_carry_no_score_and_a_refs_shape(tmp_path):
    s, _ = make(tmp_path)
    a, _ = s.put_item(item("k1", body="alpha " * 100), 1)
    open_scope(s)
    h = s.search([U1], "alpha", stale_after=STALE)[0]
    assert set(h) == {"id", "iid", "kind", "title", "origin", "updated", "url", "preview"}
    assert conn.parse_ref(h["id"]) == (CID, a) and len(h["preview"]) <= conn_store.PREVIEW


# ---- cursors, runs ----------------------------------------------------------------------------


def test_cursors_etags_and_runs(tmp_path):
    s, clock = make(tmp_path)
    s.set_cursor("changes", "c1", 1)
    s.set_cursor("changes", "c2", 2)
    assert s.get_cursor("changes") == "c2" and s.get_cursor("nope") is None
    for bad in (("", "v"), ("x" * 301, "v"), ("n", 5)):
        with pytest.raises(ValueError):
            s.set_cursor(*bad, 1)
    s.set_acl("repo:1", [U1], False, etag='W/"e1"')
    assert s.get_etag("repo:1") == 'W/"e1"'
    s.gone_scope("repo:1")
    assert s.get_etag("repo:1") is None
    r1, r2 = s.begin_run("changes"), s.begin_run("acl")
    assert s.unfinished_runs() == [(r1, "changes"), (r2, "acl")]
    s.end_run(r1, True, {"added": 3, "ms": 1.5})
    with pytest.raises(ValueError):
        s.end_run(r2, False, {"error": "text"})
    with pytest.raises(ValueError):
        s.end_run(r2, False, {"flag": True})
    with pytest.raises(ValueError):
        s.begin_run("not a word!")
    assert s.unfinished_runs() == [(r2, "acl")]
    assert s._q("SELECT ok, counts FROM runs WHERE run = ?", (r1,)) == [
        (1, '{"added": 3, "ms": 1.5}')
    ]


def test_scopes_due_oldest_first_and_counts(tmp_path):
    s, clock = make(tmp_path)
    for n in range(3):
        open_scope(s, f"repo:{n}")
        clock.advance(minutes=1)
    s.ensure_scope("repo:new")
    s.put_item(item("k1", "repo:1"), 1)
    assert s.scopes_due(timedelta(minutes=10)) == ["repo:new"]
    assert s.scopes_due(timedelta(seconds=150)) == ["repo:new", "repo:0"]
    clock.advance(minutes=60)
    c = s.counts(STALE)
    assert c == {"ok": 0, "stale": 3, "unknown": 1, "gone": 0, "items": 1}


# ---- damage: quarantine and rebuild -------------------------------------------------------------


def _damage(path):
    data = bytearray(path.read_bytes())
    for i in range(100, len(data), 97):
        data[i] ^= 0xFF
    path.write_bytes(bytes(data))


def test_a_damaged_file_is_set_aside_and_made_again_empty(tmp_path):
    s, _ = make(tmp_path)
    for n in range(300):
        s.put_item(item(f"k{n}", body="alpha " * 50), 1)
    open_scope(s)
    s.set_cursor("changes", "c1", 1)
    s.close()
    _damage(s.path)
    w = ConnStore.writer(tmp_path, CID, "fake", CLOCK)
    assert w.rebuilt and w.item_count() == 0 and w.get_cursor("changes") is None
    assert w.scopes() == [] and w.check() == []
    bad = list(w.dir.glob("store.db.bad-*"))
    assert len(bad) == 1
    # the new store works whole
    a, _ = w.put_item(item("k1", body="alpha"), 1)
    open_scope(w)
    assert seen(w, [U1]) == {a}
    # the next writer start deletes the old copy: it holds item text
    w.close()
    ConnStore.writer(tmp_path, CID, "fake", CLOCK).close()
    assert not list(w.dir.glob("store.db.bad-*"))


def test_a_reader_meets_damage_and_answers_nothing(tmp_path):
    s, _ = make(tmp_path)
    for n in range(300):
        s.put_item(item(f"k{n}", body="alpha " * 50), 1)
    open_scope(s)
    r = ConnStore.reader(tmp_path, CID, clock=CLOCK)
    assert len(r.search([U1], "alpha", stale_after=STALE, limit=5)) == 5
    s.close()
    r.close()
    _damage(s.path)
    r = ConnStore.reader(tmp_path, CID, clock=CLOCK)
    if r is not None:  # the header survived: the first read fails closed
        assert r.search([U1], "alpha", stale_after=STALE) == [] and r.damaged
        assert r.read([U1], "i-" + "0" * 26, stale_after=STALE) is None
    assert ConnStore.reader(tmp_path, "nothere") is None


def test_a_reader_given_garbage_or_another_format_gets_none(tmp_path):
    s, _ = make(tmp_path)
    s._db.execute("UPDATE meta SET v = '999' WHERE k = 'format'")
    assert ConnStore.reader(tmp_path, CID, clock=CLOCK) is None
    s.close()
    s.path.write_bytes(b"not a database at all" * 100)
    assert ConnStore.reader(tmp_path, CID, clock=CLOCK) is None


@pytest.mark.parametrize("what", ["format", "cid"])
def test_a_writer_sets_a_foreign_or_old_format_aside(tmp_path, what):
    s, _ = make(tmp_path)
    s.put_item(item("k1", body="alpha"), 1)
    s._db.execute("UPDATE meta SET v = ? WHERE k = ?", ("9" if what == "format" else "zz", what))
    s.close()
    w = ConnStore.writer(tmp_path, CID, "fake", CLOCK)
    assert w.rebuilt and w.item_count() == 0
    assert dict(w._db.execute("SELECT k, v FROM meta"))[what] in (conn_store.FORMAT, CID)


def test_a_failed_quick_check_sets_the_file_aside(tmp_path, monkeypatch):
    s, _ = make(tmp_path)
    s.put_item(item("k1", body="alpha"), 1)
    s.close()
    real = sqlite3.connect

    class Bad(sqlite3.Connection):
        def execute(self, sql, *a):
            if sql.startswith("PRAGMA quick_check"):
                return super().execute("SELECT 'row 3 missing from index x'")
            return super().execute(sql, *a)

    monkeypatch.setattr(sqlite3, "connect", lambda *a, **k: real(*a, factory=Bad, **k))
    w = ConnStore.writer(tmp_path, CID, "fake", CLOCK)  # a new file is not checked
    assert w.rebuilt and w.item_count() == 0 and list(w.dir.glob("store.db.bad-*"))


def test_a_changed_tokenizer_indexes_again(tmp_path):
    s, _ = make(tmp_path)
    a, _ = s.put_item(item("k1", body="alpha"), 1)
    open_scope(s)
    s._db.execute("UPDATE meta SET v = 'old' WHERE k = 'tokenizer'")
    s.close()
    w = ConnStore.writer(tmp_path, CID, "fake", CLOCK)
    assert not w.rebuilt and seen(w, [U1]) == {a} and w.check() == []
    assert (
        dict(w._db.execute("SELECT k, v FROM meta"))["tokenizer"]
        == conn_store.index_cols.FTS_TOKENIZE
    )


def test_a_kind_change_is_recorded(tmp_path):
    make(tmp_path, kind="fake")[0].close()
    w = ConnStore.writer(tmp_path, CID, "other", CLOCK)
    assert dict(w._db.execute("SELECT k, v FROM meta"))["kind"] == "other" and not w.rebuilt


def test_the_reader_sees_the_writers_commits_while_it_stays_open(tmp_path):
    w, _ = make(tmp_path)
    r = ConnStore.reader(tmp_path, CID, clock=CLOCK)
    a, _ = w.put_item(item("k1", body="alpha"), 1)
    assert r.search([U1], "alpha", stale_after=STALE) == []
    open_scope(w)
    assert ids(r.search([U1], "alpha", stale_after=STALE)) == [a]
    with w.batch():  # an open transaction shows nothing half done
        w.put_item(item("k2", body="alpha"), 1)
        assert ids(r.search([U1], "alpha", stale_after=STALE)) == [a]


# ---- load ---------------------------------------------------------------------------------------


def test_fts_integrity_after_5000_random_writes(tmp_path):
    s, clock = make(tmp_path)
    rng = random.Random(5)
    words = [f"w{i}" for i in range(60)]
    live: dict[str, str] = {}
    scopes = [f"repo:{i}" for i in range(6)]
    for scope in scopes[:4]:
        open_scope(s, scope, [U1])
    n = 0
    while n < 5000:
        with s.batch():
            for _ in range(50):
                n += 1
                op = rng.random()
                key = f"k{rng.randrange(800)}"
                if op < 0.55:
                    scope = rng.choice(scopes)
                    s.put_item(
                        item(
                            key,
                            scope,
                            title=" ".join(rng.choices(words, k=3)),
                            body=" ".join(rng.choices(words, k=rng.randrange(1, 40))),
                        ),
                        1,
                    )
                    live[key] = scope
                elif op < 0.75:
                    s.delete_item(key)
                    live.pop(key, None)
                elif op < 0.8:
                    s.delete_unseen(rng.choice(scopes), rng.randrange(1, 3))
                elif op < 0.88:
                    s.set_acl(rng.choice(scopes), rng.sample([U1, U2, U3], rng.randrange(4)), False)
                elif op < 0.92:
                    s.gone_scope(rng.choice(scopes))
                elif op < 0.96:
                    s.reconcile_scopes(rng.sample(scopes, 4))
                else:
                    s.forget(
                        rng.choice([r[0] for r in s._q("SELECT iid FROM items LIMIT 5")] or ["x"])
                    )
        clock.advance(seconds=1)
    assert s.check() == []
    assert s._db.execute("SELECT count(*) FROM fts").fetchone()[0] == s.item_count()
    s.compact()
    assert s.check() == []


@pytest.mark.perf
@pytest.mark.slow
def test_find_p95_at_50000_items_under_50_ms(tmp_path):
    if os.environ.get("PYTEST_XDIST_WORKER"):
        pytest.skip("timing benchmark: run alone with uv run pytest -m perf")
    n, scopes, calls, gate_ms = 50_000, 50, 300, 50
    rng = random.Random(7)
    words = [f"w{i:04d}" for i in range(4000)]
    zipf = [1 / (i + 1) for i in range(len(words))]
    s, clock = make(tmp_path)
    members = [conn.principal(CID, "u", f"{i}") for i in range(80)]
    groups = [conn.principal(CID, "g", f"g{i}") for i in range(10)]
    s.set_members([(g, m) for g in groups for m in rng.sample(members, 30)])
    for sc in range(scopes):  # 40 scopes private to some of 80 users and 10 groups, 10 public
        if sc < 40:
            s.set_acl(f"repo:{sc}", rng.sample(members, 25) + rng.sample(groups, 2), False)
        else:
            s.set_acl(f"repo:{sc}", ["*"], True)
    for start in range(0, n, 1000):
        with s.batch():
            for i in range(start, start + 1000):
                s.put_item(
                    item(
                        f"issue:{i % scopes}:{i}",
                        f"repo:{i % scopes}",
                        title=" ".join(rng.choices(words, zipf, k=6)),
                        body=" ".join(rng.choices(words, zipf, k=60)),
                    ),
                    1,
                )
    assert s.item_count() == n
    s.close()
    r = ConnStore.reader(tmp_path, CID, clock=CLOCK)
    queries = [" ".join(rng.choices(words[200:], k=2)) for _ in range(calls)]
    common = [" ".join(rng.choices(words[20:], zipf[20:], k=2)) for _ in range(calls)]
    me = rng.sample(members, 1) + [groups[0]]
    for q in queries[:10]:
        r.search(me, q, stale_after=STALE)
    out = {}
    for name, qs in (("specific", queries), ("common", common)):
        t = []
        for q in qs:
            t0 = time.perf_counter()
            r.search(me, q, stale_after=STALE)
            t.append((time.perf_counter() - t0) * 1000)
        out[name] = sorted(t)[int(len(t) * 0.95) - 1]
    print(
        f"\nfind p95 at {n} items: specific {out['specific']:.1f} ms, "
        f"common {out['common']:.1f} ms (gate {gate_ms} ms on specific)"
    )
    assert out["specific"] <= gate_ms


def test_a_question_falls_back_to_any_word_and_and_hits_rank_first(tmp_path):
    assert (
        conn_store.match_query("how do we rotate the keys?", any_word=True)
        == '"we"* OR "rotate"* OR "keys"*'
    )
    assert conn_store.match_query("the a of", any_word=True) == ""
    assert conn_store.match_query("the keys", any_word=True) == conn_store.match_query("keys")
    s, _ = make(tmp_path)
    s.put_item(item("both", title="rotate keys", body="rotate keys rotate keys"), 1)
    s.put_item(item("one", title="keys", body="keys keys keys keys keys keys"), 1)
    s.put_item(item("none", title="other", body="nothing"), 1)
    open_scope(s)
    q = "rotate the keys"
    got = s.search([U1], q, stale_after=STALE)
    assert [h["title"] for h in got] == ["rotate keys", "keys"]  # AND hit first, OR-only after
    assert len(s.search([U1], q, stale_after=STALE, limit=1)) == 1
    s2, _ = make(tmp_path / "b")
    s2.put_item(item("one", title="keys", body="keys"), 1)
    s2.set_acl("repo:1", (U2,), False)  # asker not a reader: the loose form hides it too
    assert s2.search([U1], q, stale_after=STALE) == []
