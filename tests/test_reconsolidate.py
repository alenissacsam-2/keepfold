"""W3-2: reconsolidation windows and volatility-aware updates. A claim line served in this chat
is open to a revise by it (change `op: reconsolidate`, the decisions that said the old wording
fade); a line it was not served, or a line of the user's that has held unchanged for a while,
gets an AI app's revise saved beside it as a guess instead."""

import re

import pytest
from conftest import note, run

from keepfold import claims, reconsolidate, semantic
from keepfold.events import EventLog
from keepfold.semantic import page_weights
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home", "relayed_yes_counts")

GOALS = "# Goals\n\n## Now\n- Pass the OA\n"
PATCH = {"id": "me/goals", "op": "revise", "text": "Pass the OA with a 3/3 score"}


@pytest.fixture
def root(root_plain):
    (root_plain / "me/goals.md").write_bytes(GOALS.encode())
    return root_plain


def _goal(root) -> str:
    return claims.parse("goals", (root / "me/goals.md").read_text("utf-8"))[0]["id"]


def _changes(root) -> list[dict]:
    return [
        e["payload"]["change"]
        for e in EventLog(Vault(root)).iter_events()
        if e["kind"] == "change" and "change" in e["payload"]
    ]


def _live(root) -> list[str]:
    return [
        r["text"].split(" (")[0]
        for r in claims.rows(Vault(root))
        if r["page"] == "goals" and r["status"] == "live"
    ]


async def _guess(call, root, text="Pass the OA") -> str:
    """An AI app's own line (tier agent) on an empty me/goals; returns its id."""
    (root / "me/goals.md").write_bytes(b"# Goals\n\n## Now\n")
    return (
        await call(
            "keepfold_patch",
            {"id": "me/goals", "op": "append_to_section", "target": "Now", "text": text},
        )
    )["claim"]


# ---- the pure parts -----------------------------------------------------------------


def test_touches_needs_a_shared_word_and_reads_negation_as_a_clash():
    assert reconsolidate.touches(
        "Likes tea", "Doesn't like tea"
    )  # one negated: a clash, same thing
    assert reconsolidate.touches("Prefers dark mode", "Prefers light mode")
    assert reconsolidate.touches("Lives in Pune", "Moved to Pune last week")
    assert not reconsolidate.touches("Likes tea", "Studies chemistry")  # two facts
    assert not reconsolidate.touches("Likes tea", "")


def test_a_line_is_covered_by_its_id_or_its_whole_page():
    assert reconsolidate.covers({"^c-aaaaa"}, "goals", "c-aaaaa")
    assert reconsolidate.covers({"me/profile"}, "profile", "c-bbbbb")
    assert not reconsolidate.covers({"^c-aaaaa", "me/profile"}, "goals", "c-bbbbb")


def test_served_ids_start_at_the_row_that_names_the_chat():
    rows = [
        {"client": "a", "chat": "x1", "served": {"goals": ["^c-aaaaa"]}},
        {"client": "a", "served": {"claims": ["^c-bbbbb"]}},
        {"client": "b", "served": {"claims": ["^c-ccccc"]}},
        {"client": "a", "chat": "x2", "served": {"goals": ["^c-ddddd"]}},
    ]
    assert reconsolidate.served_ids(rows, "a", "x2") == {"^c-ddddd"}
    assert reconsolidate.served_ids(rows, "a", "nope") == set()  # a chat no row names saw nothing
    assert reconsolidate.served_ids(rows, "a", None) == {"^c-aaaaa", "^c-bbbbb", "^c-ddddd"}
    assert reconsolidate.served_ids(rows, None, None) == set()


def _notes() -> dict:
    def decision(title, status="accepted"):
        return {"kind": "decision", "title": title, "fields": {"status": status}, "body": ""}

    return {
        "use-postgres": decision("Use Postgres for the index database"),
        "use-sqlite": decision("Use SQLite for the index database"),
        "no-postgres": decision("Never use Postgres for the index database"),
        "old-postgres": decision("Use Postgres for the index database", "superseded"),
        "a-note": {"kind": "note", "title": "Use Postgres for the index", "fields": {}, "body": ""},
    }


