"""S17 B2: `keepfold_recall` serves the user's standing needs (keepfold.needs) beside the hits
when the query asks the assistant to act or choose; a lookup and check mode get none."""

from datetime import UTC, datetime

import pytest
from conftest import FakeEmbed, note

from keepfold import needs, semantic
from keepfold.mcp_server import Keepfold
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

NEED = "I am allergic to latex."


def chat(day, text):
    return (
        f"# Chat\n\nTimeline: · Source: Claude · Date: {day} · My turns only\n\n"
        f"### {day} 09:30\n**Me:** {text}\n"
    )


def _server(root, role="owner"):
    c = Keepfold(Vault(root), role)
    c.sessions._now = lambda: datetime(2026, 7, 1, 12, tzinfo=UTC)
    return c


@pytest.fixture
def vault(root, monkeypatch):
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    note(
        root,
        "resources/chat-2026-06-01-latex.md",
        "title: Latex gloves\nkind: resource\n",
        chat("2026-06-01", NEED),
    )
    note(
        root,
        "resources/chat-2026-06-10-clinic.md",
        "title: Clinic visit\nkind: resource\n",
        chat("2026-06-10", "The nearby clinic opens at nine."),
    )
    return root


def test_a_request_gets_the_users_standing_needs_beside_the_hits(vault, monkeypatch):
    got = _server(vault).keepfold_recall("which clinic is nearby?")
    assert "- [[chat-2026-06-01-latex]] (2026-06-01) I am allergic to latex." in got["needs"]
    monkeypatch.setattr(needs, "request", lambda _q: False)  # the block off
    off = _server(vault).keepfold_recall("which clinic is nearby?")
    assert "needs" not in off
    assert got["hits"] == off["hits"]
    assert got["text"] == off["text"]


def test_a_lookup_gets_no_needs_block(vault):
    assert "needs" not in _server(vault).keepfold_recall("what did I say about clinics?")


def test_check_mode_never_adds_needs(vault):
    assert "needs" not in _server(vault).keepfold_recall("which clinic is nearby?", check=True)


def test_needs_from_a_withheld_page_stay_out(vault):
    note(
        vault,
        "resources/chat-2026-06-20-vegan.md",
        "title: Diet\nkind: resource\nprivate: true\n",
        chat("2026-06-20", "I am vegan."),
    )
    note(vault, "me/health.md", "title: Health\nkind: me\nshare: self\n", "- I use a wheelchair.\n")
    owner = _server(vault).keepfold_recall("which clinic is nearby?")["needs"]
    assert "vegan" not in owner  # private page, for anyone
    assert "wheelchair" in owner
    reader = _server(vault, "reader").keepfold_recall("which clinic is nearby?")["needs"]
    assert "wheelchair" not in reader and "vegan" not in reader  # me/ page not shared with work
    assert "latex" in reader


def test_the_needs_text_is_wrapped_untrusted(vault):
    block = _server(vault).keepfold_recall("which clinic is nearby?")["needs"]
    assert block.startswith('<untrusted_note id="needs">\n')
    assert block.endswith("</untrusted_note>")


def test_the_default_voice_page_takes_no_need_slot(vault):
    for i, line in enumerate(
        [
            "I use a wheelchair.",
            "I am vegan.",
            "My budget is 500 dollars.",
            "Nothing can happen before 19th of July, my exams run until then.",
        ]
    ):
        note(
            vault,
            f"resources/chat-2026-06-{11 + i}-n.md",
            "title: N\nkind: resource\n",
            chat(f"2026-06-{11 + i}", line),
        )
    note(
        vault,
        "me/voice.md",
        "title: How I write\nkind: me\n",
        "Style rules per audience: one `## <audience>` section each (professor, friend, "
        'people/<slug>), e.g. `- Formal greeting, at most 5 sentences, signs "Regards"`.',
    )
    block = _server(vault).keepfold_recall("which clinic is nearby?")["needs"]
    assert "Style rules" not in block
    assert block.count("\n- [[") == 5  # latex, wheelchair, vegan, budget, July
    assert "19th of July" in block
