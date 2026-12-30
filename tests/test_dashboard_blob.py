# ruff: noqa: F811
"""The dashboard data: the blob, privacy, clusters, ring, speed, and the page's source checks.
Part 1 of 2; the shared setup is in _dashboard_helpers.py."""

import json
import re
import time
from datetime import timedelta
from pathlib import Path

import pytest
from _dashboard_helpers import (  # noqa: F401  (fixtures)
    BRAIN_JS,
    NOW,
    _note,
    root,
)
from typer.testing import CliRunner

from keepfold import dashboard, levels, planner
from keepfold.catalog import Catalog
from keepfold.cli import app
from keepfold.events import EventLog
from keepfold.session import SessionManager
from keepfold.vault import Vault

HOSTILE = "</script><img src=x onerror=alert(1)>"


KEYS = {
    "as_of",
    "day",
    "plans",
    "paths",
    "counts",
    "today",
    "plan_cleared",
    "first_run",
    "assessments",
    "mistakes",
    "graph",
    "details",
    "history",
    "vault_name",
    "pages",
    "owner",
    "clusters",
    "ring",
    "counts_by_kind",
    "loops",
    "follow_ups",
    "resurface",
    "you",
    "help",
    "brain",
    "confidence",
    "today_ids",
    "rails",
    "studies",
    "imported",
    "leeches",
    "exam_suggestions",
    "signals",
    "recent_signals",
    "get_started",
    "unsettled",
    "applications",
    "oa_errors",
}


def blob(html: str) -> dict:
    m = re.search(r'<script type="application/json" id="data">(.*?)</script>', html, re.DOTALL)
    return json.loads(m.group(1))


def test_graph_nodes_carry_retrievability_only_for_concepts_with_a_stability(root):
    """`r`: FSRS retrievability today, 0 to 1, two decimals, folded from the events at build time: a
    concept with no graded day, a domain, an area and You have none; building writes nothing."""
    cat = root / "catalog.yaml"
    cat.write_text(
        cat.read_text(encoding="utf-8")
        + '          - id: "fresh-idea"\n            title: "Fresh idea"\n'
        + "            aliases: []\n            requires: []\n",
        encoding="utf-8",
    )
    before = {
        f: f.read_bytes() for f in root.rglob("*") if f.is_file() and ".keepfold" not in f.parts
    }
    d = dashboard.build_data(Vault(root), now=NOW)
    after = {
        f: f.read_bytes() for f in root.rglob("*") if f.is_file() and ".keepfold" not in f.parts
    }
    assert before == after
    nodes = {n["id"]: n for n in d["graph"]["nodes"]}
    assert "r" not in nodes["fresh-idea"] and nodes["fresh-idea"]["state"] == "not_started"
    for other in ("dsa", "dsa.arrays", "@you"):
        assert "r" not in nodes[other]
    for c in ("two-pointers", "arrays-basics"):
        r = nodes[c]["r"]
        assert 0.0 <= r <= 1.0 and r == round(r, 2)
    assert nodes["arrays-basics"]["r"] < 1.0  # graded 1 day ago: a little forgotten, not fresh


