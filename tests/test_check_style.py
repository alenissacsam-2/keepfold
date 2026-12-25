"""scripts/check_style.py: its measures and its baseline comparison, on tiny inputs."""

import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "check_style.py"
spec = importlib.util.spec_from_file_location("check_style", SCRIPT)
check_style = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check_style)


def test_a_long_function_and_private_ids_in_comments_are_counted(tmp_path):
    body = "\n".join(f"    x{i} = {i}" for i in range(90))
    source = f'"""Module (R71)."""\n\n\ndef long():\n{body}\n\n\n# see S17 and G-5-5\n'
    path = tmp_path / "mod.py"
    path.write_text(source, encoding="utf-8")
    assert check_style.measure_python_file(path) == {"long_functions": 1, "private_ids": 3}


def test_ordinary_words_and_lint_codes_are_not_private_ids(tmp_path):
    path = tmp_path / "mod.py"
    path.write_text("# Read the Rest of it  # noqa: B008\nx = 'R71'\n", encoding="utf-8")
    assert check_style.measure_python_file(path) == {}


def test_a_string_literal_is_not_a_comment(tmp_path):
    path = tmp_path / "mod.py"
    path.write_text("x = 'see R71 and S17'\n", encoding="utf-8")
    assert check_style.measure_python_file(path) == {}


def test_compare_reports_rises_and_falls_and_new_files():
    base = {"a.py": {"cognitive": 2, "returns": 1}}
    now = {"a.py": {"cognitive": 3}, "b.py": {"returns": 1}}
    rises, falls = check_style.compare(base, now)
    assert rises == ["a.py: cognitive 2 -> 3", "b.py: returns 0 -> 1"]
    assert falls == ["a.py: returns 1 -> 0"]


def test_an_equal_count_passes():
    counts = {"a.py": {"cognitive": 2}}
    assert check_style.report_changes(*check_style.compare(counts, counts)) == 0


def test_ts_long_functions_count_top_level_declarations_and_arrow_consts():
    body = "\n".join(f"  const x{i} = {i};" for i in range(90))
    source = (
        f"export function Big() {{\n{body}\n}}\n\n"
        f"export const Arrow = () => {{\n{body}\n}};\n\n"
        f"export const Wrapped = (p: number) => (\n  <div>{{p}}</div>\n);\n\n"
        "export const data = { a: 1 };\n"
        "function small() {\n  return 1;\n}\n"
    )
    assert check_style.long_ts_functions(source) == 2