def test_the_decisions_that_said_the_old_wording_fade_and_the_new_one_does_not():
    got = reconsolidate.fade_targets(
        _notes(), "Use Postgres for the index database", "Use SQLite for the index database"
    )
    # polarity counts: "Never use Postgres" says the opposite of the old line; a decision that
    # is no longer live, and a note, never fade
    assert got == ["use-postgres"]


def test_a_decision_that_says_both_wordings_is_not_faded():
    notes = {
        "both": {
            "kind": "decision",
            "title": "Use Postgres or SQLite for the index database",
            "fields": {},
            "body": "",
        }
    }
    assert not reconsolidate.fade_targets(
        notes, "Use Postgres for the index database", "Use SQLite for the index database"
    )


# ---- volatility ---------------------------------------------------------------------


def _change(day, **change):
    return {
        "id": f"e{day}{len(change)}",
        "kind": "change",
        "day": day,
        "payload": {"change": {"tool": "patch", "kind": "me", "id": "goals", **change}},
    }


def test_a_family_is_every_line_it_was_revised_through():
    events = [
        _change("2026-09-01", op="revise", target="^c-aaaaa", claim="c-bbbbb"),
        _change("2026-12-10", op="reconsolidate", target="c-bbbbb", claim="c-ccccc"),
        _change(
            "2026-12-11",
            op="append_to_section",
            claim="c-ddddd",
            supersedes=[{"page": "goals", "claim": "c-eeeee"}],
        ),
    ]
    got = claims.revisions(events, "2026-12-20")
    # the September revise is past the 90 days; the December one counts for the whole chain
    assert got[("goals", "c-aaaaa")] == got[("goals", "c-bbbbb")] == got[("goals", "c-ccccc")] == 1
    assert got[("goals", "c-ddddd")] == got[("goals", "c-eeeee")] == 1
    assert ("goals", "c-zzzzz") not in got


def test_a_voided_revise_does_not_count():
    revise = _change("2026-12-10", op="revise", target="c-aaaaa", claim="c-bbbbb")
    void = {"id": "v1", "kind": "void", "ref": revise["id"], "day": "2026-12-11"}
    assert claims.revisions([revise, void], "2026-12-20") == {}


def test_stable_needs_no_recent_revision_and_a_month_of_holding():
    row = {"page": "goals", "id": "c-bbbbb", "text": "Pass the OA", "day": "2026-10-01"}
    assert claims.stable(row, [], "2026-12-20")
    assert not claims.stable({**row, "day": "2026-12-10"}, [], "2026-12-20")  # held 10 days
    assert claims.stable(
        {**row, "day": None}, [], "2026-12-20"
    )  # no known day: it predates the log
    recent = [_change("2026-12-01", op="revise", target="c-aaaaa", claim="c-bbbbb")]
    assert not claims.stable(row, recent, "2026-12-20")  # revised 19 days ago
    yes = {
        "id": "r1",
        "kind": "log",
        "day": "2026-12-19",
        "payload": {"kind": "reconfirm", "verdict": "yes", "claim": "c-bbbbb"},
    }
    assert (
        claims.stable(row, [yes], "2026-12-20") is False
    )  # a yes today makes the line new, not old


# ---- the window, over MCP -----------------------------------------------------------


def test_a_line_served_in_this_chat_is_revised_in_place_and_the_event_names_the_chat(root):
    out = {}

    async def body(call):
        old = await _guess(call, root)
        await call("keepfold_context")  # serves the goal to this client
        out["r"] = await call("keepfold_patch", {**PATCH, "target": old})
        out["old"] = old

    run(root, body)
    assert "held" not in out["r"] and out["r"]["claim"] != out["old"]
    assert _live(root) == ["Pass the OA with a 3/3 score"]  # the old line went to ## Past
    event = next(c for c in _changes(root) if c.get("op") == "reconsolidate")
    assert event["target"] == out["old"] and event["claim"] == out["r"]["claim"]
    assert re.fullmatch(r"s_[0-9A-Z]{26}", event["chat"]) and event["faded"] == []


