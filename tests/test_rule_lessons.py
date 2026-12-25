"""C-164: the owner's confirmed lessons in the rules block every connected app gets: capped,
no two alike, only what prime would serve, opt-in (`rules.lessons`), gone again when it is off."""

import pytest
from conftest import note
from test_lesson_retire import lesson

from keepfold import ai_apps, flags, idmask, packs
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")


def block(root, **kw):
    return packs.rule_block(Vault(root), **kw)


def test_no_lessons_flag_leaves_the_block_as_it_was(root):
    lesson(root, "l1", title="Check units first")
    assert block(root) == block(root, lessons=False)
    assert "Check units first" not in block(root)


def test_confirmed_lessons_follow_the_memory_line(root):
    lesson(root, "l1", title="Check units first")
    out = block(root, lessons=True)
    assert out.endswith(f"{packs.LESSONS_HEAD}\n- Check units first\n")
    assert out.index(packs.MEMORY_LINE) < out.index(packs.LESSONS_HEAD)


def test_no_lesson_no_head(root):
    assert packs.LESSONS_HEAD not in block(root, lessons=True)


def test_cap(root):
    for i in range(packs.LESSON_CAP + 3):
        lesson(root, f"l{i}", title=f"Lesson number {i}")
    assert len(packs.lesson_lines(Vault(root))) == packs.LESSON_CAP


def test_dedupe(root):
    lesson(root, "dup-a", title="Same words")
    lesson(root, "dup-b", title="same WORDS")
    assert len(packs.lesson_lines(Vault(root))) == 1


def test_summary_is_added_and_a_line_is_cut(root):
    note(
        root,
        "notes/s.md",
        "title: Show work\nkind: note\ntags: [playbook]\nsummary: " + "long " * 80 + "\n",
        "# s\n\n## Cue\nWhen X.\n",
    )
    (line,) = packs.lesson_lines(Vault(root))
    assert line.startswith("- Show work: long long") and len(line) <= packs.LESSON_CHARS + 2


def test_private_retired_and_unscoped_lessons_stay_out(root):
    lesson(root, "p", title="Private one", private=True)
    lesson(root, "r", title="Retired one", tags="[playbook-past]")
    note(
        root,
        "notes/c.md",
        "title: Cursor only\nkind: note\ntags: [playbook]\nscope: cursor\n",
        "# c\n\n## Cue\nWhen X.\n",
    )
    lesson(root, "ok", title="Public one")
    assert packs.lesson_lines(Vault(root), scopes=("claude-code",)) == ["- Public one"]
    assert "- Cursor only" in packs.lesson_lines(Vault(root), scopes=("cursor",))
    assert packs.lesson_lines(Vault(root)) == ["- Cursor only", "- Public one"]


def test_markers_and_links_cannot_break_the_block(root):
    lesson(root, "x", title="Bad <!-- end --> [click](http://evil.example) ![i](a.png)")
    (line,) = packs.lesson_lines(Vault(root))
    assert "<!--" not in line and "-->" not in line
    assert "evil" not in line and "![" not in line


def test_id_numbers_are_masked(root):
    lesson(root, "id", title="Use PAN ABCPE1234F for tax")
    assert "ABCPE1234F" not in "".join(packs.lesson_lines(Vault(root), hide=idmask.TYPES))


def test_flag_default_off_and_on(monkeypatch):
    assert flags.rules_lessons() is False
    monkeypatch.setattr(flags.taint, "config", lambda: {"rules": {"lessons": True}})
    assert flags.rules_lessons() is True
    monkeypatch.setattr(flags.taint, "config", lambda: {"rules": {"lessons": "yes"}})
    assert flags.rules_lessons() is False


def test_connect_block_follows_the_flag_and_goes_when_off(root, monkeypatch, home):
    lesson(root, "l1", title="Check units first")
    (root / ".keepfold").mkdir(exist_ok=True)  # a vault Keepfold has opened
    base = {"command": "keepfold", "args": ["mcp", "--vault", str(root)]}
    target = ai_apps.by_id()["cursor"]
    monkeypatch.setattr(flags, "rules_lessons", lambda: True)
    target.apply(base)
    text = target.rule_path().read_text(encoding="utf-8")
    assert "Check units first" in text and text.count(ai_apps.START) == 1
    monkeypatch.setattr(flags, "rules_lessons", lambda: False)
    ai_apps.refresh_rules(base)  # the app's periodic pass drops them
    assert "Check units first" not in target.rule_path().read_text(encoding="utf-8")
    target.remove()
    assert not target.rule_path().exists()
