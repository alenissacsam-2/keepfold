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
    note(
        root,
        "notes/wiki-live.md",
        'title: "Live wiki note"\n',
        f"Links [[{link}]] and [[hush-c1]] and [[about]]. zebra marker word with two pointers.",
    )
    note(
        root,
        "notes/links-to-me.md",
        'title: "Links to me"\n',
        "See [[about]] and [[profile]]: two pointers and the weight limit.",
    )
    for name, scope in (("work", '"work"'), ("learn", '"learning"'), ("all", None)):
        note(
            root,
            f"notes/playbook-{name}.md",
            f'title: "Playbook {name}"\ntags: ["playbook"]\n'
            + (f"scope: {scope}\n" if scope else ""),
            f"The {name} playbook says: two pointers, graph, pointers and a zebra.",
        )
    note(
        root,
        "notes/private-note.md",
        'title: "Private note"\nprivate: true\n',
        "Private zebra with two pointers and the weight limit.",
    )
    note(
        root,
        "me/about.md",
        'title: "About me"\n',
        f"Zebra about me. I like [[{target}]] and two pointers and the weight limit.",
    )
    note(root, "me/health.md", 'title: "Health"\n', "Health notes: zebra, graph and sleep.")
    note(root, "domains/hush.md", 'id: "hush"\ntitle: "Hush"\nprivate: true\n', "# Hush\n")
    note(
        root,
        "areas/hush.sub.md",
        'id: "hush.sub"\ntitle: "Hush sub"\ndomain: "hush"\n',
        "# Hush sub\n",
    )
    note(
        root,
        "concepts/hush-c1.md",
        'id: "hush-c1"\ntitle: "Hush concept"\nparent: "[[hush.sub]]"\ndomain: "hush"\n',
        "# Hush concept\n\nHidden by its private domain: zebra, two pointers.",
    )
    note(
        root,
        "mistakes/hush.slip.md",
        'id: "hush.slip"\ntitle: "Hush slip"\nconcepts: ["[[hush-c1]]"]\n',
        "# Hush slip\n\nA mistake about the hidden concept: zebra pointers.",
    )
    note(
        root,
        "problems/hush-p.md",
        'id: "hush-p"\ntitle: "Hush problem"\nconcepts: ["[[hush-c1]]"]\nstatus: "todo"\n',
        "# Hush problem\n\nTwo pointers on the hidden concept.",
    )


MINI_Q = [
    "two pointers",
    "2 pointers",
    "technique",
    "invariant",
    "off by one",
    "arrays",
    "secret",
    "private concept",
    "hush",
    "hush concept",
    "profile",
    "sum",
    "acme",
    "sprint",
    "playbook",
    "zebra",
    "weight limit",
    "graph",
    "dsa",
    "concept",
    "pointer",
    "health",
    '"two pointers"',
    "arrays -two",
    "live wiki",
    "sleep",
    "about me",
    "bhaarat",
    "z",
]


def _mini(root: Path) -> list[str]:
    shutil.copytree(FIXTURES / "vault_mini", root)
    with (root / "catalog.yaml").open("a", encoding="utf-8", newline="\n") as f:
        f.write(
            '  - id: "hush"\n    title: "Hush"\n    areas:\n      - id: "hush.sub"\n'
            '        title: "Hush sub"\n        concepts:\n          - id: "hush-c1"\n'
            '            title: "Hush concept"\n            aliases: []\n'
            '            requires: ["two-pointers"]\n'
        )
    _extras(root, "two-pointers", "two-pointers")
    return MINI_Q


