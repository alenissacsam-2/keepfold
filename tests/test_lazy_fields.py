"""R71 B4 (F5): above `lazy_above()` pages a row keeps its raw `fields` JSON when the store opens
and decodes it on first use, so a reopen does not decode every page. A lazy row must answer
every read and every copy as the eager row does."""

import copy
import json
import shutil

import pytest
from _index_store_helpers import mk, page  # noqa: F401  (mk is a fixture)
from test_lazy_bodies import _gen, twins  # noqa: F401  (twins is a fixture)

from keepfold import index_store
from keepfold.catalog import Catalog
from keepfold.index_store import IndexStore, LazyRow
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

SYNTHETIC = 2500
HOT = ("kind", "title")


def _rows(root, monkeypatch, above):
    """The rows of a store of its own over `root`, loaded under a threshold of `above`."""
    monkeypatch.setattr(index_store, "LAZY_ABOVE", above)
    v = Vault(root)
    st = IndexStore(v)
    st.sync(Catalog.load(v))
    st._rows = None
    return st, st.rows()


def _twin(src, tmp_path, monkeypatch, above):
    dst = tmp_path / "twin"
    shutil.copytree(src, dst)
    eager, lazy = (_rows(r, monkeypatch, a) for r, a in ((src, 10**9), (dst, above)))
    return eager, lazy


def _same(eager, lazy):
    (_, erows), (_, lrows) = eager, lazy
    assert set(erows) == set(lrows) and erows
    for id, e in erows.items():
        row = lrows[id]
        assert isinstance(row, LazyRow) and not isinstance(e, LazyRow)
        assert not dict.__contains__(row, "fields")  # raw text held, not decoded
        assert all(row[k] == e[k] for k in (*HOT, "fields", "body")), id
        assert row.get("fields") == e["fields"] and "fields" in row


@pytest.mark.parametrize("n", [0, SYNTHETIC])
def test_every_field_equals_the_eager_row(tmp_path, monkeypatch, root, n):
    """The fixture vault (threshold 0) and 2,500 synthetic pages (threshold 1,000)."""
    if n:
        _gen(root, n)
    eager, lazy = _twin(root, tmp_path, monkeypatch, 1000 if n else 0)
    try:
        assert lazy[0]._lazy and not eager[0]._lazy
        _same(eager, lazy)
    finally:
        eager[0].release()
        lazy[0].release()


def test_the_open_decodes_no_fields(root, monkeypatch):
    _gen(root, 60)
    seen = []
    real = json.loads
    monkeypatch.setattr(index_store.json, "loads", lambda s, *a, **k: seen.append(s) or real(s))
    st, rows = _rows(root, monkeypatch, 0)
    try:
        n = len(rows)
        seen.clear()
        st._rows = None
        st.rows()  # the reload under test
        assert n > 50 and seen == []
    finally:
        st.release()


class _Store:
    def __init__(self, body):
        self._body = body

    def body(self, id):
        return self._body


def _rowpair():
    fields = {"kind": "note", "status": "open", "tags": ["a", "b"], "n": 3}
    eager = {"kind": "note", "title": "T", "fields": fields, "body": "text"}
    return eager, (lambda: LazyRow(_Store("text"), "x", "note", "T", json.dumps(fields)))


# each: what a caller does with a row; the answer must not depend on lazy or eager (the body,
# which a lazy row serves only by key, is left out of the comparison as it always was)
COPY_SITES = {
    "unpack": lambda r: {**r},
    "dict": lambda r: dict(r),
    "dict_items": lambda r: dict(r.items()),
    "unpack_plus": lambda r: {"id": "x", **r, "body": r["body"]},
    "keys": lambda r: sorted(r.keys()),
    "iter": lambda r: sorted(r),
    "values": lambda r: json.dumps(list(r.values()), sort_keys=True),
    "len": lambda r: len(r),
    "contains": lambda r: ("fields" in r, "kind" in r, "nope" in r),
    "copy": lambda r: r.copy(),
    "union": lambda r: r | {"z": 1},
    "json": lambda r: json.dumps(r, sort_keys=True),
    "deepcopy": lambda r: dict(copy.deepcopy(r)),
    "shallow": lambda r: dict(copy.copy(r)),
    "eq_dict": lambda r: dict(r) == dict(r),
}


@pytest.mark.parametrize("site", COPY_SITES)
def test_copy_sites_read_a_lazy_row_like_an_eager_one(site):
    eager, make = _rowpair()
    lazy_row = make()
    op = COPY_SITES[site]
    drop = lambda v: {k: x for k, x in v.items() if k != "body"} if isinstance(v, dict) else v  # noqa: E731
    want, got = op(eager), op(lazy_row)
    if site in ("keys", "iter"):
        want = [k for k in want if k != "body"]
    elif site == "values":
        want = json.dumps([v for k, v in eager.items() if k != "body"], sort_keys=True)
    elif site == "len":
        want -= 1
    elif site == "json":
        want = json.dumps(drop(eager), sort_keys=True)
    assert drop(got) == drop(want)


def test_a_row_decoded_once_keeps_one_dict():
    _, make = _rowpair()
    row = make()
    first = row["fields"]
    assert row["fields"] is first and row.get("fields") is first
    first["extra"] = 1  # a caller's in-place change stays in the row
    assert row["fields"]["extra"] == 1 and {**row}["fields"]["extra"] == 1


def test_set_before_decode_wins():
    _, make = _rowpair()
    row = make()
    row["fields"] = {"only": 1}
    assert row["fields"] == {"only": 1} and {**row}["fields"] == {"only": 1}
    row = make()
    row.update(fields={"u": 2})
    assert row["fields"] == {"u": 2}


def test_a_changed_row_decodes_the_new_value(mk, monkeypatch):  # noqa: F811
    v, st, cat = mk()
    page(v.root, "notes/a.md", "one", title="A", status="open", summary="old")
    page(v.root, "notes/b.md", "two", title="B", summary="same")
    st.sync(cat)
    monkeypatch.setattr(index_store, "LAZY_ABOVE", 0)
    st._rows = None
    rows = st.rows()
    assert st._lazy and isinstance(rows["a"], LazyRow)
    assert rows["b"]["fields"]["summary"] == "same"  # b decoded before the change
    page(v.root, "notes/a.md", "uno", title="A", status="done", summary="new")
    page(v.root, "notes/b.md", "dos", title="B", summary="again")
    assert st.sync(cat) == {"a", "b"}
    rows = st.rows()
    assert rows["a"]["fields"]["summary"] == "new" and rows["a"]["fields"]["status"] == "done"
    assert rows["b"]["fields"]["summary"] == "again" and "uno" in rows["a"]["body"]
    # another connection's commit, taken in by `poll`, from the raw text of the new row
    other = IndexStore(v)
    try:
        page(v.root, "notes/a.md", "tres", title="A", status="late", summary="third")
        other.sync(Catalog.load(v))
        assert "a" in st.poll()
        row = st.rows()["a"]
        assert isinstance(row, LazyRow) and not dict.__contains__(row, "fields")
        assert row["fields"]["status"] == "late" and row["fields"]["summary"] == "third"
    finally:
        other.release()


def test_streamed_rows_carry_their_fields(twins):  # noqa: F811
    """`Index._stream` copies each lazy row with `{**n, "body": body}`: fields must be in it."""
    resident, lazy = twins
    want = {i: n["fields"] for i, n in resident.index.iter_notes()}
    got = {i: n["fields"] for i, n in lazy.index.iter_notes()}
    assert got == want and want
    sample = next(iter(lazy.index._notes.values()))
    assert isinstance(sample, LazyRow) and "fields" in {**sample}
