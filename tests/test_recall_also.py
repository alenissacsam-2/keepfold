"""L17: `keepfold_recall(also=...)`: other phrasings of the question, each searched, a page keeps
its best score. No `also` is today's call."""

from __future__ import annotations

import pytest
from test_fact_dates import NEW, OLD, World

from keepfold.tools.read import recall as r
from keepfold.vault import VaultError

pytestmark = pytest.mark.usefixtures("home", "relayed_yes_counts")


def fake_search(index, text, limit, *a, **kw):
    pages = {"q": [("a", 0.5), ("b", 0.4)], "en": [("b", 0.9), ("c", 0.3)]}[text]
    return [{"id": i, "score": s} for i, s in pages][:limit], f"notice {text}"


def test_no_also_is_the_search_itself():
    assert r._with_also(fake_search, []) is fake_search


def test_a_page_keeps_its_best_score_and_the_notice_is_the_questions():
    hits, notice = r._with_also(fake_search, ["en"])(None, "q", 10)
    assert [h["id"] for h in hits] == ["b", "a", "c"] and hits[0]["score"] == 0.9
    assert notice == "notice q"
    assert len(r._with_also(fake_search, ["en"])(None, "q", 2)[0]) == 2


def test_phrasings_are_cleaned_and_bounded():
    assert r._also(None, "q") == []
    assert r._also(" en  x ", "q") == ["en x"]
    assert r._also(["q", "", "a", "a", "b", "c", "d"], "q") == ["a", "b", "c"]
    assert len(r._also(["x" * 999], "q")[0]) == r.ALSO_CHARS
    with pytest.raises(VaultError):
        r._also(7, "q")  # type: ignore[arg-type]


def test_the_tool_takes_also_and_a_check_ignores_it(tmp_path):
    w = World(tmp_path / "vault").at("2026-06-10")
    w.say(OLD)
    base = w("keepfold_recall", query="where do I live")
    same = w("keepfold_recall", query="where do I live", also=["where do I live"])
    assert same["text"] == base["text"]
    w("keepfold_recall", query="where do I live", also=["my home city"])
    w("keepfold_recall", query=NEW, check=True, also=["x"])