def _benchworld(root: Path) -> list[str]:
    root.mkdir()
    b = _bench()
    for d in b.load("docs.jsonl"):
        head = f"# {d['title']}\n\n"
        if d["kind"] == "note":
            b._page(
                root,
                f"notes/{d['id']}.md",
                {"title": d["title"], "date": d["day"]},
                head + d["text"],
            )
        elif d["kind"] == "chat":
            b._page(
                root,
                f"resources/{d['id']}.md",
                {"title": d["title"]},
                f"{head}Timeline: [[{d['day']}]] · Source: {d['source']} · Date: {d['day']}"
                f"\n\n{d['text']}",
            )
        else:
            line = " · ".join(
                f"{k}: {d[v]}"
                for k, v in (("Site", "site"), ("Channel", "channel"), ("Day", "day"))
                if d[v]
            )
            b._page(
                root,
                f"browse/{d['id']}.md",
                {"title": d["title"], "date": d["day"], "site": d["site"]},
                head + line,
            )
    _extras(root, "n-en-001", "n-en-001")
    qs = [q["q"] for q in b.load("questions.jsonl")]
    return (
        qs[::4]
        + [q for q in qs if any(ord(c) > 0x7F for c in q)][:8]
        + ["zebra", "two pointers", "playbook", "n-en-001"]
    )


WORLDS = {"mini": _mini, "bench": _benchworld}


def _withhold(name: str):
    if name == "none":
        return None
    if name == "me":  # a profiled client: every me/ page
        return lambda idx: {p.stem for p in idx.vault.note_paths("me")}
    if name == "playbook":  # a profile without the work scope: the playbooks scoped to work
        return lambda idx: {
            i
            for i, s in idx.playbook_scopes.items()
            if not access.scope_own(frozenset({"core", "learning"}), s)
        }
    return lambda idx: set(idx._ids.values())  # core only: no page at all


# ---- the surfaces ------------------------------------------------------------------------
# a few readers reach into tables the Index owns; they go through its methods now and through
# the raw SQL the surfaces used when the goldens were recorded


def _edges_of(idx, i):
    if hasattr(idx, "edges_of"):
        return sorted(idx.edges_of(i))
    return sorted(
        idx.db.execute(
            "SELECT dst, type FROM edges WHERE src = ?1 UNION SELECT src, type FROM edges "
            "WHERE dst = ?1",
            (i,),
        ).fetchall()
    )


def _edges_into(idx, kinds):
    if hasattr(idx, "edges_into_kinds"):
        return sorted(idx.edges_into_kinds(kinds))
    return sorted(
        idx.db.execute(
            "SELECT e.src, e.dst FROM edges e JOIN nodes n ON n.id = e.dst "
            "WHERE n.kind IN ('assessment', 'decision')"
        ).fetchall()
    )


def _edge_pairs(idx):
    if hasattr(idx, "edge_pairs"):
        return sorted(idx.edge_pairs())
    return sorted(idx.db.execute("SELECT src, dst FROM edges").fetchall())


def _phon(idx, match):
    if hasattr(idx, "phon_match"):
        return sorted(idx.phon_match(match))
    return sorted(
        idx.db.execute(
            f"SELECT id, {semantic.PHON_BM25} FROM phon WHERE phon MATCH ?", (match,)
        ).fetchall()
    )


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
        for tag, kw in (
            ("", {}),
            ("any", {"any_word": True}),
            ("concept", {"kind": "concept"}),
            ("note", {"kind": "note"}),
            ("syntax", {"syntax": True}),
        ):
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
            r.put(
                f"read:{i}",
                {
                    k: got[k]
                    for k in (
                        "id",
                        "kind",
                        "title",
                        "state",
                        "neighbours",
                        "open_mistakes",
                        "next_refresh",
                    )
                }
                | {
                    "text": hashlib.sha1(got["text"].encode()).hexdigest(),
                    "fields": sorted(got["fields"]),
                },
            )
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
    extra = [
        "hush",
        "hush.sub",
        "hush-c1",
        "hush.slip",
        "hush-p",
        "about",
        "health",
        "profile",
        "private-note",
        "playbook-work",
        "playbook-learn",
        "playbook-all",
        "wiki-live",
        "links-to-me",
        "secret-diary",
        "two-pointers",
        "nope-not-a-page",
    ]
    return sorted(set(idx_ids[::step]) | set(extra))


