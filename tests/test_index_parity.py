"""R71 brief F1: `Index` answers from the persistent store exactly as the in-memory index did.

`tests/fixtures/index_parity/*.json` were recorded with the in-memory `Index` before the change
(`KEEPFOLD_WRITE_PARITY=1 uv run pytest tests/test_index_parity.py` writes them again). Each
world (a small learning vault with private and hidden pages, playbooks and me/ pages; the search
bench corpus with the same extras) is read under four withhold sets, and every surface that
reads the index returns what the goldens hold: find, problems, title_matches, related, read and
its neighbours, linked_mistakes, the phonetic arms, semantic recall with the fake embedder, the
cascade, harvest and read-neighbour edges, X-ray's word counts. Without a withhold the scores
match too; under one, only ids and their order must (the shared store ranks with every page's
statistics, section 1.4 of the plan)."""

import hashlib
import importlib.util
import json
import os
import shutil
from pathlib import Path

import pytest
from conftest import FIXTURES, FakeEmbed, note

from keepfold import access, planner, semantic, xray
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.vault import Vault, VaultError

GOLD = FIXTURES / "index_parity"
WRITE = bool(os.environ.get("KEEPFOLD_WRITE_PARITY"))
REPORT = os.environ.get("KEEPFOLD_PARITY_REPORT")  # a JSON file the score differences go to
SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "bench_search.py"
DAY = "2026-12-01"
WITHHOLDS = ("none", "me", "playbook", "core")
TOL = 1e-9


