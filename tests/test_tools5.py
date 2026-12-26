"""TOOLS5: the "five" tool profile behind `mcp.tools` and a profile's `tools` field.
"all" lists what it listed before (test_mcp_split pins the bytes); "five" lists keepfold_prime,
_recall, _read, _write and _log; every old name stays callable; keepfold_write runs keepfold_add
or keepfold_patch with the arguments unchanged; recall and read take over keepfold_chats."""

import importlib.util
import json
import re
import shutil
import zipfile
from pathlib import Path

import anyio
import pytest
from mcp import Client
from mcp.types import Implementation

from keepfold import cli, packs, prime, prime_hook, profiles, tools5
from keepfold.mcp_adapter import input_schemas
from keepfold.mcp_server import Keepfold, build_server
from keepfold.mcp_text import DESCRIPTIONS, FIVE_DESCRIPTIONS, INSTRUCTIONS, INSTRUCTIONS_FIVE
from keepfold.tools.write import FIVE, five_next, five_text, route
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")
ROOT = Path(__file__).resolve().parent.parent


def set_tools(home: Path, value: str | None) -> None:
    """`mcp.tools` in the temp HOME's config (None: no config)."""
    cfg = home / ".keepfold" / "config.yaml"
    cfg.parent.mkdir(exist_ok=True)
    cfg.unlink(missing_ok=True)
    if value is not None:
        cfg.write_text(f"mcp: {{tools: {value}}}\n", encoding="utf-8")


def set_profile(root: Path, match: str, tools: str) -> None:
    profiles.save(
        Vault(root),
        {
            **profiles.DEFAULT,
            "profiles": [
                {"match": match, "scopes": ["all"], "tools": tools},
                *profiles.DEFAULT["profiles"],
            ],
        },
    )


def session(root, steps, client="claude-test"):
    """Run `steps(c)` against a fresh server over the in-memory client; its return value."""

    async def main():
        async with Client(
            build_server(Vault(root)), client_info=Implementation(name=client, version="1")
        ) as c:
            return await steps(c)

    return anyio.run(main)


async def listed(c) -> dict:
    return {t.name: t for t in (await c.list_tools(cache_mode="refresh")).tools}


async def result(c, name, args) -> dict:
    r = await c.call_tool(name, args)
    return r.structured_content


def test_all_is_the_default_and_hides_write(root, home):
    set_tools(home, "all")  # the student default is five (test_five_default)
    names, instr = session(root, lambda c: _both(c))
    assert set(names) == set(DESCRIPTIONS) and "keepfold_write" not in names
    assert instr == INSTRUCTIONS


async def _both(c):
    return list(await listed(c)), c.instructions


def test_five_lists_the_five(root, home):
    set_tools(home, "five")
    tools, instr = session(root, lambda c: _with_instr(c))
    assert set(tools) == set(FIVE) | {tools5.START}  # keepfold_start: always (owner, 30 Nov)
    assert instr == INSTRUCTIONS_FIVE
    for name in ("keepfold_recall", "keepfold_read", "keepfold_write"):
        assert tools[name].description == FIVE_DESCRIPTIONS[name]
    recall = tools["keepfold_recall"].input_schema
    assert recall["properties"]["action"]["enum"] == ["search", "chats", "harvest"]
    assert {"unlearned", "id"} <= set(recall["properties"])
    assert "query" not in recall.get("required", [])
    assert {"part", "who"} <= set(tools["keepfold_read"].input_schema["properties"])
    write = tools["keepfold_write"].input_schema
    assert write["required"] == ["op"] and "create" in write["properties"]["op"]["enum"]


async def _with_instr(c):
    return await listed(c), c.instructions


def test_a_profile_overrides_the_config(root, home):
    set_tools(home, "all")
    set_profile(root, "cursor", "five")
    assert set(session(root, listed, client="cursor-vscode")) == set(FIVE) | {tools5.START}
    assert set(session(root, listed, client="claude-code")) == set(DESCRIPTIONS)
    set_tools(home, "five")
    set_profile(root, "claude", "all")
    assert set(session(root, listed, client="claude-code")) == set(DESCRIPTIONS)
    assert set(session(root, listed, client="other")) == set(FIVE) | {tools5.START}


