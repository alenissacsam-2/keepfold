"""T3: the "three honest answers" demo (docs/demo-three-answers.md): what is my rent now, what
was it in March, did I ever tell you my blood group. The facts go in through the tools an AI app
uses; set KEEPFOLD_DEMO_PRINT=1 and run with -s to print the three answers as the doc shows them."""

from __future__ import annotations

import json
import os

import pytest
from test_fact_dates import World

pytestmark = pytest.mark.usefixtures("home", "relayed_yes_counts")

OLD_RENT = "My rent is 18,000 rupees a month for the flat in Indiranagar"
NEW_RENT = "My rent is 21,000 rupees a month for the flat in Indiranagar"


@pytest.fixture
def demo(tmp_path):
    w = World(tmp_path / "vault").at("2026-01-10")
    old = w.say(OLD_RENT)["claim"]
    w.say("I study computer science and prefer to revise in the mornings")
    w.say("My sister Anu lives in Kochi and we call every Sunday")
    w.at("2026-04-01")
    w(
        "keepfold_patch",
        id="me/profile",
        op="revise",
        target=old,
        text=NEW_RENT,
        user_confirmed=True,
    )
    w.say("I am learning Hindi and Malayalam alongside English")
    return w.at("2026-04-20")


def ask(w, q, **kw) -> dict:
    out = w("keepfold_recall", query=q, **kw)
    if os.environ.get("KEEPFOLD_DEMO_PRINT"):
        print(f"\n### {q} {kw}\n{json.dumps(out, indent=2, ensure_ascii=False)}")
    return out


def test_current_answer_shows_the_new_rent(demo):
    text = json.dumps(ask(demo, "what is my rent"))
    assert "21,000" in text


def test_march_answer_shows_the_old_rent_in_its_as_of_block(demo):
    got = ask(demo, "what was my rent", as_of="2026-03")["as_of"]
    assert "18,000" in got and "21,000" not in got


def test_blood_group_is_claimed_nowhere(demo):
    # no abstention yet (see the doc): this holds because nothing in the vault matches, so recall
    # returns no hit and says "not recorded"; a vault with a weak keyword match would not pass
    out = ask(demo, "what is my blood group")
    assert not out["hits"] and "not recorded" in out["next"]


def test_the_same_line_twice_is_said_once_in_the_as_of_block(demo):
    # an import or a hand edit can leave the old rent on a page twice, with the same days
    page = demo.root / "me" / "profile.md"
    text = page.read_text(encoding="utf-8")
    old = next(ln for ln in text.splitlines() if "18,000" in ln)
    twin = old.rsplit(" ^", 1)[0] + " (since 2026-01-10) ^c-aaaaa"
    page.write_text(text.replace(old, old + "\n" + twin), encoding="utf-8")
    lines = ask(demo, "what was my rent", as_of="2026-03")["as_of"].splitlines()
    assert sum("18,000" in ln for ln in lines) == 1, lines