def _world_ids(root: Path) -> list[str]:
    return sorted(p.stem for p in root.rglob("*.md") if ".keepfold" not in p.parts)


CASES = [
    (w, h, how)
    for w in WORLDS
    for h in WITHHOLDS
    for how in ("shared", "private", "memory")
    if w == "mini" or how != "memory"
]


@pytest.fixture(scope="module")
def worlds(tmp_path_factory):
    out = {}
    for name, make in WORLDS.items():
        root = tmp_path_factory.mktemp(f"parity-{name}") / "vault"
        out[name] = (root, make(root))
    return out


def _golden(world: str, withhold: str) -> Path:
    return GOLD / f"{world}-{withhold}.json"


# What a ranking decides: a profiled client's results come from the shared index, whose BM25
# statistics count every page, so their order and top-k can move a little; the candidates (every
# page a query finds) and everything that is not a ranking are exact.
SOFT = ("find:", "title:", "related:", "kw:", "ph:", "says:", "recall:", "recall-hop:")
FULL = ("kw:", "ph:")


def _names(v) -> list[str]:
    """The page ids a ranked surface names, in its order."""
    if isinstance(v, str):
        return [v]
    if isinstance(v, dict):
        return [v["id"]] if "id" in v else []
    return [i for x in v for i in _names(x)]


def _check(world, withhold, rec: Rec, held: frozenset = frozenset()):
    path = _golden(world, withhold)
    if WRITE:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(
                {"ids": rec.ids, "scores": rec.scores}, sort_keys=True, ensure_ascii=False, indent=0
            )
            + "\n",
            encoding="utf-8",
        )
        return
    gold = json.loads(path.read_text("utf-8"))
    got = json.loads(json.dumps(rec.ids, ensure_ascii=False))  # tuples to lists
    for k in gold["ids"]:  # the old edge lists named a withheld page, which every caller dropped
        if k.startswith(("edges:", "neighbours:", "harvest")):
            gold["ids"][k] = [e for e in gold["ids"][k] if not held & set(e)]
    soft = withhold != "none"
    keys = set(gold["ids"]) | set(got)
    bad = [
        k
        for k in sorted(keys)
        if gold["ids"].get(k) != got.get(k) and not (soft and k.startswith(SOFT))
    ]
    assert not bad, (
        f"{world}/{withhold}: {len(bad)} surfaces differ, first: {bad[:5]}; "
        f"{bad[0]}: want {str(gold['ids'].get(bad[0]))[:300]} got {str(got.get(bad[0]))[:300]}"
    )
    ranked = [k for k in sorted(keys) if soft and k.startswith(SOFT)]
    shown = set(got["notes"])  # what this view may show
    reordered = changed = 0
    for k in ranked:
        have, want = _names(got[k]), _names(gold["ids"][k])
        assert set(have) <= shown, f"{world}/{withhold}: {k} names a page the view may not show"
        if k.startswith(FULL):
            assert sorted(have) == sorted(want), f"{world}/{withhold}: {k} finds other pages"
        reordered += have != want and set(have) == set(want)
        changed += set(have) != set(want)
    diffs = {}
    for k, want in gold["scores"].items():
        have = rec.scores.get(k, [])
        assert len(have) == len(want), k
        if soft and k.startswith(FULL):  # the order moved with the ranking: score by page
            a, b = (
                dict(zip(got[k], have, strict=True)),
                dict(zip(gold["ids"][k], want, strict=True)),
            )
            assert a.keys() == b.keys(), k
            pairs = [(a[i], b[i]) for i in a]
        else:
            pairs = list(zip(have, want, strict=True))
        worst = max((abs(x - y) / max(abs(y), 1e-12) for x, y in pairs), default=0.0)
        if worst > TOL:
            diffs[k] = worst
    if not soft:
        assert not diffs, f"{world}/{withhold}: scores differ, first: {sorted(diffs)[:5]}"
    elif REPORT:
        p = Path(REPORT)
        old = json.loads(p.read_text("utf-8")) if p.exists() else {}
        old[f"{world}/{withhold}"] = {
            "ranked_lists": len(ranked),
            "same_order": len(ranked) - reordered - changed,
            "reordered_same_set": reordered,
            "other_top_k": changed,
            "scores": len(gold["scores"]),
            "scores_differ": len(diffs),
            "worst_rel_diff": max(diffs.values(), default=0.0),
        }
        p.write_text(json.dumps(old, indent=1, sort_keys=True), encoding="utf-8")