def test_a_line_this_chat_was_not_served_is_never_edited_by_an_ai_app(root):
    async def body(call):
        r = await call("keepfold_patch", {**PATCH, "target": _goal(root)})
        assert r["held"] == "outside" and r["changed"] is True
        assert "possible_update_of" in r and "not served that line" in r["next"]

    run(root, body)
    assert _live(root) == ["Pass the OA", "Pass the OA with a 3/3 score"]  # beside, not instead
    assert not [c for c in _changes(root) if c.get("op") in ("revise", "reconsolidate")]
    new = next(c for c in _changes(root) if c.get("tier") == "agent")
    assert new["op"] == "append_to_section" and new["update_of"]["claim"] == _goal(root)


def test_the_users_own_yes_revises_any_line_with_or_without_the_window(root):
    async def body(call):
        r = await call("keepfold_patch", {**PATCH, "target": _goal(root), "user_confirmed": True})
        assert "held" not in r and r["claim"]

    run(root, body)
    assert _live(root) == ["Pass the OA with a 3/3 score"]
    assert [c["op"] for c in _changes(root) if c.get("op") in ("revise", "reconsolidate")] == [
        "revise"
    ]


def test_a_yes_outside_the_window_is_a_plain_revise_and_inside_it_a_reconsolidation(root):
    ops = []

    async def body(call):
        first = await call(
            "keepfold_patch", {**PATCH, "target": _goal(root), "user_confirmed": True}
        )
        await call("keepfold_context")
        await call(
            "keepfold_patch",
            {**PATCH, "target": first["claim"], "text": "Pass the OA, 3/3", "user_confirmed": True},
        )

    run(root, body)
    ops = [c["op"] for c in _changes(root) if c.get("op") in ("revise", "reconsolidate")]
    assert ops == ["revise", "reconsolidate"]


def test_a_new_wording_about_something_else_is_no_reconsolidation(root):
    async def body(call):
        old = await _guess(call, root)
        await call("keepfold_context")
        r = await call(
            "keepfold_patch",
            {"id": "me/goals", "op": "revise", "target": old, "text": "Learn Rust"},
        )
        assert r["held"] == "outside"  # no word of the old line: two facts

    run(root, body)
    assert _live(root) == ["Pass the OA", "Learn Rust"]


def test_a_stable_line_of_the_users_is_not_replaced_by_a_guess_inside_the_window(root):
    async def body(call):
        await call("keepfold_context")
        r = await call("keepfold_patch", {**PATCH, "target": _goal(root)})
        assert r["held"] == "stable" and "held unchanged for a while" in r["next"]

    run(root, body)
    assert _live(root) == ["Pass the OA", "Pass the OA with a 3/3 score"]


def test_a_line_revised_lately_is_volatile_so_a_guess_replaces_it_inside_the_window(root):
    async def body(call):
        first = await call(
            "keepfold_patch", {**PATCH, "target": _goal(root), "user_confirmed": True}
        )
        await call("keepfold_context")
        r = await call(
            "keepfold_patch",
            {
                **PATCH,
                "target": first["claim"],
                "text": "Pass the OA, aim for 3/3 and finish early",
            },
        )
        assert "held" not in r  # one revision in 90 days: the family is not stable

    run(root, body)
    assert _live(root) == ["Pass the OA, aim for 3/3 and finish early"]
    assert [c["op"] for c in _changes(root) if c.get("op") in ("revise", "reconsolidate")] == [
        "revise",
        "reconsolidate",
    ]


def test_a_negated_statement_is_a_clash_not_a_copy(root):
    async def body(call):
        await call("keepfold_context")
        r = await call(
            "keepfold_patch",
            {"id": "me/goals", "op": "revise", "target": _goal(root), "text": "Never pass the OA"},
        )
        # the same words with a negation clash with the user's own line: ask them, save nothing
        assert r["changed"] is False and r["clashes_with"]["id"] == _goal(root)
        assert "Ask them" in r["next"]

    run(root, body)
    assert _live(root) == ["Pass the OA"]


