"""The caches that keep a prime's search cheap on a big vault: the typed-kind id set (kept while
no page changes) and the keyword arm's scores (kept per terms, so a prime's second search, on the
same terms as its first, does not score the vault again), and the three that cost a prime time on
every call: the X-ray ring's parsed lines, their local days, and the config file's parse."""

import contextlib
import ctypes
import gc
import json
import os
import time

import pytest
from conftest import note

from keepfold import semantic, taint, xray
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.mcp_server import Keepfold
from keepfold.review import repeats
from keepfold.tools import engine, prime_blocks
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")


@pytest.fixture
def idx(root):
    v = Vault(root)
    return Index(v, Catalog.load(v))


def _typed(core, p) -> set[str]:
    keep = prime_blocks._typed_ids(core, p)
    return {i for i in core.index._notes if keep(i)}


def test_the_typed_ids_follow_the_pages_kinds_and_a_new_page(root):
    core = Keepfold(Vault(root))
    p = prime_blocks.start(core, "anything", False, False, None)
    p.notes = core.index._notes
    first = _typed(core, p)
    kinds = {p.notes[i]["kind"] for i in first}
    assert first and kinds <= set(prime_blocks.TYPED_KINDS)
    assert first == {i for i, n in p.notes.items() if n["kind"] in prime_blocks.TYPED_KINDS}

    note(root, "projects/p-new.md", "title: Brand new\nstatus: active\n", "A project body.")
    core._refresh_index()
    p.notes = core.index._notes
    assert _typed(core, p) == first | {"p-new"}  # the set is rebuilt after a page appeared


def test_the_keyword_arm_is_kept_per_terms_not_per_query_text(root, idx):
    note(root, "notes/vehicle.md", "title: Vehicle\n", "a vehicle page")
    idx.refresh()
    one = semantic._keyword(idx, "what do I know about vehicle?")
    two = semantic._keyword(idx, "know about vehicle")  # the same terms: the same scores
    assert one and two is one


def test_the_keyword_arm_scores_again_after_a_page_changes(root, idx):
    before = semantic._keyword(idx, "vehicle")
    note(root, "notes/vehicle-extra.md", "title: Vehicle extra\n", "vehicle vehicle vehicle")
    idx.refresh()
    after = semantic._keyword(idx, "vehicle")
    assert after is not before and "vehicle-extra" in after and "vehicle-extra" not in before


def _ring(root, *rows) -> None:
    (root / ".keepfold").mkdir(exist_ok=True)
    text = "".join(json.dumps(r, separators=(",", ":")) + "\n" for r in rows)
    (root / xray.RING).write_bytes(text.encode())


def _row(ts, *claims, tool="keepfold_prime"):
    return {"ts": ts, "tool": tool, "served": {"preferences": list(claims)}, "chars": 1}


def test_the_ring_is_parsed_once_per_line_and_read_again_when_the_file_changes(root):
    v = Vault(root)
    a, b = _row("2026-12-01T10:00:00Z", "^c-aaaaa"), _row("2026-12-02T10:00:00Z", "p1", "^c-bbbbb")
    _ring(root, a, b)
    first = xray.calls(v)
    assert [c.claims for c in first] == [("c-aaaaa",), ("c-bbbbb",)]
    assert [c.row for c in first] == xray.rows(v)
    again = xray.calls(v)
    assert all(x is y for x, y in zip(first, again, strict=True))  # a line is parsed once

    _ring(root, a, b, _row("2026-12-03T10:00:00Z", "^c-ccccc"))  # a call's row came in
    third = xray.calls(v)
    assert [c.claims for c in third] == [("c-aaaaa",), ("c-bbbbb",), ("c-ccccc",)]
    assert third[0] is first[0]

    _ring(root, _row("2026-12-01T10:00:00Z", "^c-zzzzz"))  # another row of the same length
    assert [c.claims for c in xray.calls(v)] == [("c-zzzzz",)]


