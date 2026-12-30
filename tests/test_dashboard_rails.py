"""The Brain's action rails (dashboard/rails.py): This week, Orphans with a suggested link, Gaps,
Due and the "?" stubs, each a pure fold over the page rows, capped. A private page never shows."""

import time
from datetime import date

import pytest
from _dashboard_helpers import NOW, _note, root  # noqa: F401  (a fixture)

from keepfold import dashboard
from keepfold.dashboard import rails
from keepfold.vault import Vault

DAY = "2026-11-13"


def page(
    pid,
    *,
    kind="note",
    cluster="t1",
    links=(),
    tags=(),
    updated="2026-01-01",
    title=None,
    body="",
    **more,
):
    return {
        "id": pid,
        "kind": kind,
        "cluster": cluster,
        "links": list(links),
        "tags": list(tags),
        "updated": updated,
        "title": title or pid,
        "body": body,
        "source": None,
        **more,
    }


def topic(cid, count):
    return {"id": cid, "title": cid, "kind": "topic", "count": count}


def test_three_notes_linking_an_unwritten_page_make_one_stub():
    pages = [page(f"n{i}", body="see [[missing-page]] and [[n0]]") for i in range(3)]
    got = rails.build(pages, [], [], {p["id"] for p in pages}, DAY)["stubs"]
    assert got == {"n": 1, "rows": [{"id": "missing-page", "n": 3, "by": ["n0", "n1", "n2"]}]}


def test_a_link_cited_once_or_answered_by_any_note_is_no_stub():
    pages = [page("a", body="[[once]] [[hidden-one]]"), page("b", body="[[hidden-one]]")]
    known = {"a", "b", "hidden-one"}  # a private or hidden note exists under that id: not missing
    assert rails.build(pages, [], [], known, DAY)["stubs"] == {"n": 0, "rows": []}


def test_a_page_citing_a_link_twice_counts_once():
    pages = [page("a", body="[[x]] [[x]] [[x]]"), page("b", body="[[x]]")]
    assert rails.build(pages, [], [], {"a", "b"}, DAY)["stubs"]["rows"][0]["n"] == 2


def test_stubs_are_capped_at_thirty_and_ranked_by_citers():
    body = " ".join(f"[[gap-{i:02d}]]" for i in range(40))
    pages = [
        page("a", body=body),
        page("b", body=body + " [[gap-39]]"),
        page("c", body="[[gap-39]]"),
    ]
    got = rails.build(pages, [], [], {"a", "b", "c"}, DAY)["stubs"]
    assert got["n"] == 40 and len(got["rows"]) == rails.STUB_CAP
    assert got["rows"][0]["id"] == "gap-39" and got["rows"][0]["n"] == 3


def test_an_orphan_gets_the_best_matching_page_in_its_topic_as_its_link():
    pages = [
        page("lonely", title="Binary search notes", tags=["search"]),
        page("hub", title="Searching", tags=["search"], links=["other"]),
        page("other", title="Graphs", tags=["graph"]),
        page("far", title="Binary search", tags=["search"], cluster="t2", links=["hub"]),
    ]
    got = rails.build(pages, [], [], set(), DAY)["orphans"]
    assert got == {
        "n": 1,
        "rows": [{"id": "lonely", "to": "hub"}],
    }  # same topic only, a tag beats a word


def test_an_orphan_with_nothing_in_common_gets_no_suggestion_and_chats_are_no_orphans():
    pages = [
        page("lonely", title="Zebra", tags=["x"]),
        page("hub", title="Quantum", tags=["y"], links=["other"]),
        page("other", title="Graphs"),
        page("chat", kind="resource", source="Claude"),
        page("receipt", kind="session"),
    ]
    assert rails.build(pages, [], [], set(), DAY)["orphans"] == {"n": 1, "rows": [{"id": "lonely"}]}


def test_orphan_rows_are_capped_but_counted():
    pages = [page(f"p{i:02d}") for i in range(20)]
    got = rails.build(pages, [], [], set(), DAY)["orphans"]
    assert got["n"] == 20 and len(got["rows"]) == rails.ROWS


