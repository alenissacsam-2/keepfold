import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import time
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from typer.testing import CliRunner

from keepfold import dashboard, levels, planner
from keepfold.catalog import Catalog
from keepfold.cli import app
from keepfold.dashboard import data as dash_data
from keepfold.dashboard import guide as dash_guide
from keepfold.events import EventLog
from keepfold.session import SessionManager
from keepfold.vault import Vault

FIXTURES = Path(__file__).parent / "fixtures"
# uv's cache and Pythons, read before conftest points these at a temp home (wheel test only;
# macOS and Linux keep them under HOME)
UV_ENV = {
    k: os.environ[k]
    for k in ("APPDATA", "LOCALAPPDATA", "HOME", "UV_CACHE_DIR", "UV_PYTHON_INSTALL_DIR")
    if k in os.environ
}
NOW = datetime(2026, 11, 13, 12, 0, tzinfo=UTC)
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
ASSETS = dashboard.ASSETS
# its header comment names the sinks it avoids; comments are not code
BRAIN_JS = re.sub(
    r"/\*.*?\*/", "", (ASSETS / "brain3d.js").read_text(encoding="utf-8"), flags=re.DOTALL
)


@pytest.fixture
def root(tmp_path):
    r = tmp_path / "vault"
    shutil.copytree(FIXTURES / "vault_mini", r)
    log = EventLog(Vault(r))
    for i, (concept, verdict) in enumerate(
        [
            ("two-pointers", "wrong"),
            ("two-pointers", "correct"),
            ("arrays-basics", "correct"),
            ("secret-diary", "correct"),
        ]
    ):
        log.append(
            session="cli",
            kind="grade",
            source="external",
            now=NOW - timedelta(days=3 - i),
            fields={
                "object": f"concept:{concept}",
                "verdict": verdict,
                "item_type": "recall",
                "mistakes": ["dsa.off-by-one"],
            },
        )
    return r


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
    assert set(d["counts"]) == {"solid", "learning", "needs_refresh", "unverified", "not_started"}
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


def _note(root, folder, id, fields, body):
    (root / folder).mkdir(exist_ok=True)
    fm = "".join(f"{k}: {v}\n" for k, v in fields.items())
    (root / folder / f"{id}.md").write_text(f"---\n{fm}---\n{body}", encoding="utf-8")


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
    # own source is scanned in test_web_dash and test_web_dash_library).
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
    res = CliRunner().invoke(app, ["init", str(r)])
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
    assert {pages[i]["cluster"] for i in ("acme-oa-2026", "acme-2026", "sprint-test")} == {
        "placements"
    }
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


# ---- v7 review D: personal data, help in the wheel, honest labels, first run, a11y --------


def _empty_vault(tmp_path) -> Path:
    r = tmp_path / "empty"
    r.mkdir()
    (r / "catalog.yaml").write_text("schema: 1\ndomains: []\n", encoding="utf-8")
    return r


def test_plan_title_comes_from_the_track(root):
    s = dashboard.build_data(Vault(root), now=NOW)["plans"][0]
    assert s["title"] == "Test sprint"


@pytest.mark.slow  # builds the wheel, about 7 s
def test_help_files_ship_in_the_wheel(tmp_path, monkeypatch):
    # an installed Keepfold has no checkout, so the Help tab reads the wheel's copies
    uv = shutil.which("uv")
    if uv is None:
        pytest.skip("needs uv")
    repo = Path(__file__).resolve().parent.parent
    out = tmp_path / "wheel"
    r = subprocess.run(
        [uv, "build", "--wheel", "--offline", "--out-dir", str(out)],
        cwd=repo,
        capture_output=True,
        text=True,
        env=os.environ | UV_ENV,
    )
    assert r.returncode == 0, r.stderr
    [whl] = out.glob("*.whl")
    assets = tmp_path / "site" / "keepfold" / "assets"
    with zipfile.ZipFile(whl) as z:
        names = set(z.namelist())
        assert {"keepfold/assets/help/help.md", "keepfold/assets/help/GUIDE.md"} <= names
        z.extractall(tmp_path / "site", [n for n in names if n.startswith("keepfold/assets/help/")])
    monkeypatch.setattr(dash_guide, "ASSETS", assets)
    monkeypatch.setattr(dash_guide, "REPO", tmp_path / "not-a-checkout")
    h = dashboard._help()
    assert h["commands_md"].startswith("# Help")
    assert any("**Hub / topic tree**" in r for r in h["glossary_md"].splitlines())
    monkeypatch.setattr(dash_guide, "ASSETS", tmp_path / "nothing")
    assert dashboard._help() == {"commands_md": None, "glossary_md": None}
    # 3 Dec: the skill ships too, so an installed Keepfold can say Claude's copy is stale
    from keepfold import doctor, update

    skill = [n for n in names if n.startswith("keepfold/assets/skill/")]
    assert {"keepfold/assets/skill/SKILL.md", "keepfold/assets/skill/modes/graph.md"} <= set(skill)
    with zipfile.ZipFile(whl) as z:
        z.extractall(tmp_path / "site", skill)
    monkeypatch.setattr(doctor, "SKILL_ASSET", assets / "skill")
    monkeypatch.setattr(update, "CHECKOUT", tmp_path / "not-a-checkout")
    copy = tmp_path / "home" / ".claude/plugins/cache/keepfold/keepfold/0.1.0/skills/keepfold"
    shutil.copytree(repo / "skills" / "keepfold", copy)
    assert doctor.skill_copies(local="", home=tmp_path / "home") == {"Claude Code": True}
    (copy / "modes" / "graph.md").write_text("older\n", encoding="utf-8")
    assert doctor.skill_copies(local="", home=tmp_path / "home") == {"Claude Code": False}


