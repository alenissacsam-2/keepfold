"""A moved folder re-embeds nothing: the store's manifest is compared by (mtime, size), not path."""

import os
import shutil
from pathlib import Path

import pytest
from conftest import FakeEmbed, note

from keepfold import semantic
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")
N = 4
Q = "vehicle"


@pytest.fixture
def root(tmp_path):
    r = tmp_path / "vault"
    shutil.copytree(Path(__file__).parent / "fixtures" / "vault_mini", r)
    for k in range(N):
        note(r, f"resources/p{k}.md", f"title: P{k}\n", f"# P{k}\n\nAutomobile car vehicle {k}.")
    return r


def _move(root):
    """The chat-archive move: the pages go to archive/chats/ with their mtimes."""
    (root / "archive").mkdir()
    (root / "resources").rename(root / "archive/chats")


def _queued(root, fake):
    """Heads embedded by a fill in a fresh process."""
    semantic._MEM.clear()
    semantic._DONE.clear()
    v = Vault(root)
    fake.texts.clear()
    semantic.vectors(Index(v, Catalog.load(v)), fake, 4)
    return len(fake.texts)


def test_a_moved_folder_queues_nothing_and_search_finds_the_pages(root):
    fake = FakeEmbed()
    assert _queued(root, fake) >= N
    _move(root)
    assert _queued(root, fake) == 0
    v = Vault(root)
    got = {h["id"] for h in semantic.recall(Index(v, Catalog.load(v)), Q, fake, limit=20)}
    assert got >= {f"p{k}" for k in range(N)}


def test_after_a_move_an_edit_re_embeds_one_and_a_delete_drops_one(root):
    fake = FakeEmbed()
    _queued(root, fake)
    _move(root)
    p = note(root, "archive/chats/p0.md", "title: P0\n", "# P0\n\nChanged text.")
    os.utime(p, ns=(p.stat().st_atime_ns, p.stat().st_mtime_ns + 1_000_000_000))
    (root / "archive/chats/p1.md").unlink()
    assert _queued(root, fake) == 1
    semantic._MEM.clear()
    assert {"p0", "p2", "p3"} <= set(semantic._read(root)) and "p1" not in semantic._read(root)