@pytest.mark.parametrize("world,withhold,how", CASES)
def test_parity_goldens(worlds, tmp_path, monkeypatch, world, withhold, how):
    if WRITE and how != "shared":
        pytest.skip("goldens are recorded once, from the shared index")
    root, queries = worlds[world]
    work = tmp_path / "vault"  # a copy: every case reads a vault of its own
    shutil.copytree(root, work)
    idx = _build(work, how, withhold, monkeypatch)
    ids = _pick(_world_ids(work), world)
    _check(world, withhold, snapshot(idx, queries, ids, full=True), idx._withheld)


# ---- the view's own promises ---------------------------------------------------------------


def _vault(tmp_path) -> Vault:
    root = tmp_path / "vault"
    shutil.copytree(FIXTURES / "vault_mini", root)
    note(
        root,
        "notes/secret-a.md",
        'title: "Secret A"\n',
        "Quuxterm and shibboleth with a link to [[two-pointers]] and [[secret-b]].",
    )
    note(root, "notes/secret-b.md", 'title: "Secret B"\n', "Quuxterm again, linking [[secret-a]].")
    note(
        root,
        "notes/other.md",
        'title: "Other"\n',
        "Quuxterm and two pointers, and a mention of [[secret-a]].",
    )
    return Vault(root)


def test_withheld_never_in_edges_phon_vocab(tmp_path):
    """A withheld page lives in the shared store, in its edges, nodes, phonetic rows and word
    counts, but no method of a view that withholds it names it or counts it (Review Focus 1);
    a second view of the same store, that withholds nothing, still sees it."""
    v = _vault(tmp_path)
    cat = Catalog.load(v)
    ids = {"secret-a", "secret-b"}
    wide = Index(v, cat)
    narrow = Index(v, cat, withhold=lambda i: ids)
    assert wide._store is narrow._store  # one copy of the pages for both
    assert "secret-a" in {o for o, _ in wide.edges_of("two-pointers")}
    assert "secret-a" in {s for s, _ in wide.edge_pairs()}
    for i in ids:
        assert i not in narrow._notes and not narrow.visible(i) and i in narrow._private
        assert all(o not in ids for o, _ in narrow.edges_of(i))
        assert narrow.linked_mistakes(i) == []
        with pytest.raises(VaultError):
            narrow.read(i)
    assert all(o not in ids for o, _ in narrow.edges_of("two-pointers"))
    assert all(o not in ids for o, _ in narrow.edges_of("other"))
    assert not {s for s, _ in narrow.edge_pairs()} & ids
    assert wide.edges_into_kinds(("note",))
    assert all(s not in ids and d not in ids for s, d in narrow.edges_into_kinds(("note",)))
    for m in ('"shibboleth"', '"quuxterm"'):
        assert not set(narrow.fts_ids(m)) & ids and set(wide.fts_ids(m)) & ids
        assert not {i for i, _ in narrow.fts_scores(m)} & ids
    assert not narrow.fts_any('"shibboleth"') and wide.fts_any('"shibboleth"')
    assert not {i for i, _ in narrow.phon_match('{names body latin} : "quuxterm"')} & ids
    assert not set(narrow.phw_match('"quuxterm"')) & ids
    n_wide, df_wide = wide.vocab(["quuxterm", "shibboleth"])
    n_narrow, df_narrow = narrow.vocab(["quuxterm", "shibboleth"])
    assert n_narrow == n_wide - 2
    assert df_wide == {"quuxterm": 3, "shibboleth": 1}
    assert df_narrow.get("quuxterm") == 1 and not df_narrow.get("shibboleth")
    assert [h["id"] for h in narrow.find("quuxterm")] == ["other"]
    assert {h["id"] for h in wide.find("quuxterm")} == {"other", *ids}
    assert not {h["id"] for h in narrow.related("two pointers")} & ids
    assert narrow.title_matches("Secret", None) == [] and wide.title_matches("Secret", None)