def test_the_unconfirmed_revise_of_a_page_that_waits_for_a_yes_is_still_refused(root):
    (root / "me/preferences.md").write_bytes(b"# Preferences\n\n## Coding\n- Vim\n")
    vim = claims.parse("preferences", (root / "me/preferences.md").read_text("utf-8"))[0]["id"]

    async def body(call):
        bad = await call(
            "keepfold_patch",
            {"id": "me/preferences", "op": "revise", "target": vim, "text": "Neovim"},
        )
        assert bad["error"] == "invalid_argument" and "user_confirmed" in bad["message"]

    run(root, body)


# ---- fading and the stale-answer probe ----------------------------------------------


def test_the_log_fades_the_decisions_a_reconsolidation_names_until_it_is_undone(root):
    log = EventLog(Vault(root))
    event = log.append(
        session="cli",
        kind="change",
        source="tutor",
        fields={
            "payload": {
                "note": "patched",
                "change": {
                    "tool": "patch",
                    "id": "goals",
                    "kind": "me",
                    "op": "reconsolidate",
                    "faded": ["d-old"],
                },
            }
        },
    )
    assert reconsolidate.faded(log.view()) == {"d-old"}
    log.append(session="cli", kind="void", source="tutor", fields={"ref": event["id"]})
    assert reconsolidate.faded(log.view()) == frozenset()


def test_a_faded_decision_weighs_08_and_a_page_in_both_sets_both(root):
    note(
        root,
        "decisions/use-postgres.md",
        "title: Use Postgres\nkind: decision\nstatus: accepted\n",
        "# x\n",
    )
    note(
        root,
        "decisions/use-sqlite.md",
        "title: Use SQLite\nkind: decision\nstatus: accepted\n",
        "# y\n",
    )
    index = _index(root)
    older = page_weights.Older(frozenset({"use-sqlite"}), frozenset({"use-postgres"}))
    assert page_weights._weight(index, "use-postgres", False, None, False, older) == pytest.approx(
        page_weights.FADED_WEIGHT
    )
    assert page_weights._weight(index, "use-sqlite", False, None, False, older) == pytest.approx(
        page_weights.STALE_WEIGHT
    )
    assert page_weights._weight(index, "use-postgres", False, None, False, frozenset()) == 1.0


def _index(root):
    from keepfold.catalog import Catalog
    from keepfold.index import Index

    v = Vault(root)
    idx = Index(v, Catalog.load(v))
    idx.refresh()
    return idx


def test_after_a_revise_in_the_window_the_new_line_answers_what_did_i_decide(root, monkeypatch):
    """The stale-answer probe: the decision that said the old wording comes first until the
    revise fades it, and then the new line does."""
    monkeypatch.setattr(semantic, "_embedder", None)
    note(
        root,
        "decisions/use-postgres.md",
        "title: Index database choice\nkind: decision\nstatus: accepted\ndate: 2026-11-01\n"
        "review_on: 2999-01-01\nsummary: Postgres\n",
        "# Index database choice\n",
    )
    ranked = {}

    async def hits(call) -> list[str]:
        out = await call("keepfold_recall", {"query": "what did I decide about the index database"})
        return [h["id"] for h in out["hits"]]

    async def body(call):
        old = await _guess(call, root, "Decided to use Postgres for the index database")
        await call("keepfold_context")
        r = await call(
            "keepfold_patch",
            {
                "id": "me/goals",
                "op": "revise",
                "target": old,
                "text": "Decided to use SQLite for the index database",
            },
        )
        assert "held" not in r
        ranked["faded"] = await hits(call)
        monkeypatch.setattr(reconsolidate, "faded", lambda view: frozenset())  # as if not revised
        ranked["plain"] = await hits(call)

    run(root, body)
    assert next(c for c in _changes(root) if c.get("op") == "reconsolidate")["faded"] == [
        "use-postgres"
    ]
    assert ranked["plain"][:2] == ["use-postgres", "goals"]  # the stale answer
    assert ranked["faded"][:2] == ["goals", "use-postgres"]  # the new line first
