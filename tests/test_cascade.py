"""Lifecycle cascades (keepfold.cascade): once a premise changes (a test has its result, a decision
is superseded, a goal or profile line is revised), the plans, decisions and goal lines resting
on it are served "(ask)" with why, prime's `next` asks whether a plan is still on, and nothing
is written to the user's pages. A plan that still rests on a pending test stays current."""

from datetime import UTC, datetime

import numpy as np
from hypothesis import given
from hypothesis import strategies as st

from keepfold import cascade, cli, semantic
from keepfold.events import EventLog
from keepfold.mcp_server import Keepfold
from keepfold.vault import Vault


def test_names_take_capitalised_runs_not_first_words_months_or_lone_numbers():
    got = cascade.names("Clear GATE 2027 with a rank under 1000")
    assert {"GATE", "GATE 2027"} <= got
    assert not {"Clear", "1000", "2027"} & got
    assert "May" not in cascade.names("CA Inter May 2027 attempt clear karna hai")
    assert "NCLEX" in cascade.names("NCLEX pass aayi US-il nurse aakanam")  # an acronym leads
    assert cascade.names("मैं लक्ष्मी नगर, दिल्ली में रहता हूँ") == {"लक्ष्मी नगर"}  # caseless: a pair


def test_dropped_keeps_what_the_newer_line_still_says_and_shared_matches_whole_words():
    old = "Clear GATE 2027 with a rank under 1000"
    gone = cascade.dropped(old, "Drop GATE; focus on campus placements this year")
    assert "GATE 2027" in gone and "GATE" not in gone
    assert cascade.shared(old, gone, "Engineering maths for GATE 2027") == "GATE 2027"
    assert cascade.shared(old, gone, "GATE maths revision") == ""
    ca = "CA Inter May 2027 attempt clear karna hai"
    gone = cascade.dropped(ca, "CA chhod diya; ab CAT 2026 ki taiyari")
    assert cascade.shared(ca, gone, "CA Inter accounts revision") == "CA Inter"
    assert cascade.shared(ca, gone, "Interview aur aptitude") == ""  # Inter is no Interview
    assert cascade.dropped(old, None) == cascade.names(old)  # retired: every name goes


def test_han_names_are_pieces_and_the_shared_one_is_the_longest():
    old = "明年去新加坡工作"
    gone = cascade.dropped(old, "不去新加坡了，留在深圳发展")
    assert "新加坡" not in gone and "坡工作" in gone
    assert cascade.shared(old, gone, "新加坡工作签证材料") == "新加坡工作"
    assert cascade.shared(old, gone, "每天两道算法题") == ""


def test_a_past_line_that_came_back_is_no_premise():
    rows = [{"page": "goals", "id": "c-aaaaa", "status": "past", "section": "Past",
             "text": "Clear GATE 2027 (until 2026-09-01 → ^c-bbbbb)"},
            {"page": "goals", "id": "c-bbbbb", "status": "past", "section": "Past",
             "text": "Drop GATE (until 2026-10-01 → ^c-ccccc)"},
            {"page": "goals", "id": "c-ccccc", "status": "live", "section": "Now",
             "text": "Clear GATE 2027 again"}]
    [first, _] = cascade.premises(rows)
    assert first == {"page": "goals", "id": "c-aaaaa", "old": "Clear GATE 2027",
                     "new": "Clear GATE 2027 again", "day": "2026-09-01"}
    assert cascade.dropped(first["old"], first["new"]) == set()


class World:
    """A fresh vault and its server core on a clock, driven through the tools as a chat does."""

    def __init__(self, root):
        cli._init(root)
        self.root, self.now = root, [datetime(2026, 6, 1, 6, tzinfo=UTC)]
        self.k = Keepfold(Vault(root))
        self.k.sessions.clock = lambda: self.now[0]

    def at(self, day: str) -> World:
        self.now[0] = datetime.fromisoformat(day).replace(hour=6, tzinfo=UTC)
        return self

    def __call__(self, name: str, **kw) -> dict:
        out = self.k._call(name, getattr(self.k, name), kw)
        assert "error" not in out, out
        return out


def _goal(w, text, page="goals", section="Now"):
    return w("keepfold_patch", id=f"me/{page}", op="append_to_section", target=section,
             text=f"- {text}", user_confirmed=True)