def test_readiness_carries_the_weighted_share_and_plain_counts(root, monkeypatch):
    # the weighted share under both names, beside the plain solid/total count
    monkeypatch.setattr(planner, "readiness", lambda *a: 0.25)
    r = dashboard.build_data(Vault(root), now=NOW)["assessments"][0]["readiness"]
    assert r["share"] == r["weighted"] == 0.25
    assert isinstance(r["solid"], int) and isinstance(r["total"], int)


def test_empty_vault_is_a_first_run_not_done(tmp_path):
    # an empty plan on a fresh vault is not "Done for today"
    d = dashboard.build_data(Vault(_empty_vault(tmp_path)), now=NOW)
    assert d["today"] == [] and d["first_run"] is True and d["plan_cleared"] is False


def test_studies_is_false_on_an_empty_vault(tmp_path):
    r = _empty_vault(tmp_path)
    assert dashboard.studies(Vault(r), []) is False
    d = dashboard.build_data(Vault(r), now=NOW)
    assert d["studies"] is False and d["imported"] is False


@pytest.mark.parametrize(
    ("folder", "page"),
    [("concepts", "arrays-basics"), ("tracks", "sprint-test"), ("assessments", "acme-oa-2026")],
)
def test_one_study_page_alone_means_studies(tmp_path, folder, page):
    r = _empty_vault(tmp_path)
    (r / folder).mkdir()
    shutil.copy(FIXTURES / "vault_mini" / folder / f"{page}.md", r / folder)
    assert dashboard.studies(Vault(r), []) is True  # the folders listed
    assert dashboard.build_data(Vault(r), now=NOW)["studies"] is True  # build_data's notes


def test_one_grade_alone_means_studies_until_voided(tmp_path):
    from keepfold.events import void_event

    r = _empty_vault(tmp_path)
    log = EventLog(Vault(r))
    g = log.append(
        session="cli",
        kind="grade",
        source="external",
        now=NOW,
        fields={"object": "concept:x", "verdict": "correct"},
    )
    assert dashboard.build_data(Vault(r), now=NOW)["studies"] is True
    void_event(log, session="cli", event_id=g["id"], reason="test", source="self")
    assert dashboard.studies(Vault(r), list(log.iter_events())) is False


def test_the_sample_vault_studies(tmp_path):
    from keepfold import sample

    r = _empty_vault(tmp_path)
    sample.seed(Vault(r), now=NOW)
    assert dashboard.build_data(Vault(r), now=NOW)["studies"] is True


def test_imported_pages_without_study(tmp_path):
    # someone who never studies, 20 chats in: no study features, and `imported`, so the page
    # shows them no Start here
    r = _empty_vault(tmp_path)
    for i in range(20):
        _note(
            r,
            "resources",
            f"chat-{i}",
            {"kind": "resource"},
            f"# Chat {i}\n\nTimeline: [[2026-03-01]] · Source: ChatGPT · Date: 2026-03-05\n",
        )
    d = dashboard.build_data(Vault(r), now=NOW)
    assert d["studies"] is False and d["imported"] is True


def test_empty_plan_is_done_only_after_work_today(tmp_path):
    r = _empty_vault(tmp_path)
    EventLog(Vault(r)).append(
        session="cli",
        kind="grade",
        source="external",
        now=NOW,
        fields={"object": "concept:x", "verdict": "correct"},
    )
    d = dashboard.build_data(Vault(r), now=NOW)
    assert d["first_run"] is False and d["plan_cleared"] is True
    d = dashboard.build_data(Vault(r), now=NOW + timedelta(days=2))
    assert d["first_run"] is False and d["plan_cleared"] is False


