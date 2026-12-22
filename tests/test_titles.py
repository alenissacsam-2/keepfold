"""`titles.display_title`: the title the UI shows, cleaned at display time (no note changes)."""

from types import SimpleNamespace

import pytest

from keepfold.dashboard.rows import _title
from keepfold.titles import FILES_LABEL, display_title


@pytest.mark.parametrize(
    ("raw", "shown"),
    [
        ("How does BFS work? token [redacted]", "How does BFS work?"),
        ("Explain Dijkstra. My key is [redacted]", "Explain Dijkstra"),
        ("Why does the [redacted] fail", "Why does the fail"),
        ("What is a heap?", "What is a heap?"),
        ("Plan my week:", "Plan my week"),
        ("Gemini CLI chat 2026-12-21", "Gemini CLI chat 2026-12-21"),
        ("Binary search\nthe second line", "Binary search"),
        ("\n\nFirst real line", "First real line"),
        ("See [the docs](https://x.example) now", "See the docs now"),
    ],
)
def test_the_title_loses_its_mask_label_and_trailing_mark(raw, shown):
    assert display_title(raw) == shown


def test_a_title_that_is_only_a_mask_gives_the_fallback():
    assert display_title("my password is [redacted]", fallback="chat-1") == "chat-1"
    assert display_title("   ", fallback="chat-1") == "chat-1"


def test_an_extraction_label_becomes_the_first_words_said_or_the_codex_line():
    body = "# t\n\n### 10:00\n**Me:** \n\n- fix the loop in main.py please\n"
    assert display_title("Files mentioned by the user:", body) == "fix the loop in main.py please"
    assert display_title("Files mentioned by the user:") == FILES_LABEL
    assert display_title("Files mentioned by the user:", "no turns here") == FILES_LABEL


def test_a_long_title_is_cut_at_a_word_and_never_inside_a_bracket():
    long = "Explain how a heap keeps its smallest item on top (a min-heap, as in " + "word " * 30
    out = display_title(long)
    assert out.endswith("…") and len(out) <= 121
    assert "(" not in out and not out.endswith(" …")
    assert display_title("a" * 200).endswith("…")


def test_a_title_the_importer_cut_loses_its_part_word_and_open_bracket():
    assert display_title("What does the user (alen_is…") == "What does the user…"
    assert display_title("Plan the whole week of reading…") == "Plan the whole week of…"


def test_a_mask_never_survives_in_a_title_and_the_note_is_not_touched():
    note = SimpleNamespace(
        kind="resource",
        id="chat-1",
        fields={"title": "How does BFS work? token [redacted]"},
        body="x",
    )
    assert _title(note) == "How does BFS work?"
    assert note.fields["title"].endswith("[redacted]")  # the stored title stays as it was


def test_a_note_without_a_title_keeps_its_id():
    note = SimpleNamespace(kind="resource", id="calendar-2026-11", fields={}, body="")
    assert _title(note) == "calendar-2026-11"