def test_blob_schema_and_counts(root):
    d = dashboard.build_data(Vault(root), now=NOW)
    assert set(d) == KEYS
    assert set(d["counts"]) == {
        "solid",
        "practiced",
        "learning",
        "needs_refresh",
        "unverified",
        "not_started",
    }
    assert sum(d["counts"].values()) == 2  # the private concept is not counted
    kinds = [n["kind"] for n in d["graph"]["nodes"]]
    assert kinds.count("you") == 1 and kinds.count("domain") == 1 and kinds.count("area") == 1
    assert kinds.count("concept") == 2
    types = sorted(lk["type"] for lk in d["graph"]["links"])
    assert types == ["hier", "hier", "hier", "requires", "you"]
    node = next(n for n in d["graph"]["nodes"] if n["id"] == "two-pointers")
    assert set(node) == {
        "id",
        "kind",
        "title",
        "state",
        "domain",
        "area",
        "degree",
        "open_mistakes",
        "next_due",
        "r",  # the Memory lens: retrievability today, only for a concept with a stability
    }
    assert node["degree"] == 2 and node["area"] == "dsa.arrays"
    det = d["details"]["two-pointers"]
    assert set(det) == {"evidence", "requires", "required_by", "problems", "mistakes"}
    assert [e["verdict"] for e in det["evidence"]] == ["correct", "wrong"]  # newest first
    assert det["evidence"][0] == {
        "day": det["evidence"][0]["day"],
        "verdict": "correct",
        "item_type": "recall",
        "source": "external",
    }
    assert det["requires"] == ["arrays-basics"]
    assert d["details"]["arrays-basics"]["required_by"] == ["two-pointers"]
    assert {p["id"] for p in det["problems"]} == {"lc-1", "lc-167"}
    assert d["plans"] == [
        {
            "id": "sprint-test",
            "title": "Test sprint",
            "done": 2,
            "left": 3,
            "next": ["Two Sum II", "Drill set A", "Free text item: read the notes"],
        }
    ]
    a = d["assessments"][0]
    assert a["id"] == "acme-oa-2026" and a["days_left"] == 7
    assert a["readiness"]["total"] == 2
    assert 0.0 <= a["readiness"]["share"] <= 1.0  # weighted planner.readiness
    assert a["readiness"]["weighted"] == a["readiness"]["share"]
    assert d["mistakes"][0]["id"] == "dsa.off-by-one" and d["mistakes"][0]["count"] == 1
    weeks = d["history"]["weeks"]
    assert len(weeks) == 8 and sum(w["answers"] for w in weeks) == 3
    assert set(d["history"]["mistakes"]) == {"opened", "resolved"}
    assert d["plan_cleared"] is (not d["today"])


def test_private_notes_excluded(root):
    d = dashboard.build_data(Vault(root), now=NOW)
    text = json.dumps(d)
    assert "secret-diary" not in text and "Private concept" not in text


def test_private_extra_area_hides_its_concepts(root):
    """Audit F2: the dashboard hides what planner.hidden hides, extra areas included."""
    cat = root / "catalog.yaml"
    cat.write_text(
        cat.read_text(encoding="utf-8").replace(
            '            requires: ["arrays-basics"]\n',
            '            requires: ["arrays-basics"]\n            areas: ["dsa.p"]\n',
        )
        + '      - id: "dsa.p"\n        title: "Private area"\n        concepts: []\n',
        encoding="utf-8",
    )
    _note(
        root,
        "areas",
        "dsa.p",
        {
            "title": '"Private area"',
            "kind": "area",
            "domain": "dsa",
            "parent": '"[[dsa]]"',
            "private": "true",
        },
        "# Private area\n",
    )
    d = dashboard.build_data(Vault(root), now=NOW)
    assert "two-pointers" in planner.hidden(Vault(root), Catalog.load(Vault(root)))
    assert "two-pointers" not in {n["id"] for n in d["graph"]["nodes"]}
    assert "two-pointers" not in {p["id"] for p in d["pages"]}


def test_scalar_and_heading_concept_links(root):
    """Audit F5: a scalar `concepts:` is one link, and `#heading` is not part of the id."""
    p = root / "problems" / "lc-167.md"
    p.write_text(
        p.read_text(encoding="utf-8").replace(
            'concepts: ["[[two-pointers]]"]', 'concepts: "[[arrays-basics#Notes]]"'
        ),
        encoding="utf-8",
    )
    assert levels.problem_concepts(Vault(root))["lc-167"] == ["arrays-basics"]
    d = dashboard.build_data(Vault(root), now=NOW)
    assert "lc-167" in {x["id"] for x in d["details"]["arrays-basics"]["problems"]}


def data_block(html: str) -> str:
    """The text of the page's JSON data block."""
    raw = html[html.index('id="data">') :]
    return raw[: raw.index("</script>")]


