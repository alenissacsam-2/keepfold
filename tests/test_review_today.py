"""R3-4: Review as a daily instrument: Today's 5 (teaching rules, pairs, repeated corrections,
then lines 2+ chats proposed; at most 5 a day, answered cards counted), a single inference
leaving the view after 14 days (inbox.md keeps it), Approve all on repeated corrections only,
and the page's keys (J/K focus, Y, N, S; never while typing)."""

import pytest
from conftest import run
from test_review import RULE, ago, app, today  # noqa: F401  (app is a fixture)
from test_review_conflicts import chat, corrections_vault, prefs

from keepfold import review
from keepfold.app import server

pytestmark = pytest.mark.usefixtures("home")


def propose(root, text, times=1):
    """`text` proposed for me/core ## Core by `times` chats (one server each): a guess about
    the user is saved at once since 22 Nov, but me/core still waits for Approve."""
    core = root / "me" / "core.md"
    if not core.is_file():
        core.write_bytes(b"# Core\n\n## Core\n")

    async def body(call):
        await call(
            "keepfold_patch",
            {"id": "me/core", "op": "append_to_section", "target": "Core", "text": f"- {text}"},
        )

    for _ in range(times):
        run(root, body)


def test_todays_five_order_sightings_and_the_daily_cap(root, app):  # noqa: F811
    prefs(root, "Never use tabs for indentation", "Always use tabs for indentation")
    corrections_vault(root)
    propose(root, "Likes short answers", times=2)
    propose(root, "Reads on trains")  # one chat only: a single inference

    async def rule(call):
        await call("keepfold_patch", RULE)

    run(root, rule)
    view = app.review()
    by = {p["text"]: p for p in view["pending"]}
    assert by["Reads on trains"]["single"] and not by["Likes short answers"]["single"]
    assert [(t["type"], t["key"]) for t in view["today"]] == [
        ("pending", by["Quiz me before you explain"]["key"]),
        ("conflict", view["conflicts"][0]["key"]),
        ("rule", view["rules"][0]["key"]),
        ("pending", by["Likes short answers"]["key"]),
    ]  # never the single inference
    assert view["today_left"] == 5 and view["count"] == 4  # The badge is Today's 5
    app.review_approve({"key": by["Quiz me before you explain"]["key"]})
    view = app.review()  # the click answers only that it is written
    assert view["today_left"] == 4 and len(view["today"]) == 3
    app.review_conflict({"key": view["conflicts"][0]["key"], "keep": "both"})
    view = app.review()  # the click answers only that it is written
    app.review_rule_dismiss({"key": view["rules"][0]["key"]})
    view = app.review()  # the click answers only that it is written
    app.review_dismiss({"key": view["today"][0]["key"]})
    view = app.review()  # the click answers only that it is written
    assert view["today_left"] == 1 and view["today"] == []
    propose(root, "Codes at night", times=2)
    propose(root, "Uses a standing desk", times=2)
    (t,) = app.review()["today"]  # two would be offered: one is left for today
    app.review_dismiss({"key": t["key"]})
    view = app.review()  # the click answers only that it is written
    assert view["today_left"] == 0 and view["today"] == []  # done for today
    assert [p["text"] for p in view["pending"] if not p["single"]] != []  # still on the board


def test_a_single_inference_leaves_the_view_after_14_days(root, app):  # noqa: F811
    propose(root, "Reads on trains")
    propose(root, "Likes short answers", times=2)

    async def rule(call):
        await call("keepfold_patch", RULE)

    run(root, rule)
    inbox = root / "inbox.md"
    inbox.write_text(
        inbox.read_text("utf-8").replace(today(), ago(review.SINGLE_DAYS + 1)), encoding="utf-8"
    )
    texts = [p["text"] for p in app.review()["pending"]]
    assert "Reads on trains" not in texts  # out of the view ...
    assert "Reads on trains" in inbox.read_text("utf-8")  # ... not out of the inbox
    assert "Likes short answers" in texts and "Quiz me before you explain" in texts


def test_approve_all_only_on_repeated_corrections(root, app):  # noqa: F811
    corrections_vault(root)
    for n, turns in enumerate((["Never answer in French"], ["Stop answering in French"])):
        chat(root, f"c-fr{n}", turns)
    rules = app.review()["rules"]
    assert len(rules) == 2
    with pytest.raises(server.NotFound):  # an unknown key writes nothing
        app.review_rule_approve_all({"keys": [rules[0]["key"], "nope"]})
    assert not (root / "me" / "core.md").exists()
    with pytest.raises(ValueError):
        app.review_rule_approve_all({"keys": "all"})
    app.review_rule_approve_all({"keys": [x["key"] for x in rules]})
    view = app.review()  # the click answers only that it is written
    assert view["rules"] == []
    # RR-25: a standing rule goes to me/core, any other correction to me/preferences
    assert all(x["text"] in (root / "me" / f"{x['page']}.md").read_text("utf-8") for x in rules)