def test_day_is_the_keepfold_day_not_the_calendar_date(root):
    # at 01:30 local time it is still yesterday in Keepfold (04:00 rollover)
    late = datetime(2026, 11, 14, 1, 30).astimezone()
    d = dashboard.build_data(Vault(root), now=late)
    assert d["as_of"].startswith("2026-11-14") and d["day"] == "2026-11-13"


def test_today_ids_are_pages_the_owner_saved_today(root):
    # the brain's Today: never a page a Keepfold job rewrote today; an import by its item's date
    old = time.time() - 30 * 86400
    for p in root.rglob("*"):
        os.utime(p, (old, old))
    v = Vault(root)
    now = datetime.now().astimezone()
    day = dashboard.build_data(v, now=now)["day"]
    v.create_note("rollup", "2025-review", {"title": "2025 review"}, "# 2025 review\n")
    v.create_note("note", "algo-hub", {"title": "Algorithms", "tags": ["topic"]}, "# Algo\n")
    v.create_note(
        "resource",
        "old-obsidian",
        {"title": "Old", "date": "2024-03-01"},
        "# Old\n\nSource: Obsidian · Date: 2024-03-01\n\nText.\n",
    )
    v.create_note(
        "resource",
        "old-chat",
        {"title": "Chat"},
        "# Chat\n\nTimeline: [[algo-hub]] · Source: Claude · Date: 2024-03-02\n\nHi.\n",
    )
    v.create_note(
        "resource",
        "mail-today",
        {"title": "Mail", "date": day},
        f"# Mail\n\nSource: Gmail · Date: {day}\n\nText.\n",
    )
    v.create_note("note", "my-idea", {"title": "My idea"}, "# My idea\n\nMine.\n")
    v.create_note("note", "older-idea", {"title": "Older"}, "# Older\n")
    os.utime(v.path_for("note", "older-idea"), (old, old))
    d = dashboard.build_data(v, now=now)
    shown = {p["id"] for p in d["pages"]}
    assert {"2025-review", "algo-hub", "old-obsidian", "old-chat"} <= shown
    assert sorted(d["today_ids"]) == ["mail-today", "my-idea"]
    # in Today, Left and Right step through today's pages; elsewhere they turn
    assert "if (!todayStep(-1)) turn(" in BRAIN_JS and "if (!todayStep(1)) turn(" in BRAIN_JS


def test_session_receipts_get_readable_titles_and_ambient_ones_stay_out_of_today(root):
    """An AI chat's receipt (`<day>-ambient-<8>`) reads "Chat with an AI app, HH:MM" and is
    left out of Today (the pages it changed are there); a study session reads "Study session
    (mode), HH:MM" and stays. No Started line: the date from the id. The files are unchanged."""
    v = Vault(root)
    now = datetime.now().astimezone()
    day = dashboard.build_data(v, now=now)["day"]
    body = "# Session X\n\n- Mode: {m}\n- Started: {d} 14:05\n- Duration: 3 min\n\n## Changed\n"
    files = {
        f"{day}-ambient-0bkh1234": body.format(m="ambient", d=day),
        f"{day}-mock-ab12cd34": body.format(m="mock", d=day),
        "2026-01-02-ambient-zz99zz99": "# Session Y\n",
    }
    (root / "sessions").mkdir(exist_ok=True)
    for name, text in files.items():
        (root / "sessions" / f"{name}.md").write_text(text, encoding="utf-8")
    d = dashboard.build_data(v, now=now)
    titles = {p["id"]: p["title"] for p in d["pages"]}
    assert titles[f"{day}-ambient-0bkh1234"] == "Chat with an AI app, 14:05"
    assert titles[f"{day}-mock-ab12cd34"] == "Study session (mock), 14:05"
    assert titles["2026-01-02-ambient-zz99zz99"] == "Chat with an AI app, 2026-01-02"
    assert f"{day}-mock-ab12cd34" in d["today_ids"]
    assert f"{day}-ambient-0bkh1234" not in d["today_ids"]
    assert all(
        (root / "sessions" / f"{n}.md").read_text(encoding="utf-8") == t for n, t in files.items()
    )


def test_me_pages_get_friendly_titles(root):
    (root / "me" / "teaching-contract.md").write_text("---\nkind: me\n---\n# x\n", encoding="utf-8")
    pages = {p["id"]: p for p in dashboard.build_data(Vault(root), now=NOW)["pages"]}
    assert pages["teaching-contract"]["title"] == "Teaching contract"
    assert pages["profile"]["title"] == "Profile"  # a title field still wins


