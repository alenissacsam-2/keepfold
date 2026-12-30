"""Every job name the server sends has a translatable label in web/src/jobnames.ts."""

import ast
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KEYS = json.loads((ROOT / "src/keepfold/assets/i18n/keys.json").read_text(encoding="utf-8"))
WEB = (ROOT / "web/src/jobnames.ts").read_text(encoding="utf-8")


def _texts(node: ast.expr | None) -> list[str]:
    """The text a name argument can have; an f-string's variable part becomes {name}."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, ast.IfExp):
        return _texts(node.body) + _texts(node.orelse)
    if isinstance(node, ast.JoinedStr):
        return ["".join(p.value if isinstance(p, ast.Constant) else "{name}" for p in node.values)]
    return []


def _server_job_names() -> set[str]:
    names: set[str] = set()
    for path in (ROOT / "src/keepfold").rglob("*.py"):
        for n in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)):
                continue
            recv = n.func.value
            on_jobs = (isinstance(recv, ast.Attribute) and recv.attr == "jobs") or (
                isinstance(recv, ast.Name) and recv.id == "jobs"
            )
            if n.func.attr == "start" and on_jobs and n.args:
                names.update(_texts(n.args[0]))
            elif n.func.attr == "_import" and len(n.args) > 1:  # imports.py passes the title on
                names.update(_texts(n.args[1]))
    return names


def test_every_server_job_name_has_a_web_label():
    names = _server_job_names()
    assert len(names) > 30  # the scan found the registry, not nothing
    missing = [n for n in sorted(names) if n not in KEYS or n not in WEB]
    assert not missing, f"add these to web/src/jobnames.ts and run npm run strings: {missing}"
