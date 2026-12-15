"""G12 (TEAM-SERVER-DESIGN §5): the MIT core never imports the business package. It reaches
it only through entry points (`keepfold.seams`); an import, or a dynamic import of a literal
name, anywhere under src/keepfold fails here."""

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src" / "keepfold"
BUSINESS = "keepfold_business"


def _business(name) -> bool:
    return isinstance(name, str) and (name == BUSINESS or name.startswith(BUSINESS + "."))


def offenders(source: str) -> list[int]:
    """The lines of `source` that import the business package: `import`, `from ... import`,
    or a call given its name as a literal (importlib.import_module, __import__, find_spec)."""
    out = []
    for n in ast.walk(ast.parse(source)):
        if (
            isinstance(n, ast.Import)
            and any(_business(a.name) for a in n.names)
            or isinstance(n, ast.ImportFrom)
            and n.level == 0
            and _business(n.module)
            or isinstance(n, ast.Call)
            and any(isinstance(a, ast.Constant) and _business(a.value) for a in n.args)
        ):
            out.append(n.lineno)
    return sorted(out)


def test_the_core_never_imports_the_business_package():
    files = sorted(SRC.rglob("*.py"))
    assert len(files) > 100
    texts = {f: f.read_text(encoding="utf-8") for f in files}
    # a file that never names the package cannot import it by any form offenders() checks
    found = [
        f"{f.relative_to(SRC.parent).as_posix()}:{line}"
        for f, text in texts.items()
        if BUSINESS in text
        for line in offenders(text)
    ]
    assert found == [], found


def test_the_scan_sees_each_form():
    src = (
        "import keepfold_business\nfrom keepfold_business.access import Filter\n"
        "import importlib\nimportlib.import_module('keepfold_business.cli')\n"
        "__import__('keepfold_business')\nimport os, keepfold_business.hooks as h\n"
        "import keepfold_businesslike\nfrom . import keepfold_business\n"
        "x = 'keepfold_business is named in a string'\n"
    )
    assert offenders(src) == [1, 2, 4, 5, 6]
