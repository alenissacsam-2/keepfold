"""Every subprocess the app starts decides its stdin. A child that inherits ours can hang on
Windows while another thread (the MCP stdio server's main loop) is blocked reading that pipe: git
waited its full 60 s timeout (tests/test_git_run_stdin.py). New calls without `stdin=` or `input=`
fail here; ALLOWED names the ones that need the real terminal on purpose."""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPAWN = {"run", "Popen", "call", "check_call", "check_output"}
# (file, enclosing function): why it keeps the inherited stdin
ALLOWED: dict[tuple[str, str], str] = {
    ("src/keepfold/tui/jobs.py", "run_attached"): "/setup reads the real keyboard",
}


def _takes(fn: ast.AST | None, arg: str) -> bool:
    return isinstance(fn, ast.FunctionDef) and any(a.arg == arg for a in fn.args.args)


def _spawns(path: Path):
    """(function name, line) of each subprocess call in `path` with no stdin= and no input=."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    owner: dict[int, ast.AST] = {}  # node -> innermost enclosing function
    for fn in ast.walk(tree):
        if isinstance(fn, ast.FunctionDef | ast.AsyncFunctionDef):
            owner.update({id(n): fn for n in ast.walk(fn)})
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        f, fn = node.func, owner.get(id(node))
        via = getattr(f.value, "id", "") if isinstance(f, ast.Attribute) else ""
        name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
        spawns = (
            (via == "subprocess" and name in SPAWN)
            or (via == "os" and name in ("system", "popen"))
            or (via == "asyncio" and name.startswith("create_subprocess_"))
            or name == "_popen"  # app/actions.py's patchable Popen
            or (not via and name == "run" and _takes(fn, "run"))  # an injected subprocess.run
        )
        if not spawns or any(k.arg in ("stdin", "input") for k in node.keywords):
            continue
        # a **dict is fine only when its function builds a "stdin" key
        if (
            fn is not None
            and any(k.arg is None for k in node.keywords)
            and any(isinstance(c, ast.Constant) and c.value == "stdin" for c in ast.walk(fn))
        ):
            continue
        yield getattr(fn, "name", "<module>"), node.lineno


def _files() -> list[Path]:
    return [*(ROOT / "src" / "keepfold").rglob("*.py"), *(ROOT / "ee").glob("*/src/**/*.py")]


def test_every_subprocess_decides_its_stdin():
    bad = []
    for p in _files():
        rel = p.relative_to(ROOT).as_posix()
        bad += [f"{rel}:{line} in {fn}()" for fn, line in _spawns(p) if (rel, fn) not in ALLOWED]
    assert not bad, "pass stdin=subprocess.DEVNULL (or input=): " + ", ".join(bad)


def test_the_allow_list_has_no_stale_entries():
    seen = {(p.relative_to(ROOT).as_posix(), fn) for p in _files() for fn, _ in _spawns(p)}
    assert set(ALLOWED) <= seen, f"remove from ALLOWED: {sorted(set(ALLOWED) - seen)}"


def test_the_scan_finds_a_call_without_stdin(tmp_path):
    p = tmp_path / "m.py"
    p.write_text(
        "import subprocess\n\ndef f():\n    subprocess.run(['x'])\n\n"
        "def g():\n    subprocess.run(['x'], stdin=subprocess.DEVNULL)\n"
        "    subprocess.run(['x'], input=b'')\n    _popen(['y'])\n\n"
        "def h(**k):\n    subprocess.run(['x'], **{'stdin': 1})\n"
        "    subprocess.Popen(['x'], **k)\n\n"
        "def i(run):\n    run(['x'])\n\ndef j():\n    run(['x'])\n"
    )
    assert list(_spawns(p)) == [("f", 4), ("g", 9), ("i", 16)]
