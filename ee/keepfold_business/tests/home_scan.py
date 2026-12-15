"""Test-only static scans for threat tests t2 and t11 (design §4). They read source with `ast`; the
code under test is never imported, so they run before the tasks they guard have landed.

- `reachable(roots)`: the core and business modules a set of entry modules can import, following
  every `import` and `from ... import`, in functions too.
- `home_callers(modules)`: `module:function` for every call of `Path.home()`, `export_root()` or
  an `expanduser`, the three ways code reaches the service account's home folder.
- `system_users(modules)`: `module:function` for every mention of the access module's `SYSTEM`."""

from __future__ import annotations

import ast
from functools import cache
from pathlib import Path

import keepfold_business

import keepfold

PACKAGES = {
    "keepfold": Path(keepfold.__file__).parent,
    "keepfold_business": Path(keepfold_business.__file__).parent,
}
HOME_CALLS = {"home", "export_root", "expanduser"}


def source(module: str) -> Path | None:
    top, _, rest = module.partition(".")
    base = PACKAGES.get(top)
    if base is None:
        return None
    p = base.joinpath(*rest.split(".")) if rest else base
    for cand in (p.with_suffix(".py"), p / "__init__.py"):
        if cand.is_file():
            return cand
    return None


@cache
def _tree(path: Path) -> ast.Module:
    return ast.parse(path.read_text("utf-8"))


def _imports(module: str) -> set[str]:
    path = source(module)
    out: set[str] = set()
    if path is None:
        return out
    pkg = module if path.name == "__init__.py" else module.rpartition(".")[0]
    for node in ast.walk(_tree(path)):
        if isinstance(node, ast.Import):
            out |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                parts = pkg.split(".")[: len(pkg.split(".")) - node.level + 1]
                base = ".".join(parts + ([node.module] if node.module else []))
            out.add(base)
            out |= {f"{base}.{a.name}" for a in node.names}  # `from keepfold import taint`
    return {m for m in out if source(m) is not None}


def reachable(roots: list[str]) -> set[str]:
    seen: set[str] = set()
    todo = [r for r in roots if source(r) is not None]
    while todo:
        m = todo.pop()
        if m in seen:
            continue
        seen.add(m)
        parent = m.rpartition(".")[0]
        todo += [x for x in _imports(m) | ({parent} if parent else set()) if x not in seen]
    return seen


def _calls(module: str, hit) -> set[str]:
    path = source(module)
    return _calls_in(_tree(path), module, hit) if path else set()


def _calls_in(tree: ast.Module, module: str, hit) -> set[str]:
    out: set[str] = set()

    def walk(node, where):
        for child in ast.iter_child_nodes(node):
            inner = where
            if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                inner = f"{where}.{child.name}" if where else child.name
            if hit(child):
                out.add(f"{module}:{where or '<module>'}")
            walk(child, inner)

    walk(tree, "")
    return out


def _home_call(node) -> bool:
    if not isinstance(node, ast.Call):
        return False
    f = node.func
    name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
    return name in HOME_CALLS


def home_callers(modules: set[str]) -> set[str]:
    return {c for m in modules for c in _calls(m, _home_call)}


def _is_system(node) -> bool:
    return (isinstance(node, ast.Name) and node.id == "SYSTEM") or (
        isinstance(node, ast.Attribute) and node.attr == "SYSTEM"
    )


def system_users(modules: set[str]) -> set[str]:
    return {c for m in modules for c in _calls(m, _is_system)}


def scan_text(text: str, kind: str, module: str = "m") -> set[str]:
    """The same scans on a string of source (the tests' own positive controls)."""
    return _calls_in(ast.parse(text), module, _home_call if kind == "home" else _is_system)
