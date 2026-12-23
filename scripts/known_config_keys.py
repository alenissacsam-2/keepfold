"""Find the config.yaml keys Keepfold's code reads or writes, for `taint.unknown_keys`.

Doctor warns about a top-level key that no code uses (a likely typo). Finding the known keys
means parsing the whole package, which cost 2.8 s the first time Status's Copy details ran, so
the list is made here and committed as `src/keepfold/assets/known_config_keys.json`.
`tests/test_known_config_keys.py` fails when the file is stale.

Usage: `uv run python scripts/known_config_keys.py --check` (exit 1 when stale) or `--write`.
"""

import argparse
import ast
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = ROOT / "src" / "keepfold"
LIST = PACKAGE / "assets" / "known_config_keys.json"

# a file without one of these names holds no key, so it is never parsed
CONFIG_NAME = re.compile(r"\b(?:cfg|conf|config|write_config|_write_config)\b")
# rerank: the reranker's switch, removed in 0.9.0; an old config keeps it, ignored, not a typo
ALWAYS = {"version", "rerank"}
NAMES = {"cfg", "conf", "config"}


def _configish(n: ast.AST) -> bool:
    if isinstance(n, ast.Call):
        n = n.func
    if isinstance(n, ast.Attribute):
        return n.attr == "config"
    if isinstance(n, ast.IfExp):
        return _configish(n.body) or _configish(n.orelse)
    return isinstance(n, ast.Name) and n.id in NAMES


def _lit(n: ast.AST | None) -> str:
    return n.value if isinstance(n, ast.Constant) and isinstance(n.value, str) else ""


def _keys_in(tree: ast.AST) -> set[str]:
    """The keys read as `config().get("k")`, `cfg.get("k")`, `cfg["k"]` (`conf` too) and set as
    `write_config`'s or `_write_config`'s literal keys."""
    keys: set[str] = set()
    for n in ast.walk(tree):
        if (
            isinstance(n, ast.Call)
            and isinstance(n.func, ast.Attribute)
            and n.func.attr == "get"
            and n.args
            and _configish(n.func.value)
        ):
            keys.add(_lit(n.args[0]))
        elif isinstance(n, ast.Subscript) and _configish(n.value):
            keys.add(_lit(n.slice))
        elif isinstance(n, ast.Call) and (
            getattr(n.func, "attr", None) or getattr(n.func, "id", None)
        ) in ("write_config", "_write_config"):
            keys.update(k.arg for k in n.keywords if k.arg)
            body = n.args[0] if n.args else None
            if isinstance(body, ast.Lambda):
                body = body.body
            if isinstance(body, ast.Dict):
                keys.update(_lit(k) for k in body.keys)
    return keys


def scan(package: Path = PACKAGE) -> set[str]:
    """Every known top-level config key, found in the package's source."""
    keys: set[str] = set()
    for f in package.rglob("*.py"):
        try:
            text = f.read_text(encoding="utf-8")
            if CONFIG_NAME.search(text):
                keys |= _keys_in(ast.parse(text))
        except OSError, SyntaxError, ValueError:
            continue
    return (keys - {""}) | ALWAYS


def current() -> list[str]:
    """The committed list ([] when the file is missing)."""
    try:
        return json.loads(LIST.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return []


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--write", action="store_true", help="rewrite the committed list")
    args = ap.parse_args(argv)
    found = sorted(scan())
    if args.write:
        LIST.write_text(json.dumps(found, indent=1) + "\n", encoding="utf-8", newline="\n")
        print(f"{len(found)} keys written to {LIST.relative_to(ROOT)}")
        return 0
    if found != current():
        print(
            "known_config_keys.json is stale: "
            "run `uv run python scripts/known_config_keys.py --write`"
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