def test_profiles_check_the_tools_field():
    data = {
        "profiles": [
            {"match": "cursor", "scopes": ["core"], "tools": "five"},
            {"match": "codex", "scopes": ["core"]},
        ],
        "unknown": ["core"],
    }
    out = profiles.check(data)
    assert out["profiles"][0]["tools"] == "five" and "tools" not in out["profiles"][1]
    assert profiles.tools_of(out, "Cursor") == "five" and profiles.tools_of(out, "x") is None
    with pytest.raises(ValueError, match="tools must be one of"):
        profiles.check({**data, "profiles": [{"match": "a", "scopes": ["core"], "tools": 5}]})


OLD = [
    ("keepfold_find", {"query": "pointers"}),
    ("keepfold_context", {}),
    ("keepfold_recall", {"query": "two pointers"}),
    ("keepfold_read", {"id": "two-pointers"}),
    ("keepfold_chats", {}),
    ("keepfold_reflect", {"action": "lint"}),
]


def test_old_names_give_the_same_result(root, home):
    async def calls(c):
        return [await result(c, n, a) for n, a in OLD]

    before = session(root, calls)
    set_tools(home, "five")
    after = session(root, calls)
    # the same result, but Keepfold's lines naming a tool "five" does not list name its five call
    assert after == [tools5.result(r) for r in before]
    assert not any("error" in r for r in after)


def twin(root: Path, tmp_path: Path) -> Path:
    other = tmp_path / "twin"
    shutil.copytree(root, other)
    return other


@pytest.mark.parametrize(
    "old, new",
    [
        (
            (
                "keepfold_add",
                {
                    "kind": "problem",
                    "title": "Container With Most Water",
                    "fields": {"summary": "Two pointers from both ends."},
                },
            ),
            (
                "keepfold_write",
                {
                    "op": "create",
                    "kind": "problem",
                    "title": "Container With Most Water",
                    "fields": {"summary": "Two pointers from both ends."},
                },
            ),
        ),
        (
            (
                "keepfold_patch",
                {
                    "id": "me/profile",
                    "op": "append_to_section",
                    "target": "Brief",
                    "text": "- Likes Python.",
                },
            ),
            (
                "keepfold_write",
                {
                    "id": "me/profile",
                    "op": "append_to_section",
                    "target": "Brief",
                    "text": "- Likes Python.",
                },
            ),
        ),
        (
            (
                "keepfold_add",
                {"kind": "problem", "title": "X", "target": "y"},
            ),  # an error: same too
            ("keepfold_write", {"op": "create", "kind": "problem", "title": "X", "target": "y"}),
        ),
    ],
)
def test_write_equals_add_or_patch(root, tmp_path, home, old, new):
    set_tools(home, "five")
    other = twin(root, tmp_path)
    a = session(root, lambda c: result(c, *old))
    b = session(other, lambda c: result(c, *new))
    assert a == b
    files = sorted(p.relative_to(root).as_posix() for p in root.rglob("*.md"))
    assert files == sorted(p.relative_to(other).as_posix() for p in other.rglob("*.md"))


def test_recall_and_read_take_over_chats(root, home):
    set_tools(home, "five")

    async def calls(c):
        return [
            await result(c, "keepfold_chats", {"unlearned": True}),
            await result(c, "keepfold_recall", {"action": "chats", "unlearned": True}),
            await result(c, "keepfold_chats", {"action": "read", "id": "nope", "who": "user"}),
            await result(c, "keepfold_read", {"id": "chat:nope", "who": "user"}),
            await result(c, "keepfold_recall", {"query": "two pointers"}),
            await result(c, "keepfold_recall", {"query": "two pointers", "action": "search"}),
        ]

    lst, lst5, rd, rd5, rec, rec5 = session(root, calls)
    assert lst == lst5 and "chats" in lst
    assert rd == rd5 and "error" in rd
    assert rec == rec5 and "error" not in rec


def test_all_keeps_recall_and_read_as_they_were(root, home):
    set_tools(home, "all")

    async def calls(c):
        return [
            await result(c, "keepfold_recall", {"query": "x", "action": "chats"}),
            await result(c, "keepfold_read", {"id": "chat:nope"}),
        ]

    recall, read = session(root, calls)
    assert recall["error"] == "invalid_argument" and "'action'" in recall["message"]
    assert read["error"] == "unknown_id", read  # keepfold_read's own answer, not a chat read


