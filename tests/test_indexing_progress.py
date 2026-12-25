"""A big first embedding says how far it got ("Indexing 3,000 of 6,049"): the count rides the
home poll (`indexing`) and the notes folder facts, counts only, and is gone when it ends."""

import pytest
from conftest import FakeEmbed, note

from keepfold.app import server, status
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.semantic import vector_fill
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")


class Watching(FakeEmbed):
    """An embedder that notes the progress the app would show at each call (a slowed indexer)."""

    def __init__(self, app):
        super().__init__()
        self.app, self.seen = app, []

    def __call__(self, texts):
        self.seen.append(self.app.home_version()["indexing"])
        return super().__call__(texts)


def test_the_count_climbs_while_the_notes_are_embedded_and_is_gone_when_done(root, monkeypatch):
    monkeypatch.setattr(vector_fill, "INDEXING_MIN", 3)
    for i in range(10):
        note(root, f"notes/n{i}.md", f"title: N{i}\n", f"# N{i}\n\nbody {i}")
    (root / ".keepfold").mkdir(exist_ok=True)
    app, v = server.App(root), Vault(root)
    assert app.home_version()["indexing"] is None  # nothing runs
    embed = Watching(app)
    monkeypatch.setattr(vector_fill, "BATCH", 4)
    vector_fill.vectors(Index(v, Catalog.load(v)), embed, 4)
    got = [s for s in embed.seen if s]
    done, totals = [s["done"] for s in got], {s["total"] for s in got}
    assert len(done) >= 3 and done == sorted(done) and len(set(done)) == len(done)  # counts up
    assert len(totals) == 1 and done[-1] <= totals.pop()  # of all the notes that lacked vectors
    assert app.home_version()["indexing"] is None and status.facts.vault(root)["indexing"] is None


def test_a_few_edited_notes_show_no_progress_line(root, monkeypatch):
    for i in range(3):
        note(root, f"notes/n{i}.md", f"title: N{i}\n", f"# N{i}\n\nbody {i}")
    (root / ".keepfold").mkdir(exist_ok=True)
    app, v = server.App(root), Vault(root)
    embed = Watching(app)
    vector_fill.vectors(Index(v, Catalog.load(v)), embed, 4)
    assert embed.seen and not any(embed.seen)
