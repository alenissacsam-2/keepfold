"""TOOLS5 (D-10): the "five" tool profile behind `mcp.tools` and a profile's `tools` field.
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

from keepfold import packs, prime_hook, profiles
from keepfold.mcp_adapter import input_schemas
from keepfold.mcp_server import (
    DESCRIPTIONS,
    FIVE_DESCRIPTIONS,
    INSTRUCTIONS,
    INSTRUCTIONS_FIVE,
    Keepfold,
    build_server,
)
from keepfold.mcp_tools.write import FIVE, five_next, five_text, route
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
    profiles.save(Vault(root), {**profiles.DEFAULT, "profiles": [
        {"match": match, "scopes": ["all"], "tools": tools}, *profiles.DEFAULT["profiles"]]})


def session(root, steps, client="claude-test"):
    """Run `steps(c)` against a fresh server over the in-memory client; its return value."""
    async def main():
        async with Client(build_server(Vault(root)),
                          client_info=Implementation(name=client, version="1")) as c:
            return await steps(c)

    return anyio.run(main)


async def listed(c) -> dict:
    return {t.name: t for t in (await c.list_tools(cache_mode="refresh")).tools}


async def result(c, name, args) -> dict:
    r = await c.call_tool(name, args)
    return r.structured_content


def test_all_is_the_default_and_hides_write(root):
    names, instr = session(root, lambda c: _both(c))
    assert set(names) == set(DESCRIPTIONS) and "keepfold_write" not in names
    assert instr == INSTRUCTIONS


async def _both(c):
    return list(await listed(c)), c.instructions


def test_five_lists_the_five(root, home):
    set_tools(home, "five")
    tools, instr = session(root, lambda c: _with_instr(c))
    assert list(tools) == [n for n in tools if n in FIVE] and set(tools) == set(FIVE)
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
    set_profile(root, "cursor", "five")
    assert set(session(root, listed, client="cursor-vscode")) == set(FIVE)
    assert set(session(root, listed, client="claude-code")) == set(DESCRIPTIONS)
    set_tools(home, "five")
    set_profile(root, "claude", "all")
    assert set(session(root, listed, client="claude-code")) == set(DESCRIPTIONS)
    assert set(session(root, listed, client="other")) == set(FIVE)


def test_profiles_check_the_tools_field():
    data = {"profiles": [{"match": "cursor", "scopes": ["core"], "tools": "five"},
                         {"match": "codex", "scopes": ["core"]}], "unknown": ["core"]}
    out = profiles.check(data)
    assert out["profiles"][0]["tools"] == "five" and "tools" not in out["profiles"][1]
    assert profiles.tools_of(out, "Cursor") == "five" and profiles.tools_of(out, "x") is None
    with pytest.raises(ValueError, match="tools must be one of"):
        profiles.check({**data, "profiles": [{"match": "a", "scopes": ["core"], "tools": 5}]})


OLD = [("keepfold_find", {"query": "pointers"}), ("keepfold_context", {}),
       ("keepfold_recall", {"query": "two pointers"}), ("keepfold_read", {"id": "two-pointers"}),
       ("keepfold_chats", {}), ("keepfold_reflect", {"action": "lint"})]


def test_old_names_give_the_same_result(root, home):
    async def calls(c):
        return [await result(c, n, a) for n, a in OLD]

    before = session(root, calls)
    set_tools(home, "five")
    after = session(root, calls)
    # the same result, but a `next` naming a tool "five" does not list names its five call
    assert after == [{**r, "next": five_next(r["next"])} for r in before]
    assert not any("error" in r for r in after)


def twin(root: Path, tmp_path: Path) -> Path:
    other = tmp_path / "twin"
    shutil.copytree(root, other)
    return other


@pytest.mark.parametrize("old, new", [
    (("keepfold_add", {"kind": "problem", "title": "Container With Most Water",
                       "fields": {"summary": "Two pointers from both ends."}}),
     ("keepfold_write", {"op": "create", "kind": "problem",
                         "title": "Container With Most Water",
                         "fields": {"summary": "Two pointers from both ends."}})),
    (("keepfold_patch", {"id": "me/profile", "op": "append_to_section", "target": "Brief",
                         "text": "- Likes Python."}),
     ("keepfold_write", {"id": "me/profile", "op": "append_to_section", "target": "Brief",
                         "text": "- Likes Python."})),
    (("keepfold_add", {"kind": "problem", "title": "X", "target": "y"}),  # an error: same too
     ("keepfold_write", {"op": "create", "kind": "problem", "title": "X", "target": "y"})),
])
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
        return [await result(c, "keepfold_chats", {"unlearned": True}),
                await result(c, "keepfold_recall", {"action": "chats", "unlearned": True}),
                await result(c, "keepfold_chats", {"action": "read", "id": "nope", "who": "user"}),
                await result(c, "keepfold_read", {"id": "chat:nope", "who": "user"}),
                await result(c, "keepfold_recall", {"query": "two pointers"}),
                await result(c, "keepfold_recall", {"query": "two pointers", "action": "search"})]

    lst, lst5, rd, rd5, rec, rec5 = session(root, calls)
    assert lst == lst5 and "chats" in lst
    assert rd == rd5 and "error" in rd
    assert rec == rec5 and "error" not in rec


def test_all_keeps_recall_and_read_as_they_were(root):
    async def calls(c):
        return [await result(c, "keepfold_recall", {"query": "x", "action": "chats"}),
                await result(c, "keepfold_read", {"id": "chat:nope"})]

    recall, read = session(root, calls)
    assert recall["error"] == "invalid_argument" and "'action'" in recall["message"]
    assert read["error"] == "unknown_id", read  # keepfold_read's own answer, not a chat read


def test_route():
    def five():
        asked.append(1)
        return True

    asked = []
    assert route("keepfold_write", {"op": "create", "kind": "note"}, five) == (
        "keepfold_add", {"kind": "note"})
    assert route("keepfold_write", {"op": "revise", "id": "x"}, five) == (
        "keepfold_patch", {"op": "revise", "id": "x"})
    assert route("keepfold_find", {"query": "x"}, five) == ("keepfold_find", {"query": "x"})
    assert route("keepfold_read", {"id": "x"}, five) == ("keepfold_read", {"id": "x"})
    assert not asked  # the profile is looked up only for a five-only argument
    assert route("keepfold_recall", {"action": "chats"}, lambda: False) == (
        "keepfold_recall", {"action": "chats"})  # "all": as sent
    assert route("keepfold_recall", {"action": "harvest", "id": "h", "query": "q"}, five) == (
        "keepfold_chats", {"action": "harvest", "id": "h"})
    assert route("keepfold_read", {"id": "chat:a:b", "part": 2}, five) == (
        "keepfold_chats", {"id": "a:b", "part": 2, "action": "read"})


def test_write_takes_add_and_patch_arguments(root):
    schemas = input_schemas(build_server(Vault(root)))
    write, add, patch = (schemas[f"keepfold_{n}"]["properties"] for n in ("write", "add", "patch"))
    assert set(write) == set(add) | set(patch)
    assert write["kind"]["enum"] == add["kind"]["enum"]
    assert write["op"]["enum"] == ["create", *patch["op"]["enum"]]


def test_write_from_python_dispatches(root):
    core = Keepfold(Vault(root), build=False)
    calls = []
    core.keepfold_add = lambda **kw: calls.append(("add", kw)) or {}
    core.keepfold_patch = lambda **kw: calls.append(("patch", kw)) or {}
    core.keepfold_write(op="create", kind="note", title="T")
    core.keepfold_write(op="set_field", id="n", target="status", text="done")
    assert calls == [("add", {"kind": "note", "title": "T"}),
                     ("patch", {"op": "set_field", "id": "n", "target": "status",
                                "text": "done"})]


# ---- run 2: the "five" variants of text that names tools --------------------------------


def test_five_text_rewrites_old_calls():
    assert five_text('keepfold_add(kind="note", title)') == (
        'keepfold_write(op="create", kind="note", title)')
    assert five_text("then keepfold_patch(id, op)") == "then keepfold_write(id, op)"
    assert five_text('keepfold_chats(action="list", since?)') == (
        'keepfold_recall(action="chats", since?)')
    assert five_text("keepfold_chats(action='harvest')") == "keepfold_recall(action='harvest')"
    assert five_text('keepfold_chats(action="read", id, part)') == (
        'keepfold_read(id="chat:<id>", part)')
    assert five_text("keepfold_chats(unlearned=true, limit=5)") == (
        'keepfold_recall(action="chats", unlearned=true, limit=5)')
    assert five_text("keepfold_start(mode='mock')") == "keepfold_start(mode='mock')"  # stays
    assert five_next("keepfold_context(topic=x) or keepfold_find") == (
        "keepfold_recall(query=x) or keepfold_recall")


def test_next_names_the_five_call_under_five_only(root, home):
    before = session(root, lambda c: result(c, "keepfold_context", {}))
    set_tools(home, "five")
    after = session(root, lambda c: result(c, "keepfold_context", {}))
    assert "keepfold_patch" in before["next"] and "keepfold_write" in after["next"]
    assert after == {**before, "next": five_next(before["next"])}
    assert five_next("Pick a chat not yet saved and read it with action=read.") == (
        'Pick a chat not yet saved and read it with keepfold_read(id="chat:<id>").')


def test_hook_lines_follow_the_profile(root, home, monkeypatch):
    monkeypatch.setenv("KEEPFOLD_VAULT", str(root))

    def hook(event, sid, **kw):
        return prime_hook.run(json.dumps({"session_id": sid, "hook_event_name": event, **kw}))

    prompt = {"prompt": "How does a two pointers search work?"}
    assert hook("PreCompact", "a") == prime_hook.PRECOMPACT
    first = json.loads(hook("UserPromptSubmit", "a", **prompt))["hookSpecificOutput"]
    assert first["additionalContext"].endswith(prime_hook.NEXT)
    set_tools(home, "five")
    assert hook("PreCompact", "b") == prime_hook.PRECOMPACT_FIVE
    first = json.loads(hook("UserPromptSubmit", "b", **prompt))["hookSpecificOutput"]
    assert first["additionalContext"].endswith(prime_hook.NEXT_FIVE)
    assert "keepfold_patch" not in prime_hook.NEXT_FIVE + prime_hook.PRECOMPACT_FIVE


def test_use_text_follows_the_config(home):
    assert packs.use_text() == packs.USE_TEXT
    set_tools(home, "five")
    assert packs.use_text() == packs.USE_TEXT_FIVE != packs.USE_TEXT
    assert "keepfold_context" not in packs.USE_TEXT_FIVE
    assert len(packs.USE_TEXT_FIVE.splitlines()) == len(packs.USE_TEXT.splitlines())


def test_build_skills_five(tmp_path):
    spec = importlib.util.spec_from_file_location("build_skills",
                                                  ROOT / "scripts" / "build_skills.py")
    bs = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bs)
    src = ROOT / "skills" / "keepfold" / "SKILL.md"
    code, zpath = bs.build(src, tmp_path, five=True)
    texts = [code.read_text(encoding="utf-8"),
             *(p.read_text(encoding="utf-8") for p in (code.parent / "modes").glob("*.md"))]
    with zipfile.ZipFile(zpath) as z:
        texts += [z.read(n).decode("utf-8") for n in z.namelist() if n.endswith(".md")]
    assert len(texts) == 2 * (1 + len(list((src.parent / "modes").glob("*.md"))))
    assert not [t for t in texts if re.search(r"\bkeepfold_(add|patch|chats)\b", t)]
    assert 'keepfold_write(op="create"' in "".join(texts)