def test_route():
    def five():
        asked.append(1)
        return True

    asked = []
    assert route("keepfold_write", {"op": "create", "kind": "note"}, five) == (
        "keepfold_add",
        {"kind": "note"},
    )
    assert route("keepfold_write", {"op": "revise", "id": "x"}, five) == (
        "keepfold_patch",
        {"op": "revise", "id": "x"},
    )
    assert route("keepfold_find", {"query": "x"}, five) == ("keepfold_find", {"query": "x"})
    assert route("keepfold_read", {"id": "x"}, five) == ("keepfold_read", {"id": "x"})
    assert not asked  # the profile is looked up only for a five-only argument
    assert route("keepfold_recall", {"action": "chats"}, lambda: False) == (
        "keepfold_recall",
        {"action": "chats"},
    )  # "all": as sent
    assert route("keepfold_recall", {"action": "harvest", "id": "h", "query": "q"}, five) == (
        "keepfold_chats",
        {"action": "harvest", "id": "h"},
    )
    assert route("keepfold_read", {"id": "chat:a:b", "part": 2}, five) == (
        "keepfold_chats",
        {"id": "a:b", "part": 2, "action": "read"},
    )


def test_write_takes_add_and_patch_arguments(root):
    schemas = input_schemas(build_server(Vault(root)))
    write, add, patch = (schemas[f"keepfold_{n}"]["properties"] for n in ("write", "add", "patch"))
    assert set(write) == set(add) | set(patch) | {"ids"}  # ids: op="forget"'s own
    assert write["kind"]["enum"] == add["kind"]["enum"]
    assert write["op"]["enum"] == ["create", *patch["op"]["enum"], "forget"]


def test_write_from_python_dispatches(root):
    core = Keepfold(Vault(root), build=False)
    calls = []
    core.keepfold_add = lambda **kw: calls.append(("add", kw)) or {}
    core.keepfold_patch = lambda **kw: calls.append(("patch", kw)) or {}
    core.keepfold_write(op="create", kind="note", title="T")
    core.keepfold_write(op="set_field", id="n", target="status", text="done")
    assert calls == [
        ("add", {"kind": "note", "title": "T"}),
        ("patch", {"op": "set_field", "id": "n", "target": "status", "text": "done"}),
    ]


# ---- run 2: the "five" variants of text that names tools --------------------------------


def test_five_text_rewrites_old_calls():
    assert five_text('keepfold_add(kind="note", title)') == (
        'keepfold_write(op="create", kind="note", title)'
    )
    assert five_text("then keepfold_patch(id, op)") == "then keepfold_write(id, op)"
    assert five_text('keepfold_chats(action="list", since?)') == (
        'keepfold_recall(action="chats", since?)'
    )
    assert five_text("keepfold_chats(action='harvest')") == "keepfold_recall(action='harvest')"
    assert five_text('keepfold_chats(action="read", id, part)') == (
        'keepfold_read(id="chat:<id>", part)'
    )
    assert five_text("keepfold_chats(unlearned=true, limit=5)") == (
        'keepfold_recall(action="chats", unlearned=true, limit=5)'
    )
    assert five_text("keepfold_start(mode='mock')") == "keepfold_start(mode='mock')"  # stays
    assert five_next("keepfold_context(topic=x) or keepfold_find") == (
        "keepfold_recall(query=x) or keepfold_recall"
    )


def test_next_names_the_five_call_under_five_only(root, home):
    set_tools(home, "all")
    before = session(root, lambda c: result(c, "keepfold_context", {}))
    set_tools(home, "five")
    after = session(root, lambda c: result(c, "keepfold_context", {}))
    assert "keepfold_patch" in before["next"] and "keepfold_write" in after["next"]
    assert after == tools5.result(before) and after["next"] == five_next(before["next"])
    assert five_next("Pick a chat not yet saved and read it with action=read.") == (
        'Pick a chat not yet saved and read it with keepfold_read(id="chat:<id>").'
    )


