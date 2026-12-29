"""The familiarity gate of keepfold_prime (H K1): no Related block when no page stands out, a
"New ground" line and a sooner save reminder when the brain has little on the subject."""

import re

import anyio
import numpy as np
import pytest
from conftest import note
from mcp import Client
from mcp.types import Implementation

from keepfold import delta, semantic
from keepfold.mcp_server import Keepfold, build_server
from keepfold.semantic import familiarity, fusion_table
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

MODEL = "BAAI/bge-small-en-v1.5"  # the model a test embedder is read as (fusion_table._model_name)
CUTS = {"peak": 0.05, "fam": 0.75}
WORDS = {  # each word one axis, but "zephyr": between the first two (cosine 0.70 and 0.71)
    "alpha": (1, 0, 0, 0),
    "beta": (0, 1, 0, 0),
    "gamma": (0, 0, 1, 0),
    "delta": (0, 0, 0, 1),
    "zephyr": (0.70, 0.714, 0, 0),
}
FIVE_WORDS = "ridge dune estuary harbor"  # content words no page holds: only the cosine speaks


class Axes:
    """A text is the sum of the vectors of its words; a word not in WORDS weighs nothing."""

    model = MODEL

    def __call__(self, texts):
        out = np.zeros((len(texts), 4), dtype=np.float32)
        for k, text in enumerate(texts):
            for w in re.findall(r"\w+", text.lower()):
                out[k] += WORDS.get(w, 0)
        return out


@pytest.fixture
def cuts(monkeypatch):
    monkeypatch.setitem(fusion_table.FUSION, MODEL, fusion_table.FUSION[MODEL]._replace(**CUTS))
    monkeypatch.setattr(semantic, "_embedder", Axes())


def brain(root, pages: dict[str, str]) -> Keepfold:
    """A vault with one note per `pages` item (id -> the one word its text holds)."""
    for i, word in pages.items():
        note(root, f"notes/{i}.md", f"title: {i}\n", f"# {i}\n\nA page on {word}.")
    return Keepfold(Vault(root))


SPREAD = {"p-alpha": "alpha", "p-beta": "beta", "p-gamma": "gamma", "p-delta": "delta"} | {
    f"p-pad-{n}": "pad" for n in range(4)
}


def related(out: dict) -> str:
    return (
        out["context"].split("## Related\n", 1)[1].split("\n\n## ", 1)[0]
        if "## Related" in out["context"]
        else ""
    )


def test_a_familiar_prompt_is_served_as_before(root, cuts):
    out = brain(root, SPREAD).keepfold_prime(f"alpha {FIVE_WORDS}")
    assert "[[p-alpha]]" in related(out)
    assert "New ground" not in out["next"]


def test_a_prompt_that_no_page_stands_out_for_gets_no_related_and_no_new_ground(root, cuts):
    flat = {f"p-alpha-{n}": "alpha" for n in range(6)}  # six pages as close as each other
    out = brain(root, flat).keepfold_prime(f"alpha {FIVE_WORDS}")
    assert "## Related" not in out["context"] and "New ground" not in out["next"]


def test_a_new_subject_gets_the_new_ground_line_and_no_related(root, cuts):
    out = brain(root, SPREAD).keepfold_prime(f"zephyr {FIVE_WORDS}")  # nearest page: cosine 0.71
    assert "## Related" not in out["context"]
    assert (
        "New ground: little in the brain on this. Save what you teach (keepfold_log taught) "
        "and propose a topic." in out["next"]
    )


def test_a_keyword_hit_is_a_second_vote_that_the_brain_has_something(root, cuts):
    k = brain(root, SPREAD)
    note(root, "notes/coast.md", "title: Coast\n", "# Coast\n\nThe ridge, dune and estuary.")
    out = k.keepfold_prime(f"zephyr {FIVE_WORDS}")  # a page holds 3 of the 5 words: a keyword hit
    assert "New ground" not in out["next"]


def test_a_short_prompt_is_never_gated(root, cuts):
    out = brain(root, SPREAD).keepfold_prime("zephyr")  # one content word, cosine 0.71 < fam
    assert "[[p-beta]]" in related(out) and "New ground" not in out["next"]


def test_a_three_word_new_subject_is_gated_a_two_word_one_is_not(root, cuts):
    k = brain(root, SPREAD)
    assert "## Related" not in k.keepfold_prime("zephyr ridge dune")["context"]  # 3 content words
    assert "[[p-beta]]" in related(k.keepfold_prime("zephyr ridge"))  # 2: still never gated


def test_a_model_with_no_cuts_serves_as_before(root, monkeypatch):
    monkeypatch.setitem(fusion_table.FUSION, MODEL, fusion_table.FUSION[MODEL]._replace(peak=None))
    monkeypatch.setattr(semantic, "_embedder", Axes())
    out = brain(root, SPREAD).keepfold_prime(f"zephyr {FIVE_WORDS}")
    assert "[[p-beta]]" in related(out) and "New ground" not in out["next"]


def test_a_question_in_another_script_is_not_gated(root, cuts):
    k = brain(root, SPREAD)
    k._refresh_index()
    embed = semantic.embedder_at(root)
    assert familiarity.signals(k.index, embed, "यह एक नया विषय है जिसके बारे में मुझे कुछ नहीं पता") is None


def test_the_save_reminder_comes_every_third_turn_on_new_ground():
    assert [t for t in range(1, 10) if delta.nudge(t, encode=True)] == [3, 6, 9]
    assert [t for t in range(1, 17) if delta.nudge(t)] == [8, 16]


def _third_turn_next(root, prompt: str) -> str:
    """The `next` of the second chat_turn call, the chat's third user turn."""
    server = build_server(Vault(root))
    got = {}

    async def main():
        async with Client(server, client_info=Implementation(name="claude-ai", version="1")) as c:
            chat = (await c.call_tool("keepfold_prime", {"prompt": prompt})).structured_content[
                "chat"
            ]
            for n in (2, 3):
                r = await c.call_tool(
                    "keepfold_log",
                    {
                        "kind": "chat_turn",
                        "payload": {"chat": chat, "user": f"turn {n}", "gist": "ok"},
                    },
                )
                got["next"] = r.structured_content["next"]

    anyio.run(main)
    return got["next"]


def test_a_chat_primed_on_new_ground_is_reminded_on_its_third_turn(root, cuts):
    brain(root, SPREAD)
    assert "Anything since turn" in _third_turn_next(root, f"zephyr {FIVE_WORDS}")
    assert "Anything since turn" not in _third_turn_next(root, f"alpha {FIVE_WORDS}")


def test_an_embedder_that_names_no_model_is_never_gated(root, cuts):
    class Unnamed(Axes):
        model = None

    semantic._embedder = Unnamed()  # `cuts` put the named one back after the test
    out = brain(root, SPREAD).keepfold_prime(f"zephyr {FIVE_WORDS}")
    assert "[[p-beta]]" in related(out) and "New ground" not in out["next"]
