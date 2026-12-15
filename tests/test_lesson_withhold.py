"""R82 L7b: a lesson lesson_health.withheld names (hurt outweighs helped, evidence forgotten or
undone) stays out of every MCP serving path, not only the Playbooks block: find, recall, read and
every prime block (Related too). The app's own core (app_clicks) still sees it, to Keep or Retire
it. Nothing is deleted: a Keep, or an owner's edit of the page, brings it back."""

import json

import pytest
from conftest import note
from test_lesson_health import call, server
from test_lesson_retire import hurt, keep, lesson

from keepfold import forget, lesson_health
from keepfold.events import EventLog
from keepfold.mcp_server import Keepfold
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

WORD = "Zxqword"  # only the lesson's page holds it
ASK = f"how do I do the {WORD} routine"


def world(root):
    note(root, "notes/proof.md", "title: Proof\nkind: note\n", "# Proof\n\nZqfacts about it.")
    lesson(
        root,
        "zxq-lesson",
        "[[proof]]",
        cue=f"When the {WORD} routine starts.",
        title=f"{WORD} routine",
    )


def surfaces(c) -> dict[str, bool]:
    """Does each serving path of core `c` show the lesson page?"""
    context = call(c, "keepfold_prime", prompt=ASK)["context"]  # Playbooks, Related, the rest
    read = c._call("keepfold_read", c.keepfold_read, {"id": "zxq-lesson"})
    return {
        "find": "zxq-lesson" in json.dumps(call(c, "keepfold_find", query=WORD)),
        "recall": "zxq-lesson" in json.dumps(call(c, "keepfold_recall", query=ASK)),
        "read": "error" not in read,
        "prime": "zxq-lesson" in context,
    }


def test_a_lesson_whose_evidence_was_forgotten_is_in_no_mcp_path(root):
    world(root)
    assert surfaces(server(root)) == dict.fromkeys(("find", "recall", "read", "prime"), True)
    forget.page(Vault(root), "proof")
    assert (root / "notes/zxq-lesson.md").exists()  # the owner's page is not deleted
    assert lesson_health.withheld(Vault(root), EventLog(Vault(root)).iter_events(), "") == {
        "zxq-lesson": lesson_health.FORGOTTEN
    }
    assert surfaces(server(root)) == dict.fromkeys(("find", "recall", "read", "prime"), False)


def test_a_lesson_hurt_twice_is_in_no_mcp_path(root):
    lesson(
        root,
        "zxq-lesson",
        "no links",
        cue=f"When the {WORD} routine starts.",
        title=f"{WORD} routine",
    )
    assert all(surfaces(server(root)).values())
    hurt(root, "zxq-lesson", 2)
    assert not any(surfaces(server(root)).values())


def test_the_apps_own_core_still_sees_a_withheld_lesson(root):
    world(root)
    forget.page(Vault(root), "proof")
    c = Keepfold(Vault(root))
    c.over_mcp = c.app_clicks = True  # Review's view: it must see the page to Keep or Retire it
    assert surfaces(c) == {"find": True, "recall": True, "read": True, "prime": True}
    c = Keepfold(Vault(root))  # in-process (the CLI, the owner): no MCP client at all
    assert surfaces(c)["read"] is True


def test_a_keep_brings_back_a_lesson_withheld_by_rule_a(root):
    world(root)
    hurt(root, "zxq-lesson", 2)
    assert not any(surfaces(server(root)).values())
    EventLog(Vault(root)).append(
        session="cli",
        kind="change",
        source="tutor",
        fields={"payload": {"change": keep(1, "zxq-lesson")["payload"]["change"]}},
    )
    assert all(surfaces(server(root)).values())


def test_an_owner_edit_that_drops_the_forgotten_link_brings_it_back(root):
    world(root)
    c = server(root)  # one core across the change: the memo must see the page change
    forget.page(Vault(root), "proof")
    assert not any(surfaces(c).values())
    note(
        root,
        "notes/zxq-lesson.md",
        f"title: {WORD} routine\nkind: note\ntags: [playbook]\n",
        f"# L\n\n## Cue\nWhen the {WORD} routine starts.\n\n## Evidence\nthe owner's say-so\n",
    )
    assert all(surfaces(c).values())


def test_the_lesson_part_is_memoized_on_the_log_and_the_pages(root, monkeypatch):
    world(root)
    real, runs = lesson_health.withheld, []
    monkeypatch.setattr(lesson_health, "withheld", lambda *a, **k: runs.append(1) or real(*a, **k))
    c = server(root)
    call(c, "keepfold_find", query=WORD)
    first = len(runs)
    assert first >= 1
    call(c, "keepfold_find", query=WORD)
    call(c, "keepfold_find", query="proof")
    assert len(runs) == first  # nothing changed: a dict lookup, no fold
    EventLog(Vault(root)).append(
        session="cli",
        kind="log",
        source="external",
        fields={"payload": {"kind": "journal", "text": "a new event"}},
    )
    call(c, "keepfold_find", query=WORD)
    assert len(runs) == first + 1  # the log moved
    call(c, "keepfold_find", query=WORD)
    assert len(runs) == first + 1
    note(root, "notes/other.md", "title: Other\nkind: note\n", "# Other\n\nx")
    call(c, "keepfold_find", query=WORD)
    assert len(runs) == first + 2  # a page changed
