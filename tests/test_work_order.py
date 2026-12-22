"""The order background passes take their candidates in (keepfold.work_order, W3-8): ACT-R need
times gain, a near test's concepts and me/ pages first, ties as given. Pure ordering: the same
work is done, only in another order."""

import math
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import FakeEmbed, note
from test_night_extract import NOW, chat, go
from test_night_file import NIGHT, hubs, run
from test_night_nli import NOW as NLI_NOW
from test_night_nli import page as nli_page
from test_topics import BASE, page
from test_topics import vault as vault

from keepfold import semantic, work_order
from keepfold.catalog import Catalog
from keepfold.events import EventLog, local_day
from keepfold.index import Index
from keepfold.night import extract, nli
from keepfold.night import file as night_file
from keepfold.semantic import chunking
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

TODAY = "2026-12-20"
FIXTURE = Path(__file__).parent / "fixtures" / "vault_mini"


def touch(day: str, *ids: str) -> dict:
    return {"kind": "log", "day": day, "payload": {"kind": "touch", "ids": list(ids)}}


def touch_at(root, page_id: str, now: datetime | None = None) -> None:
    """A real touch event for `page_id`, stamped `now` (the clock's now when None)."""
    EventLog(Vault(root)).append(
        session="cli",
        kind="log",
        source="self",
        fields={"payload": {"kind": "touch", "ids": [page_id]}},
        now=now,
    )


# ---- the formula ---------------------------------------------------------------------------


def test_need_is_the_actr_base_level_sum():
    ev = [touch(TODAY, "a"), touch("2026-12-10", "a", "b"), touch("2026-06-20", "c")]
    n = work_order.needs(ev, TODAY)
    assert n["a"] == pytest.approx(1 + 11**-0.3)
    assert math.log(n["a"]) == pytest.approx(math.log(1 + 11**-0.3))  # B = ln(sum t^-d)
    assert n["b"] == pytest.approx(11**-0.3) and n["c"] == pytest.approx(184**-0.3)
    assert work_order.needs([touch("2026-12-25", "x")], TODAY)["x"] == 1.0  # a future day: today


def test_recent_and_frequent_beat_old_and_untouched():
    ev = [touch(TODAY, "recent"), touch("2026-01-01", "old")]
    ev += [touch(f"2026-12-0{d}", "often") for d in (1, 2, 3, 4)]
    got = work_order.Need(work_order.needs(ev, TODAY)).order(["none", "old", "often", "recent"])
    assert got == ["often", "recent", "old", "none"]  # four touches beat one today


def test_pinned_first_then_gain_and_ties_keep_the_order_given():
    need = work_order.Need({"a": 5.0, "b": 1.0}, pinned=frozenset({"z"}))
    assert need.order(["a", "b", "z"]) == ["z", "a", "b"]
    assert need.order(["a", "b"], gain={"b": 10.0}) == ["b", "a"]
    assert need.order(["a", "b"], first=["b"]) == ["b", "a"]
    assert need.order(["y", "x", "w"]) == ["y", "x", "w"]  # none touched: as given
    assert need.order([("b", 1), ("a", 2)], of=lambda t: t[0]) == [("a", 2), ("b", 1)]


def test_a_pending_tests_concepts_are_pinned_and_a_past_test_is_not(tmp_path):
    root = tmp_path / "vault"
    shutil.copytree(FIXTURE, root)
    v = Vault(root)
    cat = Catalog.load(v)
    assert "two-pointers" in work_order.load(v, cat, [], "2026-11-15").pinned  # 5 days before
    assert not work_order.load(v, cat, [], "2026-12-20").pinned  # the test is past


# ---- the vector fill -------------------------------------------------------------------------


