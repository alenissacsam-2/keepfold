"""Guard for `index_cols.FOLDS`, the stamp of the stored derived rows. It hashes the source text,
so a formatting edit moves it though no row changes, and a store stamped by the old code would
re-derive every page (minutes at 200k, with finds waiting on each batch). This test fails on
any move and says which fix the move needs."""

import ast
import hashlib
from pathlib import Path

from keepfold import dates, index_cols, langpack, loanwords, reldates, textnorm, translit, zawgyi

RECORDED = "9262c7bbb941ad9e"  # index_cols.FOLDS
RECORDED_AST = "4189cf4ffdf24707"  # `_ast_hash()`: what `derive` runs, with no text layout

SOURCES = (index_cols, dates, reldates, textnorm, translit, loanwords, langpack, zawgyi)


def _ast_hash() -> str:
    """The eight sources FOLDS hashes, as trees with their docstrings cut (a comment or a line
    break never reaches a tree), plus the bytes of the Han table and the Zawgyi model and rules."""
    h = hashlib.sha256()
    for mod in SOURCES:
        tree = ast.parse(Path(mod.__file__).read_text(encoding="utf-8"))
        for n in ast.walk(tree):
            if isinstance(
                n, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef
            ) and (
                n.body
                and isinstance(n.body[0], ast.Expr)
                and isinstance(n.body[0].value, ast.Constant)
                and isinstance(n.body[0].value.value, str)
            ):
                n.body = n.body[1:] or [ast.Pass()]
        h.update(ast.dump(tree).encode())
    assets = Path(textnorm.__file__).parent / "assets"
    for name in ("han_t2s.txt", "zawgyi_model.dat", "zawgyi_z2u.json"):
        h.update((assets / name).read_bytes())
    return h.hexdigest()[:16]


def test_folds_stamp_moves_only_with_a_decision():
    if index_cols.FOLDS == RECORDED:
        return
    tree = _ast_hash()
    verdict = (
        "AST unchanged: formatting-only edit, safe to add the old stamp to FOLDS_SAME."
        if tree == RECORDED_AST
        else f"AST changed: check whether rows change (then set RECORDED_AST to {tree})."
    )
    raise AssertionError(
        f"FOLDS changed ({RECORDED} -> {index_cols.FOLDS}). If derived rows are unchanged "
        "(formatting/comments/docstrings only): add the OLD stamp to index_store.FOLDS_SAME and "
        "update RECORDED. If rows changed: update RECORDED only (stores will re-derive). "
        f"{verdict}"
    )
