"""The shell's Brain page: the cached map read with json, the growth and level facts, the selection
keys, and the picture at 120 by 34. A fake blob in the temp vault; no numpy, no real home."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

from keepfold import planner
from keepfold.levels.states import ConceptState
from keepfold.tui import canvas, data
from keepfold.tui.boot import Ctx
from keepfold.tui.pages import PAGES
from keepfold.tui.state import Shell

NOW = datetime(2026, 12, 30, 9, 41, tzinfo=UTC)
GOLDEN = Path(__file__).parent / "fixtures" / "tui" / "brain-120x34.txt"
MISSING = "Open the app once to map your brain"


def lobe(title: str, count: int, color: str = "#8fa98b", *, archive: bool = False) -> dict:
    return {
        "id": title.lower().replace(" ", "-"),
        "title": title,
        "kind": "topic",
        "count": count,
        "color": color,
        "archive": archive,
    }


def write_blob(root: Path, lobes: list[dict], *, tracts=(), added=None) -> None:
    out = {"lobes": lobes, "tracts": [{"a": a, "b": b, "n": 3} for a, b in tracts]}
    blob = {"key": "k", "added": added or {}, "out": out}
    path = root / ".keepfold" / "brain-blob.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(blob), encoding="utf-8", newline="\n")


def screen_text(frame: canvas.Canvas) -> str:
    return "\n".join("".join(cell[0] for cell in row).rstrip() for row in frame.cells)


def shell_on(root: Path | None, facts: dict | None = None) -> Shell:
    shell = Shell(Ctx(root=root), version="0.22.0")
    shell.page = "brain"
    shell.brain = facts
    return shell


def test_the_blob_name_is_the_brainmap_store_name():
    from keepfold.brainmap import store

    assert data.BLOB == store.BLOB


def test_a_missing_blob_says_to_open_the_app_once(root):
    facts = data.brain(root, NOW)
    assert facts["mapped"] is False and facts["lobes"] == []
    text = screen_text(shell_on(root, facts).canvas(120, 34, NOW.timestamp()))
    assert MISSING in text


def test_no_vault_has_no_map_and_no_crash(tmp_path):
    shell = shell_on(None, data.no_brain())
    assert MISSING in screen_text(shell.canvas(120, 34, NOW.timestamp()))


def test_the_largest_live_topics_are_drawn_and_archive_ones_are_skipped(root):
    lobes = [
        lobe("Programming", 268),
        lobe("Old archive", 900, archive=True),
        lobe("Maths", 231),
        lobe("Biology", 176),
        lobe("Languages", 148),
        lobe("History", 121),
        lobe("Music", 90),
        lobe("Cooking", 40),
    ]
    write_blob(root, lobes)
    facts = data.brain(root, NOW)
    names = [t["title"] for t in facts["lobes"]]
    assert names == ["Programming", "Maths", "Biology", "Languages", "History", "Music"]
    assert "Old archive" not in names
    assert facts["lobes"][0]["colour"] == (0x8F, 0xA9, 0x8B)


def test_a_bad_colour_and_a_hostile_title_are_cleaned(root):
    bad = "Roadmap \x1b[31mred \u202eevil"
    write_blob(root, [lobe(bad, 5, color="red")])
    topic = data.brain(root, NOW)["lobes"][0]
    assert "\x1b" not in topic["title"] and "\u202e" not in topic["title"]
    assert topic["colour"] == data.DEFAULT_COLOUR


def test_links_are_the_tracts_between_the_drawn_topics(root):
    write_blob(
        root,
        [lobe("A", 30), lobe("Archive", 99, archive=True), lobe("B", 20), lobe("C", 10)],
        tracts=[(0, 2), (2, 1), (0, 3), (3, 0)],
    )
    facts = data.brain(root, NOW)
    # positions in the drawn list: A is 0, B is 1, C is 2; the archive lobe (index 1) is gone
    assert facts["links"] == [(0, 1), (0, 2), (2, 0)]  # (2, 1) touches the archive lobe: dropped


def test_growth_counts_each_of_the_last_thirty_days(root):
    today = NOW.date().isoformat()
    old = (NOW.date() - timedelta(days=31)).isoformat()
    added = {"p1": f"{today}T08:00:00", "p2": f"{today}T09:00:00", "p3": f"{old}T08:00:00"}
    write_blob(root, [lobe("A", 3)], added=added)
    growth = data.brain(root, NOW)["growth"]
    assert len(growth) == data.BRAIN_DAYS and growth[-1] == 2 and sum(growth) == 2


def test_the_strongest_and_weakest_concepts_come_from_the_planner_fold(root, monkeypatch):
    states = {
        "a": ConceptState(id="a", state="solid"),
        "b": ConceptState(id="b", state="learning"),
        "c": ConceptState(id="c", state="unverified"),
        "d": ConceptState(id="d", state="not_started"),
        "e": ConceptState(id="e", state="needs_refresh"),
    }
    monkeypatch.setattr(planner, "current_states", lambda v, day, cat=None: (states, {}))
    facts = data.brain(root, NOW)
    assert [r["title"] for r in facts["strong"]] == ["a", "e", "b"]
    assert [r["label"] for r in facts["weak"]] == ["Unverified", "Learning", "Needs refresh"]


def test_the_keys_move_the_selection_and_wrap(root):
    write_blob(root, [lobe("A", 3), lobe("B", 2), lobe("C", 1)])
    shell = shell_on(root, data.brain(root, NOW))
    page = PAGES["brain"]
    assert shell.brain_sel == 0
    assert page.keys(shell, "RIGHT", NOW.timestamp()) and shell.brain_sel == 1
    assert page.keys(shell, "TAB", NOW.timestamp()) and shell.brain_sel == 2
    assert page.keys(shell, "RIGHT", NOW.timestamp()) and shell.brain_sel == 0
    assert page.keys(shell, "LEFT", NOW.timestamp()) and shell.brain_sel == 2


def test_the_keys_leave_typing_and_empty_maps_alone(root):
    shell = shell_on(root, data.no_brain())
    page = PAGES["brain"]
    assert page.keys(shell, "RIGHT", NOW.timestamp()) is False  # no topics
    write_blob(root, [lobe("A", 1)])
    shell.brain = data.brain(root, NOW)
    shell.text = "abc"
    assert page.keys(shell, "LEFT", NOW.timestamp()) is False  # the line keeps the arrows
    assert shell.brain_sel == 0


def test_the_keys_reach_the_page_through_the_shell(root):
    write_blob(root, [lobe("A", 3), lobe("B", 2)])
    shell = shell_on(root, data.brain(root, NOW))
    shell.handle("RIGHT", NOW.timestamp())
    assert shell.brain_sel == 1 and shell.text == ""


def _facts() -> dict:
    topics = [
        {"title": "Programming", "kind": "topic", "count": 268, "colour": (0x8F, 0xA9, 0x8B)},
        {"title": "Maths & stats", "kind": "topic", "count": 231, "colour": (0x7F, 0x95, 0xB0)},
        {"title": "Biology", "kind": "topic", "count": 176, "colour": (0xC2, 0xA1, 0x5F)},
        {"title": "Languages", "kind": "topic", "count": 148, "colour": (0xA0, 0x84, 0x9E)},
        {"title": "History & society", "kind": "topic", "count": 121, "colour": (0x6F, 0xA3, 0xA0)},
        {"title": "Life & planning", "kind": "topic", "count": 340, "colour": (0xB4, 0x8A, 0x74)},
    ]
    growth = [2 + i % 4 + (6 if i in (9, 10, 21) else 0) for i in range(data.BRAIN_DAYS)]
    return {
        "mapped": True,
        "lobes": topics,
        "links": [(0, 1), (1, 2), (3, 4), (2, 5)],
        "pages": 1284,
        "kinds": [("notes", 812), ("sources", 214), ("journal", 197), ("decisions", 61)],
        "growth": growth,
        "strong": [{"title": "Rust lifetimes", "glyph": "\u25cf", "label": "Solid"}],
        "weak": [{"title": "Bayes rule", "glyph": "\u25d0", "label": "Learning"}],
    }


def _golden_shell(monkeypatch) -> Shell:
    monkeypatch.setattr(Shell, "vault_label", property(lambda self: "~/LearnerVault"))
    shell = shell_on(None, _facts())
    shell.brain_sel = 5
    return shell


def test_the_brain_picture_at_120_by_34_is_stable(monkeypatch):
    text = screen_text(_golden_shell(monkeypatch).canvas(120, 34, NOW.timestamp()))
    if os.environ.get("KEEPFOLD_UPDATE_GOLDEN") == "1":
        GOLDEN.parent.mkdir(parents=True, exist_ok=True)
        GOLDEN.write_text(text + "\n", encoding="utf-8", newline="\n")
    assert text + "\n" == GOLDEN.read_text(encoding="utf-8")
    assert not [ch for ch in text if ord(ch) < 32 and ch != "\n"]


def test_the_brain_page_draws_at_80_by_24_and_keeps_the_selected_name(monkeypatch):
    monkeypatch.setattr(Shell, "vault_label", property(lambda self: "~/LearnerVault"))
    shell = _golden_shell(monkeypatch)
    text = screen_text(shell.canvas(80, 24, NOW.timestamp()))
    # 24 rows leave room for the panel's top only; the levels below it are clipped, not wrapped
    assert "\u25cf Life & planning" in text and "Pages by kind" in text
    assert "Strongest" not in text