def test_hostile_title_is_inert(root):
    cat = root / "catalog.yaml"
    cat.write_text(
        cat.read_text(encoding="utf-8").replace('title: "Two pointers"', f"title: '{HOSTILE} x<y'"),
        encoding="utf-8",
    )
    html = dashboard.render_dash_snapshot(dashboard.build_data(Vault(root), now=NOW))
    data = data_block(html)  # the blob: the page's own code is not note text
    assert "</script><img" not in data and "<img" not in data
    assert "x\\u003cy" in data
    titles = {n["id"]: n["title"] for n in blob(html)["graph"]["nodes"]}
    assert titles["two-pointers"] == "x<y"  # tags stripped, the rest kept as plain text


def test_pages_embed_bodies_but_never_private_or_raw(root):
    _note(
        root,
        "notes",
        "pointer-invariant",
        {
            "title": '"Shrink from both ends"',
            "kind": "note",
            "summary": '"One invariant"',
            "tags": "[dsa, invariants]",
            "keepfold_status": "learning",
        },
        "# Idea\n\nSee [[two-pointers|the technique]] and [[secret-diary]] and [[nowhere]].\n",
    )
    _note(
        root,
        "projects",
        "hidden-project",
        {"kind": "project", "private": "true"},
        "Private project body\n",
    )
    _note(root, "raw", "paste", {"kind": "resource"}, "Raw pasted source text\n")
    _note(root, "notes", "huge", {"kind": "note"}, "x" * (dashboard.BODY_MAX + 500))
    d = dashboard.build_data(Vault(root), now=NOW)
    pages = {p["id"]: p for p in d["pages"]}
    assert d["vault_name"] == "vault"
    note = pages["pointer-invariant"]
    assert set(note) == {
        "id",
        "kind",
        "title",
        "summary",
        "tags",
        "props",
        "body",
        "links",
        "path",
        "updated",
        "date",
        "source",
        "cluster",
    }
    assert note["title"] == "Shrink from both ends" and note["summary"] == "One invariant"
    assert note["tags"] == ["dsa", "invariants"] and note["path"] == "notes/pointer-invariant.md"
    assert "[[two-pointers|the technique]]" in note["body"]
    assert note["links"] == ["two-pointers"]  # private and missing ids are dropped
    assert "keepfold_status" not in note["props"] and note["props"]["kind"] == "note"
    assert "Move the pointer on the smaller side." in pages["two-pointers"]["body"]
    assert pages["two-pointers"]["links"] == ["dsa.arrays", "arrays-basics", "dsa.off-by-one"]
    assert pages["huge"]["body"].endswith(dashboard.TRUNCATED)
    assert len(pages["huge"]["body"].encode()) <= dashboard.BODY_MAX + len(dashboard.TRUNCATED) + 4
    assert not {"secret-diary", "hidden-project", "paste"} & set(pages)
    text = json.dumps(d)
    assert "Private project body" not in text and "Raw pasted source text" not in text


def test_note_urls_never_read_as_urls_in_the_page(root):
    _note(root, "resources", "book", {"kind": "resource", "url": '"https://example.com/b"'}, "x\n")
    html = dashboard.render_dash_snapshot(dashboard.build_data(Vault(root), now=NOW))
    assert "https://example.com" not in html
    assert next(p for p in blob(html)["pages"] if p["id"] == "book")["props"]["url"] == (
        "https://example.com/b"
    )  # the same string once parsed


def test_the_brain_script_never_parses_html():
    # Note text is untrusted: the engine builds DOM nodes and sets textContent only (the dashboard's
    # own source is scanned in test_web_dash_*.py and test_web_dash_library_*.py).
    for sink in (
        "innerHTML",
        "outerHTML",
        "insertAdjacentHTML",
        "document.write",
        "DOMParser",
        "createContextualFragment",
        "srcdoc",
        "eval(",
        "new Function",
    ):
        assert sink not in BRAIN_JS, sink


