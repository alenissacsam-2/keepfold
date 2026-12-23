"""Read-only walks served from the search store (`vault.read_notes`).

Each caller that only reads the notes it walks gives the same output with the walk fed by the
store as with the YAML parse (the golden tests: one vault, two copies, one run with the store
read and one with it refused), a page edited outside Keepfold after the store was built reads
as the file says, and `_PARSED` is capped."""

import datetime as dt
import json
import os
import shutil
import sqlite3
import time
from pathlib import Path

import anyio
import pytest
from mcp import Client

from keepfold import (
    catalog,
    duplicates,
    export_notes,
    index_ro,
    index_store,
    know,
    lint,
    loops,
    planner,
    reflect,
    relink,
    review,
)
from keepfold import vault as vault_mod
from keepfold.catalog import Catalog
from keepfold.events import EventLog
from keepfold.index import Index
from keepfold.index_cols import plain
from keepfold.mcp_server import build_server
from keepfold.vault import Vault, is_private, read_notes

pytestmark = pytest.mark.usefixtures("home")
NOW = dt.datetime(2026, 12, 8, 12, 0)
TODAY = "2026-12-08"


def page(root: Path, rel: str, front: str, body: str = "", age_days: int = 5) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(f"---\n{front}---\n{body}\n", encoding="utf-8")
    t = time.time() - age_days * 86400
    os.utime(p, (t, t))