def test_read_your_writes_without_scan(tmp_path, monkeypatch):
    """A page written through the vault is in the next read, with no stat scan: the write
    marked its file (Vault.on_track), and `refresh(scan=False)` or any read applies it."""
    from keepfold.index_store import IndexStore

    v = _vault(tmp_path)
    idx = Index(v, Catalog.load(v))
    monkeypatch.setattr(IndexStore, "_scan", lambda self: pytest.fail("a stat scan ran"))
    v.create_note("note", "fresh", {"title": "Fresh"}, "# Fresh\n\nVelociraptor text.\n")
    assert idx._store.pending()
    assert idx.refresh(scan=False) == 1
    assert [h["id"] for h in idx.find("velociraptor")] == ["fresh"]
    v.create_note("note", "fresher", {"title": "Fresher"}, "# Fresher\n\nPterodactyl text.\n")
    assert [h["id"] for h in idx.find("pterodactyl")] == ["fresher"]  # a read applies it too
    v.write_text(v.root / "notes" / "fresh.md", '---\ntitle: "Fresh"\n---\nTriceratops now.\n')
    assert idx.find("velociraptor") == [] and [h["id"] for h in idx.find("triceratops")] == [
        "fresh"
    ]  # the written file is read again, whatever its stat says
    v.remove(v.root / "notes" / "fresh.md")
    assert idx.find("triceratops") == [] and "fresh" not in idx._notes


def test_outside_edit_seen_after_rescan(tmp_path):
    """A page an editor saves is seen by the stat scan (`refresh`), not before."""
    v = _vault(tmp_path)
    idx = Index(v, Catalog.load(v))
    p = v.root / "notes" / "other.md"
    p.write_text(
        '---\ntitle: "Other"\n---\nNow about diplodocus and nothing else, longer.\n',
        encoding="utf-8",
    )
    assert idx.find("diplodocus") == []  # nothing wrote it through the vault: no cue yet
    assert idx.refresh() >= 1
    assert [h["id"] for h in idx.find("diplodocus")] == ["other"]
    assert "other" not in [h["id"] for h in idx.find("quuxterm")]
    p.unlink()
    idx.refresh()
    assert idx.find("diplodocus") == [] and "other" not in idx._notes


def _child_writes(root: str) -> None:
    v = Vault(Path(root))
    idx = Index(v, Catalog.load(v))
    v.create_note("note", "from-child", {"title": "Child"}, "# Child\n\nAnkylosaurus text.\n")
    idx.refresh(scan=False)


def test_cross_process_poll(tmp_path):
    """What another process commits to the store is in this process's next read, with no
    refresh of ours (PRAGMA data_version moved, so the changed rows are loaded)."""
    import multiprocessing

    v = _vault(tmp_path)
    idx = Index(v, Catalog.load(v))
    assert idx.find("ankylosaurus") == [] and "from-child" not in idx._notes
    gen = idx.gen
    p = multiprocessing.get_context("spawn").Process(target=_child_writes, args=(str(v.root),))
    p.start()
    p.join(120)
    assert p.exitcode == 0
    assert [h["id"] for h in idx.find("ankylosaurus")] == ["from-child"]
    assert "from-child" in idx._notes and idx.gen != gen
    assert "from-child" in idx._ids.values()


