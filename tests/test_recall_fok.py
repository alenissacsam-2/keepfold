"""keepfold_recall's feeling of knowing (H K1b): a weak answer says whether the brain probably holds
something, with clues from page metadata only."""

import pytest
from conftest import note

from keepfold import semantic
from keepfold.mcp_server import Keepfold
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

HUB = 'title: Infra\nkind: note\nnote_type: structure\ntags: ["topic"]\n'


@pytest.fixture
def brain(root, monkeypatch):
    monkeypatch.setattr(semantic, "_embedder", None)  # keyword hits only
    note(root, "notes/topic-infra.md", HUB, "# Infra\n\nWhat I know about infra.")
    note(
        root,
        "notes/infra-plan.md",
        'title: Infra plan\ndate: 2026-03-04\nrelated: ["[[topic-infra]]"]\n',
        "# Infra plan\n\nKubernetes ingress behind a tailscale funnel.",
    )
    note(
        root,
        "resources/chat-2026-03-09-a1.md",
        "title: Funnel chat\nkind: resource\nresource_type: other\nstatus: reference\n"
        'related: ["[[topic-infra]]"]\ndate: 2026-03-09\n',
        "# Funnel chat\n\nTimeline: [[2026-03-09]] · Source: Claude · Date: 2026-03-09 · My turns"
        " only\n\n**Me:** kubernetes and tailscale again\n",
    )
    note(root, "notes/secret.md", "title: Secret\nprivate: true\n", "# Secret\n\nSapphire vault.")
    return Keepfold(Vault(root))


def test_two_rare_words_in_a_page_are_likely_with_clues(brain):
    out = brain.keepfold_recall("kubernetes tailscale zeppelin quokkas pelican")
    assert out["fok"]["level"] == "likely"
    clues = out["fok"]["clues"]
    assert (
        clues["when"] == "2026-03"
        and clues["app"] == ["Claude"]
        and clues["hub"] == ["topic-infra"]
    )
    assert set(clues["words"]) == {"kubernetes", "tailscale"}


def test_one_rare_word_is_weak(brain):
    out = brain.keepfold_recall("kubernetes zeppelin quokkas")
    assert out["fok"]["level"] == "weak" and out["fok"]["clues"]["words"] == ["kubernetes"]


def test_no_word_in_any_page_is_none_with_no_clues(brain):
    out = brain.keepfold_recall("zeppelin quokkas pelican")
    assert out["fok"] == {"level": "none", "clues": {}}


def test_a_page_the_caller_may_not_see_leaves_no_clue(brain):
    assert brain.keepfold_recall("sapphire zeppelin")["fok"] == {"level": "none", "clues": {}}


def test_a_good_answer_has_no_fok(brain):
    assert "fok" not in brain.keepfold_recall("kubernetes tailscale funnel")


def test_clues_are_metadata_never_note_text(brain):
    flat = str(brain.keepfold_recall("kubernetes tailscale zeppelin quokkas pelican")["fok"])
    assert "ingress" not in flat and "funnel" not in flat