def build(root: Path) -> None:
    """Pages of every kind a switched caller reads, in the shapes that tell a YAML value from a
    JSON one: unquoted dates, a time of day, quoted strings, flow and block lists, private pages."""
    page(
        root,
        "loops/call-bank.md",
        'id: call-bank\ntitle: "Call the bank"\nkind: loop\n'
        "status: open\nloop_type: commitment\ndue: 2026-12-20\n",
        "# Call the bank\n",
    )
    page(
        root,
        "loops/dentist.md",
        'id: dentist\ntitle: "Dentist"\nkind: loop\nstatus: open\n'
        "due: 2026-12-21 09:30:00\nsummary: Book it\n",
        "# Dentist\n",
    )  # a time of day
    page(root, "loops/old.md", 'id: old\ntitle: "Old"\nkind: loop\nstatus: done\n', "# Old\n")
    page(
        root,
        "loops/hidden-loop.md",
        'id: hidden-loop\ntitle: "Hidden"\nkind: loop\nprivate: true\n',
        "# Hidden\n",
    )
    page(
        root,
        "decisions/use-uv.md",
        'id: use-uv\ntitle: "Use uv"\nkind: decision\nstatus: accepted\ndate: 2026-09-01\n',
        "# Use uv\n\n## Outcome\n",
    )
    page(
        root,
        "decisions/pick-db.md",
        'id: pick-db\ntitle: "Pick db"\nkind: decision\n'
        'status: accepted\ndate: "2026-10-01"\nreview_on: 2026-11-01\n',
        "# Pick db\n\n## Outcome\n- it works\n",
    )
    page(
        root,
        "journal/2026-12.md",
        "id: 2026-12\nkind: journal\ndate: 2026-12-01\n",
        "# 2026-12\n\n- 09:00 wrote the walks\n- 10:15 more\n",
    )
    page(
        root,
        "notes/graph-a.md",
        'id: graph-a\ntitle: "Graph A"\nkind: note\n'
        'note_type: permanent\nsummary: "About graphs"\ntags: [playbook]\n'
        'related: ["[[graph-b]]", "[[nowhere]]"]\n',
        "# Graph A\n\nSee [[graph-b]] and the two pointers.\n\n## Links\n- [[graph-b]]\n"
        "- [[two-pointers]] same idea\n",
        age_days=40,
    )
    page(
        root,
        "notes/graph-b.md",
        'id: graph-b\ntitle: "Graph B"\nkind: note\n'
        'note_type: permanent\ntags:\n  - graphs\nrelated: ["[[graph-a]]"]\n',
        "# Graph B\n\nBack to [[graph-a]].\n",
    )
    page(
        root,
        "notes/lonely.md",
        'id: lonely\ntitle: "Lonely"\nkind: note\nnote_type: fleeting\ndate: 2026-11-30\n',
        "# Lonely\n\nNothing links here.\n",
    )
    page(
        root,
        "resources/paper.md",
        'id: paper\ntitle: "A paper"\nkind: resource\n'
        'summary: "Short"\ncovers: ["[[two-pointers]]"]\nsource: raw/doc.md\n',
        "# A paper\n\nTwo pointers.\n",
    )
    page(
        root,
        "resources/diary.md",
        'id: diary\ntitle: "A diary"\nkind: resource\nprivate: true\nsource: raw/secret.md\n',
        "# A diary\n",
    )
    page(root, "resources/bare.md", 'id: bare\ntitle: "Bare"\nkind: resource\n', "# Bare\n")
    page(root, "people/pat.md", 'id: pat\ntitle: "Pat"\nkind: person\nprivate: false\n', "# Pat\n")
    page(root, "people/sam.md", 'id: sam\ntitle: "Sam"\nkind: person\n', "# Sam\n")  # private
    page(
        root,
        "projects/walks.md",
        'id: walks\ntitle: "Walks"\nkind: project\nstatus: active\n'
        'related: ["[[graph-a]]"]\ntags: [graphs]\n',
        "# Walks\n",
        age_days=3,
    )
    page(
        root,
        "me/preferences.md",
        'id: preferences\ntitle: "Preferences"\nkind: me\nprivate: true\n',
        "# Preferences\n\n## Likes\n- tea\n",
    )
    page(
        root,
        "me/portrait.md",
        'id: portrait\ntitle: "Portrait"\nkind: me\n',
        "# Portrait\n\n## 2026-11\n- a line\n",
    )
    page(
        root,
        "problems/lc-1.md",
        'id: lc-1\ntitle: "Two Sum"\nkind: problem\n'
        'status: solved\nsolved_on: 2026-12-01\nconcepts: ["[[two-pointers]]"]\n',
        "# Two Sum\n",
    )
    page(
        root,
        "concepts/two-sum.md",
        'id: two-sum\ntitle: "Two Sum"\nkind: concept\n'
        'parent: "[[dsa.arrays]]"\ndomain: "dsa"\naliases: ["2sum"]\nrequires: []\n',
        "# Two Sum\n",
    )
    ring = root / ".keepfold" / "xray.jsonl"  # one X-ray call, so the playbooks are judged
    ring.parent.mkdir(exist_ok=True)
    ring.write_text(
        '{"ts": "2026-12-01T00:00:00Z", "tool": "keepfold_prime", "client": "x", '
        '"served": {}, "trimmed": {}, "chars": 0}\n',
        encoding="utf-8",
    )
    (root / "raw").mkdir()
    (root / "raw" / "doc.md").write_text("raw text\n", encoding="utf-8")
    (root / "raw" / "secret.md").write_text("secret text\n", encoding="utf-8")


@pytest.fixture
def vault_root(root_plain):
    build(root_plain)
    v = Vault(root_plain)
    Index(v, Catalog.load(v))  # a server run: the store holds every page
    index_store.release_root(root_plain)  # a cold process: the folder's open store let go
    vault_mod._PARSED.clear()
    return root_plain


def copy(root: Path, tmp_path: Path, name: str) -> Path:
    dst = tmp_path / name
    shutil.copytree(root, dst)  # copy2: the pages keep their mtimes, so the store's rows hold
    return dst


@pytest.fixture
def served(monkeypatch):
    """The paths a walk read from the store."""
    got: list[Path] = []
    real = vault_mod._store_lookup

    def wrapped(root, con):
        look = real(root, con)

        def counted(path, kind, stat):
            n = look(path, kind, stat)
            if n is not None:
                got.append(path)
            return n

        return counted

    monkeypatch.setattr(vault_mod, "_store_lookup", wrapped)
    return got


def canon(x) -> str:
    return json.dumps(x, default=repr, sort_keys=True, ensure_ascii=False)


