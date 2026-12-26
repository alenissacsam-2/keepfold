"""Team spaces on the persistent store. A request path never scans and never writes
the store; the `_Refresher` thread is its one writer; a request that wrote waits for the refresher
to apply it; the 300 s job refreshes the stores and embeds without building an `Index`."""

# ruff: noqa: F811  (the `w` fixture is imported from test_federate and then used as a parameter)
from __future__ import annotations

import os
import threading
import time
from contextlib import suppress
from pathlib import Path

import pytest
from gate_kit import page, plant
from keepfold_business import federate, spaces
from test_federate import FakeEmbed, acting, w  # noqa: F401  (w is the fixture)

from keepfold import index_store, semantic, taint
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.vault import Vault

REFRESHER = "keepfold-spaces"
CHECK = "keepfold-index-check"  # the store's daily quick_check (60 s after open), not a request


@pytest.fixture
def quiet(monkeypatch):
    """No periodic scan during a test: only the pages this process wrote reach the stores."""
    monkeypatch.setattr(spaces, "SCAN_S", 3600.0)


def exercise(w, who, rounds=3):
    # every team request runs under the pinned config (server.py), so config() reads no file
    with taint.pinned({}), acting(w, who) as v:
        for _ in range(rounds):
            for q in ("headcount", "merger plan", "zebra", "nothing"):
                federate.find(v, w.ix, q)
                federate.recall(v, w.ix, q)
                federate.prime_block(v, w.ix, q)
            for ref in ("@hr/hr-merger-plan", "@eng/eng-api", "idea-one"):
                # a space the member lacks
                with suppress(Exception):
                    federate.read(v, w.ix, ref)


def spy(monkeypatch, root):
    """Record (thread name, what) for the calls that scan a space's page folders or write a store.
    A listing of the event log (EventLog reads it on every recall, by design) and of folders
    outside the team root (the language packs) is not an index scan."""
    seen: list[tuple[str, str]] = []

    def pages_scanned(path) -> bool:
        with suppress(TypeError, ValueError):
            rel = Path(os.fspath(path)).resolve().relative_to(root.resolve())
            return not {"events", ".keepfold"} & set(rel.parts)
        return False

    def wrap(owner, name, label, only_pages=False):
        real = getattr(owner, name)

        def inner(*a, **k):
            if threading.current_thread().name != CHECK and (
                not only_pages or pages_scanned(a[0] if a else ".")
            ):
                seen.append((threading.current_thread().name, label))
            return real(*a, **k)

        monkeypatch.setattr(owner, name, inner)

    wrap(os, "scandir", "scandir", only_pages=True)
    wrap(os, "listdir", "scandir", only_pages=True)
    wrap(index_store.IndexStore, "sync", "sync")
    wrap(index_store.IndexStore, "_tx", "write")
    return seen


def test_request_path_never_scans_or_writes(w, quiet, monkeypatch):
    for who in ("ann", "bob", "cy"):  # the first request of each space waits for its build
        exercise(w, who, rounds=1)
    seen = spy(monkeypatch, w.root)
    for who in ("ann", "bob", "cy"):
        exercise(w, who)
    mine = [s for s in seen if s[0] != REFRESHER]
    assert mine == [], f"a request thread scanned or wrote: {sorted(set(mine))}"
    # the one writer is the refresher: a write through Keepfold is applied by it, not by a request
    with acting(w, "ann") as v:
        Vault(w.hr).write_text(
            w.hr / "notes" / "later.md", page("Later", "laterword", "x", "later")
        )
        assert [h["id"] for h in federate.find(v, w.ix, "laterword")] == ["@hr/later"]
    assert {s[0] for s in seen if s[1] in ("sync", "write")} == {REFRESHER}
    assert [s for s in seen if s[0] != REFRESHER] == []


def test_write_then_read_same_request(w, quiet):
    with acting(w, "ann") as v:
        assert federate.find(v, w.ix, "freshword") == []
        vault = Vault(w.hr)
        vault.write_text(w.hr / "notes" / "fresh.md", page("Fresh", "freshword here", "f", "fresh"))
        assert [h["id"] for h in federate.find(v, w.ix, "freshword")] == ["@hr/fresh"]
        assert [h["id"] for h in federate.recall(v, w.ix, "freshword")] == ["@hr/fresh"]
        assert "freshword" in federate.read(v, w.ix, "@hr/fresh")["text"]
        vault.write_text(w.hr / "notes" / "fresh.md", page("Fresh", "otherword now", "f", "fresh"))
        assert federate.find(v, w.ix, "freshword") == []
        assert [h["id"] for h in federate.find(v, w.ix, "otherword")] == ["@hr/fresh"]
        vault.remove(w.hr / "notes" / "fresh.md")
        assert federate.find(v, w.ix, "otherword") == []
    with acting(w, "bob") as v:  # a member without the space reads nothing of it, written or not
        assert federate.find(v, w.ix, "freshword") == []


def test_an_edit_outside_keepfold_shows_after_a_scan_and_the_catalog_loads_once(
    w, quiet, monkeypatch
):
    with acting(w, "ann") as v:
        federate.find(v, w.ix, "headcount")
        plant(w.hr, "by-hand", "By hand", "handword", "h")  # nothing told the store
        assert federate.find(v, w.ix, "handword") == []
        spaces.refresh(w.root)  # the refresher's scan, now
        assert [h["id"] for h in federate.find(v, w.ix, "handword")] == ["@hr/by-hand"]
        loads = []
        real = Catalog.load
        monkeypatch.setattr(
            Catalog,
            "load",
            classmethod(lambda cls, vault: loads.append(1) or real.__func__(cls, vault)),
        )
        for _ in range(20):
            federate.find(v, w.ix, "headcount")
        assert loads == []  # no Catalog.load per call
        (w.hr / "catalog.yaml").write_text("domains: []\n# moved\n", "utf-8")
        federate.find(v, w.ix, "headcount")  # the request waits for the refresher to read it
        assert len(loads) == 1
        for _ in range(5):
            federate.find(v, w.ix, "headcount")
        assert len(loads) == 1


def test_the_job_builds_no_index(w, quiet, monkeypatch):
    fake = FakeEmbed()
    monkeypatch.setattr(semantic, "_embedder", fake)
    monkeypatch.setattr(semantic, "FILL_LATER", False)
    assert spaces.save_snapshots(w.root) == 2  # first run: the stores are built, the vectors too
    built = []
    real = Index.__init__
    monkeypatch.setattr(
        Index, "__init__", lambda self, *a, **k: (built.append(1), real(self, *a, **k))[1]
    )
    assert spaces.save_snapshots(w.root) == 0  # nothing changed
    plant(w.hr, "cars", "Cars", "automobile garage", "about cars")
    assert spaces.save_snapshots(w.root) == 1  # the page was applied and embedded
    assert built == []
    with acting(w, "ann") as v:
        assert federate.recall(v, w.ix, "vehicle")[0]["id"] == "@hr/cars"


def test_the_first_request_waits_for_the_build_and_a_removed_space_is_not_reopened(w):
    with acting(w, "ann") as v:
        federate.find(v, w.ix, "headcount")
    path = w.eng
    assert (path / ".keepfold" / "index.db").is_file()
    spaces.delete(w.root, w.st, "eng", by=w.u["ann"])
    time.sleep(3 * spaces.TICK_S)  # the refresher gets its ticks
    assert not path.exists()  # nothing rebuilt the store of a folder that was removed
