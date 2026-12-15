"""R58 T8b: `lint_report` over a synthetic vault gives, uncapped and capped, exactly what the
golden file holds (written by the code before the 50k speed-up). Regenerate it only for a change
of lint's rules: KEEPFOLD_REGEN_GOLDEN=1."""

import importlib.util
import json
import os
from datetime import datetime
from pathlib import Path

import pytest

from keepfold import lint
from keepfold.vault import Vault, read_notes

pytestmark = pytest.mark.usefixtures("home")
HERE = Path(__file__).resolve().parent
GOLDEN = HERE / "fixtures" / "lint_golden.json"
NOW = datetime(2026, 12, 1, 12, 0)
FIXED = datetime(2026, 10, 1, 12, 0).timestamp()
OLD = datetime(2026, 6, 1, 12, 0).timestamp()


def _gen():
    script = HERE.parent / "scripts" / "gen_vault.py"
    spec = importlib.util.spec_from_file_location("gen_vault", script)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _page(root, folder, id, front="", body="", mtime=FIXED):
    p = root / folder / f"{id}.md"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(f'---\nid: "{id}"\n{front}---\n{body}\n', encoding="utf-8", newline="\n")
    os.utime(p, (mtime, mtime))


def _vault(tmp_path) -> Vault:
    root = tmp_path / "v"
    _gen().generate(root, 150, seed=3)
    concept = next(n.id for n in read_notes(Vault(root), "concept"))
    _page(
        root,
        "notes",
        "pb1",
        'title: "PB"\ntags: ["playbook"]\n',
        f"## Cue\nSee [[{concept}]] or mail a@b.co about src/x/run.py\n\n## Steps\ndo it\n\n"
        "## Evidence\n[[ghost-evidence]]\n",
        OLD,
    )
    _page(root, "notes", "perm1", 'title: "Perm"\nnote_type: "permanent"\n', "word " * 400)
    _page(root, "notes", "weak1", 'title: "Weak sum"\nsummary: "Weak sum"\n', "x")
    _page(root, "projects", "proj1", 'title: "P"\nstatus: "active"\n', "", OLD)
    _page(root, "notes", "dup", 'title: "D"\n')
    _page(root, "concepts", "dup", 'title: "D"\n')
    _page(root, "resources", "imp1", 'title: "I"\ncovers: []\n', "Source: ChatGPT\nzorp quux")
    _page(root, "resources", "res1", 'title: "R"\ncovers: []\n', "zorp quux")
    _page(root, "notes", "broken", 'title: "B"\n', "See [[ghost-page]] and [[people/nobody]].")
    _page(root, "concepts", "zq", 'title: "Zorp  Quux"\n', "A concept.")
    _page(
        root,
        "notes",
        "talk",
        'title: "T"\n',
        "Zorp quux and ZORP QUUX, not zorp quuxes; `zorp quux` in code is skipped.",
    )
    _page(root, "notes", "lonely", 'title: "L"\nnote_type: "fleeting"\n')
    (root / "inbox.md").write_text(
        "# Inbox\n\n- [ ] Old thought (fleeting, 2026-11-01)\n", encoding="utf-8"
    )
    return Vault(root)


def _dump(vault, monkeypatch):
    out = {"capped": lint.lint_report(vault, NOW)}
    monkeypatch.setattr(lint, "MAX_FINDINGS", 10**9)
    monkeypatch.setattr(lint, "KIND_CAP", {})
    out["all"] = lint.lint_report(vault, NOW)
    return json.loads(json.dumps(out))


def test_lint_report_unchanged(tmp_path, monkeypatch):
    got = _dump(_vault(tmp_path), monkeypatch)
    if os.environ.get("KEEPFOLD_REGEN_GOLDEN"):
        GOLDEN.write_text(json.dumps(got, indent=1) + "\n", encoding="utf-8")
    assert got == json.loads(GOLDEN.read_text(encoding="utf-8"))
    # the golden must exercise the rules this speed-up touches
    assert {
        "unlinked_mention",
        "orphan",
        "missing_link",
        "id_clash",
        "too_specific",
        "stale_lesson",
        "stale_project",
        "old_fleeting",
    } <= set(got["all"][1])


def test_trie_alternation_matches_the_flat_one():
    """Property: the trie regex finds what the flat longest-first alternation finds."""
    import re

    from hypothesis import given, settings
    from hypothesis import strategies as st

    word = st.text(alphabet="abAB c.(-é", min_size=1, max_size=6)

    @settings(max_examples=300, deadline=None)
    @given(st.sets(word, min_size=1, max_size=12), st.text(alphabet="abAB c.(-é", max_size=60))
    def check(words, text):
        words = {w.lower() for w in words}
        flat = "|".join(map(re.escape, sorted(words, key=len, reverse=True)))
        mk = lambda alt: re.compile(rf"(?<!\w)(?:{alt})(?!\w)", re.IGNORECASE)  # noqa: E731
        assert mk(lint._trie_alt(words)).findall(text) == mk(flat).findall(text)

    check()
