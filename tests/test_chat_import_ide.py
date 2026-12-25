"""The automatic chat import (keepfold.chat_import) also reads VS Code's GitHub Copilot Chat
sessions and Cursor's chat databases, from a temp home (the user data folders are never the real
ones: the `home` fixture points APPDATA, XDG_CONFIG_HOME and Path.home at tmp).

Fixtures (tests/fixtures/ide_chats) are written by hand from each app's format, never copied from
a real session:
- vscode_session_v3.json: ISerializableChatData3 of microsoft/vscode (chatModel.ts, version 3,
  VS Code 1.10x), with an old-style string message, a hidden request and unknown entries.
- vscode_session_log.jsonl: the same session kept as objectMutationLog.ts's change log (initial
  snapshot, set, push with an index, delete), the form newer VS Code writes, ending in a torn line.
- cursor_state.json: the rows of a Cursor 2.x globalStorage state.vscdb (cursorDiskKV composerData
  and bubbleId) and of an older workspace one (ItemTable chatdata tabs), as community write-ups of
  the undocumented storage describe them; the test builds the SQLite files from it."""

import json
import os
import sqlite3
import time
from contextlib import closing
from pathlib import Path

import pytest
from conftest import events, git
from test_app import app as app
from test_app import fakes as fakes
from test_app import vault as vault
from test_chat_import import dirs as dirs
from test_chat_import import page, saved
from typer.testing import CliRunner

from keepfold import chat_import, chats, taint
from keepfold.vault import CHAT_ARCHIVE, Vault

pytestmark = pytest.mark.usefixtures("home", "dirs")

FIX = Path(__file__).parent / "fixtures" / "ide_chats"
V3, LOG = "5f1c2a90-0001-4000-8000-000000000001", "5f1c2a90-0002-4000-8000-000000000002"
COMPOSER = "c0000001-0000-4000-8000-000000000001"


def allow(**sources):
    """Turn the two opt-in sources on (or as given: `allow(cursor=False)`) in the config."""
    on = {"vscode": True, "cursor": True, **sources}
    taint.write_config({"app": {"chat_import_sources": on}})


def old(path, age=3600):
    t = time.time() - age
    os.utime(path, (t, t))
    return path


def session(name, text=None, app_name="Code", hash_="hash1"):
    """A chat session file in VS Code's user data folder (a fixture's text unless given)."""
    p = chats.user_data(app_name) / "User" / "workspaceStorage" / hash_ / "chatSessions" / name
    p.parent.mkdir(parents=True, exist_ok=True)
    src = FIX / {".json": "vscode_session_v3.json", ".jsonl": "vscode_session_log.jsonl"}[p.suffix]
    p.write_bytes(src.read_bytes() if text is None else text.encode())
    return old(p)


def vscode_workspace(hash_="hash1"):
    p = chats.user_data("Code") / "User" / "workspaceStorage" / hash_ / "workspace.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes((FIX / "vscode_workspace.json").read_bytes())


def kv_db(path, table, rows, *, blobs):
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as con, con:
        con.execute(f"CREATE TABLE {table} (key TEXT UNIQUE ON CONFLICT REPLACE, value BLOB)")
        for k, v in rows.items():
            blob = json.dumps(v)
            con.execute(f"INSERT INTO {table} VALUES (?, ?)", (k, blob.encode() if blobs else blob))
    return old(path)


def cursor_dbs(extra_junk=True):
    """Cursor's global database, one older workspace database and (junk) a file that is none."""
    rows = json.loads((FIX / "cursor_state.json").read_text(encoding="utf-8"))
    user = chats.user_data("Cursor") / "User"
    kv_db(user / "globalStorage" / "state.vscdb", "cursorDiskKV", rows["global"], blobs=True)
    kv_db(
        user / "workspaceStorage" / "w1" / "state.vscdb",
        "ItemTable",
        rows["workspace"],
        blobs=False,
    )
    if extra_junk:
        junk = user / "workspaceStorage" / "w2" / "state.vscdb"
        junk.parent.mkdir(parents=True)
        junk.write_text("this is not a database", encoding="utf-8")
        old(junk)