def test_init_writes_the_wiki_bases(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.delenv("KEEPFOLD_VAULT", raising=False)
    r = tmp_path / "v"
    res = CliRunner().invoke(app, ["init", str(r), "--layout", "legacy"])
    assert res.exit_code == 0, res.output
    for name in ("Projects", "Resources", "Mistakes"):
        text = (r / "views" / f"{name}.base").read_text(encoding="utf-8")
        assert f"name: {name}" in text and f'file.inFolder("{name.lower()}")' in text
    assert "property: status" in (r / "views/Projects.base").read_text(encoding="utf-8")
    assert "direction: DESC" in (r / "views/Mistakes.base").read_text(encoding="utf-8")
    groups = json.loads((r / ".obsidian/graph.json").read_text(encoding="utf-8"))["colorGroups"]
    assert {'path:"projects/"', 'path:"resources/"', 'path:"notes/"', 'path:"decisions/"'} <= {
        g["query"] for g in groups
    }


@pytest.mark.slow  # about 19 s here
@pytest.mark.perf
def test_1000_note_vault_is_fast_and_small(tmp_path):
    r = tmp_path / "big"
    r.mkdir()
    (r / "catalog.yaml").write_text("schema: 1\ndomains: []\n", encoding="utf-8")
    para = "A paragraph of **notes** with `code` and some words to search through. " * 20
    for i in range(1000):
        folder, kind = [
            ("notes", "note"),
            ("projects", "project"),
            ("resources", "resource"),
            ("decisions", "decision"),
        ][i % 4]
        _note(
            r,
            folder,
            f"n{i}",
            {"kind": kind, "title": f'"Note {i}"', "tags": "[t1, t2]", "summary": f'"Summary {i}"'},
            f"# Note {i}\n\n{para}\n\n- [[n{(i + 1) % 1000}]] next\n- [[n{i // 2}]] half\n",
        )
    for f in r.rglob("*.md"):
        f.read_bytes()  # a virus scanner's first look at fresh files is not build time
    t0 = time.perf_counter()
    html = dashboard.render_dash_snapshot(dashboard.build_data(Vault(r), now=NOW))
    assert time.perf_counter() - t0 < 8.0  # 6-7 s on a busy box: brain layout ~4 s, YAML ~2 s
    assert len(html.encode()) < 5 * 1024 * 1024
    assert len(blob(html)["pages"]) == 1000


@pytest.mark.perf
def test_build_data_500_concepts_is_fast(tmp_path):
    r = tmp_path / "big"
    r.mkdir()
    lines = ["schema: 1", "domains:"]
    ids = []
    for d in range(5):
        lines += [f'  - id: "d{d}"', f'    title: "Domain {d}"', "    areas:"]
        for a in range(10):
            lines += [
                f'      - id: "d{d}.a{a}"',
                f'        title: "Area {d}.{a}"',
                "        concepts:",
            ]
            for c in range(10):
                cid = f"c-{d}-{a}-{c}"
                req = f'["{ids[-1]}"]' if ids and c else "[]"
                lines += [
                    f'          - id: "{cid}"',
                    f'            title: "Concept {cid}"',
                    f"            requires: {req}",
                ]
                ids.append(cid)
    (r / "catalog.yaml").write_text("\n".join(lines) + "\n", encoding="utf-8")
    events = []
    for i, cid in enumerate(ids[:300]):
        for k in range(3):
            t = NOW - timedelta(days=30 - 9 * k, minutes=i)
            events.append(
                json.dumps(
                    {
                        "id": f"01E{i:05d}{k}",
                        "key": f"k{i}.{k}",
                        "ts": t.strftime("%Y-%m-%dT%H:%M:%SZ"),
                        "day": t.date().isoformat(),
                        "session": "import",
                        "kind": "grade",
                        "source": "imported",
                        "object": f"concept:{cid}",
                        "verdict": ("correct", "partial", "wrong")[(i + k) % 3],
                        "schema": 1,
                    }
                )
            )
    (r / "events" / "2026" / "10").mkdir(parents=True)
    (r / "events" / "2026" / "10" / "import.jsonl").write_text("\n".join(events) + "\n")
    t0 = time.perf_counter()
    d = dashboard.build_data(Vault(r), now=NOW)
    assert time.perf_counter() - t0 < 2.0
    assert sum(d["counts"].values()) == 500
    assert len(d["graph"]["nodes"]) == 1 + 5 + 50 + 500


def test_cli_dashboard_no_open_writes_index_only_and_retires_the_old_page(root, monkeypatch):
    """`keepfold dashboard` no longer writes .keepfold/dashboard.html: an old one moves to
    .keepfold/backups/ once (never deleted), and index.md is still made on demand."""
    monkeypatch.delenv("KEEPFOLD_VAULT", raising=False)
    old = root / ".keepfold" / "dashboard.html"
    old.parent.mkdir(exist_ok=True)
    old.write_text("<html>old page</html>", encoding="utf-8")
    for _ in range(2):
        r = CliRunner().invoke(app, ["dashboard", "--no-open", "--vault", str(root)])
        assert r.exit_code == 0, r.output
    assert not old.exists()
    kept = list((root / ".keepfold" / "backups").glob("dashboard-*.html"))
    assert len(kept) == 1 and kept[0].read_text(encoding="utf-8") == "<html>old page</html>"
    assert "## Concepts" in (root / "index.md").read_text(encoding="utf-8")


def test_snapshot_is_self_contained_and_never_written_to_the_vault(root):
    before = {p for p in root.rglob("*") if p.is_file()}
    page = dashboard.snapshot(Vault(root), now=NOW)
    assert "default-src 'none'" in page and blob(page)["graph"]["nodes"]
    after = {p for p in root.rglob("*") if p.is_file()}
    assert not {p for p in after - before if p.suffix == ".html"}


def test_close_writes_neither_dashboard_nor_index(root, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("a whole-vault view was built at close")

    monkeypatch.setattr(dashboard, "build", boom)
    monkeypatch.setattr(dashboard, "write_index", boom)
    mgr = SessionManager(Vault(root), clock=lambda: NOW)
    mgr.start()
    mgr.note("graded", "two-pointers")  # a learning session: the full close
    assert mgr.close()["session"].startswith("s_")
    assert (root / "Today.md").is_file()
    assert not (root / ".keepfold" / "dashboard.html").exists()
    assert not (root / "index.md").exists()


def test_owner_name_from_profile(root):
    assert dashboard.build_data(Vault(root), now=NOW)["owner"] is None  # no Name line
    prof = root / "me" / "profile.md"
    text = prof.read_text(encoding="utf-8") + "- **Name:** Sam. Address them as Sam.\n"
    prof.write_text(text, encoding="utf-8")
    assert dashboard.build_data(Vault(root), now=NOW)["owner"] == {"name": "Sam"}
    prof.write_text(
        text.replace('title: "Profile"', 'title: "Profile"\nprivate: true'), encoding="utf-8"
    )
    assert dashboard.build_data(Vault(root), now=NOW)["owner"] is None


def test_ring_splits_into_waiting_and_no_topic_with_coding_apart(root):
    from keepfold.night import cards, record

    tl = "Timeline: [[2026-03-01]] · Source: {} · Date: 2026-03-05\n"
    for i, src in (
        ("wait-1", "Gemini"),
        ("wait-2", "ChatGPT"),
        ("none-1", "Perplexity"),
        ("code-1", "Claude Code"),
        ("code-2", "Codex"),
    ):
        _note(root, "resources", i, {"kind": "resource"}, tl.format(src))
    record.propose(
        Vault(root),
        cards.PASS,
        {"pid": "p1", "type": "aside", "pages": ["wait-1", "wait-2"], "producer": cards.PRODUCER},
    )
    d = dashboard.build_data(Vault(root), now=NOW)
    ring = d["ring"]
    lobe = next(c for c in d["clusters"] if c["title"] == "Unsorted chats")
    assert ring == {"waiting": 2, "no_topic": 1, "coding": 2}
    assert ring["waiting"] + ring["no_topic"] == lobe["count"]  # coding is not in the ring
    assert {p["cluster"] for p in d["pages"] if p["id"].startswith("code-")} == {"projects"}


def test_clusters_are_top_hubs_domains_and_unfiled(root):
    def hub(id, parent, extra=None):
        _note(
            root,
            "notes",
            id,
            {
                "kind": "note",
                "title": f'"{id.title()}"',
                "tags": "[topic]",
                **({"related": f'["[[{parent}]]"]'} if parent else {}),
                **(extra or {}),
            },
            f"# {id}\n",
        )

    hub("my-topic-map", None)
    hub("sql", "my-topic-map")
    hub("sql-joins", "sql")
    hub("outer-joins", "sql-joins")  # a child of a child
    hub("secret-hub", "my-topic-map", {"private": "true"})
    _note(
        root,
        "resources",
        "chat-a",
        {"kind": "resource", "related": '["[[outer-joins]]"]'},
        "# Chat A\n\nTimeline: [[2026-03-01]] · Source: Gemini · Date: 2026-03-05\n",
    )
    _note(root, "notes", "in-secret", {"kind": "note", "related": '["[[secret-hub]]"]'}, "x\n")
    _note(root, "notes", "loose", {"kind": "note"}, "x\n")
    _note(
        root,
        "notes",
        "hidden-in-sql",
        {"kind": "note", "private": "true", "related": '["[[sql]]"]'},
        "x\n",
    )
    _note(root, "notes", "on-the-map", {"kind": "note", "related": '["[[my-topic-map]]"]'}, "x\n")
    _note(
        root,
        "problems",
        "lc-secret",
        {"kind": "problem", "concepts": '["[[secret-diary]]"]'},
        "x\n",
    )
    _note(root, "journal", "2026-11-12", {"kind": "journal"}, "x\n")
    _note(root, "sessions", "s-1", {"kind": "session"}, "x\n")
    hub("people", "my-topic-map")  # a real hub with a group lobe's id
    _note(root, "projects", "keepfold", {"kind": "project"}, "x\n")
    _note(root, "decisions", "use-sql", {"kind": "decision", "related": '["[[sql]]"]'}, "x\n")
    _note(root, "loops", "call-bob", {"kind": "loop"}, "x\n")
    _note(root, "people", "bob", {"kind": "person", "private": "false"}, "x\n")  # opted in
    tl = "Timeline: [[2026-03-01]] · Source: {} · Date: 2026-03-05\n"
    _note(root, "resources", "yt-1", {"kind": "resource"}, tl.format("YouTube"))
    _note(root, "resources", "nb-1", {"kind": "resource", "tags": "[notebooklm]"}, "x\n")
    _note(root, "resources", "chat-b", {"kind": "resource"}, tl.format("Perplexity"))
    _note(root, "resources", "code-1", {"kind": "resource"}, tl.format("Claude Code"))
    d = dashboard.build_data(Vault(root), now=NOW)
    pages = {p["id"]: p for p in d["pages"]}
    assert pages["chat-a"]["cluster"] == "sql" and pages["outer-joins"]["cluster"] == "sql"
    assert pages["sql"]["cluster"] == "sql"
    assert pages["my-topic-map"]["cluster"] == pages["on-the-map"]["cluster"] == "unfiled"
    assert pages["two-pointers"]["cluster"] == "domain:dsa"
    assert pages["dsa"]["cluster"] == "domain:dsa"
    assert pages["lc-1"]["cluster"] == pages["dsa.off-by-one"]["cluster"] == "domain:dsa"
    assert pages["lc-secret"]["cluster"] == "unfiled"  # its only concept is private
    assert pages["2026-11-12"]["cluster"] == "journal" and pages["profile"]["cluster"] == "you"
    assert pages["s-1"]["cluster"] == "sessions"
    assert {pages[i]["cluster"] for i in ("acme-oa-2026", "acme-2026")} == {"placements"}
    assert pages["sprint-test"]["cluster"] == "tracks"  # a study path has its own lobe
    assert pages["loose"]["cluster"] == "unfiled" and pages["in-secret"]["cluster"] == "unfiled"
    assert {pages[i]["cluster"] for i in ("keepfold", "call-bob")} == {"projects"}
    assert pages["use-sql"]["cluster"] == "sql"  # a hub wins over the group
    assert pages["bob"]["cluster"] == "people-group" and pages["people"]["cluster"] == "people"
    assert pages["yt-1"]["cluster"] == pages["nb-1"]["cluster"] == "media"
    assert pages["chat-b"]["cluster"] == "chats"
    assert pages["code-1"]["cluster"] == "projects"  # a coding session: never the ring
    assert pages["chat-a"]["date"] == "2026-03-05" and pages["chat-a"]["source"] == "Gemini"
    assert pages["loose"]["source"] is None
    lobes = {c["id"]: c for c in d["clusters"]}
    assert lobes["sql"] == {"id": "sql", "title": "Sql", "kind": "topic", "count": 5}
    assert lobes["domain:dsa"]["kind"] == "domain"
    assert lobes["unfiled"]["title"] == "Unfiled" and lobes["unfiled"]["kind"] == "unfiled"
    assert lobes["you"] == {"id": "you", "title": "About you", "kind": "group", "count": 1}
    assert lobes["placements"]["title"] == "Tests and applications"
    assert lobes["tracks"]["title"] == "Study paths"
    assert "my-topic-map" not in lobes
    assert lobes["people"]["kind"] == "topic"
    assert lobes["people-group"] == {
        "id": "people-group",
        "title": "People",
        "kind": "group",
        "count": 1,
    }
    assert lobes["projects"]["title"] == "Projects, decisions and loops"
    assert lobes["media"]["title"] == "YouTube and NotebookLM"
    assert lobes["chats"]["title"] == "Unsorted chats"
    assert sum(c["count"] for c in d["clusters"]) == len(d["pages"])
    counts = [c["count"] for c in d["clusters"]]
    assert counts == sorted(counts, reverse=True)
    assert d["counts_by_kind"]["resource"] == 5
    assert sum(d["counts_by_kind"].values()) == len(d["pages"])
    # a public page's own props may name a private hub (as bodies may); the lobes never do
    seen = set(pages) | set(lobes) | {p["cluster"] for p in d["pages"]}
    assert not {"secret-hub", "hidden-in-sql"} & seen
    assert "Secret-Hub" not in json.dumps(d)


def test_loops_and_you_hold_no_private_text(root):
    _note(
        root,
        "loops",
        "ask-bob",
        {"kind": "loop", "title": '"Ask <b>Bob</b>"', "status": "open", "date": "2026-11-01"},
        "x\n",
    )
    _note(
        root,
        "loops",
        "secret-loop",
        {"kind": "loop", "title": '"Secret loop"', "status": "open", "private": "true"},
        "x\n",
    )
    _note(
        root,
        "decisions",
        "pick-db",
        {"kind": "decision", "title": '"Pick a DB"', "status": "accepted", "date": "2026-10-01"},
        "## Outcome\n",
    )
    _note(
        root,
        "decisions",
        "secret-choice",
        {
            "kind": "decision",
            "title": '"Secret choice"',
            "status": "accepted",
            "date": "2026-10-01",
            "private": "true",
        },
        "## Outcome\n",
    )
    _note(
        root,
        "me",
        "personality",
        {"id": '"personality"', "private": "true"},
        "# Personality\n\n## Core\n- Secret trait ^c-ccccc\n",
    )
    d = dashboard.build_data(Vault(root), now=NOW)
    assert [r["id"] for r in d["loops"]] == ["ask-bob"]
    assert d["loops"][0]["title"] == "Ask Bob" and d["loops"][0]["created"] == "2026-11-01"
    assert [r["id"] for r in d["follow_ups"]] == ["pick-db"]
    assert "pick-db" in {r["id"] for r in d["resurface"]}
    you = d["you"]
    assert set(you) == {"know", "unconfirmed", "changes"}
    assert {"page": "personality", "private": True} in you["know"]["pages"]
    text = json.dumps(d)
    assert "Secret" not in text and "<i>" not in text and "<b>" not in text


def test_help_texts_from_the_checkout(root):
    h = dashboard.build_data(Vault(root), now=NOW)["help"]
    assert h["commands_md"].startswith("# Help")
    rows = h["glossary_md"].splitlines()
    assert rows[0].startswith("| Name |") and all(r.startswith("|") for r in rows)
    assert any("**Hub / topic tree**" in r for r in rows)


def test_stage_is_a_keyboard_widget_with_help():
    # the stage takes keys, so it is an application described by a key help naming the rail
    for part in (
        "'role', 'application'",
        "'aria-roledescription', '3D brain'",
        "'aria-describedby', keysId",
        "The outline in the side rail lists every page.",
    ):
        assert part in BRAIN_JS, part
    assert "'role', 'img'" not in BRAIN_JS


def test_hover_picks_only_at_rest():
    # a hover pick (a synchronous readPixels) waits for the pointer to rest, never every move
    assert "if (!drag) { pendingPick = p;" not in BRAIN_JS
    assert "setTimeout(() => { pendingPick = p; invalidate(); }, PICK_REST_MS)" in BRAIN_JS


def test_forecast_waits_for_calibration(root):
    """The exam-day forecast shows behind the home card's gate; before it, how far off it is."""
    log = EventLog(Vault(root))

    def stamped(n, start=0):  # two-pointers already has graded history, so each one counts
        for i in range(start, start + n):  # one cold item a day, a forecast with skill
            ok = i % 4 != 3
            log.append(
                session="cli",
                kind="grade",
                source="tutor",
                predicted_p=0.8 if ok else 0.2,
                now=NOW - timedelta(days=40 - i),
                fields={"object": "concept:two-pointers", "verdict": "correct" if ok else "wrong"},
            )

    stamped(12)
    r = dashboard.build_data(Vault(root), now=NOW)["assessments"][0]["readiness"]
    assert r["forecast"] is None and r["calibrating"] == {"n": 11, "need": 30}  # 1st: no history
    stamped(19, 12)
    r = dashboard.build_data(Vault(root), now=NOW)["assessments"][0]["readiness"]
    assert 0.0 <= r["forecast"] <= 1.0 and r["calibrating"] is None


def test_confidence_mirror_in_the_blob_skips_private_concepts(root):
    log = EventLog(Vault(root))
    for i, concept in enumerate(["two-pointers"] * 3 + ["secret-diary"] * 5):
        log.append(
            session="cli",
            kind="grade",
            source="tutor",
            now=NOW - timedelta(hours=i),
            fields={"object": f"concept:{concept}", "verdict": "correct", "confidence": 4},
        )
    rows = dashboard.build_data(Vault(root), now=NOW)["confidence"]
    assert [r["confidence"] for r in rows] == [1, 2, 3, 4]
    assert rows[3] == {
        "confidence": 4,
        "label": "4 (certain)",
        "n": 3,
        "right": 3,
        "share": None,
    }  # under the band minimum; the private 5 not counted


def test_an_open_mistake_row_names_the_prerequisite_to_go_back_to(root):
    """A miss on two-pointers after its last pass, with Array basics not yet solid: the row says
    `back`; before that miss it has no `back` key."""
    assert "back" not in dashboard.build_data(Vault(root), now=NOW)["mistakes"][0]
    EventLog(Vault(root)).append(
        session="cli",
        kind="grade",
        source="external",
        now=NOW,
        fields={
            "object": "concept:two-pointers",
            "verdict": "wrong",
            "item_type": "recall",
            "mistakes": ["dsa.off-by-one"],
        },
    )
    row = dashboard.build_data(Vault(root), now=NOW)["mistakes"][0]
    assert row["back"] == [
        {"id": "arrays-basics", "title": "Array basics", "why": "is not solid yet"}
    ]
