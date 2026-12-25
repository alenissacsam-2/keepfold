"""A playbook that cites a chat page the owner forgot is withheld (FORGOTTEN) and never served
to an AI app, in the classic vault (archive/chats/) and in a rooms vault (8-episodes/chats/)."""

import pytest
from conftest import note
from rooms_util import move_to_rooms
from test_lesson_health import call, server

from keepfold import forget, lesson_health
from keepfold.events import EventLog
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

ASK = "how do I send the Zxqword status"


@pytest.mark.parametrize("rooms", [False, True], ids=["classic", "rooms"])
def test_a_playbook_on_a_forgotten_chat_is_withheld_in_both_layouts(root, rooms):
    v = Vault(root)
    if rooms:
        move_to_rooms(v)
    assert v.chat_home().startswith("8-episodes" if rooms else "archive")
    note(
        root, f"{v.chat_home()}/chat-x.md", "title: A chat\nkind: resource\n", "# A chat\n\nZqfacts"
    )
    v.create_note(
        "note",
        "pb-1",
        {"title": "Zxqword status", "kind": "note", "tags": ["playbook"], "summary": "Do it."},
        "# Zxqword status\n\n## Cue\n\nsend the Zxqword status\n\n## Steps\n\n- Do it.\n\n"
        "## Evidence\n\n- [[chat-x]]\n",
    )

    def withheld():
        return lesson_health.withheld(v, EventLog(v).iter_events(), "")

    def served():
        return "pb-1" in call(server(root), "keepfold_prime", prompt=ASK)["context"]

    assert withheld() == {} and served()

    forget.page(v, "chat-x")

    assert withheld() == {"pb-1": lesson_health.FORGOTTEN}
    assert not served()