def _world(tmp_path):
    w = World(tmp_path / "vault")
    w.at("2026-06-01")
    ids = {"job": _goal(w, "I work at Finly as a backend engineer", "profile",
                        "Background")["claim"],
           "gate-goal": _goal(w, "Clear GATE 2027 with a rank under 1000")["claim"]}
    _goal(w, "Get promoted to staff engineer at Finly by 2027")
    ids["oa"] = w("keepfold_add", kind="assessment", title="Zoho OA",
                  fields={"date": "2026-09-05", "kind": "oa", "company": "Zoho"})["id"]
    ids["iv"] = w("keepfold_add", kind="assessment", title="Infosys interview",
                  fields={"date": "2026-12-15", "kind": "interview",
                          "company": "Infosys"})["id"]
    oa, iv = ids["oa"], ids["iv"]
    for key, title, steps in (("sprint", "Zoho OA sprint", f"- [ ] Two mocks before [[{oa}]]"),
                              ("prep", "Interview prep", f"- [ ] Aptitude for [[{oa}]]\n"
                               f"- [ ] HR answers for [[{iv}]]")):
        ids[key] = w("keepfold_add", kind="track", title=title,
                     fields={"status": "active", "summary": "Practice"})["id"]
        w("keepfold_patch", id=ids[key], op="append_to_section", target="Steps", text=steps)
    ids["gate"] = w("keepfold_add", kind="track", title="GATE maths revision",
                    fields={"status": "active", "summary": "Engineering maths for GATE 2027"})["id"]
    ids["pg"] = w("keepfold_add", kind="decision", title="Use Postgres for the app",
                  fields={"date": "2026-06-01", "status": "accepted",
                          "summary": "Postgres as the database"})["id"]
    ids["host"] = w("keepfold_add", kind="decision", title="Host the app database on Render",
                    fields={"date": "2026-06-02", "status": "accepted",
                            "summary": "Render's free Postgres plan", "related": [ids["pg"]]})["id"]
    w.at("2026-09-06")("keepfold_log", kind="assessment_result",
                       payload={"assessment": ids["oa"], "outcome": "fail"})
    w.at("2026-09-14")("keepfold_patch", id=ids["pg"], op="set_field", target="status",
                       text="superseded")
    ids["sqlite"] = w("keepfold_add", kind="decision", title="Switch the app to SQLite",
                      fields={"date": "2026-09-14", "status": "accepted",
                              "summary": "SQLite instead", "related": [ids["pg"]]})["id"]
    w.at("2026-10-20")("keepfold_patch", id="me/goals", op="revise", target=ids["gate-goal"],
                       text="Drop GATE; focus on campus placements this year",
                       user_confirmed=True)
    w("keepfold_patch", id="me/profile", op="revise", target=ids["job"],
      text="I now work at Paystream as a senior backend engineer", user_confirmed=True)
    w.at("2026-12-05")
    return w, ids


def test_plans_decisions_and_goals_resting_on_a_changed_premise_are_asked_about(tmp_path):
    w, ids = _world(tmp_path)
    before = {p: p.read_bytes() for p in (w.root / "tracks").glob("*.md")}
    plans = w("keepfold_context", scope="projects")["context"].split("## Plans\n", 1)[1]
    line = {i: next(ln for ln in plans.splitlines() if f"[[{i}]]" in ln)
            for i in ("sprint", "prep", "gate") for i in [ids[i]]}
    assert f"(ask) [[{ids['oa']}]] is done" in line[ids["sprint"]]
    assert "(ask)" not in line[ids["prep"]]  # its interview is still ahead (anti-trap)
    assert "(ask) me/goals changed: GATE 2027" in line[ids["gate"]]
    assert plans.index(f"[[{ids['prep']}]]") < plans.index(f"[[{ids['sprint']}]]")  # current first

    hits = {h["id"]: h for h in w("keepfold_recall", query="app database Postgres Render SQLite",
                                   limit=8)["hits"]}
    assert hits[ids["host"]]["ask"] == f"[[{ids['pg']}]] is superseded"
    assert "ask" not in hits[ids["sqlite"]]  # it replaced the old one: no ask
    found = {h["id"]: h for h in w("keepfold_find", kind="track")["hits"]}
    assert found[ids["sprint"]]["ask"] == f"[[{ids['oa']}]] is done"
    assert "ask" not in found[ids["prep"]]

    goals = w("keepfold_context", scope="all")["context"].split("## Goals\n", 1)[1]
    assert "Get promoted to staff engineer at Finly by 2027 (ask)" in goals  # job-to-goal

    nxt = w("keepfold_prime", prompt="Plan my practice for today")["next"]
    assert f"Is [[{ids['sprint']}]] still on? [[{ids['oa']}]] is done." in nxt
    assert f"Is [[{ids['gate']}]] still on? me/goals changed." in nxt
    assert f"[[{ids['prep']}]]" not in nxt and "GATE 2027" not in nxt  # no note text in next
    assert before == {p: p.read_bytes() for p in (w.root / "tracks").glob("*.md")}


