"""The night's index pass: index.md is rewritten only after a page changed, never on a read-only
vault."""

import os
import time
from types import SimpleNamespace

import pytest
from conftest import note

from keepfold.dashboard import files
from keepfold.night import passes

pytestmark = pytest.mark.usefixtures("home")


def _app(root, reason=""):
    return SimpleNamespace(root=root, read_only=lambda: reason)


@pytest.fixture
def writes(monkeypatch):
    """Counts the index writes the pass makes (the real write_index still runs)."""
    seen = []
    real = files.write_index

    def counting(vault, *, now):
        seen.append(now)
        return real(vault, now=now)

    monkeypatch.setattr(files, "write_index", counting)
    return seen


def test_the_pass_writes_index_md_and_a_second_run_with_no_change_does_not(root_plain, writes):
    r = root_plain
    note(r, "notes/new-idea.md", 'id: "new-idea"\n', "x")
    past = time.time() - 3600  # pages older than the first index write, as a real vault has
    os.utime(r / "notes" / "new-idea.md", (past, past))

    assert passes._index(_app(r), time.monotonic() + 30) == {"index": 1}
    assert (r / "index.md").is_file() and len(writes) == 1
    assert "new-idea" in (r / "index.md").read_text(encoding="utf-8")

    assert passes._index(_app(r), time.monotonic() + 30) == {}
    assert len(writes) == 1  # nothing changed: no rewrite


def test_a_page_changed_after_the_index_write_triggers_a_rewrite(root_plain, writes):
    r = root_plain
    passes._index(_app(r), time.monotonic() + 30)
    later = time.time() + 60  # a page written after index.md
    page = note(r, "notes/later.md", 'id: "later"\n', "x")
    os.utime(page, (later, later))

    passes._index(_app(r), time.monotonic() + 30)
    assert len(writes) == 2


def test_a_read_only_vault_is_skipped(root_plain, writes):
    r = root_plain
    assert passes._index(_app(r, "read-only: too new"), time.monotonic() + 30) == {}
    assert writes == [] and not (r / "index.md").exists()


def test_the_index_pass_is_registered(root_plain):
    assert "index" in passes._passes
    from keepfold.night import health

    assert health.PASSES["index"] == "Index map"


def test_a_deleted_page_triggers_a_rewrite(root_plain, writes):
    r = root_plain
    gone = note(r, "notes/gone.md", 'id: "gone"\n', "x")
    passes._index(_app(r), time.monotonic() + 30)
    assert "gone" in (r / "index.md").read_text(encoding="utf-8")
    past = time.time() - 3600  # the deletion below must not be hidden by a newer mtime
    os.utime(r / "index.md", (past + 1800, past + 1800))
    gone.unlink()

    assert passes._index(_app(r), time.monotonic() + 30) == {"index": 1}
    assert len(writes) == 2 and "gone" not in (r / "index.md").read_text(encoding="utf-8")


def test_an_appended_event_triggers_a_rewrite(root_plain, writes):
    r = root_plain
    passes._index(_app(r), time.monotonic() + 30)
    (r / "events").mkdir(exist_ok=True)
    ev = r / "events" / "2026-12-24.jsonl"
    ev.write_text('{"kind": "log"}\n', encoding="utf-8")
    later = time.time() + 60  # the event lands after index.md
    os.utime(ev, (later, later))

    assert passes._index(_app(r), time.monotonic() + 30) == {"index": 1}
    assert len(writes) == 2


def test_a_past_deadline_skips_the_write(root_plain, writes):
    r = root_plain
    assert passes._index(_app(r), time.monotonic() - 1) == {}
    assert writes == [] and not (r / "index.md").exists()
