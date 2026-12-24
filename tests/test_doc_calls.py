"""P1 call lint: every `keepfold_<tool>(...)` snippet the model reads (the skill and its modes,
INSTRUCTIONS, tool descriptions, string literals in the server modules and tools/) must match the
real input schemas. The MCP SDK silently drops an unknown argument, so a wrong name in a doc
never errors.

Rules: the tool exists; every `name=` is a real parameter; a quoted (or bare word) value of an
enum parameter is in the enum. A positional argument is either a bare parameter name, the
shorthand for "pass it" (`keepfold_chats(action="read", id, part)`, `id?` when optional), or a
value in first place, standing for the tool's first parameter (`keepfold_read("x")`). Snippets
with no parens or only a `...` placeholder are prose and skipped."""

import ast
import re
from pathlib import Path

import anyio
import pytest
from mcp import Client

from keepfold import mcp_text, packs, prime_hook, tools5
from keepfold.mcp_server import build_server
from keepfold.tools.write import FIVE
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / "skills" / "keepfold"
CALL = re.compile(r"\bkeepfold_([a-z_]+)\(")
WORD = re.compile(r"[a-z_]+")
SERVER_FILES = ("mcp_server.py", "mcp_text.py", "mcp_resources.py", "mcp_web_tools.py")
PAIRS = {"(": ")", "[": "]", "{": "}", "<": ">"}  # <placeholder, with commas>
ALLOW: set[tuple[str, str]] = set()  # (source, snippet): keep tiny, one-line reason each


def _strings(path: Path) -> list[str]:
    """String literals in a module, docstrings excluded (they are not model-facing)."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    docs = {
        id(n.body[0].value)
        for n in ast.walk(tree)
        if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
        and n.body
        and isinstance(n.body[0], ast.Expr)
    }
    out = []
    for n in ast.walk(tree):
        if isinstance(n, ast.JoinedStr):  # an f-string: its literal parts, `…` per field
            out.append("".join(v.value if isinstance(v, ast.Constant) else "…" for v in n.values))
        elif isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs:
            out.append(n.value)
    return out


def sources() -> list[tuple[str, str]]:
    files = [SKILL / "SKILL.md", *sorted((SKILL / "modes").glob("*.md"))]
    return (
        [(str(p.relative_to(ROOT)), p.read_text(encoding="utf-8")) for p in files]
        + [("INSTRUCTIONS", mcp_text.INSTRUCTIONS)]
        + [(f"DESCRIPTIONS[{k}]", v) for k, v in mcp_text.DESCRIPTIONS.items()]
        + [(name, s) for name in SERVER_FILES for s in _strings(ROOT / "src" / "keepfold" / name)]
        + [
            (f"tools/{p.name}", s)
            for p in sorted((ROOT / "src" / "keepfold" / "tools").glob("*.py"))
            for s in _strings(p)
        ]
    )


def _split(text: str) -> list[str] | None:
    """Top-level arguments of the call whose `(` ended just before `text`; None if unclosed."""
    args, depth, quote, cur = [], 0, None, ""
    for ch in text[:600]:
        if quote:
            quote = None if ch == quote else quote
        elif ch in "\"'`" and not (ch == "'" and cur[-1:].isalnum()):  # prime's ids: no quote
            quote = ch
        elif ch in PAIRS:
            depth += 1
        elif ch in PAIRS.values():
            if depth == 0:
                return [*args, cur.strip()] if cur.strip() or args else []
            depth -= 1
        elif ch == "," and depth == 0:
            args.append(cur.strip())
            cur = ""
            continue
        cur += ch
    return None


def calls(srcs):
    for src, text in srcs:
        for m in CALL.finditer(text):
            args = _split(text[m.end() :])
            if args is None or args in (["..."], ["…"]):
                continue
            yield src, f"keepfold_{m.group(1)}({', '.join(args)})", m.group(1), args


def _enum(prop: dict) -> list | None:
    for p in (prop, *prop.get("anyOf", ())):
        if "enum" in p:
            return p["enum"]
    return None


def lint(tools: dict, srcs) -> tuple[list[str], int]:
    """(findings, snippets seen) for `srcs` [(source, text)] against `tools` {name: properties}."""
    bad, seen = [], 0
    for src, snippet, tool, args in calls(srcs):
        seen += 1
        if (src, snippet) in ALLOW:
            continue
        props = tools.get(f"keepfold_{tool}")
        if props is None:
            bad.append(f"{src}: {snippet}: no tool keepfold_{tool}")
            continue
        for i, arg in enumerate(args):
            name, eq, value = arg.partition("=")
            if arg in ("...", "…"):
                continue
            if not eq or not re.fullmatch(r"\s*\w+\s*", name):  # positional
                if not (arg.rstrip("?") in props or i == 0 and props):
                    bad.append(f"{src}: {snippet}: positional argument {arg!r} (name it)")
                continue
            name, value = name.strip(), value.strip()
            if name not in props:
                bad.append(f"{src}: {snippet}: no parameter {name!r}")
                continue
            enum = _enum(props[name])
            lit = value[1:-1] if value[:1] in "\"'" and value[-1:] == value[:1] else value
            if enum and WORD.fullmatch(lit) and lit not in enum:
                bad.append(f"{src}: {snippet}: {name}={lit!r} not in {enum}")
    return bad, seen


@pytest.fixture
def tools(root, home):
    """The "all" profile's tools (keepfold_write is listed under "five" only), with the opt-in
    ones switched on (the skill names keepfold_clip for when web.agent_fetch is on)."""
    (home / ".keepfold").mkdir(exist_ok=True)
    (home / ".keepfold" / "config.yaml").write_text("web: {agent_fetch: true}\n", encoding="utf-8")
    return {
        t.name: t.parameters.get("properties", {})
        for t in build_server(Vault(root))._tool_manager.list_tools()
        if t.name != "keepfold_write"
    }


@pytest.fixture
def five_tools(root, home):
    """TOOLS5: the "five" profile's tools as its tools/list serves them (recall and read with
    keepfold_chats' arguments)."""
    (home / ".keepfold").mkdir(exist_ok=True)
    (home / ".keepfold" / "config.yaml").write_text("mcp: {tools: five}\n", encoding="utf-8")

    async def main():
        async with Client(build_server(Vault(root))) as c:
            return {
                t.name: t.input_schema.get("properties", {}) for t in (await c.list_tools()).tools
            }

    return anyio.run(main)