def test_snapshot_parses_build_the_same_dashboard(root):
    # notes served from the index snapshot (no file read, no YAML) give the same blob
    from keepfold import vault as vault_mod
    from keepfold.index import Index

    v = Vault(root)
    idx = Index(v, Catalog.load(v))
    idx.refresh()
    idx.save_snapshot()
    dashboard.build(v, now=NOW)  # the brain keeps its first layout; compare after it
    for p in [p for p in vault_mod._PARSED if p.is_relative_to(root)]:
        del vault_mod._PARSED[p]  # a fresh process: nothing parsed yet
    want = dashboard.build_data(v, now=NOW)
    for p in [p for p in vault_mod._PARSED if p.is_relative_to(root)]:
        del vault_mod._PARSED[p]
    with dashboard._snapshot_parses(v):
        served = {p for p in vault_mod._PARSED if p.is_relative_to(root)}
        got = dashboard.build_data(v, now=NOW)
    assert served and got == want
    assert not served & set(vault_mod._PARSED)  # scoped: later reads parse the files again


# ---- L1: leeches and answer time (display only) --------------------------------------------


def _leech(root):
    """arrays-basics: learned 20 days ago, then forgotten on 5 later days (the fixture's
    correct a day ago does not clear it)."""
    log = EventLog(Vault(root))
    for i, verdict in enumerate(["correct"] + ["wrong"] * 5):
        log.append(
            session="cli",
            kind="grade",
            source="tutor",
            now=NOW - timedelta(days=20 - i),
            fields={"object": "concept:arrays-basics", "verdict": verdict},
        )


def test_a_leech_is_tagged_and_listed_for_someone_who_studies(root, monkeypatch):
    _leech(root)
    d = dashboard.build_data(Vault(root), now=NOW)
    why = (
        "A topic you keep forgetting: forgotten 5 times after you learned it. "
        "Simplify or split its note."
    )
    assert d["leeches"] == [{"id": "arrays-basics", "title": "Array basics", "lapses": 5}]
    assert d["details"]["arrays-basics"]["leech"] == why
    assert "leech" not in d["details"]["two-pointers"]
    assert all(i["why"] == why for i in d["today"] if i["id"] == "arrays-basics")
    monkeypatch.setattr(dash_data, "studies", lambda *a, **k: False)
    d = dashboard.build_data(Vault(root), now=NOW)
    assert d["leeches"] == [] and "leech" not in d["details"]["arrays-basics"]


def _timed(root, gaps):
    """One ask and its grade on two-pointers per gap (seconds), a day apart, oldest first."""
    log = EventLog(Vault(root))
    for i, gap in enumerate(gaps):
        t = NOW - timedelta(days=len(gaps) + 5 - i)
        a = log.append(
            session="cli",
            kind="ask",
            source="tutor",
            now=t,
            fields={"object": "concept:two-pointers", "question": "q"},
        )
        log.append(
            session="cli",
            kind="grade",
            source="tutor",
            now=t + timedelta(seconds=gap),
            fields={"ref": a["id"], "verdict": "correct"},
        )


@pytest.mark.parametrize(
    ("gaps", "want"),
    [
        ([10, 30, 20], 20),  # the median
        ([10, 30, 20, 16 * 60], 20),  # over 15 minutes: the person left
        ([10, 16 * 60, 30], None),  # under 3 pairs left
        ([600, 600, 600] + [5] * 10, 5),  # only the last 10
    ],
)
def test_answer_time_is_the_median_of_recent_pairs(root, gaps, want):
    _timed(root, gaps)
    det = dashboard.build_data(Vault(root), now=NOW)["details"]["two-pointers"]
    assert det.get("answer_secs") == want


def test_answer_time_is_display_only(root):
    """The same answers given in 5 s or 14 minutes fold to the same states."""
    slow, fast = root.parent / "slow", root.parent / "fast"
    shutil.copytree(root, slow)
    shutil.copytree(root, fast)
    _timed(slow, [14 * 60] * 4)
    _timed(fast, [5] * 4)
    fold = [
        levels.fold(EventLog(Vault(r)).iter_events(), "2026-11-13")[0]["two-pointers"]
        for r in (slow, fast)
    ]
    assert fold[0].attempts == fold[1].attempts == 6  # the fixture's 2 and 4 here
    assert {**vars(fold[0]), "last_seen": None} == {**vars(fold[1]), "last_seen": None}


def test_a_hand_edited_stamp_skips_its_gap_not_the_dashboard(root):
    _timed(root, [10, 30, 20, 40])
    f = sorted((root / "events").glob("*/*/cli.jsonl"))[-1]
    rows = [json.loads(x) for x in f.read_text("utf-8").splitlines()]
    # the newest grade (its gap 40 s) gets a stamp no parser reads
    max((r for r in rows if r.get("kind") == "grade" and r.get("ref")), key=lambda r: r["ts"])[
        "ts"
    ] = "yesterday-ish"
    f.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    det = dashboard.build_data(Vault(root), now=NOW)["details"]["two-pointers"]
    assert det.get("answer_secs") == 20