def golden(vault_root, tmp_path, monkeypatch, served, fn, files: tuple[str, ...] = ()) -> str:
    """`fn(vault)` over the vault with the store refused, then over a copy with it read; the same
    text, and the store gave pages. `files`: vault files whose bytes join the text (a sync's)."""

    def run(name, store):
        root = copy(vault_root, tmp_path, name)
        vault_mod._PARSED.clear()
        with monkeypatch.context() as m:
            if not store:
                m.setattr(index_ro, "connect", lambda root: None)
            v = Vault(root)
            out = canon(fn(v))
            return out + "".join((root / f).read_text(encoding="utf-8") for f in files)

    parsed = run("parsed", False)
    assert not served  # nothing from the store while it was refused
    stored = run("stored", True)
    assert served, "the store gave no page: the walk was not served from it"
    assert parsed == stored
    return stored


def test_walk_gives_the_pages_of_the_parse(vault_root, served):
    v = Vault(vault_root)

    def rows(it):  # the stored values are JSON: a YAML date is its ISO text
        return [(n.id, n.kind, n.path, canon(plain(n.fields)), n.body) for n in it]

    want = rows(v.iter_notes())
    vault_mod._PARSED.clear()
    got = rows(read_notes(v))
    assert got == want
    assert any(n.fields.get("due") for n in v.iter_notes("loop"))
    # only the settled pages came from the store: private ones and the time-of-day page parse
    stored = {p.stem for p in served}
    assert {"graph-a", "call-bank", "paper"} <= stored
    assert not {"hidden-loop", "preferences", "sam", "dentist"} & stored


def test_a_walk_fills_no_parse_cache(vault_root, served):
    v = Vault(vault_root)
    vault_mod._PARSED.clear()
    notes = list(read_notes(v, "note"))
    assert notes and {p.stem for p in served} == {n.id for n in notes}
    assert not vault_mod._PARSED


def test_a_page_edited_outside_keepfold_reads_as_the_file_says(vault_root, served):
    """The store was built; then a page changes, one is added and one removed behind its back."""
    v = Vault(vault_root)
    p = vault_root / "notes" / "graph-b.md"
    old = p.stat()
    p.write_text(
        p.read_text(encoding="utf-8").replace("Back to", "Edited, back to"), encoding="utf-8"
    )
    # worst case: the same size and, within a tick, almost the same mtime
    os.utime(p, ns=(old.st_atime_ns, old.st_mtime_ns + 1))
    (vault_root / "notes" / "fresh.md").write_text(
        '---\nid: fresh\ntitle: "Fresh"\nkind: note\n---\n# Fresh\n', encoding="utf-8"
    )
    (vault_root / "notes" / "lonely.md").unlink()
    vault_mod._PARSED.clear()
    by_id = {n.id: n for n in read_notes(v, "note")}
    assert "Edited, back to" in by_id["graph-b"].body
    assert by_id["fresh"].fields["title"] == "Fresh"
    assert "lonely" not in by_id
    assert {p.stem for p in served} == {"graph-a"}  # only the untouched page came from the store
    # a front-matter edit that keeps the size
    a = vault_root / "notes" / "graph-a.md"
    stat = a.stat()
    a.write_text(
        a.read_text(encoding="utf-8").replace("About graphs", "About graphz"), encoding="utf-8"
    )
    os.utime(a, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1000))
    vault_mod._PARSED.clear()
    assert {n.id: n for n in read_notes(v, "note")}["graph-a"].fields["summary"] == "About graphz"


def test_a_racy_or_unsettled_row_is_read_from_the_file(vault_root, served):
    con = sqlite3.connect(vault_root / ".keepfold" / "index.db")
    con.execute("UPDATE pages SET confirmed = 0 WHERE id = 'graph-a'")
    con.commit()
    con.close()
    vault_mod._PARSED.clear()
    list(read_notes(Vault(vault_root), "note"))
    assert "graph-a" not in {p.stem for p in served} and "graph-b" in {p.stem for p in served}


