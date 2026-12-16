"""S12: memory leaves Keepfold as easily as it comes in. `keepfold export notes --format memrec`
writes memrec.jsonl; this file proves the round trip:

1. fixed point: fixture F -> vault V1 -> export E1 -> fresh vault V2 -> export E2, and E1 == E2
   byte for byte (only the ids Keepfold stamps are set aside, see STAMPED);
2. fidelity: what Keepfold keeps of each record of F is what E1 holds; what it drops is listed
   in DROPPED, and the Keepfold row of docs/benchmarks/migration.md names each one;
3. privacy: private, hidden and forgotten text never reaches E1, and --include-private keeps its
   guard;
4. the CLI command;
5. the per-adapter field counts in the doc are the counts of the fixtures.

Nothing real is read: the vaults are temp folders and the records are tests/fixtures/memimport."""

from __future__ import annotations

import dataclasses
import subprocess
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

import pytest
from test_export_notes import CANARY, _setup
from typer.testing import CliRunner

from keepfold import export_notes, memrec, memwrite, tombstone
from keepfold.app import hello
from keepfold.browse import privacy
from keepfold.cli import app, exchange
from keepfold.events import EventLog
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")
ROOT = Path(__file__).parent.parent
FIX = Path(__file__).parent / "fixtures" / "memimport"
F = FIX / "roundtrip" / "records.jsonl"
DOC = ROOT / "docs" / "benchmarks" / "migration.md"
NOW = datetime(2026, 12, 9, 9, tzinfo=UTC)
FORGOT = "Quokka-7h3k-zzy"
# The one thing set aside before E1 and E2 are compared: the source_id of a claim (its `c-` id
# hashes the day it was imported) and of a chat (its page id hashes the import path, which holds
# the source id of the record that came in). A page and a playbook keep theirs: it is
# derived from the title and the text, which come back the same.
STAMPED = ("claim", "chat")
# Fields and records of F that do not come back, each named as the Keepfold row of
# docs/benchmarks/migration.md names it.
DROPPED = (
    "scope",
    "category",
    "note",
    "extra",
    "source_version",
    "supersedes",
    "valid_to",
    "expires",
    "status",
    "inference",
    "assistant turns",
    "chat title",
    "claim and chat tags",
    "link rel",
    "origin human",
    "origin of pages and chats",
    "source_time of a claim",
    "kind_hint other than preference, goal and profile",
    "turn time seconds",
    "past claims",
    "held claims",
    "private pages",
    "deleted claims",
    "person records",
    "link records",
)
ABSENT = {"rt-c5", "rt-c6", "rt-c7", "rt-c8", "rt-p3", "rt-n1", "rt-l1"}  # records E1 lacks


def empty_vault(tmp_path: Path, name: str) -> Vault:
    root = tmp_path / name
    root.mkdir()
    (root / ".gitignore").write_text(".keepfold/*\n")
    subprocess.run(["git", "-C", str(root), "init", "-q"], check=True)
    return Vault(root)


def land(v: Vault, records) -> memwrite.Result:
    return memwrite.run(
        v, "mem0", yes=True, records=iter(list(records)), settings=privacy.Settings()
    )


def export(v: Vault, dest: Path, **kw) -> Path:
    export_notes.export(v, dest, list(EventLog(v).iter_events()), NOW, fmt="memrec", **kw)
    return dest / "memrec.jsonl"


def stamped_out(raw: bytes) -> bytes:
    """`raw` with the source_id of each STAMPED record replaced by a fixed word."""
    out = []
    for rec in memrec.read_bytes(raw):
        out.append(dataclasses.replace(rec, source_id="stamped") if rec.kind in STAMPED else rec)
    return "".join(memrec.dumps(r) + "\n" for r in out).encode()


@pytest.fixture
def flow(tmp_path):
    """F landed in V1 and V2, E1 and E2 their exports."""
    f_records = list(memrec.read(F))
    v1, v2 = empty_vault(tmp_path, "v1"), empty_vault(tmp_path, "v2")
    assert land(v1, f_records).failed == []
    e1 = export(v1, tmp_path / "e1")
    rep = memrec.Report()
    assert land(v2, memrec.read(e1, rep)).failed == [] and rep.skipped == 0
    e2 = export(v2, tmp_path / "e2")
    return f_records, e1, e2, v1


# ---- 1. the fixed point -----------------------------------------------------------------------


def test_the_second_export_is_the_first_byte_for_byte(flow):
    _, e1, e2, _ = flow
    a, b = e1.read_bytes(), e2.read_bytes()
    kinds = Counter(r.kind for r in memrec.read_bytes(a))
    assert kinds == {"claim": 4, "page": 2, "playbook": 1, "chat": 1}
    raw_equal = [x for x, y in zip(a.splitlines(), b.splitlines(), strict=True) if x == y]
    assert len(raw_equal) >= 3  # the pages and the playbook, even before the set-aside
    assert stamped_out(a) == stamped_out(b)