# Mind Mirror: chains of replaced lines and decisions in you.changes
MARKED_UP = (
    "Reads [the docs](https://example.com/x) ![shot](http://example.com/i.png) "
    "<b>first</b> (confirmed 2026-05-02) (until 2026-07-01) ^c-fffff"
)


def _changed(root) -> dict:
    """me/preferences (a revised, a retired and a marked-up line), a line revised onto another
    page, a superseded decision chain, one replaced by a private decision, and private pages
    with chains of their own; {(kind, first version id): chain} and the chain order."""
    _note(
        root,
        "me",
        "preferences",
        {"id": '"preferences"'},
        "# Preferences\n\n## Tools\n- Uses uv (since 2026-09-03) ^c-bbbbb\n\n## Past\n"
        "- Uses Pipenv (until 2026-09-03 → ^c-bbbbb) ^c-aaaaa\n"
        "- Drinks coffee (until 2026-10-01) ^c-ccccc\n"
        f"- {MARKED_UP}\n",
    )
    _note(
        root,
        "me",
        "goals",
        {"id": '"goals"'},
        "# Goals\n\n## Past\n- Wants to fly planes (until 2026-08-01 → ^c-ddddd) ^c-eeeee\n",
    )
    _note(
        root,
        "me",
        "setup",
        {"id": '"setup"'},
        "# Setup\n\n## Plans\n- Wants to build robots ^c-ddddd\n",
    )
    _note(
        root,
        "me",
        "personality",
        {"id": '"personality"', "private": "true"},
        "# Personality\n\n## Core\n- Secret new ^c-ggggg\n\n## Past\n"
        "- Secret old (until 2026-09-01 → ^c-ggggg) ^c-hhhhh\n",
    )
    _note(
        root,
        "decisions",
        "db-sqlite",
        {"kind": "decision", "title": '"Use SQLite"', "status": "superseded", "date": "2026-05-01"},
        "x\n",
    )
    _note(
        root,
        "decisions",
        "db-postgres",
        {"kind": "decision", "title": '"Use Postgres"', "status": "accepted", "date": "2026-08-20"},
        "Replaces [[db-sqlite]].\n",
    )
    _note(
        root,
        "decisions",
        "secret-old",
        {
            "kind": "decision",
            "title": '"Secret old plan"',
            "status": "superseded",
            "date": "2026-04-01",
            "private": "true",
        },
        "x\n",
    )
    _note(
        root,
        "decisions",
        "cache-redis",
        {
            "kind": "decision",
            "title": '"Cache in Redis"',
            "status": "superseded",
            "date": "2026-03-01",
        },
        "x\n",
    )
    _note(
        root,
        "decisions",
        "secret-cache",
        {
            "kind": "decision",
            "title": '"Secret cache"',
            "status": "accepted",
            "date": "2026-06-01",
            "private": "true",
        },
        "Replaces [[cache-redis]].\n",
    )
    EventLog(Vault(root)).append(
        session="cli",
        kind="change",
        source="tutor",
        now=datetime(2026, 6, 12, 8, 0, tzinfo=UTC),
        fields={"payload": {"change": {"kind": "me", "id": "preferences", "claim": "c-aaaaa"}}},
    )
    got = dashboard.build_data(Vault(root), now=NOW)["you"]["changes"]
    return {(c["kind"], c["versions"][0]["id"]): c for c in got}


def test_a_revised_line_is_a_two_version_chain(root):
    assert _changed(root)[("line", "c-aaaaa")] == {
        "kind": "line",
        "page": "preferences",
        "versions": [
            {
                "id": "c-aaaaa",
                "page": "preferences",
                "text": "Uses Pipenv",
                "from": "2026-06-12",
                "until": "2026-09-03",
                "open_start": False,
                "status": "past",
            },  # from its event
            {
                "id": "c-bbbbb",
                "page": "preferences",
                "text": "Uses uv",
                "from": "2026-09-03",
                "until": None,
                "open_start": False,
                "status": "live",
            },
        ],
    }  # from its (since …)


def test_a_retired_line_with_no_start_starts_at_its_pages_first_day(root):
    # no since and no event: the page's earliest known day (the event that wrote c-aaaaa)
    assert _changed(root)[("line", "c-ccccc")]["versions"] == [
        {
            "id": "c-ccccc",
            "page": "preferences",
            "text": "Drinks coffee",
            "from": "2026-06-12",
            "until": "2026-10-01",
            "open_start": True,
            "status": "retired",
        }
    ]