class Promo:
    """A warm embedder: lines about a promotion point one way, every other line its own way."""

    def __call__(self, texts):
        out = np.zeros((len(texts), 64), dtype=np.float32)
        for k, t in enumerate(texts):
            out[k, 0 if "promot" in t.lower() else 1 + k % 63] = 1
        return out


def test_a_meaning_guess_is_recorded_when_the_line_changes_and_served_without_a_model(
        tmp_path, monkeypatch):
    w = World(tmp_path / "vault")
    job = _goal(w, "I work at Finly as a backend engineer", "profile", "Background")["claim"]
    _goal(w, "Get promoted to staff engineer at Finly by 2027")
    ids = {k: w("keepfold_add", kind="track", title=t, fields={"status": "active",
                                                              "summary": s})["id"]
           for k, t, s in (("promo", "Staff promotion packet", "Design docs for the review"),
                           ("cloud", "Cloud reading list", "One chapter a week"))}
    monkeypatch.setattr(semantic, "_embedder", Promo())  # a model in memory while it changes
    w.at("2026-08-25")("keepfold_patch", id="me/profile", op="revise", target=job,
                       text="I now work at Paystream", user_confirmed=True)
    [rests] = [e["payload"]["change"]["rests"] for e in EventLog(w.k.vault).iter_events()
               if e["kind"] == "change" and "rests" in e["payload"]["change"]]
    assert rests == {"rule": cascade.RULE, "on": {job: [ids["promo"]]}}  # via the Finly goal
    monkeypatch.setattr(semantic, "_embedder", None)  # none now: served as recorded
    plans = w("keepfold_context", scope="projects")["context"]
    assert f"[[{ids['promo']}]] Staff promotion packet (ask) me/profile changed" in plans
    assert f"[[{ids['cloud']}]] Cloud reading list (ask)" not in plans
    # a guess another rule made is not trusted
    other = {"kind": "change", "id": "e1", "payload": {"change": {
        "id": "profile", "rests": {"rule": cascade.RULE + 1, "on": {job: [ids["cloud"]]}}}}}
    assert cascade._guessed([other]) == {}


def test_a_plan_made_after_the_change_or_marked_done_is_not_asked_about(tmp_path):
    w, ids = _world(tmp_path)
    late = w("keepfold_add", kind="track", title="GATE 2027 mocks",
             fields={"status": "active", "summary": "Back on GATE 2027"})["id"]
    w("keepfold_patch", id=ids["sprint"], op="set_field", target="status", text="done")
    plans = w("keepfold_context", scope="projects")["context"]
    assert f"[[{late}]] GATE 2027 mocks" in plans and f"[[{late}]] GATE 2027 mocks (ask)" \
        not in plans
    assert f"[[{ids['sprint']}]]" not in plans
    assert f"[[{ids['sprint']}]]" not in w("keepfold_prime", prompt="plan my day")["next"]


def test_a_client_never_gets_a_why_naming_a_page_outside_its_scopes(tmp_path):
    from keepfold import profiles
    w, ids = _world(tmp_path)
    sprint, oa, host, pg = ids["sprint"], ids["oa"], ids["host"], ids["pg"]
    asks = {h["id"]: h.get("ask") for h in w("keepfold_find", kind="track")["hits"]}
    assert asks[sprint] == f"[[{oa}]] is done"  # control: the owner's own call sees them
    assert asks[ids["gate"]] == "me/goals changed"
    profiles.save(w.k.vault, {"profiles": [{"match": "gemini", "scopes": ["coding"]}],
                              "unknown": ["all"]})
    w.k.over_mcp, w.k.sessions.client = True, "gemini-cli-mcp-client"
    assert "learning" not in (w.k._scopes() or {"learning"})  # control: the scope is really off
    # before its index is rebuilt for these scopes, the cached fold is filtered (a test's why)
    assert sprint not in w.k._cascade() and host in w.k._cascade()
    out = w("keepfold_find", kind="track")
    asks = {h["id"]: h.get("ask") for h in out["hits"]}
    assert asks[sprint] is None and f"[[{oa}]] is done" not in out["text"]
    assert asks[ids["gate"]] is None  # me/goals is outside the coding scope too
    assert w.k._cascade() == {host: (f"[[{pg}]] is superseded", "")}  # decisions: every scope