def chat_events(root):
    return [e for e in events(root) if (e.get("payload") or {}).get("kind") == "chat_saved"]


def written(root):
    folder = root / CHAT_ARCHIVE
    return sorted(folder.glob("*.md")) if folder.is_dir() else []


# ---- VS Code Copilot Chat --------------------------------------------------------------------


def test_vscode_sessions_in_both_formats_become_chat_pages(root_committed):
    allow()
    session(f"{V3}.json")
    session(f"{LOG}.jsonl")
    vscode_workspace()
    assert chat_import.run(Vault(root_committed)) == {"saved": 2}

    body = page(root_committed, "vscode-copilot", f"chatSessions/{V3}")
    assert "Source: VS Code Copilot · " in body and "Who: me and VS Code Copilot" in body
    assert "**Me:** How does heap sort work?" in body and "**Me:** Why is it not stable?" in body
    assert "### AI answers" in body and "Heap sort builds a max-heap" in body
    for gone in ("SYSTEM-INITIATED", "TOOL-REFERENCE", "TOOL-CALL"):
        assert gone not in body, gone

    # the change log: the truncating push dropped one request, the torn last line is skipped
    log = page(root_committed, "vscode-copilot", f"chatSessions/{LOG}")
    assert (
        "**Me:** Explain binary search trees" in log and "**Me:** What is a balanced tree?" in log
    )
    assert "DROPPED-BY-TRUNCATE" not in log


def test_a_vscode_session_is_read_again_only_when_it_changes(root_committed):
    allow()
    path = session(f"{V3}.json")
    v = Vault(root_committed)
    assert chat_import.run(v) == {"saved": 1}
    before = len(chat_events(root_committed))
    assert chat_import.run(v) == {}  # stats only

    data = json.loads(path.read_text(encoding="utf-8"))
    data["requests"].append(
        {"requestId": "r9", "message": {"text": "And heap insertion?"}, "timestamp": 1789000000000}
    )
    path.write_text(json.dumps(data), encoding="utf-8")
    old(path)
    assert chat_import.run(v) == {"updated": 1}
    body = page(root_committed, "vscode-copilot", f"chatSessions/{V3}")
    assert body.count("**Me:**") == 3 and "And heap insertion?" in body
    assert len(chat_events(root_committed)) == before + 1
    assert chat_import.run(v) == {}


def test_an_unknown_vscode_shape_is_skipped_and_counted(root_committed):
    allow()
    session("junk-1.json", "not json at all")
    session("junk-2.json", json.dumps({"version": 9, "sessions": []}))
    session("junk-3.jsonl", '{"kind": 7}\n{"kind": 1, "k": ["a"], "v": 2}\n')
    session("empty.json", json.dumps({"version": 3, "requests": []}))
    session(f"{V3}.json")
    v = Vault(root_committed)
    assert chat_import.run(v) == {"unrecognised": 3, "empty": 1, "saved": 1}
    assert chat_import.run(v) == {}  # not tried again until a file changes


def test_the_vscode_workspace_folder_is_the_session_folder(root_committed):
    allow()
    from keepfold.chat_import import vscode

    vscode_workspace()
    p = session(f"{V3}.json")
    assert vscode.read(p).cwd.endswith("/Users/student/algo-course")
    other = session(f"{V3}.json", hash_="no-workspace-json")
    assert vscode.folder(other) == ""


def test_a_vscode_chat_in_a_local_only_category_is_written_private(root_committed):
    allow()
    text = json.dumps(
        {
            "requests": [
                {"message": {"text": "what do these symptoms mean"}, "timestamp": 1789000000000}
            ]
        }
    )
    session("health.json", text)
    assert chat_import.run(Vault(root_committed)) == {"saved": 1}
    assert "private: true" in page(root_committed, "vscode-copilot", "chatSessions/health")


# ---- Cursor ----------------------------------------------------------------------------------