def test_a_chain_spans_two_pages(root):
    c = _changed(root)[("line", "c-eeeee")]
    assert c["page"] == "setup"
    assert [
        (v["page"], v["text"], v["from"], v["until"], v["status"], v["open_start"])
        for v in c["versions"]
    ] == [
        ("goals", "Wants to fly planes", "2026-08-01", "2026-08-01", "past", True),
        ("setup", "Wants to build robots", "2026-08-01", None, "live", False),
    ]  # the one before


def test_a_superseded_decision_chain(root):
    got = _changed(root)
    assert got[("decision", "db-sqlite")] == {
        "kind": "decision",
        "page": "db-postgres",
        "versions": [
            {
                "id": "db-sqlite",
                "page": "db-sqlite",
                "text": "Use SQLite",
                "from": "2026-05-01",
                "until": "2026-08-20",
                "open_start": False,
                "status": "past",
            },
            {
                "id": "db-postgres",
                "page": "db-postgres",
                "text": "Use Postgres",
                "from": "2026-08-20",
                "until": None,
                "open_start": False,
                "status": "live",
            },
        ],
    }
    # replaced by a private decision: it ends, retired, and the private one never shows
    (redis,) = got[("decision", "cache-redis")]["versions"]
    assert redis["status"] == "retired" and redis["until"] >= "2026-03-01"


def test_private_pages_never_show_in_changes(root):
    got = _changed(root)
    text = json.dumps(list(got.values()))
    for bad in ("Secret", "c-ggggg", "c-hhhhh", "secret-old", "secret-cache", "personality"):
        assert bad not in text, bad
    order = list(got)  # newest change first
    assert (
        order.index(("line", "c-ccccc"))
        < order.index(("line", "c-aaaaa"))
        < order.index(("line", "c-eeeee"))
        < order.index(("line", "c-fffff"))
    )
    assert ("line", "c-ddddd") not in got  # a live line nothing replaced is no change


def test_change_text_is_plain_without_ids_or_stamps(root):
    (v,) = _changed(root)[("line", "c-fffff")]["versions"]
    assert v["text"] == "Reads the docs first"
    assert v["until"] == "2026-07-01" and v["status"] == "retired"


def test_an_undated_decision_starts_open_on_its_file_day(root):
    _note(
        root,
        "decisions",
        "ui-tk",
        {"kind": "decision", "title": '"Use Tk"', "status": "superseded"},
        "x\n",
    )
    _note(
        root,
        "decisions",
        "ui-web",
        {
            "kind": "decision",
            "title": '"Use a web page"',
            "status": "accepted",
            "date": "2099-01-01",
        },
        "Replaces [[ui-tk]].\n",
    )
    (c,) = dashboard.build_data(Vault(root), now=NOW)["you"]["changes"]
    tk, web = c["versions"]
    file_day = dashboard._file_day(Vault(root).read("decision", "ui-tk"))
    assert tk["open_start"] and tk["from"] == file_day and tk["until"] == "2099-01-01"
    assert not web["open_start"] and web["status"] == "live"


def test_no_changes_on_a_vault_without_history(root):
    assert dashboard.build_data(Vault(root), now=NOW)["you"]["changes"] == []


# ---- the next dashboard's snapshot (render_dash_snapshot), under a hash-only CSP ----


def _dash_parts(html: str) -> tuple[str, str, str]:
    csp = re.search(r'<meta http-equiv="Content-Security-Policy" content="([^"]*)">', html)[1]
    js = re.search(r'<script type="module">(.*?)</script>', html, re.DOTALL)[1]
    css = re.search(r"<style>(.*?)</style>", html, re.DOTALL)[1]
    return csp, js, css


def _fonts_in(css: str) -> list[str]:
    """The families whose @font-face is in `css`, with how each file is referenced."""
    out = []
    for face in re.findall(r"@font-face\{[^}]*\}", css):
        out.append(
            re.search(r"font-family:([^;]+)", face)[1]
            + ("|data" if "url(data:font/woff2;base64," in face else "|url")
        )
    return out


def test_the_dash_snapshot_names_its_script_and_style_by_hash_and_allows_nothing_inline():
    html = dashboard.render_dash_snapshot({"pages": [], "note": "</script><b>x</b> http://x"})
    csp, js, css = _dash_parts(html)
    sha = lambda t: (  # noqa: E731
        "'sha256-" + base64.b64encode(hashlib.sha256(t.encode()).digest()).decode() + "'"
    )
    assert csp == (
        f"default-src 'none'; script-src {sha(js)}; style-src {sha(css)}; img-src data:; font-src "
        f"data:"
    )
    assert "unsafe" not in csp and "{{" not in html
    shell = html.replace(js, "")
    assert (
        shell.count("<script") == 3
        and shell.count("<style") == 1
        and '<link rel="stylesheet"' not in shell
    )
    assert re.search(r"<script\b[^>]*\bsrc=", shell) is None
    built = (ASSETS / "web" / "dash.js").read_text(encoding="utf-8")
    assert js == built.replace("</script", "<\\/script").replace("<!--", "<\\!--")
    data = re.search(r'<script type="application/json" id="data">(.*?)</script>', html, re.DOTALL)[
        1
    ]
    assert "<" not in data and "http://" not in data  # no way out of the data block
    assert json.loads(data) == {"pages": [], "note": "</script><b>x</b> http://x"}