def test_a_page_and_a_playbook_keep_their_source_id(flow):
    _, e1, e2, _ = flow
    ids = lambda p: sorted(r.source_id for r in memrec.read(p) if r.kind in ("page", "playbook"))  # noqa: E731
    assert ids(e1) == ids(e2) and len(ids(e1)) == 3


def test_the_manifest_is_one_memrec_reads(flow):
    _, e1, _, _ = flow
    m = memrec.read_manifest(e1.parent)
    assert (
        m.source_tool == "keepfold"
        and m.exported_at
        and m.counts == {"chat": 1, "claim": 4, "page": 2, "playbook": 1}
    )


# ---- 2. what comes back -----------------------------------------------------------------------


def test_each_kept_field_comes_back_and_each_dropped_one_is_gone(flow):
    f_records, e1, _, _ = flow
    got = list(memrec.read(e1))
    assert len(got) == 8 and not any(
        r.text in ("Asha lived in Pune", "Asha may be a night owl", "Private health details.")
        for r in got
    )
    by_text = {r.text: r for r in got if r.kind != "chat"}
    by_title = {r.title: r for r in got if r.kind in ("page", "playbook")}
    src = {r.source_id: r for r in f_records}
    assert set(src) >= ABSENT

    for sid in ("rt-c1", "rt-c2", "rt-c3", "rt-c4"):
        f, e = src[sid], by_text[src[sid].text]
        assert e.kind == "claim" and e.origin == "ai"  # an import is never confirmed
        assert e.kind_hint == (
            f.kind_hint if f.kind_hint in ("preference", "goal", "profile") else "profile"
        )
        day = f.valid_from if f.time_source == "world" else f.source_time
        assert e.valid_from == day and e.time_source == ("world" if day else "none")
        assert e.tags == () and e.title == ""
    assert src["rt-c2"].origin == "human" and src["rt-c4"].kind_hint == "decision"

    for sid in ("rt-p1", "rt-p2"):
        f = src[sid]
        e = by_title[f.title]
        assert (e.kind, e.text, e.tags) == ("page", f.text, f.tags)
        # a page with no date takes the day it was imported (memwrite.page), so E1 carries one
        assert e.valid_from == f.valid_from if f.valid_from else len(e.valid_from or "") == 10
    assert by_title["Study plan"].links == (memrec.Link("networks-basics"),)
    assert src["rt-p1"].links == (memrec.Link("rt-p2", "cites"),)  # rel and target are not kept

    f, e = src["rt-b1"], by_title["When the build fails"]
    assert (e.kind, e.text, e.tags) == ("playbook", f.text, f.tags)

    (chat,) = (r for r in got if r.kind == "chat")
    fc = src["rt-ch1"]
    mine = [t for t in fc.turns if t.role == "user"]
    assert chat.turns == tuple(memrec.Turn("user", t.text, t.time[:16] + ":00Z") for t in mine)
    assert mine[-1].time.endswith(":30Z")  # seconds are not kept
    first = datetime.fromisoformat(mine[0].time).astimezone().date().isoformat()
    assert chat.source_time == first
    assert chat.title == "Help me plan my study week" != fc.title and chat.tags == ()

    # every field in DROPPED's first group is empty in every exported record, and F had it set
    for name, empty in (
        ("scope", {}),
        ("category", ""),
        ("note", ""),
        ("extra", {}),
        ("source_version", ""),
        ("supersedes", ""),
        ("valid_to", None),
        ("expires", None),
        ("status", "live"),
        ("inference", False),
    ):
        assert any(getattr(r, name) != empty for r in f_records), name
        assert all(getattr(r, name) == empty for r in got), name
    # F's human claim came back as ai; the export cannot tell who wrote a page or a chat
    assert Counter((r.kind == "claim", r.origin) for r in got) == {
        (True, "ai"): 4,
        (False, "unknown"): 4,
    }


def test_the_doc_names_every_dropped_field_and_the_fixture_counts(flow):
    f_records, e1, _, _ = flow
    row = next(x for x in DOC.read_text("utf-8").splitlines() if x.startswith("| Keepfold"))
    assert all(d in row for d in DROPPED), [d for d in DROPPED if d not in row]
    assert f"{len(f_records)} records in, {len(list(memrec.read(e1)))} records out" in row


# ---- 3. privacy -------------------------------------------------------------------------------


