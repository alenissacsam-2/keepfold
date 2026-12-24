"""O6: commitments from the owner's own words (night.commitments): the English rules on a fixed
Thursday, the pass over chat pages (the owner's turns only, the verbatim gate, at most 5 a day,
a dismissed one never back) and Create's loop with its due day and reminder."""

import os
import time
from datetime import date, datetime

import pytest
from conftest import events, note
from test_app import app as app
from test_app import call
from test_app import fakes as fakes
from test_app import vault as vault

from keepfold import loops
from keepfold.events import EventLog
from keepfold.night import commitments as cm
from keepfold.night import passes, proposals
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

SAID = date(2026, 12, 24)  # a Thursday
LOCAL = datetime(2026, 12, 24, 10, 0)
NOW = LOCAL.astimezone()  # the pass's aware clock


def got(sentence: str):
    return cm.find(sentence, SAID, LOCAL)


# ---- the rules ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("said", "title", "due", "remind_at"),
    [
        ("I have to submit the lab by Friday.", "Submit the lab by Friday", "2026-12-25", None),
        (
            "I've got to finish the report by 30 Dec",
            "Finish the report by 30 Dec",
            "2026-12-30",
            None,
        ),
        ("Exam on 3 Jan", "Exam on 3 Jan", "2027-01-03", None),
        ("The deadline is January 5th.", "The deadline is January 5th", "2027-01-05", None),
        ("Assignment due on 2026-12-30", "Assignment due on 2026-12-30", "2026-12-30", None),
        ("I promised Riya the notes.", "Promised Riya the notes", None, None),
        (
            "I told Dev I'd send the draft tomorrow",
            "Told Dev I'd send the draft tomorrow",
            "2026-12-25",
            None,
        ),
        ("remind me at 5pm to call mum", "Call mum", None, "2026-12-24T17:00"),
        ("Remind me tomorrow at 9am to email the prof", "Email the prof", None, "2026-12-25T09:00"),
        ("remind me to book the bus at 17:30", "Book the bus", None, "2026-12-24T17:30"),
    ],
)
def test_the_rules_find_a_commitment_with_its_day(said, title, due, remind_at):
    c = got(said)
    assert c and (c.title, c.due, c.remind_at) == (title, due, remind_at)


@pytest.mark.parametrize(
    "said",
    [
        "Should I submit the lab by Friday?",
        "When is the exam on 3 Jan?",
        "If I had to submit by Friday I would panic.",
        "I might have to submit the lab by Friday.",
        "I don't have to submit the lab by Friday.",
        "I had to submit the lab by Friday.",
        "The exam on 3 Jan was hard.",
        "Can you remind me at 5pm to call mum?",
        "I have to sleep early.",  # no day
        "I have to submit it by 1 Dec.",  # a day already past
        "Remind me at 8am to run.",  # a time already past
        "Remind me to call mum.",  # no time
        "Exam soon, submit by next Friday",  # "next Friday" names no day
        "I have to " + "submit the lab " * 20 + "by Friday.",  # too long: pasted
    ],
)
def test_a_question_a_hypothetical_a_negation_or_the_past_is_none(said):
    assert got(said) is None


def test_a_long_turn_is_pasted_text_and_gives_no_sentence():
    assert cm.sentences("I have to submit the lab by Friday.") == [
        "I have to submit the lab by Friday."
    ]
    assert cm.sentences("word " * 400) == []


def test_a_turn_is_said_on_the_day_of_its_heading():
    body = "### 2026-12-20 09:00\n**Me:** first\n\n### 2026-12-22 18:30\n**Me:** second\n"
    assert cm.said_day(body, "second", date(2026, 1, 1)) == date(2026, 12, 22)
    assert cm.said_day(body, "first", date(2026, 1, 1)) == date(2026, 12, 20)
    assert cm.said_day("no headings", "x", date(2026, 1, 1)) == date(2026, 1, 1)


# ---- the pass -----------------------------------------------------------------------------

HEAD = "# Chat {id}\n\nTimeline: · Source: Claude · Date: 2026-12-24 · My turns only\n\n"
FM = 'title: "Chat {id}"\nkind: resource\nresource_type: other\n'


def chat(root, id, *turns, ai=None, private=False, age_s=3600):
    """A chat page of 24 Dec 2026, touched `age_s` before NOW; `ai`: an assistant reply."""
    body = HEAD.format(id=id) + "".join(f"### 2026-12-24 09:00\n**Me:** {t}\n\n" for t in turns)
    if ai:
        body += f"**Claude:** {ai}\n"
    p = note(
        root, f"resources/{id}.md", FM.format(id=id) + ("private: true\n" if private else ""), body
    )
    os.utime(p, (NOW.timestamp() - age_s,) * 2)


def proposed(root):
    return [e["payload"] for e in events(root) if e.get("payload", {}).get("kind") == "proposed"]


def waiting(root):
    v = Vault(root)
    return proposals.pending(v, EventLog(v).iter_events(), NOW)