def test_no_store_means_a_plain_parse(root_plain, served):
    build(root_plain)
    v = Vault(root_plain)
    assert not (root_plain / ".keepfold" / "index.db").exists()
    assert [n.id for n in read_notes(v, "note")] == [n.id for n in v.iter_notes("note")]
    assert not served and not (root_plain / ".keepfold" / "index.db").exists()  # never built


def test_a_duck_vault_serves_its_own_notes():
    class Served:
        def iter_notes(self, kind=None):  # home._Served's shape: no `readonly`
            return iter([kind])

    assert list(read_notes(Served(), "note")) == ["note"]


def test_the_store_connection_is_closed_with_the_walk(vault_root, monkeypatch):
    opened = []
    real = index_ro.connect

    def spy(root):
        opened.append(con := real(root))
        return con

    monkeypatch.setattr(index_ro, "connect", spy)
    it = read_notes(Vault(vault_root), "note")
    next(it)
    it.close()  # a caller that stops early
    with pytest.raises(sqlite3.ProgrammingError):
        opened[0].execute("SELECT 1")


def test_parsed_is_capped_and_the_oldest_leave(root_plain, monkeypatch):
    monkeypatch.setattr(vault_mod, "_PARSED", {})
    monkeypatch.setattr(vault_mod, "_PARSED_MAX", 3)
    v = Vault(root_plain)
    paths = []
    for i in range(6):
        p = root_plain / "notes" / f"n{i}.md"
        page(root_plain, f"notes/n{i}.md", f"id: n{i}\nkind: note\n", "x\n")
        paths.append(p.resolve())
    for p in paths[:3]:
        v._parse(p, "note")
    v._parse(paths[0], "note")  # a hit makes it the newest
    for p in paths[3:5]:
        v._parse(p, "note")
    assert list(vault_mod._PARSED) == [paths[0], paths[3], paths[4]]


def test_a_held_snapshot_keeps_every_seed_while_a_build_walks_its_pages(vault_root, monkeypatch):
    # Home reads page by page (vault._parse): each hit re-files its seed, and under the plain cap
    # that pushed out the seeds not reached yet, which were then read and YAML-parsed from the file
    from keepfold import dashboard
    from keepfold.vault import reading

    monkeypatch.setattr(vault_mod, "_PARSED_MAX", 2)
    v = Vault(vault_root)
    with dashboard._snapshot_parses(v):
        seeds = [p for p in vault_mod._PARSED if p.is_relative_to(vault_root)]
        assert len(seeds) > 2
        monkeypatch.setattr(reading, "_read_page", lambda p: pytest.fail(f"parsed {p.name}"))
        for p in seeds:
            v._parse(p, "note")  # the kind only labels the Note
    assert vault_mod._SEEDS_HELD == []


# ---- one golden test per switched caller --------------------------------------------------


def test_golden_lint_report(vault_root, tmp_path, monkeypatch, served):
    golden(vault_root, tmp_path, monkeypatch, served, lambda v: lint.lint_report(v, NOW))


def test_golden_worth_a_look(vault_root, tmp_path, monkeypatch, served):
    golden(
        vault_root,
        tmp_path,
        monkeypatch,
        served,
        lambda v: lint.worth_a_look(v, TODAY, events=[], limit=50),
    )


def test_golden_reflect_emerging(vault_root, tmp_path, monkeypatch, served):
    golden(
        vault_root, tmp_path, monkeypatch, served, lambda v: reflect.emerging(v, dt.datetime.now())
    )


def test_golden_reflect_portrait(vault_root, tmp_path, monkeypatch, served):
    golden(
        vault_root,
        tmp_path,
        monkeypatch,
        served,
        lambda v: reflect.portrait(v, Catalog.load(v), NOW),
    )


def test_golden_review_unused_playbooks(vault_root, tmp_path, monkeypatch, served):
    golden(vault_root, tmp_path, monkeypatch, served, lambda v: review.unused(v, [], TODAY))


def test_golden_review_private_me_pages(vault_root, tmp_path, monkeypatch, served):
    got = golden(vault_root, tmp_path, monkeypatch, served, lambda v: sorted(review._private(v)))
    assert "preferences" in got


