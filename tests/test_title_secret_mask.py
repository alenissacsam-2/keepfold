"""X7.14: a fake key hand-edited into a page's title is `[redacted]` in every MCP tool that serves
titles; a normal title is unchanged, and the page on disk is never rewritten."""

import json

import pytest
from conftest import run

from keepfold import taint

pytestmark = pytest.mark.usefixtures("home")

# assembled at run time, so no key-shaped string sits in the repo (see test_secrets.py)
KEY = "sk" + "-FAKE1234567890abcdefghijKLMN"
CALLS = [
    ("keepfold_context", {"topic": "arrays"}),
    ("keepfold_read", {"id": "arrays-basics"}),
    ("keepfold_recall", {"query": "array basics pointers"}),
    ("keepfold_find", {"query": "arrays"}),
    ("keepfold_find", {"query": "arrays", "kind": "concept"}),
    ("keepfold_prime", {"prompt": "explain arrays basics and pointers to me"}),
]


def _serve(root, title):
    page = root / "concepts" / "arrays-basics.md"
    page.write_bytes(
        page.read_bytes().replace(b'title: "Array basics"', f'title: "{title}"'.encode())
    )
    (root / ".keepfold").mkdir(exist_ok=True)
    (root / ".keepfold" / "profiles.json").write_text('{"profiles":[],"unknown":["all"]}')
    taint.write_config({"mcp": {"tools": "all"}})
    seen = {}

    async def body(call):
        for name, args in CALLS:
            seen[name + args.get("kind", "")] = json.dumps(
                await call(name, args), ensure_ascii=False
            )

    run(root, body)
    return seen, page


def test_a_secret_in_a_title_is_redacted_on_every_read_path(root):
    seen, page = _serve(root, f"Array basics {KEY}")
    assert KEY not in "".join(seen.values()) and "FAKE1234567890" not in "".join(seen.values())
    assert "[redacted]" in seen["keepfold_context"] and "[redacted]" in seen["keepfold_read"]
    assert KEY in page.read_text(encoding="utf-8")  # served masked, stored as written


def test_a_normal_title_is_served_unchanged(root):
    seen, _ = _serve(root, "Array basics")
    assert "[redacted]" not in "".join(seen.values())
    assert "Array basics" in seen["keepfold_context"] and "Array basics" in seen["keepfold_read"]