def test_cursor_chats_of_every_storage_become_pages_with_the_users_turns_only(root_committed):
    allow()
    cursor_dbs()
    # a row, a tab and a file of a shape nobody knows: skipped and counted, the rest imported
    assert chat_import.run(Vault(root_committed)) == {"saved": 3, "unrecognised": 3}

    body = page(root_committed, "cursor", f"cursor/{COMPOSER}")
    assert "Source: Cursor · " in body and "Who: me and Cursor" in body
    assert body.index("How do I reverse a linked list?") < body.index("And a doubly linked one?")
    assert "private: true" not in body
    assert "What is a hash map?" in page(
        root_committed, "cursor", "cursor/d0000001-0000-4000-8000-000000000001"
    )
    everything = "".join(p.read_text(encoding="utf-8") for p in written(root_committed))
    assert "NEVER-KEPT" not in everything  # no AI text of Cursor is kept


def test_a_cursor_chat_in_a_local_only_category_is_written_private(root_committed):
    allow()
    cursor_dbs()
    chat_import.run(Vault(root_committed))
    body = page(root_committed, "cursor", "cursor/c0000002-0000-4000-8000-000000000002")
    assert "private: true" in body


def test_reimporting_cursor_adds_nothing_and_a_new_turn_updates_the_page(root_committed):
    allow()
    cursor_dbs()
    v = Vault(root_committed)
    chat_import.run(v)
    before = (len(chat_events(root_committed)), sorted(p.name for p in written(root_committed)))
    assert chat_import.run(v) == {}  # no file changed: stats only

    db = chats.user_data("Cursor") / "User" / "globalStorage" / "state.vscdb"
    with closing(sqlite3.connect(db)) as con, con:  # Cursor wrote again: the file changed
        con.execute(
            "INSERT INTO cursorDiskKV VALUES (?, ?)",
            (
                f"bubbleId:{COMPOSER}:b4",
                json.dumps({"type": 1, "text": "What about a ring buffer?"}).encode(),
            ),
        )
        row = con.execute(
            "SELECT value FROM cursorDiskKV WHERE key = ?", (f"composerData:{COMPOSER}",)
        ).fetchone()
        data = json.loads(row[0])
        data["fullConversationHeadersOnly"].append({"bubbleId": "b4", "type": 1})
        con.execute(
            "UPDATE cursorDiskKV SET value = ? WHERE key = ?",
            (json.dumps(data).encode(), f"composerData:{COMPOSER}"),
        )
    old(db)
    got = chat_import.run(v)
    # the file's other chats are as they were; its row of an unknown shape is counted again
    assert got == {"updated": 1, "unchanged": 1, "unrecognised": 1}
    assert "What about a ring buffer?" in page(root_committed, "cursor", f"cursor/{COMPOSER}")
    assert sorted(p.name for p in written(root_committed)) == before[1]  # the same pages
    assert len(chat_events(root_committed)) == before[0] + 1


def test_a_cursor_database_being_written_is_left_until_it_is_quiet(root_committed):
    allow()
    cursor_dbs(extra_junk=False)
    os.utime(chats.user_data("Cursor") / "User" / "globalStorage" / "state.vscdb", None)  # just now
    waiting = chat_import.pending(Vault(root_committed))
    assert [(s, p.parent.name) for s, p, _ in waiting] == [("cursor", "w1")]


def test_a_cursor_database_is_never_changed_by_the_import(root_committed):
    allow()
    cursor_dbs()
    files = list((chats.user_data("Cursor") / "User").rglob("state.vscdb*"))
    before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in files}
    chat_import.run(Vault(root_committed))
    assert {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in files} == before
    assert sorted((chats.user_data("Cursor") / "User").rglob("*-*")) == []  # no journal or wal left


# ---- dry run, the switch and the CLI ---------------------------------------------------------


def test_a_dry_run_reads_everything_and_writes_nothing(root_committed):
    allow()
    session(f"{V3}.json")
    cursor_dbs()
    v = Vault(root_committed)
    assert chat_import.run(v, dry_run=True) == {"saved": 4, "unrecognised": 3}
    assert written(root_committed) == [] and saved(root_committed) == []
    assert git(root_committed, "status", "--porcelain") == ""  # no page, no journal line
    # the real pass finds the same, since nothing was remembered
    assert chat_import.run(v) == {"saved": 4, "unrecognised": 3}