def five_sources() -> list[tuple[str, str]]:
    hook = [
        prime_hook.NEXT_FIVE,
        prime_hook.PRECOMPACT_FIVE,
        prime_hook.NUDGE,
        prime_hook.AGAIN_NEXT,
        prime_hook.AGAIN_NUDGE,
        prime_hook.HEAD,
        prime_hook.AGAIN,
    ]
    return (
        [
            ("INSTRUCTIONS_FIVE", mcp_text.INSTRUCTIONS_FIVE),
            ("packs.USE_TEXT_FIVE", packs.USE_TEXT_FIVE),
        ]
        + [(f"FIVE_DESCRIPTIONS[{k}]", v) for k, v in mcp_text.FIVE_DESCRIPTIONS.items()]
        + [("prime_hook", s) for s in hook]
    )


def test_doc_calls_match_schemas(tools, five_tools):
    # the model-facing texts of the "all" profile against its tools; the other string literals
    # (`next` lines, the five texts) against either profile's
    either = {**tools, **{k: {**tools.get(k, {}), **v} for k, v in five_tools.items()}}
    src = sources()
    texts = [s for s in src if s[0] not in SERVER_FILES and not s[0].startswith("tools/")]
    bad, seen = lint(tools, texts)
    more, seen2 = lint(either, [s for s in src if s not in texts])
    assert seen + seen2 > 50  # the extractor still finds the docs' calls
    assert not bad + more, "\n".join(bad + more)


def test_five_texts_name_only_the_five(five_tools):
    assert set(five_tools) == set(FIVE) | {tools5.START}  # keepfold_start: listed always
    bad, seen = lint(five_tools, five_sources())
    assert seen >= 5  # INSTRUCTIONS_FIVE's and the descriptions' calls
    assert not bad, "\n".join(bad)
    words = re.compile(r"\bkeepfold_[a-z_]+")
    named = {w for _, text in five_sources() for w in words.findall(text)}
    assert named <= set(FIVE), named - set(FIVE)  # prose mentions too, not only calls


def test_student_instructions_name_only_the_student_set(tools, five_tools):
    student = {k: v for k, v in {**tools, **five_tools}.items() if k in {*FIVE, *tools5.STUDY}}
    assert len(student) == 10
    bad, seen = lint(student, [("INSTRUCTIONS_STUDENT", mcp_text.INSTRUCTIONS_STUDENT)])
    assert seen >= 5 and not bad, "\n".join(bad)
    named = set(re.findall(r"\bkeepfold_[a-z_]+", mcp_text.INSTRUCTIONS_STUDENT))
    assert named <= set(student), named - set(student)


# the skill's tools "five" has no equivalent for (the study sessions, the reflect pack, find's
# kinds, context's overview, as_me): an open owner question, so its five variant keeps them
SKILL_ONLY = {
    "keepfold_start",
    "keepfold_end",
    "keepfold_ask",
    "keepfold_grade",
    "keepfold_reflect",
    "keepfold_find",
    "keepfold_context",
    "keepfold_as_me",
}
OPT_IN = {"keepfold_clip"}  # listed under either profile while web.agent_fetch is on


def test_five_skill_calls_match_the_five(tools, five_tools):
    from keepfold.tools.write import five_text

    srcs = [(f"five:{src}", five_text(text)) for src, text in sources() if src.startswith("skills")]
    bad, seen = lint({**{k: tools[k] for k in SKILL_ONLY | OPT_IN}, **five_tools}, srcs)
    assert seen > 40 and not bad, "\n".join(bad)
    named = {w for _, text in srcs for w in re.findall(r"\bkeepfold_[a-z_]+\b", text)}
    assert named <= set(FIVE) | SKILL_ONLY | OPT_IN, named - set(FIVE) - SKILL_ONLY - OPT_IN


def test_lint_catches_the_dogfood_mistakes(tools):
    srcs = [
        ("a", 'keepfold_add(kind="note", title="T", summary="s", note_type="fleeting")'),
        ("b", "then keepfold_patch(page, reject, target=<the line>)."),
        ("c", "keepfold_log(kind='touch', fair=true) and keepfold_start(mode=\"mocks\")"),
        ("d", "keepfold_lint() and keepfold_find (prose) and keepfold_grade(...)"),
        ("e", 'keepfold_read("my-topic-map"), keepfold_chats(action="read", id, part?)'),
    ]
    bad, seen = lint(tools, srcs)
    assert seen == 7 and len(bad) == 6, bad
    assert [b.split(":")[0] for b in bad] == ["a", "a", "b", "c", "c", "d"]
