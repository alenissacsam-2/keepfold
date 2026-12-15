"""R54b: the keyword-only rank stops weighing hits once none can reach the top (semantic._PRUNE).
It must return what the full pass returns: ids, order, scores, match labels and via, on a vault of
2,000 pages with quiet weights, STALE pages, recent journals, chats, links and own pages."""

import random
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest
from conftest import _vault, note

from keepfold import semantic
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.vault import Vault

PAGES = 2000
VOCAB = [f"w{i}" for i in range(60)] + ["alpha", "bravo", "harbor", "lantern", "orchard"]
TL = "Timeline: [[2026-05-01]] · Source: Gemini · Date: {d}\n\n"


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("prune")
    with pytest.MonkeyPatch.context() as mp:
        h = tmp / "home"
        h.mkdir()
        for var in ("HOME", "USERPROFILE"):
            mp.setenv(var, str(h))
        mp.setattr(Path, "home", classmethod(lambda cls: h))
        root = _vault(tmp, commit=False, contract=True)
        rng = np.random.default_rng(7)
        today = datetime.now(UTC).date()
        for i in range(PAGES):
            words = [VOCAB[(int(z) - 1) % len(VOCAB)] for z in rng.zipf(1.3, 40)]
            body = f"# Page {i}\n\n" + " ".join(words) + "\n"
            link = f'related: ["[[p{i - 1}]]"]\n' if i % 5 else ""
            day = (today - timedelta(days=int(rng.integers(0, 400)))).isoformat()
            if i % 10 == 0:
                note(
                    root, f"journal/{day}-{i}.md", f"title: Journal {i}\ndate: {day}\n{link}", body
                )
            elif i % 10 == 1:
                note(
                    root, f"resources/p{i}.md", f"title: Chat {i}\n{link}", TL.format(d=day) + body
                )
            elif i % 10 == 2:
                st = "superseded" if i % 20 == 2 else "accepted"
                note(
                    root,
                    f"decisions/p{i}.md",
                    f"title: Dec {i}\nstatus: {st}\ndate: {day}\n{link}",
                    body,
                )
            else:
                note(root, f"notes/p{i}.md", f"title: Note {i}\n{link}", body)
        v = Vault(root)
        yield Index(v, Catalog.load(v))


def _run(ix, q, limit, hops, chats, quiet, keep):
    return semantic.recall(ix, q, None, limit=limit, hops=hops, chats=chats, quiet=quiet, keep=keep)


@pytest.mark.slow
def test_the_pruned_keyword_rank_is_the_full_pass(world, monkeypatch):
    ix, rng = world, random.Random(11)
    ids = sorted(ix._notes)
    cases, labels = 0, set()
    for n in range(70):
        q = " ".join(rng.sample(VOCAB, rng.choice([1, 2, 2, 3])))
        if n % 7 == 0:
            q = "what is the " + q + " now"  # is_current: the stronger recency
        quiet = (
            None
            if n % 3 == 0
            else {i: rng.choice([0.0, 0.5, 1.5, 2.0]) for i in rng.sample(ids, 60)}
        )
        own = set(rng.sample(ids, rng.choice([0, 0, 2, 6])))
        m = rng.randrange(2, 5)
        keep = None if n % 4 else (lambda i, m=m: sum(map(ord, i)) % m != 0)
        monkeypatch.setattr(semantic, "_own_pages", lambda index, query, own=own: own)
        for limit in (1, 5, 20, 50):
            for hops in (0, 1, 2):
                chats = n % 5 == 0
                monkeypatch.setattr(semantic, "_PRUNE", True)
                got = _run(ix, q, limit, hops, chats, quiet, keep)
                monkeypatch.setattr(semantic, "_PRUNE", False)
                assert got == _run(ix, q, limit, hops, chats, quiet, keep), (q, limit, hops)
                labels |= {h["match"] for h in got}
                cases += 1
    assert cases == 70 * 12
    assert {"keyword", "linked"} <= labels  # the bridges were there to compare


def test_a_broad_query_weighs_only_the_front_of_the_hits(world, monkeypatch):
    kw = semantic._keyword(world, "w0")
    assert len(kw) > 1000  # a broad query
    weighed = []
    real = semantic._plain
    monkeypatch.setattr(semantic, "_plain", lambda *a: weighed.append(a[1]) or real(*a))
    semantic.recall(world, "w0", None, limit=5, hops=0)
    assert 0 < len(set(weighed)) < len(kw) // 2