def test_this_week_names_the_three_topics_that_turned_most():
    pages = (
        [page(f"a{i}", cluster="a", updated=DAY) for i in range(3)]
        + [page(f"b{i}", cluster="b", updated="2026-11-08") for i in range(2)]
        + [page("c", cluster="c", updated="2026-11-06")]  # seven days ago: out
        + [page("d", cluster="d", updated=DAY, kind="session")]  # a receipt: not a topic turning
        + [page(f"e{i}", cluster="e", updated="2026-11-12") for i in range(1)]
    )
    got = rails.build(pages, [], [], set(), DAY)["week"]
    assert got == [{"c": "a", "n": 3}, {"c": "b", "n": 2}, {"c": "e", "n": 1}]


def test_a_gap_is_two_big_topics_with_a_shared_tag_and_no_link():
    pages = (
        [page(f"a{i}", cluster="a", tags=["memory"]) for i in range(3)]
        + [page(f"b{i}", cluster="b", tags=["Memory"]) for i in range(3)]
        + [page(f"c{i}", cluster="c", tags=["memory"]) for i in range(3)]
        + [page(f"d{i}", cluster="d", tags=["other"]) for i in range(3)]
    )
    pages[0]["links"] = ["c0"]  # a and c are tied already
    clusters = [topic(c, 3) for c in "abcd"] + [topic("small", 2)]
    got = rails.build(pages, clusters, [], set(), DAY)["gaps"]
    assert got == {
        "n": 2,
        "rows": [{"a": "a", "b": "b", "tag": "memory"}, {"a": "b", "b": "c", "tag": "memory"}],
    }


def test_due_lists_shown_concepts_whose_review_has_come_oldest_first():
    pages = [page(c, kind="concept") for c in ("x", "y", "z", "later")] + [page("n")]
    nodes = [
        {"id": "x", "next_due": "2026-11-10"},
        {"id": "y", "next_due": DAY},
        {"id": "z", "next_due": "2026-11-01"},
        {"id": "later", "next_due": "2026-11-14"},
        {"id": "n", "next_due": "2026-01-01"},
        {"id": "gone", "next_due": "2026-01-01"},
    ]
    got = rails.build(pages, [], nodes, set(), DAY)["due"]
    assert got == {"n": 3, "rows": [{"id": "z"}, {"id": "x"}, {"id": "y"}]}


def test_the_folds_are_pure_and_ordered():
    pages = [page(f"p{i}", body="[[w]] [[v]]") for i in range(4)]
    again = [dict(p) for p in pages]
    assert rails.build(pages, [], [], set(), DAY) == rails.build(again[::-1], [], [], set(), DAY)
    assert pages == again  # nothing was changed in the rows


def test_the_home_has_rails_and_a_private_page_is_in_none(root):  # noqa: F811
    _note(
        root,
        "notes",
        "open-one",
        {"title": "Open one", "tags": "[ds]"},
        "## Links\n- [[nowhere-yet]]\n",
    )
    _note(
        root,
        "notes",
        "open-two",
        {"title": "Open two", "tags": "[ds]"},
        "[[nowhere-yet]] and [[secret-note]]",
    )
    _note(root, "notes", "open-three", {"title": "Open three"}, "[[nowhere-yet]]")
    _note(
        root,
        "notes",
        "secret-note",
        {"title": "Secret", "private": "true"},
        "[[nowhere-yet]] [[nowhere-yet]]",
    )
    _note(
        root, "notes", "secret-two", {"title": "Secret two", "private": "true"}, "[[only-private]]"
    )
    data = dashboard.build_data(Vault(root), now=NOW)
    got = data["rails"]
    assert set(got) == {"week", "orphans", "gaps", "due", "stubs"}
    assert got["stubs"]["rows"] == [
        {"id": "nowhere-yet", "n": 3, "by": ["open-one", "open-three", "open-two"]}
    ]
    assert "secret-note" not in str(got) and "only-private" not in str(got)
    assert date.fromisoformat(data["day"])


def test_rails_stay_small_on_a_big_vault():
    pages = [
        page(f"p{i}", body=f"[[s{i % 90}]] [[s{(i + 1) % 90}]]", updated=DAY) for i in range(6000)
    ]
    start = time.process_time()  # CPU time: a loaded box does not count
    got = rails.build(pages, [topic("t1", 6000)], [], set(), DAY)
    assert time.process_time() - start < 3
    assert len(got["stubs"]["rows"]) == rails.STUB_CAP
    assert all(len(got[k]["rows"]) <= rails.ROWS for k in ("orphans", "gaps", "due"))


@pytest.mark.parametrize("bad", ["", None])
def test_a_page_without_a_day_is_never_this_week(bad):
    assert rails.build([page("a", updated=bad)], [], [], set(), DAY)["week"] == []
