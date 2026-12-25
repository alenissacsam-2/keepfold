"""C1, the core read gate (TEAM-SERVER-DESIGN part 1): `keepfold.seams` and its call sites
in the five stores. Filters are registered in process through fake entry points (MIT test
code); no business package is installed; the whole-surface sweep is test_failclosed.py."""

import json
import os
import shutil
import time
from contextlib import closing
from importlib.metadata import EntryPoint, EntryPoints
from pathlib import Path

import pytest
from conftest import FakeEmbed, note

from keepfold import seams, semantic, vecstore
from keepfold import vault as vault_mod
from keepfold.catalog import Catalog
from keepfold.events import EventLog
from keepfold.index import Index
from keepfold.vault import Vault, VaultError

pytestmark = pytest.mark.usefixtures("home")
FIXTURE = Path(__file__).parent / "fixtures" / "vault_mini"


def register(monkeypatch, *values: str) -> None:
    """These business filters installed, as entry points (none: no business package)."""
    eps = EntryPoints(EntryPoint("filter", v, seams.GROUP) for v in values)
    monkeypatch.setattr(
        seams,
        "entry_points",
        lambda group, name=None: eps.select(group=group, **({"name": name} if name else {})),
    )
    seams.filter.cache_clear()


class Allow:
    """Lets `alice` read and write, `reader` read; records every question."""

    api = seams.API
    asked: list = []

    def allows(self, root, mode, caller):
        Allow.asked.append((Path(root), mode, caller))
        return caller == "alice" or (caller == "reader" and mode == "read")


class OldApi(Allow):
    api = seams.API + 1


class Broken:
    def __init__(self):
        raise RuntimeError("cannot start")


class Raises(Allow):
    def allows(self, root, mode, caller):
        raise RuntimeError("bug")


class Truthy(Allow):
    def allows(self, root, mode, caller):
        return 1  # not True: denied


@pytest.fixture(autouse=True)
def _fresh_filter(monkeypatch):
    register(monkeypatch)  # no business package, whatever this environment holds
    Allow.asked = []
    yield
    seams.filter.cache_clear()


@pytest.fixture
def root(tmp_path):
    r = tmp_path / "vault"
    shutil.copytree(FIXTURE, r)
    note(
        r,
        "notes/pasta.md",
        'title: "Pasta"\nsummary: "a recipe"\n',
        "# Pasta\n\nA recipe from the kitchen, cooking slowly. See [[two-pointers]].",
    )
    EventLog(Vault(r)).append(
        session="cli",
        kind="log",
        source="self",
        fields={"payload": {"kind": "journal", "text": "pasta night"}},
    )
    return r.resolve()


def mark(root):
    seams.mark(root, {"team": "t-test", "kind": "space"})


# ---- the gate itself -----------------------------------------------------------------------


def test_an_unmarked_vault_never_looks_for_a_filter(root, monkeypatch):
    def no(**kw):
        raise AssertionError("an unmarked vault looked up the business package")

    monkeypatch.setattr(seams, "entry_points", no)
    v = Vault(root)
    assert not seams.business_mode(v.root) and seams.allowed(v.root, "write")
    seams.check(v.root, "read")
    assert v.read("note", "pasta").fields["title"] == "Pasta"
    assert [h["id"] for h in Index(v, Catalog.load(v)).find("pasta")] == ["pasta"]
    assert len(list(EventLog(v).iter_events())) == 1


