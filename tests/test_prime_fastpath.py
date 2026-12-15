"""R54: the cuts that keep a broad keepfold_prime fast change no answer. A page with no score factor
of its own weighs 1.0 without `_factors` (semantic._plain), and the playbook scan reads the
playbook ids the store keeps (Index.playbook_scopes); both must give what the full pass gives.
(tests/test_prime_golden.py holds the byte-for-byte snapshots of whole worlds.)"""

from datetime import UTC, datetime, timedelta

import pytest
from conftest import FakeEmbed, note

from keepfold import prime, semantic
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.mcp_server import Keepfold
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

BODY = "# {t}\n\n{tl}Automobile car motor basics{z}.\n"
TL = "Timeline: [[2026-05-01]] · Source: Gemini · Date: 2026-05-05\n\n"


@pytest.fixture
def world(root):
    day = (datetime.now(UTC) - timedelta(days=3)).date().isoformat()
    note(
        root,
        "notes/cars.md",
        "title: Cars\nsummary: car basics\n",
        BODY.format(t="Cars", tl="", z=""),
    )
    note(root, "notes/motor.md", "title: Motor\n", BODY.format(t="Motor", tl="", z=" motor"))
    note(
        root,
        "notes/car-playbook.md",
        'title: Car playbook\nsummary: how to talk cars\ntags: ["playbook"]\n',
        BODY.format(t="Car playbook", tl="", z=" steps"),
    )
    note(
        root,
        "notes/other-playbook.md",
        "title: Other\ntags: playbook\n",
        BODY.format(t="Other", tl="", z=""),
    )
    note(
        root, "resources/gem-cars.md", "title: Gem cars\n", BODY.format(t="Gem", tl=TL, z=" blimp")
    )
    note(root, "resources/book.md", "title: Book\n", BODY.format(t="Book", tl="", z=""))
    note(
        root,
        "decisions/old.md",
        "title: Car plan\nstatus: superseded\n",
        BODY.format(t="Car plan", tl="", z=" old"),
    )
    note(
        root,
        "decisions/new.md",
        "title: Car plan\nstatus: accepted\ndate: 2026-12-01\n",
        BODY.format(t="Car plan", tl="", z=" new"),
    )
    note(root, f"journal/{day}.md", f"title: Journal {day}\n", BODY.format(t="J", tl="", z=" car"))
    return root


def _index(root) -> Index:
    v = Vault(root)
    return Index(v, Catalog.load(v))


def _recalls(ix, quiet=None):
    return {
        (q, chats): semantic.recall(ix, q, FakeEmbed(), limit=8, chats=chats, quiet=quiet)
        for q in ("automobile car motor", "what is the car plan now", "vehicle")
        for chats in (False, True)
    }


@pytest.mark.parametrize("quiet", [None, {"book": 0.5, "gem-cars": 0.0}])
def test_plain_pages_rank_as_the_full_pass_ranks_them(world, monkeypatch, quiet):
    ix = _index(world)
    got = _recalls(ix, quiet)
    seen = ix.memo("weigh_plain", dict)
    assert seen["cars"] is True  # the fast path ran
    if quiet is None:  # and a chat, a STALE page and a journal page each left it
        assert seen["gem-cars"] is False and seen["old"] is False
        assert seen[next(i for i in ix._notes if i[:2] == "20")] is False
    monkeypatch.setattr(semantic, "_plain", lambda *a: False)  # every page by `_factors`
    assert _recalls(_index(world), quiet) == got


def _scan(ix):  # the walk of every page the pool replaced
    return sorted(
        i
        for i, n in ix._notes.items()
        if n["kind"] == "note"
        and "playbook" in (t if isinstance(t := n["fields"].get("tags"), list) else [t])
    )


def test_the_pool_follows_a_playbook_added_changed_and_forgotten(world):
    v = Vault(world)
    ix = _index(world)
    assert sorted(ix.playbook_scopes) == _scan(ix) == ["car-playbook", "other-playbook"]
    note(world, "notes/new-playbook.md", "title: New\ntags: [playbook]\n", "# New\n")
    note(world, "notes/cars.md", "title: Cars\ntags: [playbook, x]\n", "# Cars\n")
    note(world, "notes/other-playbook.md", "title: Other\ntags: [misc]\n", "# Other\n")
    ix = _index(world)
    ix.refresh()
    assert sorted(ix.playbook_scopes) == _scan(ix) == ["car-playbook", "cars", "new-playbook"]
    v.path_for("note", "car-playbook").unlink()
    ix = _index(world)
    ix.refresh()
    assert sorted(ix.playbook_scopes) == _scan(ix) == ["cars", "new-playbook"]


def test_the_playbook_pool_gives_the_scan_of_every_page(world):
    ix = _index(world)
    pool = list(ix.playbook_scopes)
    assert sorted(pool) == ["car-playbook", "other-playbook"]
    args = (Vault(world), "how do I talk about cars", [], ix._notes, set(), None, [])
    full = prime.playbooks(*args)
    assert full and prime.playbooks(*args, pool=pool) == full
    assert prime.playbooks(*args[:4], {"car-playbook"}, *args[5:], pool=pool) == prime.playbooks(
        *args[:4], {"car-playbook"}, *args[5:]
    )


def test_a_prime_is_the_same_with_the_fast_paths_off(world, monkeypatch):
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    asks = ["How does a car motor work? Explain it.", "how do I talk about cars now"]
    fast = [Keepfold(Vault(world)).keepfold_prime(p)["context"] for p in asks]
    assert "[[car-playbook]]" in fast[1]
    monkeypatch.setattr(semantic, "_plain", lambda *a: False)
    full = prime.playbooks  # the scan of every page: no pool
    monkeypatch.setattr(prime, "playbooks", lambda *a, **k: full(*a[:9], **k))
    assert [Keepfold(Vault(world)).keepfold_prime(p)["context"] for p in asks] == fast