def test_golden_planner_plans_and_today(vault_root, tmp_path, monkeypatch, served):
    def fn(v):
        cat = Catalog.load(v)
        states, _ = planner.current_states(v, TODAY, cat)
        return [
            planner.plans(v, cat),
            planner.today(v, cat, states, now=NOW),
            planner.mock_paper(v, cat, states, now=NOW),
        ]

    golden(vault_root, tmp_path, monkeypatch, served, fn)


def test_golden_planner_hidden(vault_root, tmp_path, monkeypatch, served):
    got = golden(
        vault_root,
        tmp_path,
        monkeypatch,
        served,
        lambda v: sorted(planner.hidden(v, Catalog.load(v))),
    )
    assert "secret-diary" in got


def test_golden_know_report(vault_root, tmp_path, monkeypatch, served):
    golden(vault_root, tmp_path, monkeypatch, served, lambda v: know.report(v, [], TODAY))


def test_golden_catalog_area_hint_and_sync(vault_root, tmp_path, monkeypatch, served):
    def fn(v):
        return [Catalog.load(v).area_hint(), catalog.sync(v)]

    got = golden(vault_root, tmp_path, monkeypatch, served, fn, files=("catalog.yaml",))
    assert "two-sum" in got  # the hand-made concept page was adopted into catalog.yaml


def test_golden_loops(vault_root, tmp_path, monkeypatch, served):
    def fn(v):
        return [
            loops.loops(v, None),
            loops.follow_ups(v, TODAY),
            loops.resurface(v, TODAY, limit=20, events=[]),
            loops._known(v),
        ]

    got = golden(vault_root, tmp_path, monkeypatch, served, fn)
    assert "2026-12-21 09:30:00" in got  # the time of day reads as YAML gives it


def test_golden_export_levels(vault_root, tmp_path, monkeypatch, served):
    from keepfold import tombstone

    def fn(v):
        out = {f"concepts/{p.name}" for p in (v.root / "concepts").glob("*.md")}
        return export_notes._levels(v, list(EventLog(v).iter_events()), NOW, out, tombstone.of([]))

    golden(vault_root, tmp_path, monkeypatch, served, fn)


def test_golden_relink_hub(vault_root, tmp_path, monkeypatch, served):
    got = golden(vault_root, tmp_path, monkeypatch, served, relink.hub_text)
    assert "pat" in got and "sam" not in got


def test_golden_duplicates(vault_root, tmp_path, monkeypatch, served):
    page(
        vault_root,
        "problems/lc-2.md",
        'id: lc-2\ntitle: "Two Sums"\nkind: problem\n'
        'concepts: ["[[two-sum]]", "[[two-pointers]]"]\n',
        "# Two Sums\n",
    )
    Index(Vault(vault_root), Catalog.load(Vault(vault_root)))  # the store takes the new page
    index_store.release_root(vault_root)
    golden(vault_root, tmp_path, monkeypatch, served, lambda v: duplicates.find(v)[0])


def _call(root, rel):
    out = {}

    async def main():
        async with Client(build_server(Vault(root))) as client:
            r = await client.call_tool("keepfold_read", {"id": rel})
            out["err"], out["text"] = r.is_error, (r.structured_content or {}).get("text")

    anyio.run(main)
    return out


def test_golden_read_raw(vault_root, tmp_path, monkeypatch, served):
    def fn(v):
        return [_call(v.root, "raw/doc.md"), _call(v.root, "raw/secret.md")]

    got = golden(vault_root, tmp_path, monkeypatch, served, fn)
    assert "raw text" in got and "secret text" not in got  # a private resource's raw file is hidden


def test_private_is_what_the_file_says(vault_root, served):
    v = Vault(vault_root)
    vault_mod._PARSED.clear()
    private = {n.id for n in read_notes(v) if is_private(n)}
    assert {"hidden-loop", "preferences", "sam", "diary", "secret-diary"} <= private
    assert "pat" not in private