def test_no_raw_table_sql_outside_index():
    """Only index.py and index_store.py touch the store's tables: every other module asks an
    Index method, which applies the view's withhold set (Review Focus 1). index_ro.py is the one
    other reader: the hook's read-only open (F2), which sees owner pages through no view and is
    never used by a server. graph.py (R60) is the third: its fill reads page text and gens as the
    store's own consumer, and `neighbours` goes through `Index._q`, so the withhold set applies."""
    import re

    root = Path(__file__).resolve().parent.parent
    pat = re.compile(
        r"\b(FROM|JOIN)\s+(phon|phw|edges|nodes|fts|fts_v|pages|derived)\b"
        r"|fts5vocab|INSERT\s+INTO\s+(phon|phw|edges|nodes|fts)\b"
    )  # SQL, not prose
    own = {
        root / "src" / "keepfold" / "index_ro.py",
        root / "src" / "keepfold" / "graph.py",
        # verify-forgotten (B1 T1) reads fts5vocab in a temp COPY of any database to report
        # counts of a forgotten string; it serves no client, so no withhold set applies
        root / "src" / "keepfold" / "verify_forgotten.py",
        # the hot postings (R71 B3) are the store's own: rowids and counts of fts, handed to
        # Index, which maps them to ids and drops the withheld ones after scoring
        root / "src" / "keepfold" / "hot.py",
        # a connector's own database (its own fts table, principals joined in SQL), not the index
        root / "ee" / "keepfold_business" / "src" / "keepfold_business" / "conn_store.py",
    }
    own_dirs = {
        root / "src" / "keepfold" / "index_store",
        root / "src" / "keepfold" / "index",
    }  # the two packages
    hits = [
        f"{p.relative_to(root)}:{n}"
        for tree in (root / "src", root / "ee")
        for p in tree.rglob("*.py")
        if p not in own and not (set(p.parents) & own_dirs) and "tests" not in p.parts
        for n, line in enumerate(p.read_text("utf-8", "replace").splitlines(), 1)
        if pat.search(line)
    ]
    assert not hits, f"raw index-table SQL outside index.py and index_store.py: {hits}"


def test_a_view_that_never_writes_leaves_the_folder_alone(tmp_path):
    """`save=False` (the app's dry run, a team request) has a store of its own, in memory: no
    index.db, and no deleted snapshot, however the other views fare."""
    v = _vault(tmp_path)
    (v.root / ".keepfold").mkdir(exist_ok=True)
    snap = v.root / ".keepfold" / "index-snapshot.json"
    snap.write_text('{"schema": 1, "files": {}}', "utf-8")
    idx = Index(v, Catalog.load(v), save=False)
    assert idx._store.mode == "memory" and [h["id"] for h in idx.find("quuxterm")]
    assert not (v.root / ".keepfold" / "index.db").exists() and snap.is_file()
    wide = Index(v, Catalog.load(v))
    assert wide._store is not idx._store and (v.root / ".keepfold" / "index.db").is_file()
    idx.close()


def test_a_client_that_withholds_pages_gets_rank_order_without_scores(tmp_path):
    """The shared index scores with every page's statistics (section 1.4), so a client with a
    withhold set (here a reader: the me/ pages not shared with work) never gets a number out of
    keepfold_recall, only the order; the owner, who withholds nothing, still does (A3, Q2)."""
    from keepfold.mcp_server import Keepfold

    v = _vault(tmp_path)
    owner = Keepfold(v)
    reader = Keepfold(v, role="reader")
    got = owner.keepfold_recall("quuxterm")["hits"]
    assert got and all("score" in h for h in got)
    held = reader.keepfold_recall("quuxterm")["hits"]
    assert [h["id"] for h in held] and not any("score" in h for h in held)
    assert reader.index._withheld and not owner.index._withheld
