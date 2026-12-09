"""Vault files are written only through `keepfold.vault`, in the business package too (the core's
tests/test_vault_writes.py, for kb/). The scan finds direct writes in kb/ (`open` with a write mode,
`Path.write_text` / `write_bytes`, `os.replace`, `shutil.move` / `copy*`) and fails for any module
not in ALLOWED. `atomic.replace(path, data)` (the core's one temp-file write) and sqlite are not
direct writes; a module that uses them for server state still must not touch a vault. A new module
that writes outside a vault gets one ALLOWED line saying where and why."""

import ast
from pathlib import Path

import keepfold_business

SRC = Path(keepfold_business.__file__).parent
MODES = set("wax+")
SHUTIL = {"move", "copy", "copy2", "copyfile", "copytree"}
# module (relative to kb/): why it writes without keepfold.vault. Server state, never a vault.
ALLOWED: dict[str, str] = {
    "audit.py": "server/audit/: the hash-chained log appends with O_APPEND and fsync, the HMAC key "
                "is created O_EXCL 0600, a torn tail is moved aside (audit.DIRECT_WRITES)",
    "conn_store.py": "connectors/<cid>/: a damaged store.db is set aside with os.replace; SQLite "
                     "files of a connector cache under the team root, never a vault",
    "exports.py": "`export --out`: copies an export zip to a new file the operator names, outside "
                  "the team root, never into a vault",
    "rootbackup.py": "`backup`: copies the team root into a new folder the operator names, "
                     "outside the team root, never into a vault",
}


def _mode(node: ast.Call, at: int) -> str:
    arg = node.args[at] if len(node.args) > at else next(
        (k.value for k in node.keywords if k.arg == "mode"), None)
    if arg is None:
        return ""
    return arg.value if isinstance(arg, ast.Constant) and isinstance(arg.value, str) else "?"


def _writes(path: Path):
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
        via = getattr(f.value, "id", "") if isinstance(f, ast.Attribute) else ""
        if name in ("write_text", "write_bytes") and len(node.args) < 2:  # 2 args: Vault's
            yield name, node.lineno
        elif (via, name) == ("os", "replace") or (via == "shutil" and name in SHUTIL):
            yield f"{via}.{name}", node.lineno
        elif isinstance(f, ast.Name) and name == "open" and (MODES | {"?"}) & set(_mode(node, 1)):
            yield "open", node.lineno
        elif (isinstance(f, ast.Attribute) and name == "open" and via not in ("os", "webbrowser")
              and MODES & set(_mode(node, 0))):
            yield "Path.open", node.lineno


def test_only_allowed_modules_write_files_directly():
    bad = []
    for p in sorted(SRC.rglob("*.py")):
        rel = p.relative_to(SRC).as_posix()
        if rel not in ALLOWED:
            bad += [f"{rel}:{line} {kind}" for kind, line in _writes(p)]
    assert not bad, ("write vault files through keepfold.vault, or add the module to ALLOWED "
                     "with its reason: " + ", ".join(bad))


def test_every_allowed_module_still_writes():
    idle = [m for m in ALLOWED if not list(_writes(SRC / m))]
    assert not idle, f"drop these from ALLOWED, they no longer write directly: {idle}"


def test_the_scan_finds_each_write(tmp_path):
    p = tmp_path / "m.py"
    p.write_text("import os, shutil\n"
                 "p.write_text('x')\n"
                 "vault.write_text(p, 'x')\n"
                 "open(p, 'a')\n"
                 "open(p)\n"
                 "p.open('wb')\n"
                 "z.open(i)\n"
                 "os.replace(a, b)\n"
                 "shutil.copy2(a, b)\n"
                 "p.write_bytes(b'')\n")
    assert [k for k, _ in sorted(_writes(p), key=lambda x: x[1])] == [
        "write_text", "open", "Path.open", "os.replace", "shutil.copy2", "write_bytes"]