def fixture_chats(root):
    chat(root, "c1", "I have to submit the lab by Friday.")
    chat(root, "c2", "Hello. Exam on 3 Jan.")
    chat(root, "c3", "I promised Riya the notes.")
    chat(root, "q1", "Should I submit the lab by Friday?")  # a question
    chat(root, "q2", "If I had to submit by Friday I would panic.")  # a hypothetical
    chat(
        root, "a1", "Hi there.", ai="You have to submit the lab by Friday and the exam is on 4 Jan."
    )
    chat(root, "p1", "I have to submit the thesis by Friday.", private=True)


def test_the_fixture_chats_give_three_proposals_and_none_from_ai_text_or_questions(root):
    fixture_chats(root)
    out = cm.run(Vault(root), now=NOW)
    assert out["proposed"] == 3 and out["found"] == 3
    assert out["skipped_private"] == 1
    cards = {p["title"]: p for p in waiting(root)}
    assert set(cards) == {"Submit the lab by Friday", "Exam on 3 Jan", "Promised Riya the notes"}
    lab = cards["Submit the lab by Friday"]
    assert (lab["type"], lab["due"], lab["sources"], lab["producer"]) == (
        "commitment",
        "2026-12-25",
        ["c1"],
        proposals.COMMITMENT_PRODUCER,
    )
    assert lab["after"] == "Submit the lab by Friday (due 2026-12-25)" and lab["quotes"] == [
        "I have to submit the lab by Friday."
    ]
    assert (
        cards["Exam on 3 Jan"]["due"] == "2027-01-03"
        and "due" not in cards["Promised Riya the notes"]
    )
    n = len(events(root))
    assert cm.run(Vault(root), now=NOW)["chats"] == 0 and len(events(root)) == n  # settled


def test_at_most_five_a_day_and_the_rest_wait_for_the_next(root):
    for k in range(7):
        chat(root, f"n{k}", f"I promised Riya note number {k}.", age_s=100 * k)
    out = cm.run(Vault(root), now=NOW)
    assert out["proposed"] == 5 and out["left"] == 2
    assert len(waiting(root)) == 5
    assert cm.run(Vault(root), now=NOW)["proposed"] == 0  # the day's five are spent
    assert cm.run(Vault(root), now=NOW.replace(day=25))["proposed"] == 2  # the capped chats read


def test_a_chat_without_its_sentence_in_the_owners_turn_is_never_proposed(root):
    chat(root, "c1", "I promised Riya the notes.")
    v = Vault(root)
    assert (
        proposals.make_commitment(v, "I promised Dev the notes.", "c1", "Promised Dev", "promised")
        is None
    )
    assert (
        proposals.make_commitment(v, "I promised Riya the notes.", "nope", "x", "promised") is None
    )
    assert proposed(root) == []


def test_an_old_chat_is_never_read(root):
    chat(root, "old", "I promised Riya the notes.", age_s=20 * 86400)  # touched 20 days ago
    assert cm.run(Vault(root), now=NOW) == {}  # never read


def test_the_pass_returns_by_its_deadline(root):
    fixture_chats(root)
    out = cm.run(Vault(root), now=NOW, until=time.monotonic() - 1)
    assert out["proposed"] == 0 and out["left"] == 7 and proposed(root) == []


def test_the_pass_is_registered_with_the_night():
    assert "commitments" in passes._passes and "commitments" in passes.health.PASSES


# ---- the owner's click --------------------------------------------------------------------


def _click(app, pid, answer):
    return call(app, "POST", "/api/review/night", {"pid": pid, "answer": answer})


def test_create_adds_the_loop_with_its_day_and_reminder(app, vault):
    chat(vault, "c1", "I have to submit the lab by Friday.")
    chat(vault, "c2", "Remind me at 5pm to call mum.")
    cm.run(Vault(vault), now=NOW)
    cards = {p["title"]: p for p in waiting(vault)}
    assert cards["Call mum"]["remind_at"] == "2026-12-24T17:00"
    assert _click(app, cards["Submit the lab by Friday"]["pid"], "create")[0] == 200
    assert _click(app, cards["Call mum"]["pid"], "create")[0] == 200
    v = Vault(vault)
    lab = v.read("loop", "submit-the-lab-by-friday").fields
    assert (str(lab["due"]), lab["status"], lab["loop_type"]) == (
        "2026-12-25",
        "open",
        "commitment",
    )
    assert "c1" in str(lab["related"]) and "remind_at" not in lab
    assert v.read("loop", "call-mum").fields["remind_at"] == "2026-12-24T17:00"
    assert [r["id"] for r in loops.due_reminders(v, datetime(2026, 12, 24, 17, 0))] == ["call-mum"]
    assert waiting(vault) == []


def test_a_dismissed_commitment_never_comes_back(app, vault):
    chat(vault, "c1", "I promised Riya the notes.")
    cm.run(Vault(vault), now=NOW)
    (card,) = waiting(vault)
    assert _click(app, card["pid"], "dismiss")[0] == 200 and waiting(vault) == []
    chat(vault, "c2", "Again: I promised Riya the notes.")  # the same commitment in another chat
    assert cm.run(Vault(vault), now=NOW)["proposed"] == 0 and waiting(vault) == []
    chat(vault, "c1", "I promised Riya the notes.", "Edited chat.")  # the first chat read again
    assert cm.run(Vault(vault), now=NOW)["proposed"] == 0 and waiting(vault) == []
    assert len(proposed(vault)) == 1