def test_caseless_and_lowercase_names_are_word_pairs_without_function_words():
    deva = "मैं लक्ष्मी नगर, दिल्ली में किराये के कमरे में रहता हूँ"  # के splits किराये from कमरे
    assert cascade.names(deva) == {"लक्ष्मी नगर"}
    mal = "ഞാൻ തിരുവനന്തപുരം ടെക്നോപാർക്കിൽ ജോലി ചെയ്യുന്നു"
    assert cascade.names(mal) == {"തിരുവനന്തപുരം ടെക്നോപാർക്കിൽ", "ടെക്നോപാർക്കിൽ ജോലി", "ജോലി ചെയ്യുന്നു"}
    assert "backend engineer" in cascade.names("I work at Finly as a backend engineer")
    assert cascade.dropped(deva, "मैं अब नोएडा सेक्टर 62 में फ्लैट में रहता हूँ") \
        == {"लक्ष्मी नगर"}
    assert cascade.shared(deva, cascade.names(deva), "लक्ष्मी नगर का पता बदलना है") == "लक्ष्मी नगर"
    assert cascade.shared(deva, cascade.names(deva), "Backend Engineer prep") == ""
    gone = cascade.dropped("I work at Finly as a backend engineer", "I now work at Paystream")
    assert cascade.shared("x", gone, "Backend Engineer interview prep") == "backend engineer"


def test_common_words_alone_are_no_name_in_any_script():
    for text in ("मैं और तुम का है", "यह मेरा है और वह भी", "ഞാൻ ഒരു ആണ് ഇത് ഉണ്ട്", "it is on the day to do",
                 "mera ka hai aur ab ho"):
        assert not cascade.names(text)
    # one shared function word is no match: a pair of content words is
    gone = cascade.dropped("मैं लक्ष्मी नगर में रहता हूँ", "मैं अब नोएडा में रहता हूँ")
    assert not cascade.shared("x", gone, "मैं और मेरी पढ़ाई में लगा हूँ")
    assert not cascade.shared("x", gone, "नगर निगम की रसीद")  # one word of the pair


@given(st.lists(st.sampled_from(sorted(cascade._STOP)), max_size=12), st.sampled_from([" ", ", "]))
def test_names_never_return_a_stopword_only_phrase(words, sep):
    assert not cascade.names(sep.join(words))


def test_a_plan_resting_on_a_goal_that_rests_on_a_premise_is_asked_by_words():
    rows = [{"page": "profile", "id": "c-aaaaa", "status": "past", "section": "Past",
             "text": "I work at Finly as a backend engineer (until 2026-08-25 → ^c-bbbbb)"},
            {"page": "profile", "id": "c-bbbbb", "status": "live", "section": "Background",
             "text": "I now work at Paystream as a senior backend engineer"},
            {"page": "goals", "id": "c-ggggg", "status": "live", "section": "Now",
             "text": "Get promoted to staff engineer at Finly by 2027"}]

    def note(title, summary, kind="track"):
        return {"kind": kind, "title": title, "fields": {"status": "active", "summary": summary},
                "body": ""}

    notes = {"profile": note("p", "", "me"), "goals": note("g", "", "me"),
             "staff-promotion-packet": note("Staff promotion packet", "Collect impact notes"),
             "aws-plan": note("AWS exam study plan", "Practice tests"),
             "engineer-wiki": note("Engineer wiki", "Backend engineer reading")}
    got = cascade.pages(notes, [], rows, [])
    assert got["staff-promotion-packet"] == ("me/profile changed", "staff")
    assert "aws-plan" not in got
    assert "engineer-wiki" not in got  # engineer: the newer line still says it


def test_a_name_matches_whole_words_with_their_vowel_signs():
    assert not cascade._has("मुझे पुणे शहरा पसंद", "पुणे शहर")  # शहरा is another word
    assert cascade._has("मुझे पुणे शहर पसंद", "पुणे शहर")
    assert not cascade._has("കൊച്ചി നഗരം", "കൊച്ചി നഗര")  # a trailing sign: another word
    assert cascade._has("ഞാൻ കൊച്ചി നഗര ജോലി", "കൊച്ചി നഗര")