def test_a_marked_vault_with_no_filter_answers_nothing_at_every_store(root):
    v = Vault(root)
    idx = Index(v, Catalog.load(v))  # built before the mark: check at use, not at open
    assert idx.find("pasta")
    mark(root)
    assert json.loads((root / seams.MARKER).read_text(encoding="utf-8")) == {
        "team": "t-test",
        "kind": "space",
    }
    assert seams.business_mode(v.root) and not seams.allowed(v.root, "read")
    with pytest.raises(VaultError) as e:
        seams.check(v.root, "read")
    assert e.value.code == "not_allowed" and "keepfold vault release" in str(e.value)

    def code(fn, *a, **k):
        with pytest.raises(VaultError) as e:
            fn(*a, **k)
        return e.value.code

    # reads by id: as a missing page
    assert code(v.read, "note", "pasta") == code(v.read, "note", "no-such") == "unknown_id"
    assert code(v.read_path, root / "BRIEF.md") == "unknown_id"
    assert code(idx.read, "pasta") == "unknown_id"
    with pytest.raises(VaultError) as e:
        idx.read("pasta")
    assert e.value.did_you_mean is None
    # searches and listings: nothing
    assert list(v.iter_notes()) == [] and v.note_paths("note") == []
    assert idx.find("pasta") == idx.find("", "due") == idx.problems() == []
    assert idx.related("pasta") == idx.title_matches("Pasta", None) == []
    assert idx.linked_mistakes("two-pointers") == []
    assert semantic.recall(idx, "pasta recipe", FakeEmbed()) == []
    assert semantic.linked(idx, ["pasta"]) == []
    assert semantic.explained(idx, {}, []) == ([], [])
    assert semantic.search_vectors(idx, FakeEmbed(), 4)[0] == []
    assert semantic.heads(v.root)[0] == []
    assert idx.refresh() == 0 and Index(v, Catalog(v))._notes == {}  # built marked: empty
    # the other stores raise
    assert code(v._parse, root / "notes" / "pasta.md", "note") == "not_allowed"
    assert code(lambda: list(EventLog(v).iter_events())) == "not_allowed"
    assert code(Catalog.load, v) == "not_allowed"
    # writes: refused before any check that could name a page
    assert code(v.create_note, "note", "pasta", {"title": "x"}, "") == "not_allowed"
    assert code(v.write_text, root / "Today.md", "x") == "not_allowed"
    assert code(v.set_field, "note", "pasta", "summary", "x") == "not_allowed"
    assert code(v.remove, root / "notes" / "pasta.md") == "not_allowed"
    assert code(v.move, root / "notes" / "pasta.md", root / "notes" / "p2.md") == "not_allowed"
    assert (
        code(EventLog(v).append, session="cli", kind="log", source="self", fields={"payload": {}})
        == "not_allowed"
    )
    assert v.sweep_tmp(0) == 0
    assert (root / "notes" / "pasta.md").is_file()


def test_the_parse_cache_is_checked_before_it_is_read(root):
    v = Vault(root)
    p = root / "notes" / "pasta.md"
    v._parse(p, "note")
    assert p in vault_mod._PARSED
    mark(root)
    with pytest.raises(VaultError):
        v._parse(p, "note")


@pytest.mark.parametrize(
    "values",
    [
        (),
        ("test_seams:Allow", "test_seams:Allow"),
        ("test_seams:Missing",),
        ("no_such_module:Filter",),
        ("test_seams:Broken",),
        ("test_seams:OldApi",),
        ("test_seams:Raises",),
        ("test_seams:Truthy",),
    ],
    ids=[
        "none",
        "two",
        "no-attr",
        "no-module",
        "init-raises",
        "other-api",
        "allows-raises",
        "not-true",
    ],
)
def test_every_broken_filter_denies(root, monkeypatch, values):
    register(monkeypatch, *values)
    mark(root)
    with seams.acting_as("alice"):
        assert not seams.allowed(root, "read") and not seams.allowed(root, "write")
        with pytest.raises(VaultError):
            Catalog.load(Vault(root))


def test_the_filter_gets_the_root_the_mode_and_the_caller(root, monkeypatch):
    register(monkeypatch, "test_seams:Allow")
    mark(root)
    assert isinstance(seams.filter(), Allow)
    v = Vault(root)
    assert seams.caller() is None and not seams.allowed(v.root, "read")
    with seams.acting_as("reader"):
        assert seams.caller() == "reader"
        assert v.read("note", "pasta").fields["title"] == "Pasta"
        with pytest.raises(VaultError) as e:
            v.write_text(root / "Today.md", "x")
        assert e.value.code == "not_allowed"
        with seams.acting_as("alice"):
            v.write_text(root / "Today.md", "x")
        assert seams.caller() == "reader"
    assert seams.caller() is None
    assert (v.root, "read", "reader") in Allow.asked and (v.root, "write", "alice") in Allow.asked


