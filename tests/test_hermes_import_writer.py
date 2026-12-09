"""`keepfold import hermes` lands through memwrite (R81 T20): a batch id, the ledger, one-batch
undo, and a rerun that says nothing new. The Hermes home is the one tests/test_hermes_import.py
builds in a temp folder; nothing real is read."""

import json
import os
import sqlite3
from contextlib import closing

import pytest
from conftest import events, tiers
from test_hermes_import import T0, _go, _pages, hh  # noqa: F401  (hh is the fixture)
from typer.testing import CliRunner

from keepfold import fact_harvest, hermes_import
from keepfold.cli import app
from keepfold.vault import Vault, VaultError

pytestmark = pytest.mark.usefixtures("home")
runner = CliRunner()
HAND = "Plays chess on weekends"


def _ledger(root):
    p = root / ".keepfold" / "imports" / "hermes.jsonl"
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()]


def _undo(root, batch):
    return runner.invoke(app, ["import", "undo", batch, "--vault", str(root)]).output


def test_a_real_run_has_a_batch_and_a_ledger_row_per_item(root_plain, hh):  # noqa: F811
    r = _go(root_plain, hh)
    rows = [x for x in _ledger(root_plain) if x["status"] == "landed"]
    assert len(r["batch"]) == 26
    assert {x["kind"] for x in rows} == {"claim", "playbook", "chat"} and len(rows) == 6
    assert {x["batch"] for x in rows} == {r["batch"]}
    out = hermes_import.report(r)
    assert out[-1] == f"Batch {r['batch']}: undo it with `keepfold import undo {r['batch']}`."


def test_a_dry_run_has_a_batch_but_no_ledger_and_no_undo_line(root_plain, hh):  # noqa: F811
    r = _go(root_plain, hh, dry=True)
    assert r["batch"] and not (root_plain / ".keepfold" / "imports").exists()
    assert not [x for x in hermes_import.report(r, True) if x.startswith("Batch")]


def test_undo_removes_exactly_what_the_import_added(root_plain, hh):  # noqa: F811
    fact_harvest._save(Vault(root_plain), [("by-hand", "profile", HAND, False)])
    before, n = dict(tiers(root_plain)), len(events(root_plain))
    r = _go(root_plain, hh)
    assert set(tiers(root_plain)) - set(before) == {
        "Likes short answers", "Lives in Pune and studies computer science",
        "The laptop runs Windows 11", "Uses uv for every Python project"}
    assert len(_pages(root_plain, "resource")) == 1 and len(_pages(root_plain, "note")) == 1
    assert f"Undid import batch {r['batch']}: 6 items" in _undo(root_plain, r["batch"])
    assert tiers(root_plain) == before and HAND in tiers(root_plain)
    assert _pages(root_plain, "note") == [] and _pages(root_plain, "resource") == []
    assert len(events(root_plain)) > n  # the undo is itself logged, nothing erased
    assert all(x["status"] == "undone" for x in _ledger(root_plain))


def test_what_you_undid_does_not_come_back_on_the_next_run(root_plain, hh):  # noqa: F811
    _undo(root_plain, _go(root_plain, hh)["batch"])
    again = _go(root_plain, hh)
    assert again["imported"] == 0 and again["updated"] == 0
    assert again["reasons"].get("you undid this import") == 6  # 4 lines, the playbook and the chat
    assert "playbooks" not in again and _pages(root_plain, "note") == []
    assert _pages(root_plain, "resource") == []


def test_a_rerun_says_nothing_new(root_plain, hh):  # noqa: F811
    _go(root_plain, hh)
    ledger = root_plain / ".keepfold" / "imports" / "hermes.jsonl"
    before = ledger.read_bytes()
    r = _go(root_plain, hh)
    assert (r["imported"], r["updated"], r["duplicate"]) == (0, 0, 6)
    assert not [x for x in hermes_import.report(r) if x.startswith("Batch")]
    assert ledger.read_bytes() == before


def test_a_playbook_you_edited_is_kept_by_undo(root_plain, hh):  # noqa: F811
    r = _go(root_plain, hh)
    (note,) = _pages(root_plain, "note")
    p = Vault(root_plain).path_for("note", note)
    st = p.stat()
    p.write_text(p.read_text(encoding="utf-8") + "\nMy own step.\n", encoding="utf-8")
    # an edit in the same second as the import: the file time alone cannot tell (CI flake)
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns))
    _undo(root_plain, r["batch"])
    assert _pages(root_plain, "note") == [note]


def test_the_cli_prints_the_batch_and_undo_works_from_it(root_plain, hh):  # noqa: F811
    out = runner.invoke(app, ["import", "hermes", "--home", str(hh), "--vault",
                              str(root_plain)]).output
    line = next(x for x in out.splitlines() if x.startswith("Batch "))
    batch = line.split()[1].rstrip(":")
    assert f"keepfold import undo {batch}" in line and tiers(root_plain)
    _undo(root_plain, batch)
    assert _pages(root_plain, "note") == [] and _pages(root_plain, "resource") == []


def test_an_unreadable_database_refuses_the_run_before_anything_is_written(
        root_plain, hh):  # noqa: F811
    (hh / "state.db").write_bytes(b"not a database at all, just text" * 10)
    with pytest.raises(VaultError):
        _go(root_plain, hh)
    assert set(tiers(root_plain)) == {"Test learner, synthetic."}
    assert not (root_plain / ".keepfold" / "imports").exists()


def test_a_chat_you_edited_is_left_alone_and_writes_no_row_an_undo_could_hold_out(root_plain,
                                                                                   hh):  # noqa: F811
    _go(root_plain, hh)
    (pid,) = _pages(root_plain, "resource")
    md = Vault(root_plain).path_for("resource", pid)
    md.write_text(md.read_text(encoding="utf-8") + "My own note.\n", encoding="utf-8")
    with closing(sqlite3.connect(hh / "state.db")) as con:
        con.execute("INSERT INTO messages (session_id, role, content, timestamp) VALUES "
                    "('s1', 'user', 'And what about the networks exam', ?)", (T0 + 600,))
        con.commit()
    r = _go(root_plain, hh)
    assert r["imported"] == r["updated"] == 0
    assert "networks exam" not in md.read_text(encoding="utf-8")
    assert not [x for x in _ledger(root_plain) if x.get("batch") == r["batch"]]
