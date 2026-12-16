"""G05 a full disk and G23 size caps: a failed write changes nothing and says disk_full; an
oversized event or page is refused with the limit; importers cut a page instead of failing."""

import errno
import json
import shutil
from datetime import UTC, datetime
from pathlib import Path

import pytest
from conftest import run

from keepfold import events
from keepfold.events import EventLog
from keepfold.tools.hints import ERROR_NEXT
from keepfold.vault import (
    MAX_EVENT_BYTES,
    MAX_PAGE_BYTES,
    Vault,
    VaultError,
)

pytestmark = pytest.mark.usefixtures("home")
FIXTURE = Path(__file__).parent / "fixtures" / "vault_mini"
NOON = datetime(2026, 11, 13, 12, 0, tzinfo=UTC)
FULL = OSError(errno.ENOSPC, "No space left on device")


@pytest.fixture
def ev(tmp_path):
    root = tmp_path / "vault"
    shutil.copytree(FIXTURE, root)
    return EventLog(Vault(root))


def big(n):
    """A payload of about n bytes: values stay under the 2,000-character field limit."""
    return {f"k{i:04d}": "a" * 1900 for i in range(n // 1900)}


def put(ev, payload, key=None):
    return ev.append(
        session="cli", kind="log", source="self", now=NOON, key=key, fields={"payload": payload}
    )


class HalfWriter:
    """A real file whose write puts half the bytes down, then reports a full disk."""

    def __init__(self, f):
        self.f = f

    def write(self, data):
        self.f.write(data[: len(data) // 2])
        raise FULL

    def __getattr__(self, name):
        return getattr(self.f, name)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.f.close()


def test_full_disk_during_event_append_leaves_no_torn_line(ev, monkeypatch):
    first = put(ev, {"n": 1})
    (path,) = list((ev.vault.root / "events").rglob("*.jsonl"))
    before = path.read_bytes()
    real = open
    monkeypatch.setattr(
        events, "open", lambda p, m, **kw: HalfWriter(real(p, m, **kw)), raising=False
    )
    with pytest.raises(VaultError) as e:
        put(ev, {"n": 2})
    assert e.value.code == "disk_full" and "nothing was changed" in str(e.value).lower()
    assert path.read_bytes() == before
    monkeypatch.undo()
    second = put(ev, {"n": 3})
    ids = [x["id"] for x in ev.iter_events()]
    assert ids.count(first["id"]) == 1 and second["id"] in ids and len(ids) == 2


def test_full_disk_on_a_page_write_keeps_the_old_page(tmp_path, monkeypatch):
    root = tmp_path / "vault"
    shutil.copytree(FIXTURE, root)
    v = Vault(root)
    path = next(p for p in v.note_paths("concept"))
    before = path.read_bytes()
    real = events.os.fsync

    def boom(fd):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr("keepfold.atomic.os.fsync", boom)
    with pytest.raises(VaultError) as e:
        v.append_to_section("concept", path.stem, "Notes", "x")
    assert e.value.code == "disk_full"
    assert path.read_bytes() == before and not list(path.parent.glob(".*.tmp"))
    monkeypatch.setattr("keepfold.atomic.os.fsync", real)
    v.append_to_section("concept", path.stem, "Notes", "x")
    assert b"x" in path.read_bytes()


def test_windows_disk_full_codes_count():
    for code in (39, 112):
        e = OSError(0, "disk full")
        e.winerror = code
        assert events.disk_full(e).code == "disk_full"
    assert events.disk_full(OSError(errno.EACCES, "no")) is None


def test_mcp_returns_disk_full_with_next(root, monkeypatch):
    def boom(fd):
        raise OSError(errno.ENOSPC, "No space left on device")

    async def body(call):
        await call("keepfold_start", {"mode": "log"})
        monkeypatch.setattr("keepfold.atomic.os.fsync", boom)
        out = await call(
            "keepfold_add", {"kind": "note", "title": "Graph search", "fields": {"summary": "x"}}
        )
        monkeypatch.undo()
        assert out["error"] == "disk_full" and out["next"] == ERROR_NEXT["disk_full"], out
        assert not list(root.rglob(".*.tmp"))

    run(root, body)


def test_event_over_the_cap_is_refused(ev):
    with pytest.raises(VaultError) as e:
        put(ev, big(MAX_EVENT_BYTES + 5000))
    assert e.value.code == "invalid_argument"
    assert "limit is 256 KB" in str(e.value) and "split it into several log calls" in str(e.value)


def test_event_just_under_the_cap_passes(ev):
    e = put(ev, big(MAX_EVENT_BYTES - 4000))
    line = (json.dumps(e, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
    assert MAX_EVENT_BYTES - 6000 < len(line) <= MAX_EVENT_BYTES


def test_page_cap(tmp_path):
    root = tmp_path / "vault"
    shutil.copytree(FIXTURE, root)
    v = Vault(root)
    fields = {"title": "Big", "kind": "note"}
    v.create_note("note", "tiny", fields, "\n")
    head = v.path_for("note", "tiny").stat().st_size - 1  # "big" is one byte shorter
    v.create_note("note", "big", fields, "a" * (MAX_PAGE_BYTES - head) + "\n")
    assert v.path_for("note", "big").stat().st_size == MAX_PAGE_BYTES
    with pytest.raises(VaultError) as e:
        v.create_note("note", "bigger", fields, "a" * MAX_PAGE_BYTES)
    assert e.value.code == "invalid_argument" and "limit is 1024 KB" in str(e.value)
    assert "split it into several pages" in str(e.value)
    with pytest.raises(VaultError):  # growing a full page is refused
        v.update_text(v.path_for("note", "big"), lambda t: t + "more\n")
    v.update_text(v.path_for("note", "big"), lambda t: t[:-10] + "\n")  # shrinking passes


def test_imports_are_stored_whole_and_tools_are_capped(tmp_path):
    root = tmp_path / "vault"
    shutil.copytree(FIXTURE, root)
    v = Vault(root)
    body = "é" * MAX_PAGE_BYTES  # 2 MB of UTF-8
    v.create_note(
        "resource", "huge", {"title": "Huge", "kind": "resource"}, "## Log\n" + body, cap=False
    )
    path = v.path_for("resource", "huge")
    assert path.stat().st_size > MAX_PAGE_BYTES
    # a month page over 1 MB still appends for an importer, and an agent's append is refused
    v.append_to_section("resource", "huge", "Log", "- more", cap=False)
    assert path.read_text(encoding="utf-8").rstrip().endswith("- more")
    with pytest.raises(VaultError) as e:
        v.append_to_section("resource", "huge", "Log", "- again")
    assert e.value.code == "invalid_argument" and "split it into several pages" in str(e.value)
    v.update_text(path, lambda t: t + "tail\n", cap=False)
    assert path.read_text(encoding="utf-8").endswith("tail\n")


def test_chat_import_and_sources_pass_cap_false(monkeypatch):
    import inspect

    from keepfold import chat_import, memwrite, sources

    for mod in (chat_import.landing, sources, memwrite):  # landing writes the chat pages
        text = inspect.getsource(mod)
        assert "cap=False" in text and "cut=True" not in text
    for part in Path(chat_import.__file__).parent.glob("*.py"):
        assert "cut=True" not in part.read_text(encoding="utf-8")


def test_keepfold_add_over_the_cap_is_invalid_argument(root):
    async def body(call):
        out = await call(
            "keepfold_add",
            {"kind": "resource", "title": "Huge", "raw_text": "a" * (MAX_PAGE_BYTES + 10)},
        )
        assert out["error"] == "invalid_argument"
        assert "split it into several pages" in out["message"]

    run(root, body)


def test_keepfold_patch_growing_a_page_past_the_cap_is_refused(root):
    Vault(root).create_note(
        "note",
        "bigpage",
        {"title": "Big page", "kind": "note"},
        "## Notes\n" + "b" * MAX_PAGE_BYTES,
        cap=False,
    )

    async def body(call):
        out = await call(
            "keepfold_patch",
            {"id": "bigpage", "op": "append_to_section", "target": "Notes", "text": "- one more"},
        )
        assert out["error"] == "invalid_argument"
        assert "split it into several pages" in out["message"]

    run(root, body)
