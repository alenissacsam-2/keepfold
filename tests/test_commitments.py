"""The goal evidence board and the said-versus-did rows (keepfold.goal_board, keepfold.said_did):
pure folds over synthetic events and notes, and Home serving them. Made-up data only."""

import json
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace as NS

from keepfold import goal_board, said_did
from keepfold.home import HomeCache
from keepfold.vault import Vault

FIXTURES = Path(__file__).parent / "fixtures"
TODAY = "2026-11-13"
NOW = datetime(2026, 11, 13, 12, 0, tzinfo=UTC)


def _day(back: int) -> str:
    return (datetime.fromisoformat(TODAY) - timedelta(days=back)).date().isoformat()


def _touch(back, *ids):
    return {"kind": "log", "day": _day(back), "payload": {"kind": "touch", "ids": list(ids)}}


def _grade(back, concept, verdict="correct"):
    return {"kind": "grade", "day": _day(back), "object": f"concept:{concept}", "verdict": verdict}


def _tick(back, page):
    return {
        "kind": "change",
        "day": _day(back),
        "payload": {"change": {"op": "check_item", "id": page}},
    }


def _vault(**kinds):
    notes = {k: [NS(id=i, kind=k, fields=f, body=b) for i, f, b in v] for k, v in kinds.items()}
    return NS(iter_notes=lambda kind: iter(notes.get(kind, [])))


GOALS = """# Goals
## Now
- Pass the OS exam [[paging]] [[scheduling]] ^c-aaaaa
- Get fit ^c-bbbbb
- Old plan [[paging]] (until 2026-01-01) ^c-ccccc
## Past
- Done thing [[paging]] ^c-ddddd
"""


def test_board_counts_window_moves_on_linked_pages():
    evs = [
        _touch(1, "paging"),
        _grade(3, "paging"),
        _tick(5, "scheduling"),
        _touch(20, "paging"),
        _grade(2, "paging", "wrong"),
        _touch(1, "other"),
    ]
    a, b = goal_board.board(GOALS, evs, TODAY)  # the expired and the Past lines are out
    assert (a["id"], b["id"]) == ("c-aaaaa", "c-bbbbb")
    assert a["kinds"] == {"touched": 1, "passed": 1, "step": 1}
    assert a["notes"] == [{"id": "paging", "n": 2}, {"id": "scheduling", "n": 1}]
    assert a["last"] == _day(1) and a["links"] == ["paging", "scheduling"]
    assert b["links"] == [] and b["notes"] == [] and b["last"] is None


def test_board_last_looks_past_the_window_and_text_is_plain():
    (a,) = goal_board.board(
        "## Now\n- [x](http://e.com) win [[paging]] ^c-aaaaa\n", [_touch(30, "paging")], TODAY
    )
    assert a["notes"] == [] and a["last"] == _day(30)
    assert "http" not in a["text"] and "[[" not in a["text"]


def test_board_is_empty_without_a_goals_page():
    assert goal_board.board("", [_touch(1, "paging")], TODAY) == []


def test_said_did_plan_days_loops_and_decisions():
    v = _vault(
        track=[
            ("t1", {"title": "OS", "days_per_week": 5}, "- [ ] [[paging]]\n"),
            ("t2", {"title": "No days"}, ""),
            ("t3", {"title": "Bad", "days_per_week": 9}, ""),
        ],
        loop=[
            ("l1", {"due": _day(3), "status": "done"}, ""),
            ("l2", {"due": _day(2), "status": "open"}, ""),
            ("l3", {"due": _day(2), "status": "dropped"}, ""),
            ("l4", {"due": _day(40), "status": "open"}, ""),
            ("l5", {"due": _day(-5), "status": "open"}, ""),
        ],
        decision=[
            ("d1", {"status": "accepted", "date": _day(25)}, "## Outcome\nWent well\n"),
            ("d2", {"status": "accepted", "date": _day(24)}, "## Outcome\n"),
            ("d3", {"status": "proposed", "date": _day(25)}, ""),
        ],
    )
    evs = [
        _touch(0, "paging"),
        _touch(0, "t1"),
        _grade(2, "paging"),
        _tick(4, "t1"),
        _touch(9, "paging"),
    ]
    rows = said_did.fold(v, evs, TODAY)
    assert [(r["kind"], r["said"], r["did"]) for r in rows] == [
        ("plan", 5, 3),
        ("loops", 2, 1),
        ("decisions", 2, 1),
    ]
    assert rows[0]["id"] == "t1" and rows[0]["title"] == "OS"


def test_said_did_has_no_rows_when_nothing_was_said():
    assert said_did.fold(_vault(), [], TODAY) == []


def test_home_serves_both(tmp_path):
    root = tmp_path / "vault"
    shutil.copytree(FIXTURES / "vault_mini", root)
    (root / ".keepfold").mkdir()
    (root / "me").mkdir(exist_ok=True)
    (root / "me" / "goals.md").write_bytes(
        b"---\nid: goals\n---\n# Goals\n## Now\n- Learn arrays [[arrays-basics]] ^c-xxxxx\n"
    )
    home = HomeCache(Vault(root), clock=lambda: NOW).get()
    assert [g["id"] for g in home["goal_board"]] == ["c-xxxxx"]
    assert home["said_did"] == []
    json.dumps(home["goal_board"])