@pytest.fixture
def fill_root(tmp_path):
    root = tmp_path / "vault"
    shutil.copytree(FIXTURE, root)
    soon = (datetime.now(UTC) + timedelta(days=3)).date().isoformat()
    note(
        root,
        "assessments/soon-quiz.md",
        f'id: "soon-quiz"\ndate: "{soon}"\noutcome: "pending"\n'
        'tests: {"concept:two-pointers": 1.0}\n',
        "# Soon quiz",
    )
    for name in ("old-note", "recent-note", "stale-note"):
        note(root, f"notes/{name}.md", f'title: "{name}"\n', f"# {name}\n\nSome text on {name}.")
    now = datetime.now(UTC)
    touch_at(root, "recent-note", now)
    touch_at(root, "recent-note", now)
    touch_at(root, "stale-note", now - timedelta(days=200))
    return root


def embedded(root, **kw) -> list[str]:
    """The page ids whose chunk 0 `semantic.vectors` embeds, in the order it embeds them."""
    v = Vault(root)
    idx = Index(v, Catalog.load(v))
    by_text = {chunking._text(n): i for i, n in idx._notes.items()}
    fake = FakeEmbed()
    semantic.vectors(idx, fake, 4, **kw)
    return [by_text[t] for t in fake.texts if t in by_text]


def test_the_fill_goes_me_pages_then_a_near_tests_concepts_then_by_need(fill_root):
    got = embedded(fill_root, newest=True)
    assert got[:2] == ["profile", "two-pointers"]  # me/ first, then the quiz's concept
    assert got.index("recent-note") < got.index("stale-note") < got.index("old-note")


def test_the_fill_embeds_the_same_pages_in_either_order(fill_root, tmp_path):
    copy = tmp_path / "copy"  # the first run saves its vectors: the second needs a store of its own
    shutil.copytree(fill_root, copy)
    assert sorted(embedded(fill_root, newest=True)) == sorted(embedded(copy))


# ---- the night passes ----------------------------------------------------------------------------


def test_the_file_pass_takes_its_cap_by_need(vault, monkeypatch):
    page(vault, "loose-1", f"{BASE} d3")  # sure under b-z-1, as loose-0 is under a-x-1
    touch_at(vault, "loose-1", NIGHT)
    monkeypatch.setattr(night_file, "CAP", 1)
    assert run(vault)["done"] == 1
    assert hubs(vault, "loose-1") == ["b-z-1"] and hubs(vault, "loose-0") == []
    assert run(vault)["done"] == 1  # the other one the next tick: the same work, later
    assert hubs(vault, "loose-0") == ["a-x-1"]


def test_the_extract_pass_reads_a_touched_old_chat_in_the_first_batch(root):
    for k in range(5):
        at = NOW - timedelta(days=k)
        chat(
            root,
            f"chat-{local_day(at)}-x{k}-abcdef",
            "Hello there.",
            when=at.astimezone().strftime("%Y-%m-%d %H:%M"),
            day=local_day(at),
        )
    oldest = f"chat-{local_day(NOW - timedelta(days=4))}-x4-abcdef"
    touch_at(root, oldest, NOW)
    assert go(root, batch=2)["chats"] == 2
    led = extract.Ledger(Vault(root))
    done = {r["item"] for r in led.items(extract.PASS)}
    assert oldest in done and f"chat-{local_day(NOW)}-x0-abcdef" in done and len(done) == 2


def test_the_nli_pass_visits_a_touched_page_first(tmp_path, monkeypatch):
    root = tmp_path / "vault"
    (root / ".keepfold").mkdir(parents=True)
    nli_page(root, "aa-pay", "I paid 450 rupees for the Kindle book.")
    nli_page(root, "bb-pay", "I paid 900 rupees for the Kindle book.")
    touch_at(root, "aa-pay", NLI_NOW)  # newest-first with equal dates would start at bb-pay
    seen = []
    real = nli._Tick._stmts
    monkeypatch.setattr(nli._Tick, "_stmts", lambda self, i: seen.append(i) or real(self, i))
    nli.run(SimpleNamespace(root=root), 10**12, now=NLI_NOW)
    assert seen[0] == "aa-pay"