def test_the_ring_reads_as_rows_do(root):
    v = Vault(root)
    row = _row("2026-12-05T10:00:00Z", "^c-aaaaa")
    _ring(root, _row("2026-12-01T10:00:00Z"), row, row, _row("2026-12-09T10:00:00Z"))
    with (root / xray.RING).open("ab") as f:
        f.write(b'not json\n[1, 2]\n{"tool":"keepfold_prime","ts":"2020-01-01T00:00:00Z"}\n')
    for since in ("", "2026-12-05T00:00:00Z", "2026-12-10T00:00:00Z"):
        assert [c.row for c in xray.calls(v, since)] == xray.rows(v, since)
    # a row that does not lead with its stamp is never skipped; a line twice in the ring is two rows
    assert len(xray.calls(v, "2026-12-10T00:00:00Z")) == 1
    assert len(xray.calls(v, "2026-12-05T00:00:00Z")) == 4


@contextlib.contextmanager
def _zone(name):
    """The process's time zone, as tests/conftest.py pins it, set to `name` and put back."""
    old = os.environ.get("TZ")

    def tzset(value):
        os.environ["TZ"] = value
        if hasattr(time, "tzset"):
            time.tzset()
        else:  # Windows: the C runtime reads TZ again here
            ctypes.cdll.ucrtbase._tzset()

    tzset(name)
    try:
        yield
    finally:
        tzset(old or "UTC0")


def test_the_served_days_follow_the_time_zone_and_local_day(root, monkeypatch):
    v = Vault(root)
    _ring(root, _row("2026-12-20T20:00:00Z", "^c-aaaaa"), _row("not a stamp", "^c-bbbbb"))
    assert list(repeats._served_days(v)) == [("c-aaaaa", "2026-12-20")]  # tests run in UTC
    with _zone("JST-9"):  # 05:00 on the 21st, a day rolls over at 04:00
        assert list(repeats._served_days(v)) == [("c-aaaaa", "2026-12-21")]
    assert list(repeats._served_days(v)) == [("c-aaaaa", "2026-12-20")]
    monkeypatch.setattr(repeats, "local_day", lambda ts, tz=None: "2000-01-01")
    assert list(repeats._served_days(v)) == [("c-aaaaa", "2000-01-01")]


def test_the_config_is_parsed_again_when_its_file_changes(home):
    path = home / ".keepfold" / "config.yaml"
    path.parent.mkdir()
    path.write_text("exclude: [a]\n", encoding="utf-8")
    got = taint.config()
    assert got == {"exclude": ["a"]}
    got["exclude"].append("mine")  # what a caller gets is its own copy
    assert taint.config() == {"exclude": ["a"]}

    taint.write_config({"exclude": ["b"]})  # a replace: another file
    assert taint.config()["exclude"] == ["b"]
    st = path.stat()
    path.write_text("exclude: [c]\n", encoding="utf-8")  # in place, the same size
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 10**9))
    assert taint.config()["exclude"] == ["c"]
    st = path.stat()
    path.write_text(
        "exclude: [e]\n", encoding="utf-8"
    )  # the same size within one mtime tick (a coarse clock)
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
    assert taint.config()["exclude"] == ["e"]

    path.write_text("exclude: [\n", encoding="utf-8")  # broken: never kept
    assert taint.config() == {} and taint.config_error()
    path.write_text("exclude: [d]\n", encoding="utf-8")
    assert taint.config()["exclude"] == ["d"] and taint.config_error() is None
    path.unlink()
    assert taint.config() == {} and taint.config_error() is None


def test_a_big_index_leaves_the_garbage_collectors_walk_after_its_calls(root, monkeypatch):
    monkeypatch.setattr(engine, "GC_FREEZE_CALL", 2)
    core = Keepfold(Vault(root))

    def call():
        core._call("keepfold_find", core.keepfold_find, {"query": "anything"})

    gc.collect()
    before = gc.get_freeze_count()
    try:
        call()
        call()
        assert gc.get_freeze_count() == before  # a small vault is left alone
        monkeypatch.setattr(engine, "GC_FREEZE_PAGES", 1)
        core._calls = 0
        call()
        assert gc.get_freeze_count() == before  # not yet the call
        call()
        assert gc.get_freeze_count() > before
    finally:
        gc.unfreeze()
