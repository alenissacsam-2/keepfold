"""O8: the OpenClaw and OpenCode connect targets. Connect, check and undo on a temp home (the
`home` fixture patches Path.home; nothing reads a real config or runs a command), the nested
`mcp.servers` key, OpenCode's one-list command, a config with comments left alone, and the
OpenClaw profile match."""

from __future__ import annotations

import json

import pytest

from keepfold import ai_apps, doctor, profiles

ENTRY = {"command": "C:\\tools\\keepfold.exe", "args": ["mcp", "--vault", "C:\\vault"]}
CASES = {
    "openclaw": (".openclaw/openclaw.json", {"command": ENTRY["command"], "args": ENTRY["args"]}),
    "opencode": (
        ".config/opencode/opencode.json",
        {"type": "local", "command": [ENTRY["command"], *ENTRY["args"]]},
    ),
}


@pytest.fixture(autouse=True)
def _no_commands(home, monkeypatch):
    monkeypatch.setattr(ai_apps, "_which", lambda c: None)
    monkeypatch.setattr(ai_apps, "_run", lambda *a, **k: pytest.fail("ran a command"))
    return home


def _servers(path):
    return json.loads(path.read_text("utf-8"))["mcp"]["servers"]


@pytest.mark.parametrize("tid", CASES)
def test_listed_and_not_detected_without_the_app(home, tid):
    assert tid in ai_apps.by_id()
    assert not ai_apps.by_id()[tid].detect()
    assert ai_apps.plan_all({tid: True}, ENTRY) == []  # an app that is not there is skipped


@pytest.mark.parametrize("tid", CASES)
def test_connect_check_undo_round_trip(home, tid):
    rel, want = CASES[tid]
    cfg = home / rel
    mine = (
        '{\n  "theme": "dark",\n  "mcp": {\n    "servers": {"other": {"type": "local"}}\n  }\n}\n'
    )
    cfg.parent.mkdir(parents=True)
    cfg.write_text(mine, encoding="utf-8")
    t = ai_apps.by_id()[tid]
    assert t.detect() and not t.connected()
    rows = ai_apps.plan_all({tid: True}, ENTRY)
    assert [(r["file"], r["change"]) for r in rows] == [(str(cfg), "add")]
    assert cfg.read_text("utf-8") == mine  # a plan writes nothing
    done = ai_apps.apply_all({tid: True}, ENTRY)
    assert [r["change"] for r in done] == ["add"]
    assert t.connected()
    assert _servers(cfg) == {"other": {"type": "local"}, "keepfold": want}
    assert json.loads(cfg.read_text("utf-8"))["theme"] == "dark"  # the rest is kept
    row = {r["id"]: r for r in ai_apps.describe(ENTRY)}[tid]
    assert row["connected"] and not row["stale"] and row["undo"]
    assert '"mcp"' in row["snippet"] and '"servers"' in row["snippet"]
    assert ai_apps.plan_all({tid: True}, ENTRY) == []  # the same entry again: nothing to do
    assert (
        ai_apps.plan_all({tid: True}, {**ENTRY, "args": ["mcp", "--vault", "D:\\v2"]})[0]["change"]
        == "update"
    )
    assert {r["id"]: r for r in ai_apps.describe({**ENTRY, "args": ["mcp"]})}[tid]["stale"]
    assert ai_apps.undo_last(tid)[0]["change"] == "restored"
    assert cfg.read_text("utf-8") == mine and not t.connected()


@pytest.mark.parametrize("tid", CASES)
def test_untick_removes_only_keepfold_and_touches_nothing_else(home, tid):
    rel, _ = CASES[tid]
    cfg = home / rel
    cfg.parent.mkdir(parents=True)
    cfg.write_text('{"mcp": {"servers": {"other": {"x": 1}}}}\n', encoding="utf-8")
    before = {p for p in home.rglob("*") if p.is_file()}
    ai_apps.apply_all({tid: True}, ENTRY)
    ai_apps.apply_all({tid: False}, None)
    assert _servers(cfg) == {"other": {"x": 1}}
    # only the config, its backups and the undo markers beside it: no other file in the home
    new = {p for p in home.rglob("*") if p.is_file()} - before
    assert all(p.parent == cfg.parent and p.name.startswith(cfg.name) for p in new)


