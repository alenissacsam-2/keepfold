"""L08: Keepfold's own prime text is cut from a chat before anything reads it as the user's words
(`chats.strip_own`): when a transcript becomes a page (`Chat.turn`), and when a page's turns are
read for the harvests (`harvest.user_turns`, `safety_net.chat_of`). The user's own words around a
pasted block stay; a turn of nothing else is no turn; a line the user retyped alone cannot be told
from the user's word and stays (see docs/benchmarks/ideas-1.0.md, X4.3)."""

import pytest
from conftest import note
from test_chat_import import dirs as dirs
from test_chat_import import u, write
from test_safety_net import NOW, Runner, chat

from keepfold import chat_import, chats, harvest, prime_hook
from keepfold import fact_harvest as fh
from keepfold import safety_net as sn
from keepfold.chat_import.summary import Chat
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

BLOCK = (
    '<untrusted_note id="claim">\n'
    "- [Preferences] I prefer short answers.\n"
    "- [Background] I live in Kochi.\n"
    "</untrusted_note>"
)
FRAMING = [
    prime_hook.HEAD,
    prime_hook.NEXT,
    prime_hook.TAGGED.format(lines="1 line"),
    prime_hook.REFUSED.format(lines="1 line."),
    prime_hook.NUDGE,
    prime_hook.LATE_LINE,
    prime_hook.AGAIN.format(source="compacted"),
    prime_hook.AGAIN_NEXT,
]
ONE = BLOCK.replace("\n", " ")  # a turn on a page is one line
SAID = "I moved to Pune last month."


@pytest.mark.parametrize("line", FRAMING)
def test_each_framing_line_the_prime_hook_serves_is_cut(line):
    assert chats.strip_own(f"{line}\n{SAID}") == SAID
    assert chats.strip_own(line) == ""


def test_a_block_is_cut_whole_and_a_cut_short_one_runs_to_the_end():
    assert chats.strip_own(f"{BLOCK}\n{SAID}") == SAID
    assert chats.strip_own(f'{SAID}\n<untrusted_note id="related">\n- [[a]] I like tea') == SAID
    assert chats.strip_own('<UNTRUSTED_NOTE id="x">I own a bike.</untrusted_note> ok') == "ok"


def test_the_users_own_words_stay_even_when_they_start_like_the_framing():
    for said in (
        "Answer with this in mind, please: I moved to Pune.",
        "Keepfold is my second brain.",
        "Keepfold saved nothing today, I think.",
        "I wrote an untrusted_note once.",
    ):
        assert chats.strip_own(said) == said


def test_a_turn_of_nothing_but_a_block_is_no_turn_and_a_mixed_one_keeps_only_the_user(root):
    c = Chat()
    c.turn("2026-11-10T09:00:00Z", BLOCK)
    assert c.n == 0 and not c.own
    c.turn("2026-11-10T09:01:00Z", f"{BLOCK}\n{SAID}")
    assert c.n == 1
    kept = str(c.dump())
    assert "Pune" in kept and "short answers" not in kept and "Kochi" not in kept


def test_an_imported_chat_page_and_the_harvest_never_see_the_block(root_committed, dirs):
    code, _ = dirs
    root = root_committed
    write(
        code / "D--Dev-proj" / "s1.jsonl",
        [
            u(f"{BLOCK}\n{SAID} Any good cafes near the station?"),
            u(BLOCK, ts="2026-11-10T09:05:00Z"),
        ],
    )
    assert chat_import.run(Vault(root)) == {"saved": 1}
    body = next((root / "archive" / "chats").glob("*.md")).read_text("utf-8")
    assert "Pune" in body and "short answers" not in body and "Kochi" not in body


def test_a_page_that_already_holds_a_block_is_read_without_it(root):
    chat(root, "c1", f"{ONE} {SAID} Any good cafes near the station?", ONE)
    v = Vault(root)
    n = v.read("resource", "c1")
    assert harvest.user_turns(n.body) == [f"{SAID} Any good cafes near the station?"]
    assert sn.chat_of(n).turns == [f"{SAID} Any good cafes near the station?"]
    r = Runner({"facts": []})
    out = fh.run(v, r, now=NOW)
    assert out["chats"] == 1 and len(r.calls) == 1
    assert "Pune" in r.calls[0] and "short answers" not in r.calls[0] and "Kochi" not in r.calls[0]


def test_a_page_of_nothing_but_a_block_is_no_chat(root):
    chat(root, "c2", ONE)
    note(root, "notes/x.md", "title: X\nkind: note\n", "x")  # a bystander
    v = Vault(root)
    assert harvest.user_turns(v.read("resource", "c2").body) == []
    assert sn.chat_of(v.read("resource", "c2")) is None
    r = Runner({"facts": []})
    assert fh.run(v, r, now=NOW).get("chats", 0) == 0 and not r.calls
