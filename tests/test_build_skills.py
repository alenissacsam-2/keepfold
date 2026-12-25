import importlib.util
import re
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("build_skills", ROOT / "scripts" / "build_skills.py")
bs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bs)


def keys(fields):
    return [f.split(":", 1)[0] for f in fields]


def test_build_writes_both_variants(tmp_path):
    src = ROOT / "skills" / "keepfold" / "SKILL.md"
    src_fields, src_body = bs.split(src.read_text(encoding="utf-8"))
    code, zpath = bs.build(src, tmp_path)

    c_fields, c_body = bs.split(code.read_text(encoding="utf-8"))
    assert c_body == src_body
    assert c_fields[: len(src_fields)] == src_fields
    assert "disable-model-invocation: true" in c_fields
    assert "allowed-tools: mcp__plugin_keepfold_keepfold__*" in c_fields

    with zipfile.ZipFile(zpath) as z:
        names = sorted(z.namelist())
        modes = sorted(src.parent.glob("modes/*.md"))
        assert names == [
            "keepfold/",
            "keepfold/SKILL.md",
            "keepfold/modes/",
            *(f"keepfold/modes/{m.name}" for m in modes),
        ]
        p_fields, p_body = bs.split(z.read("keepfold/SKILL.md").decode("utf-8"))
    assert keys(p_fields) == ["name", "description", "license"]
    assert p_body == src_body
    for m in (src.parent / "modes").glob("*.md"):
        assert (code.parent / "modes" / m.name).read_bytes() == m.read_bytes()


def test_no_gate_left(tmp_path):
    """U4: Keepfold is always on, so nothing shipped may gate it behind /keepfold."""
    code, zpath = bs.build(ROOT / "skills" / "keepfold" / "SKILL.md", tmp_path)
    with zipfile.ZipFile(zpath) as z:
        bodies = [code.read_text(encoding="utf-8"), z.read("keepfold/SKILL.md").decode("utf-8")]
    for text in bodies:
        assert "Outside /keepfold" not in text and "do not call `keepfold_*`" not in text
    shipped = [
        (ROOT / "plugin" / ".mcp.json").read_text(encoding="utf-8"),
        (ROOT / "plugin" / "hooks" / "hooks.json").read_text(encoding="utf-8"),
        *(p.read_text(encoding="utf-8") for p in (ROOT / "dist").glob("*.json")),
    ]
    for text in shipped:
        assert "--gate" not in text and "UserPromptExpansion" not in text
    assert "SessionEnd" in shipped[1]


def test_modes_have_rows_and_files():
    """Every keepfold_start mode has a row in the core table; each referenced modes/ file exists."""
    import re
    import typing

    from keepfold.mcp_server import Keepfold

    skill = ROOT / "skills" / "keepfold"
    core = (skill / "SKILL.md").read_text(encoding="utf-8")
    from mcp.server import mcpserver as sdk

    # Context resolves in mcp_server's globals only after build_server: name it here, so the
    # test passes alone and under -n auto too
    hint = typing.get_type_hints(Keepfold.keepfold_start, localns={"Context": sdk.Context})["mode"]
    for mode in typing.get_args(hint):
        assert f"| `{mode}` |" in core, mode
    refs = set(re.findall(r"`(modes/[\w-]+\.md)`", core))
    assert refs
    for r in refs:
        assert (skill / r).is_file(), r
    # 900 until 3 Dec: the exam and plan kinds took 20 words; 21 Dec: the plan mode row;
    # 22 Dec: the syllabus, teach and skill_use lines, then the cards and exam rows; 25 Dec: the
    # plain-speech memory line
    assert len(core.split()) <= 1005


def test_help_lists_every_mode_and_command():
    """`/keepfold help` (modes/help.md) names every mode of the core table and every visible CLI
    command, so the list people read cannot fall behind."""
    import typer.main

    from keepfold.cli import app

    skill = ROOT / "skills" / "keepfold"
    core = (skill / "SKILL.md").read_text(encoding="utf-8")
    help_text = (skill / "modes" / "help.md").read_text(encoding="utf-8")
    for mode in re.findall(r"^\| `(\w+)` \|", core, re.MULTILINE):
        if mode != "home":  # home is plain /keepfold
            assert f"/keepfold {mode}" in help_text, mode
    from keepfold import seams

    plugins = {name for name, _ in seams.plugins("keepfold.cli")}  # e.g. business: its own docs
    cmd = typer.main.get_command(app)
    for name, c in cmd.commands.items():
        if not c.hidden and name not in plugins:
            assert f"`{name}" in help_text or f" {name}" in help_text, name


def test_the_built_skill_says_tests_are_dated_and_plans_are_tracks(tmp_path):
    """3 Dec: the plugin copy and the zip teach assessment-with-a-date and track, in both the
    default and the "five" build (where keepfold_add( is keepfold_write(op="create", )."""
    src = ROOT / "skills" / "keepfold" / "SKILL.md"
    for five in (False, True):
        code, zpath = bs.build(src, tmp_path / str(five), five=five)
        with zipfile.ZipFile(zpath) as z:
            texts = [
                (code.parent / "modes" / "graph.md").read_text(encoding="utf-8"),
                z.read("keepfold/modes/graph.md").decode("utf-8"),
            ]
            texts += [z.read("keepfold/modes/harvest.md").decode("utf-8")]
        for graph in texts[:2]:
            assert "Study plans and sprints" in graph and "never a loop" in graph
            assert ('keepfold_write(op="create", kind="track"' in graph) == five
        assert "a study plan, sprint or test is never a project" in texts[2]
    # the checked-in plugin copy was rebuilt from the source
    plugin = ROOT / "plugin" / "skills" / "keepfold" / "modes" / "graph.md"
    assert plugin.read_bytes() == (src.parent / "modes" / "graph.md").read_bytes()


def test_the_plugin_marketplace_and_package_versions_agree():
    """A skill change needs a version bump (Claude Code caches a plugin per version); the three
    places that carry it must move together."""
    import json
    import tomllib

    plugin = json.loads((ROOT / "plugin" / ".claude-plugin" / "plugin.json").read_text("utf-8"))
    market = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text("utf-8"))
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]["version"]
    assert {plugin["version"], market["plugins"][0]["version"], pyproject} == {pyproject}