def test_the_dash_snapshot_inlines_only_the_fonts_its_text_needs():
    face = lambda data: _fonts_in(_dash_parts(dashboard.render_dash_snapshot(data))[2])  # noqa: E731
    latin = ["Mona Sans|data", "Mona Sans|data", "Instrument Serif|data"]
    assert (
        face({"pages": [{"title": "Plain English"}]}) == latin
    )  # the Latin files always, nothing else
    assert face({"pages": [{"title": "संख्या सिद्धांत"}]}) == [*latin, "Anek Devanagari|data"]
    assert face({"pages": [{"title": "ഗണിതം"}]}) == [*latin, "Anek Malayalam|data"]
    assert face({"pages": [{"title": "संख्या"}, {"title": "ഗണിതം"}]}) == [
        *latin,
        "Anek Devanagari|data",
        "Anek Malayalam|data",
    ]
    # the character is checked on the JSON text before escaping: U+0900 and U+097F edges count, U+0980 does not  # noqa: E501
    assert face({"t": "\u0900"}) == [*latin, "Anek Devanagari|data"] and face({"t": "\u097f"}) == [
        *latin,
        "Anek Devanagari|data",
    ]
    assert (
        face({"t": "\u0980"}) == latin
        and face({"t": "\u0d00"}) == [*latin, "Anek Malayalam|data"]
        and face({"t": "\u0d80"}) == latin
    )
    for data in ({"pages": []}, {"pages": [{"title": "संख्या ഗണിതം"}]}):
        css = _dash_parts(dashboard.render_dash_snapshot(data))[2]
        assert (
            not re.search(r"url\((?!data:)", css) and "./fonts/" not in css
        )  # no url left that is not data:


# Two budgets, each raised only with a reason in the commit that raises it: the dashboard's code
# (dash.js and dash.css as embedded, fonts left out) and the whole snapshot of an empty home with
# the two Latin Mona Sans files as base64. A failure names the sizes.
# CODE_CAP: strings +9,200 B (15 Dec); room for langOf and Indic type; the Galaxy view switch
# +9,800 B (1,027,217 measured); the Galaxy's look (haze and rings, suns, comets, belt, halo)
# +6,400 B (1,038,839 measured); the Brain view's dust, rays, callouts, hover card and Memory lens
# +5,030 B (1,044,105 measured); the stage title, hover tag, full view and phone toolbar
# +9,504 B (1,053,609 measured); the night look's engine (crisp dust, squares, rays, callouts,
# motes, haze) merged with that chrome +14,620 B (1,068,229 measured); the sky (solar altitude,
# four layers, inline noise), the glass tiers and the new tokens +9,900 B (1,078,113 measured,
# cap 0.5 % above); the mascot's six states and the sound engine (Web Audio, no files)
# +8,200 B (1,086,288 measured, cap 0.5 % above); the lively mascot (idle breath, blink, glance,
# fidget, tap reactions; owner 20 Dec) +13,800 B (1,100,123 measured, cap 0.5 % above); the v4
# sweep (21 Dec) deleted the paper-look pages, the old Library, You and Ideas tabs and the unused
# CSS: down to 805,635 measured, cap 0.5 % above (the new Brain, Study and Home pages are in);
# the 3D brain
# and galaxy back on the Brain page (g7, 21 Dec: the engine is bundled again) +161,421 B (967,056
# measured, cap 0.5 % above); the student bento, Your subjects and Studying now (st5, 21 Dec)
# +6,685 B (973,741 measured, cap 0.5 % above); the 0.12 review fixes (21 Dec: the Brain's
# full view, Memory lens and Look quality, Home and Needs you keys, the shell's pill and lock,
# Study's chips, Chat and the palettes) +17,949 B (991,690 measured, cap 0.5 % above).
# P5 (21 Dec, Study by learning path, no kit Row) +13,493 B (1,005,183 measured, cap +2 KB).
# SNAPSHOT_CAP likewise: 1,197,753 measured; with P5 1,211,246 (+2 KB).
# G5 (in-app review) +7,335 B: 1,012,518 code, 1,218,581 snapshot (cap +2 KB).
# SW1 (new-path form) +5,473 B: 1,017,991 code, 1,224,054 snapshot (caps +2 KB);
# its Hindi snapshot 1,609,283.
# Coursework (21 Dec): +3,369 B, 1,015,887 code, 1,221,950 snapshot (cap +2 KB).
# W4 merged (form + coursework + study time): 1,021,084 code, 1,227,147 snapshot (caps +2 KB).
# G4 (timed paper, 21 Dec): +7,833 B, 1,028,917 code, 1,234,980 snapshot (caps +2 KB);
# its Hindi snapshot 1,623,613.
# audit fixes merged (21 Dec, au1-au6 + scrollbar rules): code 1,032,954,
# snapshot 1,239,017 measured, caps +2 KB.
# W2-5 placement prep (22 Dec: merged companies, one stage chip, grouped list): code
# 1,036,213, snapshot 1,242,276 measured, caps +2 KB.
# ptitle (22 Dec: display titles, search snippets, human properties, the palette's recent notes,
# actions and settings index): +5,495 B code, 1,043,653 code, 1,249,716 snapshot, caps +2 KB.
CODE_CAP = 1_045_700
SNAPSHOT_CAP = 1_251_800