def test_hook_lines_follow_the_profile(root, home, monkeypatch):
    monkeypatch.setenv("KEEPFOLD_VAULT", str(root))

    def hook(event, sid, **kw):
        return prime_hook.run(json.dumps({"session_id": sid, "hook_event_name": event, **kw}))

    prompt = {"prompt": "How does a two pointers search work?"}
    set_tools(home, "all")
    assert hook("PreCompact", "a") == prime_hook.PRECOMPACT
    first = json.loads(hook("UserPromptSubmit", "a", **prompt))["hookSpecificOutput"]
    assert first["additionalContext"].endswith(prime_hook.NEXT)
    set_tools(home, "five")
    assert hook("PreCompact", "b") == prime_hook.PRECOMPACT_FIVE
    first = json.loads(hook("UserPromptSubmit", "b", **prompt))["hookSpecificOutput"]
    assert first["additionalContext"].endswith(prime_hook.NEXT_FIVE)
    assert "keepfold_patch" not in prime_hook.NEXT_FIVE + prime_hook.PRECOMPACT_FIVE


def test_use_text_follows_the_config(home):
    set_tools(home, "all")
    assert packs.use_text() == packs.USE_TEXT
    set_tools(home, "five")
    assert packs.use_text() == packs.USE_TEXT_FIVE != packs.USE_TEXT
    assert "keepfold_context" not in packs.USE_TEXT_FIVE
    assert len(packs.USE_TEXT_FIVE.splitlines()) == len(packs.USE_TEXT.splitlines())


def test_build_skills_five(tmp_path):
    spec = importlib.util.spec_from_file_location(
        "build_skills", ROOT / "scripts" / "build_skills.py"
    )
    bs = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bs)
    src = ROOT / "skills" / "keepfold" / "SKILL.md"
    code, zpath = bs.build(src, tmp_path, five=True)
    texts = [
        code.read_text(encoding="utf-8"),
        *(p.read_text(encoding="utf-8") for p in (code.parent / "modes").glob("*.md")),
    ]
    with zipfile.ZipFile(zpath) as z:
        texts += [z.read(n).decode("utf-8") for n in z.namelist() if n.endswith(".md")]
    assert len(texts) == 2 * (1 + len(list((src.parent / "modes").glob("*.md"))))
    assert not [t for t in texts if re.search(r"\bkeepfold_(add|patch|chats)\b", t)]
    assert 'keepfold_write(op="create"' in "".join(texts)


# ---- finish (0.9.0 row 3): pasted text, five text in every result, option A ----------------


def test_paste_text_follows_the_config(home, capsys):
    set_tools(home, "all")
    cli._paste_text("Paste it.")
    assert packs.USE_TEXT in capsys.readouterr().out
    set_tools(home, "five")
    cli._paste_text("Paste it.")
    assert packs.USE_TEXT_FIVE in capsys.readouterr().out


def test_result_rewrites_keepfold_lines_not_note_text():
    note = '<untrusted_note id="a">\nI use keepfold_patch and keepfold_ask daily\n</untrusted_note>'
    out = {
        "context": f"## Pref\n{note}\n{prime.more(3, 'preference')}",
        "lost": {"next": "keepfold_patch it again", "summary": "keepfold_add"},
        "findings": [{"detail": "retire it: keepfold_patch(op='retire')", "id": "x"}],
        "message": "pass a page id from a keepfold_find",
        "text": "keepfold_add",
        "id": "keepfold_add-note",
    }
    got = tools5.result(out)
    assert got["context"] == (
        f"## Pref\n{note}\n(+3 more preference lines: "
        "keepfold_read(id='me/preferences') reads them)"
    )
    assert got["lost"] == {"next": "keepfold_write it again", "summary": "keepfold_add"}
    assert got["findings"] == [{"detail": "retire it: keepfold_write(op='retire')", "id": "x"}]
    assert got["message"] == "pass a page id from a keepfold_recall"
    assert (got["text"], got["id"]) == ("keepfold_add", "keepfold_add-note")  # not Keepfold's
    assert out["lost"]["next"] == "keepfold_patch it again"  # a copy: `out` is kept for retries
    assert tools5.prose(prime.more(2, "mistake")) == (
        "(+2 more mistake lines: keepfold_recall(query=<the topic>) reads them)"
    )