def _bench():
    spec = importlib.util.spec_from_file_location("bench_search", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---- the worlds ------------------------------------------------------------------------

def _extras(root: Path, link: str, target: str) -> None:
    """Pages every world gets: me/ pages (one links out, a note links in), three playbooks with
    scopes work, learning and all, a private note, and a private domain with an area, a concept,
    a mistake and a problem under it (hidden by their parent). `link`: a page id the extras
    link to; `target`: a page id a me/ page links to."""
    note(root, "notes/wiki-live.md", 'title: "Live wiki note"\n',
         f"Links [[{link}]] and [[hush-c1]] and [[about]]. zebra marker word with two pointers.")
    note(root, "notes/links-to-me.md", 'title: "Links to me"\n',
         "See [[about]] and [[profile]]: two pointers and the weight limit.")
    for name, scope in (("work", '"work"'), ("learn", '"learning"'), ("all", None)):
        note(root, f"notes/playbook-{name}.md",
             f'title: "Playbook {name}"\ntags: ["playbook"]\n' + (f"scope: {scope}\n" if scope
                                                                  else ""),
             f"The {name} playbook says: two pointers, graph, pointers and a zebra.")
    note(root, "notes/private-note.md", 'title: "Private note"\nprivate: true\n',
         "Private zebra with two pointers and the weight limit.")
    note(root, "me/about.md", 'title: "About me"\n',
         f"Zebra about me. I like [[{target}]] and two pointers and the weight limit.")
    note(root, "me/health.md", 'title: "Health"\n', "Health notes: zebra, graph and sleep.")
    note(root, "domains/hush.md", 'id: "hush"\ntitle: "Hush"\nprivate: true\n', "# Hush\n")
    note(root, "areas/hush.sub.md", 'id: "hush.sub"\ntitle: "Hush sub"\ndomain: "hush"\n',
         "# Hush sub\n")
    note(root, "concepts/hush-c1.md",
         'id: "hush-c1"\ntitle: "Hush concept"\nparent: "[[hush.sub]]"\ndomain: "hush"\n',
         "# Hush concept\n\nHidden by its private domain: zebra, two pointers.")
    note(root, "mistakes/hush.slip.md",
         'id: "hush.slip"\ntitle: "Hush slip"\nconcepts: ["[[hush-c1]]"]\n',
         "# Hush slip\n\nA mistake about the hidden concept: zebra pointers.")
    note(root, "problems/hush-p.md",
         'id: "hush-p"\ntitle: "Hush problem"\nconcepts: ["[[hush-c1]]"]\nstatus: "todo"\n',
         "# Hush problem\n\nTwo pointers on the hidden concept.")


MINI_Q = ["two pointers", "2 pointers", "technique", "invariant", "off by one", "arrays",
          "secret", "private concept", "hush", "hush concept", "profile", "sum", "acme", "sprint",
          "playbook", "zebra", "weight limit", "graph", "dsa", "concept", "pointer", "health",
          '"two pointers"', "arrays -two", "live wiki", "sleep", "about me", "bhaarat", "z"]


def _mini(root: Path) -> list[str]:
    shutil.copytree(FIXTURES / "vault_mini", root)
    with (root / "catalog.yaml").open("a", encoding="utf-8", newline="\n") as f:
        f.write('  - id: "hush"\n    title: "Hush"\n    areas:\n      - id: "hush.sub"\n'
                '        title: "Hush sub"\n        concepts:\n          - id: "hush-c1"\n'
                '            title: "Hush concept"\n            aliases: []\n'
                '            requires: ["two-pointers"]\n')
    _extras(root, "two-pointers", "two-pointers")
    return MINI_Q


def _benchworld(root: Path) -> list[str]:
    root.mkdir()
    b = _bench()
    for d in b.load("docs.jsonl"):
        head = f"# {d['title']}\n\n"
        if d["kind"] == "note":
            b._page(root, f"notes/{d['id']}.md", {"title": d["title"], "date": d["day"]},
                    head + d["text"])
        elif d["kind"] == "chat":
            b._page(root, f"resources/{d['id']}.md", {"title": d["title"]},
                    f"{head}Timeline: [[{d['day']}]] · Source: {d['source']} · Date: {d['day']}"
                    f"\n\n{d['text']}")
        else:
            line = " · ".join(f"{k}: {d[v]}" for k, v in
                              (("Site", "site"), ("Channel", "channel"), ("Day", "day")) if d[v])
            b._page(root, f"browse/{d['id']}.md",
                    {"title": d["title"], "date": d["day"], "site": d["site"]}, head + line)
    _extras(root, "n-en-001", "n-en-001")
    qs = [q["q"] for q in b.load("questions.jsonl")]
    return qs[::4] + [q for q in qs if any(ord(c) > 0x7F for c in q)][:8] + [
        "zebra", "two pointers", "playbook", "n-en-001"]


WORLDS = {"mini": _mini, "bench": _benchworld}


def _withhold(name: str):
    if name == "none":
        return None
    if name == "me":  # a profiled client: every me/ page
        return lambda idx: {p.stem for p in idx.vault.note_paths("me")}
    if name == "playbook":  # a profile without the work scope: the playbooks scoped to work
        return lambda idx: {i for i, s in idx.playbook_scopes.items()
                            if not access.scope_own(frozenset({"core", "learning"}), s)}
    return lambda idx: set(idx._ids.values())  # core only: no page at all


# ---- the surfaces ------------------------------------------------------------------------
# a few readers reach into tables the Index owns; they go through its methods now and through
# the raw SQL the surfaces used when the goldens were recorded

def _edges_of(idx, i):
    if hasattr(idx, "edges_of"):
        return sorted(idx.edges_of(i))
    return sorted(idx.db.execute(
        "SELECT dst, type FROM edges WHERE src = ?1 UNION SELECT src, type FROM edges "
        "WHERE dst = ?1", (i,)).fetchall())


def _edges_into(idx, kinds):
    if hasattr(idx, "edges_into_kinds"):
        return sorted(idx.edges_into_kinds(kinds))
    return sorted(idx.db.execute(
        "SELECT e.src, e.dst FROM edges e JOIN nodes n ON n.id = e.dst "
        "WHERE n.kind IN ('assessment', 'decision')").fetchall())


def _edge_pairs(idx):
    if hasattr(idx, "edge_pairs"):
        return sorted(idx.edge_pairs())
    return sorted(idx.db.execute("SELECT src, dst FROM edges").fetchall())


def _phon(idx, match):
    if hasattr(idx, "phon_match"):
        return sorted(idx.phon_match(match))
    return sorted(idx.db.execute(f"SELECT id, {semantic.PHON_BM25} FROM phon WHERE phon MATCH ?",
                                 (match,)).fetchall())


class Rec:
    """What one case returns: `ids` (exact) and `scores` (compared only without a withhold)."""

    def __init__(self):
        self.ids: dict = {}
        self.scores: dict = {}

    def put(self, key: str, ids, scores=None):
        self.ids[key] = ids
        if scores is not None:
            self.scores[key] = [float(s) for s in scores]


def _ranked(d: dict) -> tuple[list, list]:
    order = sorted(d, key=lambda i: (-d[i], i))
    return order, [d[i] for i in order]


def snapshot(idx: Index, queries: list[str], ids: list[str], full: bool) -> Rec:
    r = Rec()
    notes = idx._notes
    r.put("notes", sorted(notes))
    r.put("private", sorted(idx._private))
    r.put("flagged", sorted(idx._flagged))
    r.put("playbooks", {i: s for i, s in sorted(idx.playbook_scopes.items())})
    r.put("files", sorted((idx._rel(p), i) for p, i in idx._ids.items()))
    r.put("stats", len(idx._stats))
    for q in queries:
        for tag, kw in (("", {}), ("any", {"any_word": True}), ("concept", {"kind": "concept"}),
                        ("note", {"kind": "note"}), ("syntax", {"syntax": True})):
            r.put(f"find:{tag}:{q}", idx.find(q, **kw))
        r.put(f"title:{q}", [idx.title_matches(q, None), idx.title_matches(q, "concept")])
        r.put(f"related:{q}", idx.related(q))
        r.put(f"problems:{q}", idx.problems(q))
    for k in ("due", "weak", "ready"):
        r.put(f"state:{k}", [idx.find("", kind=k), idx.find("two", kind=k)])
    r.put("problems", idx.problems())
    for i in ids:
        try:
            got = idx.read(i)
            r.put(f"read:{i}", {k: got[k] for k in ("id", "kind", "title", "state", "neighbours",
                                                    "open_mistakes", "next_refresh")}
                  | {"text": hashlib.sha1(got["text"].encode()).hexdigest(),
                     "fields": sorted(got["fields"])})
        except VaultError as e:
            r.put(f"read:{i}", {"err": e.code, "suggest": e.did_you_mean})
        r.put(f"mistakes:{i}", idx.linked_mistakes(i))
        r.put(f"edges:{i}", _edges_of(idx, i))
    for q in queries:
        for tag, d in (("kw", semantic._keyword(idx, q)), ("ph", semantic._phonetic(idx, q))):
            order, vals = _ranked(d)
            r.put(f"{tag}:{q}", order, vals)
        r.put(f"cover:{q}", sorted(semantic._cover(idx, q).items()))
        r.put(f"cover-phon:{q}", sorted(semantic._cover(idx, q, phon=True).items()))
        for n, (m, w) in enumerate(semantic._phon_terms(idx, q)):
            got = _phon(idx, m)
            r.put(f"phon:{q}:{n}", [i for i, _ in got], [s for _, s in got])
            if w:
                got = sorted(idx.phw(w))
                r.put(f"phw:{q}:{n}", [i for i, _ in got], [s for _, s in got])
    for i in ids[:40]:
        n = notes.get(i)
        if n is not None:
            for name in semantic._names(i, n["title"])[:2]:
                r.put(f"says:{i}:{' '.join(name)}", semantic._says(idx, name))
        r.put(f"neighbours:{i}", sorted(semantic._neighbours(idx, i)))
    if full:  # semantic recall with the fake embedder: the hybrid arms and the graph hop
        embed = _bench().prefixed(FakeEmbed())
        for q in queries[:24]:
            r.put(f"recall:{q}", [h["id"] for h in semantic.recall(idx, q, embed, 8, near=True)])
            r.put(f"recall-hop:{q}", [h["id"] for h in semantic.recall(idx, q, embed, 8, 2)])
    r.put("cascade", _edges_into(idx, ("assessment", "decision")))
    r.put("harvest", _edge_pairs(idx))
    words = sorted({w for q in queries for w in xray._words(q)}) + ["zebra", "playbook"]
    r.put("xray", sorted(xray._rarity(idx, words).items()))
    return r


def _build(root: Path, how: str, withhold: str, monkeypatch) -> Index:
    if how == "memory":
        monkeypatch.setenv("KEEPFOLD_INDEX", "memory")
    v = Vault(root)
    cat = Catalog.load(v)
    idx = Index(v, cat, withhold=_withhold(withhold), save=(how != "private"))
    idx.states, idx.day = planner.current_states(v, DAY, cat)[0], DAY
    idx.refresh()
    return idx


def _pick(idx_ids: list[str], world: str) -> list[str]:
    step = 1 if world == "mini" else 7
    extra = ["hush", "hush.sub", "hush-c1", "hush.slip", "hush-p", "about", "health", "profile",
             "private-note", "playbook-work", "playbook-learn", "playbook-all", "wiki-live",
             "links-to-me", "secret-diary", "two-pointers", "nope-not-a-page"]
    return sorted(set(idx_ids[::step]) | set(extra))


def _world_ids(root: Path) -> list[str]:
    return sorted(p.stem for p in root.rglob("*.md") if ".keepfold" not in p.parts)


CASES = [(w, h, how) for w in WORLDS for h in WITHHOLDS for how in ("shared", "private", "memory")
         if w == "mini" or how != "memory"]


@pytest.fixture(scope="module")
def worlds(tmp_path_factory):
    out = {}
    for name, make in WORLDS.items():
        root = tmp_path_factory.mktemp(f"parity-{name}") / "vault"
        out[name] = (root, make(root))
    return out


def _golden(world: str, withhold: str) -> Path:
    return GOLD / f"{world}-{withhold}.json"


def _check(world, withhold, rec: Rec):
    path = _golden(world, withhold)
    if WRITE:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"ids": rec.ids, "scores": rec.scores}, sort_keys=True,
                                   ensure_ascii=False, indent=0) + "\n", encoding="utf-8")
        return
    gold = json.loads(path.read_text("utf-8"))
    got = json.loads(json.dumps(rec.ids, ensure_ascii=False))  # tuples to lists
    bad = [k for k in gold["ids"] if gold["ids"][k] != got.get(k)] \
        + [k for k in got if k not in gold["ids"]]
    assert not bad, f"{world}/{withhold}: {len(bad)} surfaces differ, first: {bad[:5]}"
    diffs = {}
    for k, want in gold["scores"].items():
        have = rec.scores.get(k, [])
        assert len(have) == len(want), k
        worst = max((abs(a - b) / max(abs(b), 1e-12) for a, b in zip(have, want, strict=True)),
                    default=0.0)
        if worst > TOL:
            diffs[k] = worst
    if withhold == "none":
        assert not diffs, f"{world}/{withhold}: scores differ, first: {sorted(diffs)[:5]}"
    elif REPORT:
        p = Path(REPORT)
        old = json.loads(p.read_text("utf-8")) if p.exists() else {}
        old[f"{world}/{withhold}"] = {"n_scored": len(gold["scores"]), "differ": len(diffs),
                                      "worst": max(diffs.values(), default=0.0),
                                      "keys": sorted(diffs)[:10]}
        p.write_text(json.dumps(old, indent=1), encoding="utf-8")


@pytest.mark.parametrize("world,withhold,how", CASES)
def test_parity_goldens(worlds, tmp_path, monkeypatch, world, withhold, how):
    if WRITE and how != "shared":
        pytest.skip("goldens are recorded once, from the shared index")
    root, queries = worlds[world]
    work = tmp_path / "vault"  # a copy: every case reads a vault of its own
    shutil.copytree(root, work)
    idx = _build(work, how, withhold, monkeypatch)
    ids = _pick(_world_ids(work), world)
    _check(world, withhold, snapshot(idx, queries, ids, full=True))