def test_a_shared_index_asks_at_each_use(root, monkeypatch):
    """One long-lived Index serves whoever is acting: a caller the filter refuses gets nothing,
    and its refresh drops no page, so the next allowed caller is served in full."""
    register(monkeypatch, "test_seams:Allow")
    mark(root)
    v, embed = Vault(root), FakeEmbed()
    with seams.acting_as("alice"):
        idx = Index(v, Catalog.load(v))
        assert [h["id"] for h in idx.find("pasta")] == ["pasta"]
        assert semantic.recall(idx, "recipe kitchen", embed)
    with seams.acting_as("bob"):
        assert idx.refresh() == 0
        assert idx.find("pasta") == [] and semantic.recall(idx, "recipe kitchen", embed) == []
        with pytest.raises(VaultError) as e:
            idx.read("pasta")
        assert e.value.code == "unknown_id"
    with seams.acting_as("alice"):
        assert [h["id"] for h in idx.find("pasta")] == ["pasta"]
        assert idx.read("pasta")["title"] == "Pasta"


def test_a_denied_vector_call_leaves_the_store_alone(root):
    """With no pages listed, every stored row would look gone: the gate comes first."""
    v, embed = Vault(root), FakeEmbed()
    idx = Index(v, Catalog.load(v))
    semantic.vectors(idx, embed, 4)
    store = root / semantic.CACHE
    with closing(vecstore.connect(store, create=False)) as con:
        before = vecstore.manifests(con)
    assert "pasta" in before
    mark(root)
    assert semantic.vectors(Index(v, Catalog(v)), embed, 4)[0] == []
    with closing(vecstore.connect(store, create=False)) as con:
        assert vecstore.manifests(con) == before


def test_another_process_s_mark_and_release_show_within_the_restat(root, monkeypatch):
    monkeypatch.setattr(seams, "_MARKED", {})  # the fixture's writes cached the real clock
    clock = [1000.0]
    monkeypatch.setattr(seams.time, "monotonic", lambda: clock[0])
    v = Vault(root)
    assert seams.allowed(v.root, "read")
    (root / seams.MARKER).write_text("{}", encoding="utf-8")  # another process marks it
    clock[0] += seams.RESTAT_S - 0.1
    assert seams.allowed(v.root, "read")  # cached: one lookup
    clock[0] += 0.2
    assert not seams.allowed(v.root, "read")
    (root / seams.MARKER).unlink()
    assert not seams.allowed(v.root, "read")
    clock[0] += seams.RESTAT_S
    assert seams.allowed(v.root, "read")


def test_a_marker_that_cannot_be_statted_counts_as_marked(root, monkeypatch):
    monkeypatch.setattr(seams, "_MARKED", {})
    real = os.stat

    def stat(p, *a, **k):
        if str(p).endswith("business.json"):
            raise PermissionError(13, "denied")
        return real(p, *a, **k)

    monkeypatch.setattr(seams.os, "stat", stat)
    assert seams.business_mode(Vault(root).root)


def test_release_makes_a_plain_vault_again_with_no_package(root):
    v = Vault(root)
    mark(root)
    with pytest.raises(VaultError):
        Catalog.load(v)
    assert seams.release(root) is True
    assert not (root / seams.MARKER).exists() and not seams.business_mode(v.root)
    assert v.read("note", "pasta").fields["title"] == "Pasta"
    assert seams.release(root) is False


def test_plugins_loads_a_group_and_skips_a_broken_entry(monkeypatch):
    eps = EntryPoints(
        [
            EntryPoint("good", "test_seams:Allow", "keepfold.cli"),
            EntryPoint("bad", "test_seams:Missing", "keepfold.cli"),
        ]
    )
    monkeypatch.setattr(seams, "entry_points", lambda group, name=None: eps.select(group=group))
    assert seams.plugins("keepfold.cli") == [("good", Allow)]
    assert seams.plugins("keepfold.other") == []


