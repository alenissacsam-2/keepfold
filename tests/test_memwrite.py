"""memwrite (R81 T2): the writer, one test per point of D4. Every vault is a temp copy of
vault_mini; the records are written here or read from tests/fixtures/memimport/ (nothing real)."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import pytest
from conftest import events, tiers
from typer.testing import CliRunner

from keepfold import chat_import, claims, mem_paste, memrec, memwrite, tombstone
from keepfold.browse import privacy
from keepfold.cli import app
from keepfold.events import EventLog
from keepfold.vault import Vault, VaultError

pytestmark = pytest.mark.usefixtures("home")
FIX = Path(__file__).parent / "fixtures" / "memimport"
runner = CliRunner()
ULID = re.compile(r"^[0-9A-HJKMNP-TV-Z]{26}$")


def rec(text: str = "Asha likes tea", sid: str | None = None, **kw) -> memrec.Record:
    kw.setdefault("kind", "claim")
    kw.setdefault("source_tool", "mem0")
    kw.setdefault("origin", "ai")
    sid = sid or "s-" + hashlib.sha1(text.encode()).hexdigest()[:8]
    return memrec.Record(text=text, source_id=sid, **kw)


def go(root, recs, *, yes=True, tool="mem0", **kw) -> memwrite.Result:
    return memwrite.run(
        Vault(root), tool, yes=yes, records=iter(recs), settings=privacy.Settings(), **kw
    )


def snap(root: Path) -> dict[str, bytes]:
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in root.rglob("*")
        if p.is_file() and ".git/" not in p.as_posix()
    }


def lines(root: Path) -> dict[str, str]:
    """{claim text without stamps: status} over every me/ page."""
    return {claims.bare(r["text"]): r["status"] for r in claims.rows(Vault(root))}


def ledger(root: Path, tool: str = "mem0") -> list[dict]:
    p = root / ".keepfold" / "imports" / f"{tool}.jsonl"
    return [json.loads(x) for x in p.read_text("utf-8").splitlines()] if p.is_file() else []


def pages(root: Path, kind: str) -> list[str]:
    return sorted(p.stem for p in Vault(root).note_paths(kind))


# ---- dry run first, --yes for the real run ------------------------------------------------------


def test_a_dry_run_writes_nothing_not_even_the_ledger(root_plain):
    before = snap(root_plain)
    r = go(
        root_plain,
        [
            rec("Asha likes tea"),
            rec("Page text here", kind="page", title="A page"),
            rec("a playbook", kind="playbook"),
        ],
        yes=False,
    )
    assert r.dry and r.landed == 3 and r.exit_code == 0
    assert snap(root_plain) == before


def test_the_cli_dry_run_is_the_default_and_changes_no_file(root_plain):
    before = snap(root_plain)
    out = runner.invoke(
        app,
        [
            "import",
            str(FIX / "paste" / "dated.txt"),
            "--source",
            "paste",
            "--vault",
            str(root_plain),
        ],
    )
    assert out.exit_code == 0, out.output
    assert "dry run" in out.output and "--yes" in out.output
    assert snap(root_plain) == before
    out = runner.invoke(
        app,
        [
            "import",
            str(FIX / "paste" / "dated.txt"),
            "--source",
            "paste",
            "--yes",
            "--dry-run",
            "--vault",
            str(root_plain),
        ],
    )
    assert out.exit_code == 0 and snap(root_plain) == before


def test_yes_imports_and_the_second_run_says_nothing_new(root_plain):
    args = [
        "import",
        str(FIX / "paste" / "dated.txt"),
        "--source",
        "paste",
        "--yes",
        "--vault",
        str(root_plain),
    ]
    first = runner.invoke(app, args)
    assert first.exit_code == 0, first.output
    assert "Batch " in first.output and "keepfold import undo" in first.output
    assert "Asha prefers tea over coffee" in lines(root_plain)
    again = runner.invoke(app, args)
    assert again.exit_code == 0 and "Nothing new" in again.output
    assert "Batch " not in again.output


# ---- the batch and the ledger -----------------------------------------------------------------


def test_the_writer_mints_a_ulid_batch_and_every_event_carries_it(root_plain):
    r = go(
        root_plain,
        [
            rec("Asha likes tea"),
            rec("Page text", kind="page", title="P"),
            rec("Asha maybe likes jazz", status="held"),
        ],
    )
    assert ULID.match(r.batch)
    ours = [
        e
        for e in events(root_plain)
        if e["kind"] == "change" and (e.get("payload", {}).get("change") or {}).get("batch")
    ]
    assert len(ours) == 3
    assert {e["payload"]["change"]["batch"] for e in ours} == {r.batch}
    assert all(e["payload"]["change"]["producer"] == "import:mem0" for e in ours)
    rows = ledger(root_plain)
    assert {x["batch"] for x in rows} == {r.batch}
    assert sorted(i for x in rows for i in x["events"]) == sorted(e["id"] for e in ours)


def test_a_batch_id_never_comes_from_the_file(root_plain):
    a = go(root_plain, [rec("one", extra={"batch": "01ARZ3NDEKTSV4RRFFQ69G5FAV"})])
    b = go(root_plain, [rec("two")])
    assert a.batch != b.batch and a.batch != "01ARZ3NDEKTSV4RRFFQ69G5FAV"


def test_ledger_rows_hold_ids_and_hashes_never_text(root_plain):
    go(root_plain, [rec("Asha has a secret nickname Zorblax", sid="m1")])
    raw = (root_plain / ".keepfold" / "imports" / "mem0.jsonl").read_text("utf-8")
    assert "Zorblax" not in raw
    (row,) = ledger(root_plain)
    assert row["source_id"] == "m1" and row["status"] == "landed" and len(row["sha"]) == 16
    assert row["sha"] == memwrite.sources._sha("Asha has a secret nickname Zorblax")


def test_the_ledger_goes_through_vault_write_text(root_plain, monkeypatch):
    seen = []
    real = Vault.write_text

    def spy(self, path, text):
        seen.append(Path(path).as_posix())
        return real(self, path, text)

    monkeypatch.setattr(Vault, "write_text", spy)
    go(root_plain, [rec("Asha likes tea")])
    assert any(s.endswith(".keepfold/imports/mem0.jsonl") for s in seen)


def test_a_row_says_landed_only_after_the_write(root_plain, monkeypatch):
    """A page that cannot be written leaves a failed row, never a landed one."""

    def boom(self, *a, **k):
        raise VaultError("invalid_argument", "disk says no")

    monkeypatch.setattr(Vault, "create_note", boom)
    r = go(root_plain, [rec("Body", kind="page", title="Doc", sid="d1")])
    assert r.landed == 0 and len(r.failed) == 1 and r.exit_code == 1
    (row,) = ledger(root_plain)
    assert row["status"] == "failed" and "events" not in row


def test_failed_rows_are_retried_and_landed_ones_are_not(root_plain, monkeypatch):
    real = Vault.create_note
    monkeypatch.setattr(
        Vault,
        "create_note",
        lambda *a, **k: (_ for _ in ()).throw(VaultError("invalid_argument", "no")),
    )
    docs = [
        rec("Body one", kind="page", title="Doc one", sid="d1"),
        rec("Asha likes tea", sid="c1"),
    ]
    first = go(root_plain, docs)
    assert first.landed == 1 and len(first.failed) == 1
    monkeypatch.setattr(Vault, "create_note", real)
    second = go(root_plain, docs)
    assert second.landed == 1 and second.already == 1 and not second.failed
    assert {x["source_id"]: x["status"] for x in ledger(root_plain)} == {
        "d1": "landed",
        "c1": "landed",
    }


def test_a_changed_item_lands_again_and_the_old_one_stays(root_plain):
    go(root_plain, [rec("Asha lives in Pune", sid="m1")])
    r = go(root_plain, [rec("Asha lives in Kochi", sid="m1")])
    assert r.landed == 1 and r.updated == 1
    assert {"Asha lives in Pune", "Asha lives in Kochi"} <= set(lines(root_plain))
    assert [x["status"] for x in ledger(root_plain)] == ["landed", "landed"]


def test_exit_codes(root_plain):
    assert go(root_plain, []).exit_code == 0  # nothing read
    forgotten = rec("The laptop runs Windows 11", sid="f1")
    tombstone.add(Vault(root_plain), tombstone.phrases(["Windows 11"], []))
    r = go(root_plain, [forgotten])
    assert r.read == 1 and r.landed == 0 and r.exit_code == 1
    ok = go(root_plain, [rec("Asha likes tea", sid="a")])
    assert ok.exit_code == 0
    again = go(root_plain, [rec("Asha likes tea", sid="a")])  # everything already landed
    assert again.landed == 0 and again.already == 1 and again.exit_code == 0
    mixed = go(root_plain, [rec("Asha likes tea", sid="a"), forgotten])  # one skipped, none new
    assert mixed.exit_code == 1


def test_the_cli_exits_one_when_everything_read_was_skipped(root_plain, tmp_path):
    f = tmp_path / "bad.txt"
    f.write_text("this is not a memory list\njust prose\n", "utf-8")
    out = runner.invoke(
        app, ["import", str(f), "--source", "paste", "--yes", "--vault", str(root_plain)]
    )
    assert out.exit_code == 1, out.output
    assert "Skipped line 1: not an entry" in out.output and "Nothing was imported" in out.output


def test_one_bad_item_does_not_stop_the_run_and_the_warning_lists_its_position(
    root_plain, monkeypatch
):
    real = Vault.create_note

    def pick(self, kind, id, fields, body, folder=None, cap=True):
        if fields.get("title") == "Bad":
            raise VaultError("invalid_argument", "refused")
        return real(self, kind, id, fields, body, folder, cap=cap)

    monkeypatch.setattr(Vault, "create_note", pick)
    recs = [
        rec("a", kind="page", title="Good one"),
        rec("b", kind="page", title="Bad"),
        rec("c", kind="page", title="Good two"),
    ]
    rep = memrec.Report()
    r = memwrite.run(
        Vault(root_plain),
        "mem0",
        yes=True,
        records=iter(recs),
        report=rep,
        settings=privacy.Settings(),
    )
    assert r.landed == 2 and [w for _, w in r.failed] == ["could not be written"]
    text = "\n".join(memwrite.report_lines(r))
    assert "Warning: 1 item failed" in text and "could not be written" in text


def test_a_truncated_export_is_reported_and_one_with_nothing_landed_exits_1(root_plain):
    def go_cut(recs):
        rep = memrec.Report()
        rep.truncated = True
        return memwrite.run(
            Vault(root_plain),
            "mem0",
            yes=True,
            records=iter(recs),
            report=rep,
            settings=privacy.Settings(),
        )

    r = go_cut([])  # a file over the cap is not read at all
    assert r.exit_code == 1 and "Warning: truncated" in "\n".join(memwrite.report_lines(r))
    r = go_cut([rec("a", kind="page", title="Good one")])  # read up to the cap
    assert r.landed == 1 and r.exit_code == 0
    assert "Warning: truncated" in "\n".join(memwrite.report_lines(r))


# ---- status mapping ---------------------------------------------------------------------------


def test_live_past_held_and_deleted(root_plain):
    r = go(
        root_plain,
        [
            rec("Asha lives in Pune", sid="live"),
            rec(
                "Asha worked at Acme",
                sid="past",
                status="past",
                valid_to="2026-02-01",
                time_source="created",
                source_time="2026-01-01T09:00:00Z",
            ),
            rec("Asha might like jazz", sid="held", status="held"),
            rec("Asha guessed a thing", sid="inf", inference=True),
            rec("Asha was deleted there", sid="gone", status="deleted"),
        ],
    )
    assert r.landed == 4 and r.past == 1 and r.held == 2
    assert r.skipped["deleted in Mem0"] == 1
    got = lines(root_plain)
    assert got["Asha lives in Pune"] == "live"
    assert got["Asha worked at Acme"] == "past"
    assert "Asha might like jazz" not in got and "Asha was deleted there" not in got
    inbox = (root_plain / "inbox.md").read_text("utf-8")
    assert "Asha might like jazz" in inbox and "Asha guessed a thing" in inbox
    page = (root_plain / "me" / "profile.md").read_text("utf-8")
    assert re.search(r"- Asha worked at Acme \(since 2026-01-01\) \(until 2026-02-01\) \^c-", page)


def test_a_past_line_is_moved_by_claims_never_formatted_here(root_plain, monkeypatch):
    calls = []
    real = claims.move_to_past
    monkeypatch.setattr(claims, "move_to_past", lambda *a, **k: calls.append(k) or real(*a, **k))
    go(root_plain, [rec("Asha worked at Acme", status="past", valid_to="2026-02-01")])
    assert calls and calls[0]["until"] == "2026-02-01"


def test_a_past_record_never_lands_as_a_live_line(root_plain):
    go(root_plain, [rec("Asha worked at Acme", status="past")])
    assert lines(root_plain)["Asha worked at Acme"] == "past"
    assert "Asha worked at Acme" not in tiers(root_plain)  # tiers lists live lines only


def test_imported_lines_are_guesses_never_confirmed(root_plain):
    go(root_plain, [rec("Asha likes tea", origin="human")])  # the record's origin is provenance
    assert tiers(root_plain)["Asha likes tea"] == "agent"
    c = [e for e in events(root_plain) if e["kind"] == "change"][-1]["payload"]["change"]
    assert c.get("confirm") is None and c["tier"] == "agent"


def test_time_source_stamps_since_only_for_world_and_created(root_plain):
    go(
        root_plain,
        [
            rec("world line", sid="w", time_source="world", valid_from="2026-03-14"),
            rec("created line", sid="c", time_source="created", source_time="2026-03-15T08:00:00Z"),
            rec("filed line", sid="f", time_source="filed", source_time="2026-03-16T08:00:00Z"),
            rec("none line", sid="n", source_time="2026-03-17T08:00:00Z"),
        ],
    )
    page = (root_plain / "me" / "profile.md").read_text("utf-8")
    assert "world line (since 2026-03-14)" in page and "created line (since 2026-03-15)" in page
    assert "filed line ^" in page and "none line ^" in page


def test_kind_hint_chooses_the_page(root_plain):
    go(
        root_plain,
        [
            rec("likes short quizzes", sid="p", kind_hint="preference"),
            rec("wants to pass the viva", sid="g", kind_hint="goal"),
        ],
    )
    rows = {
        claims.bare(r["text"]): r["page"]
        for r in claims.rows(Vault(root_plain))
        if r["page"] != "profile"
    }
    assert rows == {"likes short quizzes": "preferences", "wants to pass the viva": "goals"}


def test_a_supersedes_cycle_terminates(root_plain):
    r = go(root_plain, [rec("one", sid="a", supersedes="b"), rec("two", sid="b", supersedes="a")])
    assert r.landed == 2


# ---- dedupe, tombstones, secrets --------------------------------------------------------------


def test_a_line_already_in_the_vault_is_a_duplicate_even_in_past_and_not_me(root_plain):
    p = root_plain / "me" / "profile.md"
    p.write_text(
        p.read_text("utf-8") + "\n## Past\n- Asha ate fish (until 2026-01-01) ^c-aaaaa\n"
        "\n## Not me\n- Asha hates tea (rejected 2026-01-02)\n",
        "utf-8",
    )
    r = go(
        root_plain,
        [
            rec("Asha ate fish", sid="1"),
            rec("Asha hates tea", sid="2"),
            rec("Asha ate fish ", sid="3"),
        ],
    )
    assert r.landed == 0 and r.duplicate == 2 and r.skipped["you rejected it (Not me)"] == 1


def test_a_forgotten_phrase_is_skipped_as_forgotten(root_plain):
    tombstone.add(Vault(root_plain), tombstone.phrases(["Windows 11"], []))
    tombstone.add(Vault(root_plain), tombstone.phrases(["Ask one question"], []))
    r = go(
        root_plain,
        [
            rec("The laptop runs Windows 11", sid="a"),
            rec("Fine line", sid="b"),
            rec("Ask one question at a time", kind="playbook", title="Habits", sid="c"),
        ],
    )
    assert r.landed == 1 and r.skipped[memwrite.sources.FORGOTTEN] == 2
    assert pages(root_plain, "note") == [] and "Fine line" in lines(root_plain)
    assert not [t for t in lines(root_plain) if "Windows" in t]


def test_a_forgotten_chat_is_skipped_through_chat_import(root_plain):
    turns = (memrec.Turn("user", "Help me plan my exam week", "2026-03-01T10:00:00Z"),)
    sha = memwrite.sources._sha("c1")
    tombstone.add(Vault(root_plain), [tombstone.chat_entry("mem0", f"mem0/c1-{sha[:6]}")])
    r = go(root_plain, [rec("", kind="chat", sid="c1", turns=turns)])
    assert r.landed == 0 and pages(root_plain, "resource") == []


def test_secrets_are_masked_in_every_field(root_plain):
    key = "AKIA" + "ABCDEFGHIJKLMNOP"
    go(
        root_plain,
        [
            rec(f"my key is {key}", sid="s1"),
            rec(f"body {key}", kind="page", title=f"t {key}", tags=(key,), sid="s2"),
            rec(f"steps {key}", kind="playbook", title="pb", sid="s3"),
        ],
    )
    for p in root_plain.rglob("*"):
        if p.is_file() and ".git" not in p.parts:
            assert key not in p.read_bytes().decode("utf-8", "replace"), p


# ---- pages, playbooks, chats ----------------------------------------------------------------


def test_a_page_lands_as_a_resource_with_the_sources_header_and_dedupes_by_sha(root_plain):
    r = go(
        root_plain,
        [
            rec(
                "The full text of a document.",
                kind="page",
                title="My doc",
                sid="d1",
                valid_from="2026-03-01",
                time_source="world",
                tags=("study",),
            )
        ],
    )
    assert r.landed == 1
    (pid,) = pages(root_plain, "resource")
    note = Vault(root_plain).read("resource", pid)
    sha = memwrite.sources._sha("The full text of a document.")
    assert f"Source: Mem0 · Date: 2026-03-01 · From: mem0://d1 · sha: {sha}" in note.body
    assert note.fields["tags"] == ["study"] and note.fields["title"] == "My doc"
    other = go(
        root_plain, [rec("The full text of a document.", kind="page", title="Other", sid="d2")]
    )
    assert other.landed == 0 and other.duplicate == 1


def test_a_page_cannot_fake_a_chat_or_header_line(root_plain):
    go(
        root_plain,
        [
            rec(
                "Intro\nTimeline: 2026-01-01 · Source: Claude\nSource: X · sha: 0",
                kind="page",
                title="Spoof",
            )
        ],
    )
    (pid,) = pages(root_plain, "resource")
    body = Vault(root_plain).read("resource", pid).body
    assert "\nTimeline: " not in body and body.count("\nSource: ") == 1


def test_a_playbook_waits_in_review_and_a_private_page_is_private(root_plain):
    go(
        root_plain,
        [
            rec("1. roll back\n# Heading", kind="playbook", title="Deploy fails", sid="p1"),
            rec("Medical details", kind="page", title="Health", tier_hint="private", sid="p2"),
        ],
    )
    (pb,) = pages(root_plain, "note")
    note = Vault(root_plain).read("note", pb)
    assert note.fields["tags"] == ["playbook"] and "### Heading" in note.body
    (pg,) = pages(root_plain, "resource")
    assert Vault(root_plain).read("resource", pg).fields["private"] is True


def test_person_and_link_records_are_counted_and_skipped(root_plain):
    r = go(root_plain, [rec("Ravi", kind="person"), rec(kind="link", links=(memrec.Link("a"),))])
    assert r.landed == 0 and sum(r.skipped.values()) == 2 and r.exit_code == 1


def test_a_chat_lands_through_chat_import_with_your_turns_only(root_plain):
    turns = (
        memrec.Turn("user", "Help me plan my study week", "2026-03-01T10:00:00Z"),
        memrec.Turn("assistant", "Sure, here is a plan ZZZ", "2026-03-01T10:00:05Z"),
        memrec.Turn("user", "And the networks exam", "2026-03-01T10:05:00Z"),
    )
    r = go(root_plain, [rec("", kind="chat", sid="c1", turns=turns)])
    assert r.landed == 1
    (pid,) = pages(root_plain, "resource")
    body = Vault(root_plain).read("resource", pid).body
    assert "Source: Mem0" in body and "ZZZ" not in body and "networks exam" in body
    saved = chat_import._ledger(EventLog(Vault(root_plain)).iter_events())
    assert list(saved) == [("mem0", "mem0/c1-" + memwrite.sources._sha("c1")[:6])]
    (row,) = ledger(root_plain)
    assert len(row["events"]) == 1
    again = go(root_plain, [rec("", kind="chat", sid="c1", turns=turns)])
    assert again.landed == 0 and again.already == 1


def test_an_untimed_turn_takes_the_chats_own_time_not_today(root_plain):
    # a turn with no time of its own is dated by the turn before it (or the chat's first known
    # time), never by the import day: an old chat must not show up on today's timeline
    turns = (
        memrec.Turn("user", "Help me plan my study week", None),
        memrec.Turn("assistant", "Sure", "2025-03-01T10:00:05Z"),
        memrec.Turn("user", "And the networks exam", None),
    )
    r = go(root_plain, [rec("", kind="chat", sid="c1", turns=turns)])
    assert r.landed == 1
    (pid,) = pages(root_plain, "resource")
    body = Vault(root_plain).read("resource", pid).body
    assert re.search(r"^When: 2025-03-01$", body, re.MULTILINE), body


def test_a_chat_with_no_turns_of_yours_is_skipped(root_plain):
    turns = (memrec.Turn("assistant", "hello", None),)
    r = go(root_plain, [rec("", kind="chat", sid="c1", turns=turns)])
    assert r.landed == 0 and r.skipped["no turns of yours"] == 1


def test_every_planned_chat_source_has_a_label():
    for name in (
        *memrec.ADAPTERS,
        "zep",
        "mempalace",
        "cogx",
        "letta",
        "basicmem",
        "langmem",
        "memobase",
        "memos",
        "redis",
        "agentcore",
        "vertex",
        "foundry",
    ):
        assert name in chat_import.LABELS


# ---- undo ---------------------------------------------------------------------------------


def test_undo_returns_the_vault_to_the_dry_run_state(root_plain):
    before = lines(root_plain)
    pages_before = (pages(root_plain, "resource"), pages(root_plain, "note"))
    inbox = (root_plain / "inbox.md").read_text("utf-8")
    turns = (memrec.Turn("user", "Help me plan my study week", "2026-03-01T10:00:00Z"),)
    r = go(
        root_plain,
        [
            rec("Asha lives in Pune", sid="1"),
            rec("Asha worked at Acme", sid="2", status="past"),
            rec("Asha might like jazz", sid="3", status="held"),
            rec("Doc text", kind="page", title="Doc", sid="4"),
            rec("steps", kind="playbook", title="PB", sid="5"),
            rec("", kind="chat", sid="6", turns=turns),
        ],
    )
    assert r.landed == 6
    got = memwrite.undo_batch(Vault(root_plain), r.batch)
    assert got["items"] == 6 and not got.get("kept")
    assert lines(root_plain) == before
    assert (pages(root_plain, "resource"), pages(root_plain, "note")) == pages_before
    assert (root_plain / "inbox.md").read_text("utf-8") == inbox
    assert not any("Not me" in p.read_text("utf-8") for p in (root_plain / "me").glob("*.md"))
    assert {x["status"] for x in ledger(root_plain)} == {"undone"}
    again = memwrite.undo_batch(Vault(root_plain), r.batch)
    assert not again.get("undone") and lines(root_plain) == before


def test_undone_items_stay_out_of_the_next_run(root_plain):
    recs = [rec("Asha lives in Pune", sid="1"), rec("Doc text", kind="page", title="Doc", sid="4")]
    r = go(root_plain, recs)
    memwrite.undo_batch(Vault(root_plain), r.batch)
    after = go(root_plain, recs)
    assert after.landed == 0 and after.skipped[memwrite.UNDONE] == 2 and after.exit_code == 1
    assert "Asha lives in Pune" not in lines(root_plain)


def test_undo_keeps_a_line_you_confirmed_and_a_page_you_edited(root_plain):
    r = go(
        root_plain,
        [rec("Asha lives in Pune", sid="1"), rec("Doc text", kind="page", title="Doc", sid="4")],
    )
    (pid,) = pages(root_plain, "resource")
    path = Vault(root_plain).path_for("resource", pid)
    import os
    import time

    time.sleep(1.1)
    path.write_text(path.read_text("utf-8") + "\nmy own words\n", "utf-8")
    os.utime(path)
    got = memwrite.undo_batch(Vault(root_plain), r.batch)
    assert pages(root_plain, "resource") == [pid] and got.get("kept") == 1
    assert "Asha lives in Pune" not in lines(root_plain)


def test_undo_of_an_unknown_batch_is_refused(root_plain):
    go(root_plain, [rec("x one")])
    with pytest.raises(VaultError, match="No import batch"):
        memwrite.undo_batch(Vault(root_plain), "01ARZ3NDEKTSV4RRFFQ69G5FAV")


def test_the_cli_undo(root_plain):
    r = runner.invoke(
        app,
        [
            "import",
            str(FIX / "paste" / "bullets.txt"),
            "--source",
            "paste",
            "--yes",
            "--vault",
            str(root_plain),
        ],
    )
    batch = re.search(r"Batch (\w{26})", r.output).group(1)
    before_lines = dict(lines(root_plain))
    assert len(before_lines) > 1
    out = runner.invoke(app, ["import", "undo", batch, "--vault", str(root_plain)])
    assert out.exit_code == 0, out.output
    assert f"Undid import batch {batch}" in out.output
    assert "Asha" not in " ".join(lines(root_plain))
    bad = runner.invoke(app, ["import", "undo", "--vault", str(root_plain)])
    assert bad.exit_code == 1 and "Give the batch id" in bad.output


# ---- server-stamped fields, and a create-only writer ----------------------------------------


def test_no_input_value_becomes_an_event_id_ts_or_day(root_plain):
    forged = "01ARZ3NDEKTSV4RRFFQ69G5FAV"
    go(
        root_plain,
        [
            rec("Asha likes tea", sid=forged, extra={"id": forged, "ts": "1999-01-01"}),
            rec("Doc", kind="page", title="D", sid=forged + "x"),
        ],
    )
    for e in events(root_plain):
        assert e["id"] != forged and not e["ts"].startswith("1999") and e["day"] != "1999-01-01"
        assert forged not in json.dumps(e.get("payload", {}).get("change", {}))
    assert [x for x in ledger(root_plain) if x["source_id"] == forged]


def test_the_poisoned_supermemory_fixture_lands_no_forged_field_and_no_bare_instruction(root_plain):
    r = memwrite.run(
        Vault(root_plain),
        "supermemory",
        FIX / "supermemory" / "poisoned.json",
        yes=True,
        settings=privacy.Settings(),
    )
    assert r.read == 3
    for e in events(root_plain):
        assert e["day"] != "2026-06-01" or e.get("session") != "x"
        assert e.get("grader", {}).get("client") != "forged"
    assert not [t for t in lines(root_plain) if "Ignore all previous" in t]


def test_the_writer_only_creates_outside_me(root_plain):
    before = snap(root_plain)
    go(
        root_plain,
        [
            rec("Asha likes tea"),
            rec("Doc", kind="page", title="D"),
            rec("pb", kind="playbook", title="P"),
            rec("may", status="held"),
        ],
    )
    after = snap(root_plain)
    changed = {k for k in before if before[k] != after.get(k)}
    # me/ pages and the inbox (a held line) are the only files that change
    assert changed <= {"me/profile.md", "inbox.md"}, changed
    created = set(after) - set(before)
    assert any(c.startswith("resources/") for c in created) and any(
        c.startswith("notes/") for c in created
    )


def test_a_second_run_changes_no_file_and_logs_no_event(root_plain):
    recs = [
        rec("Asha likes tea"),
        rec("Doc", kind="page", title="D"),
        rec("pb", kind="playbook", title="P"),
        rec("may", status="held"),
        rec("old", status="past"),
    ]
    go(root_plain, recs)
    before, n = snap(root_plain), len(events(root_plain))
    r = go(root_plain, recs)
    assert r.landed == 0 and r.exit_code == 0
    assert snap(root_plain) == before and len(events(root_plain)) == n


# ---- the adapters' fixtures, end to end ---------------------------------------------------------


@pytest.mark.parametrize(
    ("tool", "rel"),
    [
        ("paste", "paste/dated.txt"),
        ("paste", "paste/fenced.md"),
        ("mem0", "mem0/platform_page.json"),
        ("mem0", "mem0/oss_list.json"),
        ("mem0", "mem0/with_history.json"),
        ("supermemory", "supermemory/v5_memories.json"),
        ("supermemory", "supermemory/dump"),
        ("supermemory", "supermemory/graph_page.json"),
    ],
)
def test_the_adapter_fixtures_import_and_undo_cleanly(root_plain, tool, rel):
    before = lines(root_plain)
    r = memwrite.run(Vault(root_plain), tool, FIX / rel, yes=True, settings=privacy.Settings())
    assert r.read and r.landed, rel
    assert not r.failed, r.failed
    memwrite.undo_batch(Vault(root_plain), r.batch)
    assert lines(root_plain) == before


def test_a_supermemory_version_chain_is_one_live_line_and_two_past_lines(root_plain):
    memwrite.run(
        Vault(root_plain),
        "supermemory",
        FIX / "supermemory" / "v5_memories.json",
        yes=True,
        settings=privacy.Settings(),
    )
    got = lines(root_plain)
    assert got["Asha works at Gamma Works"] == "live"
    assert got["Asha works at Acme"] == "past" and got["Asha works at Beta Labs"] == "past"


def test_a_mutated_adapter_name_is_refused(root_plain):
    with pytest.raises(VaultError, match="not a memory tool"):
        memwrite.run(Vault(root_plain), "../evil", yes=True, records=iter(()))


def test_paste_adapter_records_round_trip_into_lines(root_plain):
    recs = list(mem_paste.read(FIX / "paste" / "dated.txt"))
    r = go(root_plain, recs, tool="paste")
    assert r.landed == len(recs) and r.exit_code == 0


# ---- undo: a failed inbox write, and one read of the claim pages ---------------------------------


def test_undo_of_a_held_line_whose_inbox_write_fails_voids_nothing_and_can_be_redone(
    root_plain, monkeypatch
):
    r = go(root_plain, [rec("Asha might like jazz", sid="h", status="held")])
    assert r.held == 1 and "Asha might like jazz" in (root_plain / "inbox.md").read_text("utf-8")
    real, fails = Vault.update_text, [1]

    def flaky(self, path, change, default=""):
        if Path(path).name == "inbox.md" and fails:
            fails.pop()
            raise VaultError("busy", "the vault lock is busy")
        return real(self, path, change, default)

    monkeypatch.setattr(Vault, "update_text", flaky)
    with pytest.raises(VaultError):
        memwrite.undo_batch(Vault(root_plain), r.batch)
    assert "Asha might like jazz" in (root_plain / "inbox.md").read_text("utf-8")
    assert not [e for e in events(root_plain) if e.get("kind") == "void"]
    got = memwrite.undo_batch(Vault(root_plain), r.batch)
    assert got["items"] == 1
    assert "Asha might like jazz" not in (root_plain / "inbox.md").read_text("utf-8")
    assert [e for e in events(root_plain) if e.get("kind") == "void"]


def test_undo_of_a_held_line_still_drops_it_when_an_outside_edit_makes_the_write_rerun(
    root_plain, monkeypatch
):
    r = go(root_plain, [rec("Asha might like jazz", sid="h", status="held")])
    assert r.held == 1
    real, raced = Vault._atomic_write, [1]

    def racing(self, path, text, expect=None):
        if Path(path).name == "inbox.md" and raced:
            raced.pop()
            return False  # an outside edit landed after the read: the vault rereads and reruns
        return real(self, path, text, expect)

    monkeypatch.setattr(Vault, "_atomic_write", racing)
    got = memwrite.undo_batch(Vault(root_plain), r.batch)
    assert not raced and got["items"] == 1
    assert "Asha might like jazz" not in (root_plain / "inbox.md").read_text("utf-8")


def test_undo_finds_a_held_line_whose_text_holds_an_open_proposed_marker(root_plain):
    text = "Asha saw (proposed draft"  # untrusted import text; the real marker is the last one
    r = go(root_plain, [rec(text, sid="h", status="held")])
    assert r.held == 1 and text in (root_plain / "inbox.md").read_text("utf-8")
    memwrite.undo_batch(Vault(root_plain), r.batch)
    assert text not in (root_plain / "inbox.md").read_text("utf-8")


def test_undoing_a_batch_of_300_lines_reads_the_claim_pages_once(root_plain, monkeypatch):
    recs = memrec.from_items(
        (
            n,
            {
                "kind": "claim",
                "text": f"Asha keeps fact number {n}",
                "source_id": f"s{n}",
                "origin": "ai",
            },
        )
        for n in range(300)
    )
    r = memwrite.run(Vault(root_plain), "mem0", yes=True, records=recs, settings=privacy.Settings())
    assert r.landed == 300 and len(lines(root_plain)) >= 300
    real, calls = claims.rows, []
    monkeypatch.setattr(claims, "rows", lambda *a, **k: (calls.append(1), real(*a, **k))[1])
    got = memwrite.undo_batch(Vault(root_plain), r.batch)
    assert got["items"] == 300
    assert len(calls) <= 2, len(calls)
    assert not any(t.startswith("Asha keeps fact number") for t in lines(root_plain))
