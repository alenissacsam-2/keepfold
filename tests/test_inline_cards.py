"""Inline flashcards in concept pages (`Q :: A`, `Q ::: A`, `{{c1::cloze}}`): the parser's edge
cases, stable ids, and the cards reaching the Study review. Made-up vaults only."""

import shutil
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from test_study_review import LONG_AGO, _event

from keepfold import study_review
from keepfold.events import EventLog
from keepfold.inline_cards import parse
from keepfold.vault import Vault

FIXTURES = Path(__file__).parent / "fixtures"


def qa(body: str) -> list[tuple[str, str]]:
    return [(c.question, c.answer) for c in parse("n", body)]


def test_pair_and_reversible_pair():
    assert qa("What is a stack? :: LIFO") == [("What is a stack?", "LIFO")]
    assert qa("- Stack ::: LIFO") == [("Stack", "LIFO"), ("LIFO", "Stack")]


def test_not_cards():
    body = "\n".join(
        [
            "See http://example.com/x for more",
            "Use std::vector here",
            r"Path C:\dir::file",
            "a::b",
            "Empty answer ::  ",
            ":: no question",
            "Code `Q :: A` inline",
            "```",
            "Q :: A in a fence",
            "{{c1::hidden}} in a fence",
            "```",
            "~~~",
            "Q2 :: A2",
            "~~~",
        ]
    )
    assert qa(body) == []


def test_cloze_with_hint_and_several_clozes():
    assert qa("The {{c1::heap::a tree}} is used by {{c2::Dijkstra}}.") == [
        ("The [a tree] is used by Dijkstra.", "heap"),
        ("The heap is used by [...].", "Dijkstra"),
    ]
    assert qa("{{c1::a}} and {{c1::b}} and {{c2::c}}") == [
        ("[...] and [...] and c", "a, b"),
        ("a and b and [...]", "c"),
    ]


def test_ids_are_stable_across_edits_elsewhere_and_change_with_the_line():
    ids = lambda b: {c.question: c.id for c in parse("note1", b)}  # noqa: E731
    a = ids("intro\nQ1 :: A1\nQ2 :: A2")
    b = ids("a new intro line\nmore\nQ1 :: A1\nQ2 :: A2 edited")
    assert a["Q1"] == b["Q1"] and a["Q1"].startswith("note1.")
    assert "Q2" in a and "Q2" in b and a["Q2"] != b["Q2"]
    assert len(parse("n", "Q :: A\nQ :: A")) == 1  # a repeated line is one card


def test_parsing_a_thousand_notes_is_cheap():
    body = "\n".join(["Plain prose about arrays and pointers. " * 3] * 30 + ["Q :: A"])
    t = time.process_time()  # CPU time: a loaded box does not count
    for i in range(1000):
        parse(f"n{i}", body)
    assert time.process_time() - t < 2


def _vault(tmp_path, page: str) -> Path:
    r = tmp_path / "vault"
    shutil.copytree(FIXTURES / "vault_mini", r)
    (r / ".keepfold").mkdir()
    p = r / "concepts" / "arrays-basics.md"
    p.write_text(p.read_text(encoding="utf-8") + page, encoding="utf-8", newline="\n")
    _event(EventLog(Vault(r)), "grade", "arrays-basics", LONG_AGO, verdict="wrong")
    return r


def test_cards_reach_the_review_and_rotate_by_last_grade(tmp_path):
    r = _vault(tmp_path, "\nWhat is O(1) access? :: Index math\nA {{c1::stack}} is LIFO\n")
    v, now = Vault(r), datetime.now(UTC)
    asked = study_review.asks(v)
    first = asked["arrays-basics"]
    assert (first["question"], first["answer_key"]) == ("What is O(1) access?", "Index math")
    (card,) = study_review.queue(v, now)["cards"]
    assert card["question"] == "What is O(1) access?" and card["answer"] == "Index math"
    assert card["card"].startswith("arrays-basics.")
    # grading that question makes the other card the next one offered
    _event(
        EventLog(v),
        "grade",
        "arrays-basics",
        LONG_AGO - timedelta(days=1),
        verdict="correct",
        question="What is O(1) access?",
    )
    assert study_review.asks(v)["arrays-basics"]["question"] == "A [...] is LIFO"