# ---- the cost on an unmarked vault -----------------------------------------------------


def _best(fn, reps: int = 7) -> float:
    out = []
    for _ in range(reps):
        t0 = time.perf_counter()
        fn()
        out.append(time.perf_counter() - t0)
    return min(out)


def _ab(fn, monkeypatch, reps: int = 9) -> tuple[float, float]:
    """The best time of `fn` with the gate and with it stubbed out, the two taking turns so
    the machine's other load falls on both alike."""
    gated, bare = [], []
    for _ in range(reps):
        gated.append(_best(fn, 1))
        with monkeypatch.context() as m:
            m.setattr(seams, "check", lambda root, mode: None)
            m.setattr(seams, "allowed", lambda root, mode: True)
            bare.append(_best(fn, 1))
    return min(gated), min(bare)


def _checks(fn, monkeypatch) -> int:
    """How many times `fn` asks the gate."""
    n, real = [0], seams.allowed

    def counted(root, mode):
        n[0] += 1
        return real(root, mode)

    with monkeypatch.context() as m:
        m.setattr(seams, "allowed", counted)  # check calls allowed
        fn()
    return n[0]


@pytest.mark.perf  # timing bounds: they fail when other work loads every core
def test_g9_the_gate_costs_a_lookup_on_an_unmarked_vault(tmp_path, monkeypatch, capsys):
    """On an unmarked vault a `seams.check` is a dictionary lookup and a clock read: a
    `Vault._parse` cache hit asks it once and a recall at most three times (the reconsolidation
    fold reads the log), so it adds under 5% to the one and 1% to the other. With -s it prints
    those calls timed with the gate and with it stubbed out, in turns (the machine's other load
    makes those two noisy)."""
    r = tmp_path / "vault"
    shutil.copytree(FIXTURE, r)
    words = ["vehicle", "recipe", "kitchen", "motor"]
    for i in range(600):
        note(
            r,
            f"resources/r-{i}.md",
            f'title: "Page {i} {words[i % 4]}"\n',
            f"# Page {i}\n\nText about {words[i % 4]} n{i}. See [[r-{i + 1}]].",
        )
    v, embed = Vault(r), FakeEmbed()
    paths = sorted((r / "resources").glob("*.md"))
    idx = Index(v, Catalog.load(v))
    semantic.recall(idx, "vehicle motor", embed)  # embeds the pages once

    def parse():
        for p in paths:
            v._parse(p, "resource")

    def recall():
        for _ in range(20):
            semantic.recall(idx, "vehicle motor", embed)
            semantic.recall(idx, "vehicle motor", None)

    n = 200_000
    check = _best(lambda: [seams.check(v.root, "read") for _ in range(n)]) / n
    per_parse = _checks(parse, monkeypatch) / len(paths)
    per_recall = _checks(recall, monkeypatch) / 40
    (p1, p0), (r1, r0) = _ab(parse, monkeypatch), _ab(recall, monkeypatch)
    p1, p0, r1, r0 = p1 / len(paths), p0 / len(paths), r1 / 40, r0 / 40
    with capsys.disabled():
        print(
            f"\nG9: check {check * 1e9:.0f} ns; _parse hit {p1 * 1e6:.2f} us gated, "
            f"{p0 * 1e6:.2f} us bare ({per_parse:g} check); recall {r1 * 1e3:.3f} ms gated, "
            f"{r0 * 1e3:.3f} ms bare ({per_recall:g} checks)"
        )
    assert per_parse == 1 and per_recall <= 3  # older_versions reads the log per recall (W3-2)
    assert check < 3e-6
    assert per_parse * check < 0.05 * p1
    assert per_recall * check < 0.01 * r1


def test_the_prime_hook_thread_reads_as_the_caller(root, monkeypatch):
    """The hook's worker thread carries the caller: a team server runs it once per member."""
    from keepfold import prime_hook

    register(monkeypatch, "test_seams:Allow")
    mark(root)
    with seams.acting_as("alice"):
        assert prime_hook._light(root, "a pasta recipe", budget=10) is not None
    assert (root, "read", "alice") in Allow.asked