def test_private_hidden_and_forgotten_text_never_reaches_the_export(root, tmp_path):
    _setup(root)  # a private page, a hidden concept, a private chat, browse/private, a person
    v = Vault(root)
    (root / "notes" / "forgot.md").write_text(
        f"---\ntitle: Forgot\n---\nKeep this. {FORGOT}\n", "utf-8"
    )
    with (root / "me" / "preferences.md").open("a", encoding="utf-8") as fh:
        fh.write(f"- Likes {FORGOT} a lot ^c-eeeee\n")
    land(v, memrec.read(F))  # its private page and its held claims are the writer's own
    tombstone.add(v, tombstone.phrases([FORGOT], [FORGOT]))
    dest = tmp_path / "out"
    raw = export(v, dest).read_bytes()
    for gone in (
        CANARY,
        FORGOT,
        "hidden-topic",
        "Hidden topic",
        "Private health details.",
        "Health notes",
        "Asha may be a night owl",
        "Asha sees a doctor",
    ):
        assert gone.encode() not in raw, gone
    assert b"Study plan" in raw and b"Keep this." in raw and b"Open note" in raw
    assert CANARY.encode() not in (dest / "manifest.json").read_bytes()

    with_private = export(v, tmp_path / "all", include_private=True).read_bytes()
    assert CANARY.encode() in with_private and FORGOT.encode() not in with_private
    recs = {r.title: r for r in memrec.read_bytes(with_private)}
    assert recs["Health notes"].tier_hint == "private" and recs["Study plan"].tier_hint == "normal"


def test_include_private_keeps_the_existing_guard(root, tmp_path, monkeypatch):
    _setup(root)
    args = ["export", "notes", "--format", "memrec", "--vault", str(root), "--include-private"]
    run = CliRunner()
    r = run.invoke(app, [*args, str(tmp_path / "a")])  # CliRunner is no terminal
    assert r.exit_code == 1 and "real terminal" in r.output and not (tmp_path / "a").exists()
    monkeypatch.setattr(exchange, "is_terminal", lambda: True)
    monkeypatch.setattr(hello, "verify", lambda *a, **k: (False, "Cancelled."))
    r = run.invoke(app, [*args, str(tmp_path / "b")])
    assert r.exit_code == 1 and "Cancelled." in r.output and not (tmp_path / "b").exists()
    monkeypatch.setattr(hello, "verify", lambda *a, **k: (True, None))
    r = run.invoke(app, [*args, str(tmp_path / "c")])
    assert r.exit_code == 0, r.output
    assert CANARY.encode() in (tmp_path / "c" / "memrec.jsonl").read_bytes()


# ---- 4. the command ---------------------------------------------------------------------------


def test_the_cli_writes_memrec_jsonl(root, tmp_path):
    land(Vault(root), memrec.read(F))
    dest = tmp_path / "cli"
    r = CliRunner().invoke(
        app, ["export", "notes", str(dest), "--format", "memrec", "--vault", str(root)]
    )
    assert r.exit_code == 0, r.output
    assert "(memrec)" in r.output and "records" in r.output
    rep = memrec.Report()
    recs = list(memrec.read(dest / "memrec.jsonl", rep))
    assert recs and rep.skipped == 0 and {x.kind for x in recs} >= {"claim", "page", "chat"}
    assert (dest / "manifest.json").is_file()
    assert not list(tmp_path.glob(".cli-stage-*")) and not (dest / ".keepfold").exists()


# ---- 5. the doc's numbers are the fixtures' ---------------------------------------------------

FIELDS = (
    "text",
    "title",
    "turns",
    "kind_hint",
    "category",
    "tags",
    "valid_from",
    "valid_to",
    "source_time",
    "expires",
    "status",
    "supersedes",
    "links",
    "origin",
    "inference",
    "tier_hint",
    "scope",
    "note",
    "source_version",
)
NEUTRAL = {"kind_hint": "other", "status": "live", "origin": "unknown", "tier_hint": "normal"}


def fill_line(adapter: str) -> str:
    """The golden records of `adapter` (every fixture but the poisoned ones), counted: how many
    records, by kind, how many have each field set, and the names of the `extra` keys."""
    recs = [
        r
        for p in sorted((FIX / adapter).glob("*.records.jsonl"))
        if "poisoned" not in p.name
        for r in memrec.read(p)
    ]
    assert recs, adapter
    n = Counter()
    for r in recs:
        for f in FIELDS:
            v = getattr(r, f)
            n[f] += bool(v) and v != NEUTRAL.get(f)
    kinds = Counter(r.kind for r in recs)
    extra = sorted({k for r in recs for k in r.extra})
    return (
        f"{len(recs)} records ({', '.join(f'{k} {kinds[k]}' for k in sorted(kinds))}); "
        + ", ".join(f"{f} {n[f]}" for f in FIELDS if n[f])
        + (f"; extra keys: {', '.join(extra)}" if extra else "; no extra keys")
    )


def test_the_doc_has_a_row_per_adapter_with_the_fixtures_counts():
    rows = {
        x.split("|")[1].strip(): x
        for x in DOC.read_text("utf-8").splitlines()
        if x.startswith("| ")
    }
    assert set(memrec.ADAPTERS) | {"Keepfold (round trip)"} <= set(rows)
    for a in memrec.ADAPTERS:
        assert fill_line(a) in rows[a], f"{a}: the doc differs from the fixtures: {fill_line(a)}"