def test_the_cli_dry_run_says_what_would_be_written(root_committed):
    allow()
    from keepfold.cli import app as cli

    session(f"{V3}.json")
    out = CliRunner().invoke(
        cli, ["import-chats", "--auto", "--dry-run", "--vault", str(root_committed)]
    )
    assert out.exit_code == 0, out.output
    assert "1 chat page would be written (dry run: nothing written) (1 saved)." in out.output
    assert written(root_committed) == []
    assert CliRunner().invoke(cli, ["import-chats", "--dry-run"]).exit_code == 1


def test_the_switch_off_imports_neither(app):
    session(f"{V3}.json")
    cursor_dbs()
    taint.write_config({"app": {"chat_import": False}})
    assert app.chat_import_auto() is None and saved(app.root) == []
    taint.write_config(
        {"app": {"chat_import": True, "chat_import_sources": {"vscode": True, "cursor": True}}}
    )
    assert {s for s, _, _ in chat_import.pending(Vault(app.root))} == {"vscode-copilot", "cursor"}


# ---- off until turned on -----------------------------------------------------------------------


def test_neither_app_is_read_until_turned_on(root_committed):
    session(f"{V3}.json")
    cursor_dbs()
    v = Vault(root_committed)
    assert chat_import.opted_in() == set() and chat_import.pending(v) == []  # no config at all
    assert chat_import.run(v) == {} and written(root_committed) == []
    for off in ({}, {"vscode": False, "cursor": "yes"}, {"vscode": 1}):  # only `true` counts
        taint.write_config({"app": {"chat_import_sources": off}})
        assert chat_import.pending(v) == []
    taint.write_config({"app": "not a mapping"})
    assert chat_import.pending(v) == []


def test_each_app_is_turned_on_by_itself_and_off_again(root_committed):
    from keepfold.cli import app as cli

    session(f"{V3}.json")
    cursor_dbs(extra_junk=False)
    v = Vault(root_committed)
    run = CliRunner().invoke
    assert "vscode chats are on" in run(cli, ["import-chats", "--enable-source", "vscode"]).output
    assert chat_import.opted_in() == {"vscode-copilot"}
    assert chat_import.run(v) == {"saved": 1}  # VS Code only: Cursor's databases stay unread
    assert [e["payload"]["source"] for e in chat_events(root_committed)] == ["vscode-copilot"]

    out = run(
        cli, ["import-chats", "--enable-source", "cursor", "--auto", "--vault", str(root_committed)]
    )
    assert (
        out.exit_code == 0
        and "cursor chats are on" in out.output
        and "3 chat pages written" in out.output
    )

    assert "vscode chats are off" in run(cli, ["import-chats", "--disable-source", "vscode"]).output
    assert chat_import.opted_in() == {"cursor"}
    assert {s for s, _, _ in chat_import.pending(v)} <= {"cursor"}
    assert len(written(root_committed)) == 4  # a page already written stays


def test_turning_a_source_on_keeps_the_other_settings_and_refuses_what_it_cannot_do(root_committed):
    from keepfold.cli import app as cli

    taint.write_config({"app": {"chat_import": True}, "exclude": ["D:/secret"]})
    run = CliRunner().invoke
    assert run(cli, ["import-chats", "--enable-source", "cursor"]).exit_code == 0
    cfg = taint.config()
    assert cfg["app"] == {"chat_import": True, "chat_import_sources": {"cursor": True}}
    assert cfg["exclude"] == ["D:/secret"]
    assert run(cli, ["import-chats", "--enable-source", "notes"]).exit_code == 1
    assert (
        run(cli, ["import-chats", "--auto", "--dry-run", "--enable-source", "vscode"]).exit_code
        == 1
    )
    assert taint.config()["app"]["chat_import_sources"] == {"cursor": True}


def test_an_unreadable_config_turns_the_opt_in_sources_off(root_committed):
    session(f"{V3}.json")
    allow()
    taint._config_path().write_text("app: [broken", encoding="utf-8")
    assert chat_import.opted_in() == set()