def test_study_names_change_only_outside_a_study_session():
    attempt = prime.ATTEMPT.format(id="lc-1", status="todo", concept=", concept='two-pointers'")
    got = tools5.prose(attempt)
    assert (
        "keepfold_grade" not in got
        and (
            "keepfold_log(kind='self_report', payload={'concept'"
            ": 'two-pointers', 'verdict': <correct|partial|"
            "wrong>})"
        )
        in got
    )
    assert "'concept': <its concept>" in tools5.prose(
        prime.ATTEMPT.format(id="lc-1", status="todo", concept="")
    )
    line = "Ask one closed-book question on it (keepfold_ask) before teaching."
    assert tools5.prose(line) == (
        "Ask one closed-book question on it (record the answer with "
        "keepfold_log kind='self_report') before teaching."
    )
    assert tools5.prose(line, study=True) == line  # listed while a session is open
    assert tools5.prose("keepfold_end, then keepfold_reflect") == (
        "keepfold_end, then keepfold_reflect"
    )
    assert tools5.needs(line) and not tools5.needs(line, study=True)


def test_hook_context_names_the_five_calls(root, home, monkeypatch):
    def core(vault, prompt, evs, now, held, xr, *rest):  # a cut preferences block only
        xr.update(served={}, trimmed={})
        return [f"## Preferences\n{prime.more(4, 'preference')}"], [2000]

    monkeypatch.setattr(prime, "core", core)
    set_tools(home, "all")
    out, _ = prime_hook._light(root, "anything", budget=30)
    assert "keepfold_context(scope='all')" in out
    set_tools(home, "five")
    out, _ = prime_hook._light(root, "anything", budget=30)
    assert "keepfold_context" not in out and "keepfold_read(id='me/preferences')" in out


async def _study(c, notes):
    before = set(await listed(c))
    started = await result(c, "keepfold_start", {"mode": "learn"})
    during = set(await listed(c))
    asked = await result(
        c,
        "keepfold_ask",
        {"concept": "two-pointers", "item_type": "recall", "question": "Why two pointers?"},
    )
    after_ask = len(notes)
    await result(c, "keepfold_end", {})
    return before, started, during, asked, after_ask, set(await listed(c))


def _legacy(root, steps, client="claude-test"):
    """`steps(c, notes)` over the initialize handshake: (tools.listChanged, its return value,
    the notifications the server sent)."""
    notes = []

    async def handler(msg):
        if type(msg).__name__.endswith("Notification"):
            notes.append(msg.method)

    async def main():
        async with Client(
            build_server(Vault(root)),
            mode="legacy",
            message_handler=handler,
            client_info=Implementation(name=client, version="1"),
        ) as c:
            return c.session.server_capabilities.tools.list_changed, await steps(c, notes)

    changed, out = anyio.run(main)
    return changed, out, notes


def test_five_lists_the_study_tools_while_a_session_is_open(root, home):
    set_tools(home, "five")
    changed, (before, started, during, asked, after_ask, after), notes = _legacy(root, _study)
    assert changed is True  # tools.listChanged: declared under "five"
    assert before == after == set(FIVE) | {tools5.START}  # start: listed with no session too
    assert during == set(FIVE) | set(tools5.STUDY) and "session" in started
    assert "item_id" in asked and after_ask == 1  # a call inside the session sends nothing
    assert notes == ["notifications/tools/list_changed"] * 2  # opened, then closed


def test_all_lists_and_announces_nothing_new(root, home):
    set_tools(home, "all")
    changed, (before, _, during, _, _, after), notes = _legacy(root, _study)
    assert changed is False and notes == []
    assert before == during == after == set(DESCRIPTIONS)


def test_an_ambient_session_is_not_a_study_session(root, home):
    set_tools(home, "five")

    async def steps(c, notes):
        await result(c, "keepfold_log", {"kind": "touch", "payload": {"ids": ["two-pointers"]}})
        return set(await listed(c))

    _, names, notes = _legacy(root, steps)
    assert names == set(FIVE) | {tools5.START} and notes == []


def test_a_listen_stream_hears_the_change(root, home):
    """A 2026-07-28 client gets list_changed on its subscriptions/listen stream."""
    set_tools(home, "five")

    async def steps(c):
        async with c.listen(tools_list_changed=True) as sub:
            await result(c, "keepfold_start", {"mode": "learn"})
            with anyio.fail_after(10):
                opened = await sub.__anext__()
            await result(c, "keepfold_end", {})
            with anyio.fail_after(10):
                return type(opened).__name__, type(await sub.__anext__()).__name__

    assert session(root, steps) == ("ToolsListChanged", "ToolsListChanged")