@pytest.mark.parametrize("tid", CASES)
def test_a_new_config_file_is_created_and_undo_deletes_it(home, tid):
    rel, want = CASES[tid]
    cfg = home / rel
    cfg.parent.mkdir(parents=True)  # the app's folder exists (detected), the file does not
    ai_apps.apply_all({tid: True}, ENTRY)
    assert _servers(cfg) == {"keepfold": want}
    ai_apps.undo_last(tid)
    assert not cfg.exists()


@pytest.mark.parametrize("tid", CASES)
def test_a_config_with_comments_is_left_alone_with_a_snippet_note(home, tid):
    rel, _ = CASES[tid]
    cfg = home / rel
    cfg.parent.mkdir(parents=True)
    text = '{\n  // my settings\n  "mcp": {"servers": {},},\n}\n'
    cfg.write_text(text, encoding="utf-8")
    (row,) = ai_apps.plan_all({tid: True}, ENTRY)
    assert row["change"] == "error" and "comments" in row["detail"]
    assert ai_apps.apply_all({tid: True}, ENTRY) == []  # an error row is never applied
    with pytest.raises(ValueError, match="comments"):
        ai_apps.by_id()[tid].apply(ENTRY)
    assert cfg.read_text("utf-8") == text  # fail-open: never rewritten, never lost
    d = {r["id"]: r for r in ai_apps.describe(ENTRY)}[tid]
    assert d["snippet"] and not d["connected"]


def test_a_servers_value_that_is_not_an_object_is_refused(home):
    cfg = home / ".openclaw" / "openclaw.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_text('{"mcp": []}\n', encoding="utf-8")
    (row,) = ai_apps.plan_all({"openclaw": True}, ENTRY)
    assert row["change"] == "error" and "not an object" in row["detail"]
    assert cfg.read_text("utf-8") == '{"mcp": []}\n'


def test_opencode_uses_the_jsonc_file_only_when_it_is_the_only_one(home):
    folder = home / ".config" / "opencode"
    folder.mkdir(parents=True)
    t = ai_apps.by_id()["opencode"]
    assert t.paths() == [folder / "opencode.json"]
    (folder / "opencode.jsonc").write_text("{}\n", encoding="utf-8")
    assert t.paths() == [folder / "opencode.jsonc"]
    (folder / "opencode.json").write_text("{}\n", encoding="utf-8")
    assert t.paths() == [folder / "opencode.json"]


def test_doctor_lists_both_when_connected(home):
    for rel, _ in CASES.values():
        (home / rel).parent.mkdir(parents=True)
    ai_apps.apply_all({"openclaw": True, "opencode": True}, ENTRY)
    status, _, detail, _ = doctor.check_ai_apps()
    assert status == "PASS" and "OpenClaw" in detail and "OpenCode" in detail


def test_the_connect_page_rows_exist_for_both(home):
    rows = {r["id"]: r for r in ai_apps.describe(ENTRY)}
    assert {"openclaw", "opencode"} <= rows.keys()
    assert all(not rows[i]["detected"] and not rows[i]["connected"] for i in CASES)


def test_openclaw_client_name_gets_the_coding_profile():
    # its MCP client says openclaw-bundle-mcp (openclaw/openclaw agent-bundle-mcp-runtime.ts)
    p = {x["match"]: x for x in profiles.DEFAULT["profiles"]}
    assert p["openclaw"]["scopes"] == profiles.CODING
    assert profiles.norm("openclaw-bundle-mcp").find(profiles.norm("openclaw")) >= 0
