"""Bug review 7 Dec late, #6 and #7: a space whose folder is gone is left out of Home and the
new-hire pack; a line a steward's edit added is credited to the steward only."""

from __future__ import annotations

from keepfold_business import access, onboarding, policy, queue, spaces
from test_onboarding import Clock, seed_who, view  # noqa: F401
from test_onboarding import w as w
from webkit import call

from keepfold import seams
from keepfold.events import EventLog
from keepfold.vault import Vault


def _as(w, who, v):
    return seams.acting_as(policy.Caller(policy.Principal(w.ids[who], "mcp", None, "t"), v))


def test_a_space_with_no_folder_is_skipped_not_a_failure(w):
    seed_who(w)
    v = view(w, "c")
    with _as(w, "c", v):  # a pending proposal in hr is what made Home's queue read fail
        queue.propose(w.root, v, "ops", "keepfold_add", {"kind": "note", "title": "t"}, "app")
    # removed the way the app removes a space: the proposal above opened hr's index, and Windows
    # refuses a bare rmtree over an open index.db (the refresher drops its watch, the file closes)
    with seams.acting_as(access.SYSTEM):
        spaces._remove_vault(spaces.space_root(w.root, "hr"))
    home = call(w, "a", "GET", "/api/team/home")
    pack = call(w, "a", "GET", "/api/team/onboarding")
    assert home.status_code == 200 and pack.status_code == 200, (home.text, pack.text)
    assert [s["space"] for s in pack.json()["spaces"]] == ["ops"]
    assert home.json()["review"]["count"] == 1


def test_a_steward_edited_line_is_credited_once(w):
    v, va = view(w, "c"), view(w, "a")
    with _as(w, "c", v):
        q = queue.propose(
            w.root, v, "ops", "keepfold_add", {"kind": "note", "title": "Plan one"}, "app"
        )["id"]
    with _as(w, "a", va):
        assert queue.approve(w.root, va, "ops", q, edits={"title": "Plan one by ann"})["ok"]
    with seams.acting_as(access.SYSTEM):
        events = list(EventLog(Vault(spaces.space_root(w.root, "ops"))).iter_events())
    done = [e["payload"] for e in events if (e.get("payload") or {}).get("kind") == "queue_done"]
    lines, steward = set(done[0]["lines"]), set(done[0]["steward_lines"])
    assert steward and steward <= lines  # the edit added a line, and it is among the final lines
    with seams.acting_as(access.SYSTEM):
        _t, _w, people = onboarding._space_events(w.root, "ops", "2000-01-01")
    assert people[w.ids["a"]] == len(steward) and people[w.ids["c"]] == len(lines - steward)
    assert sum(people.values()) == len(lines)