def test_the_dash_snapshot_stays_within_its_two_size_budgets():
    html = dashboard.render_dash_snapshot({"pages": []})
    _, js, css = _dash_parts(html)
    bare = re.sub(r"url\(data:font/woff2;base64,[^)]*\)", "url()", css)
    code, whole = len(js.encode()) + len(bare.encode()), len(html.encode())
    assert code <= CODE_CAP, f"dash.js + dash.css are {code} bytes, over the {CODE_CAP} budget"
    assert whole <= SNAPSHOT_CAP, f"the snapshot is {whole} bytes, over the {SNAPSHOT_CAP} budget"


# a Hindi snapshot of an empty home (the Devanagari face inlined, about 344 KB, plus the dash
# share of the string table: `@meta` only until the Hindi drafts land). Measured 1,525,058 bytes
# at, +5%; the translation slice raises it once with the table's measured size.
# +5,186 B of dash Hindi strings (1,607,186 measured).
# The Galaxy view switch: +9,800 B of dash code (1,616,989 measured); the Galaxy's look +6,400 B
# (1,629,794); the Brain view's sharpening and its Hindi strings +6,300 B (1,636,235 measured);
# the title serif (inlined, +29,500 B) and the full view's strings and code (1,676,831 measured);
# the night look's engine merged (1,691,451 measured); the sky and the glass tiers (1,701,335
# measured); the lively mascot (1,723,416 measured, cap 0.5 % above); the v4 sweep (21 Dec) and the
# Hindi drafts of its new strings: 1,389,313 measured, cap 0.5 % above; the engine back (g7):
# 1,552,153
# measured, cap 0.5 % above; the student bento and subjects with their Hindi strings (st5):
# 1,559,999 measured, cap 0.5 % above; the 0.12 review fixes with their Hindi strings: 1,580,045
# measured, cap 0.5 % above.
# P5 (21 Dec, Study by learning path) with its Hindi strings: 1,595,096 measured, cap +2 KB.
# G5 (the in-app review) with its Hindi strings: +8,077 B, 1,603,173 measured, cap +2 KB.
# P8 (21 Dec, study time and streak), Hindi strings too: +1,287 B, 1,605,868 measured, cap +2 KB.
# Coursework with its Hindi strings: +4,381 B, 1,607,554 measured, cap +2 KB.
# W4 merged, Hindi: 1,613,583 measured, cap +2 KB.
# audit fixes merged (21 Dec: au1-au6), Hindi: 1,628,331 measured, cap +2 KB.
# W2-5 placement prep, Hindi: 1,632,129 measured, cap +2 KB.
# ptitle (22 Dec), Hindi: 1,640,302 measured, cap +2 KB.
HI_SNAPSHOT_CAP = 1_642_400


def test_a_hindi_snapshot_stays_within_its_size_budget(monkeypatch):
    monkeypatch.setenv("KEEPFOLD_LANG", "hi")
    whole = len(dashboard.render_dash_snapshot({"pages": []}).encode())
    assert whole <= HI_SNAPSHOT_CAP, f"the Hindi snapshot is {whole} bytes, over {HI_SNAPSHOT_CAP}"


def test_a_url_the_snapshot_cannot_inline_is_an_error_and_a_dropped_face_leaves_none(monkeypatch):
    with pytest.raises(ValueError, match="cannot inline"):
        dashboard._inline_fonts("a{background:url(http://x/y.png)}")
    with pytest.raises(ValueError, match="cannot inline"):
        dashboard._inline_fonts("@font-face{src:url(./fonts/../next.js)}")
    gone = "@font-face{font-family:D;src:url(./fonts/anek-devanagari-x.woff2)}.k{color:red}"
    assert dashboard._inline_fonts(gone, "plain") == ".k{color:red}"
