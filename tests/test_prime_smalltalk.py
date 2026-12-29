"""keepfold_prime and small talk: a greeting, an ack or a question the vault does not hold gets
no Related pages (a chat titled like the greeting, a journal day with its words, are echoes)."""

import re

import pytest
from conftest import FakeEmbed, note

from keepfold import semantic
from keepfold.mcp_server import Keepfold
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

SMALL_TALK = ["hi", "hello there", "thanks a lot", "hey, how are you doing today", "good morning"]
ABSENT = [
    "what's the capital of Peru",
    "tell me a joke about penguins",
    "who won the cricket final",
]
TOPIC = ["explain binary search trees", "how does database indexing work"]


def chat(root, name, text, day="2026-03-01"):
    tl = f"Timeline: [[2026-03-01]] · Source: Claude · Date: {day} · My turns only"
    note(
        root,
        f"resources/{name}.md",
        f"title: {name}\nkind: resource\n",
        f"# {name}\n\n{tl}\n\n**Me:** {text}",
    )


def build(root) -> Keepfold:
    for n, t in [
        ("hi", "hi there, hello"),
        ("thanks", "thanks a lot, thank you"),
        ("hello there", "hello there, how are you"),
        ("good morning", "good morning, how are you doing today"),
        ("capital cities", "what is the capital of peru, i guess lima"),
        ("penguin jokes", "tell me a joke about penguins"),
        ("sports chat", "who won the final, tell me"),
    ]:
        chat(root, n, t)
    for d, t in [("2026-03-02", "hello, thanks, how are you doing today"), ("2026-03-03", "hi")]:
        note(root, f"journal/{d}.md", f"title: {d}\nkind: journal\n", f"# {d}\n\n{t}")
    note(
        root,
        "notes/bst.md",
        "title: Binary search trees\n",
        "# Binary search trees\n\nA BST keeps keys ordered; lookup is O(log n).",
    )
    note(
        root,
        "notes/db.md",
        "title: Database indexing\n",
        "# Database indexing\n\nA B-tree index speeds up lookups in a database.",
    )
    return Keepfold(Vault(root))


def related(out: dict) -> list[str]:
    m = re.search(
        r'## Related\n<untrusted_note id="related">\n(.*?)</untrusted_note>',
        out["context"],
        re.DOTALL,
    )
    return re.findall(r"^- \[\[([^\]]+)\]\]", m[1], re.MULTILINE) if m else []


@pytest.fixture
def core(root, monkeypatch):
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    return build(root)


@pytest.mark.parametrize("prompt", SMALL_TALK + ABSENT)
def test_no_topic_prompt_carries_no_related(core, prompt):
    assert related(core.keepfold_prime(prompt)) == []


@pytest.mark.parametrize("prompt", TOPIC)
def test_topic_prompt_still_carries_its_page(core, prompt):
    assert related(core.keepfold_prime(prompt))
