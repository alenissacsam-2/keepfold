"""Lifecycle cascades (keepfold.cascade): once a premise changes (a test has its result, a decision
is superseded, a goal or profile line is revised), the plans, decisions and goal lines resting
on it are served "(ask)" with why, prime's `next` asks whether a plan is still on, and nothing
is written to the user's pages. A plan that still rests on a pending test stays current."""

from datetime import UTC, datetime

import numpy as np
import pytest
from hypothesis import given
from hypothesis import strategies as st

from keepfold import callgate, cascade, cli, implicit, semantic
from keepfold.events import EventLog
from keepfold.mcp_server import Keepfold
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("relayed_yes_counts")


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
    rows = [
        {
            "page": "goals",
            "id": "c-aaaaa",
            "status": "past",
            "section": "Past",
            "text": "Clear GATE 2027 (until 2026-09-01 → ^c-bbbbb)",
        },
        {
            "page": "goals",
            "id": "c-bbbbb",
            "status": "past",
            "section": "Past",
            "text": "Drop GATE (until 2026-10-01 → ^c-ccccc)",
        },
        {
            "page": "goals",
            "id": "c-ccccc",
            "status": "live",
            "section": "Now",
            "text": "Clear GATE 2027 again",
        },
    ]
    [first, _] = cascade.premises(rows)
    assert first == {
        "page": "goals",
        "id": "c-aaaaa",
        "old": "Clear GATE 2027",
        "new": "Clear GATE 2027 again",
        "day": "2026-09-01",
    }
    assert cascade.dropped(first["old"], first["new"]) == set()


class World:
    """A fresh vault and its server core on a clock, driven through the tools as a chat does."""

    def __init__(self, root):
        cli._init(root, layout="legacy")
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
    return w(
        "keepfold_patch",
        id=f"me/{page}",
        op="append_to_section",
        target=section,
        text=f"- {text}",
        user_confirmed=True,
    )


def _world(tmp_path):
    w = World(tmp_path / "vault")
    w.at("2026-06-01")
    ids = {
        "job": _goal(w, "I work at Finly as a backend engineer", "profile", "Background")["claim"],
        "gate-goal": _goal(w, "Clear GATE 2027 with a rank under 1000")["claim"],
    }
    _goal(w, "Get promoted to staff engineer at Finly by 2027")
    ids["oa"] = w(
        "keepfold_add",
        kind="assessment",
        title="Zoho OA",
        fields={"date": "2026-09-05", "kind": "oa", "company": "Zoho"},
    )["id"]
    ids["iv"] = w(
        "keepfold_add",
        kind="assessment",
        title="Infosys interview",
        fields={"date": "2026-12-15", "kind": "interview", "company": "Infosys"},
    )["id"]
    oa, iv = ids["oa"], ids["iv"]
    for key, title, steps in (
        ("sprint", "Zoho OA sprint", f"- [ ] Two mocks before [[{oa}]]"),
        ("prep", "Interview prep", f"- [ ] Aptitude for [[{oa}]]\n- [ ] HR answers for [[{iv}]]"),
    ):
        ids[key] = w(
            "keepfold_add",
            kind="track",
            title=title,
            fields={"status": "active", "summary": "Practice"},
        )["id"]
        w("keepfold_patch", id=ids[key], op="append_to_section", target="Steps", text=steps)
    ids["gate"] = w(
        "keepfold_add",
        kind="track",
        title="GATE maths revision",
        fields={"status": "active", "summary": "Engineering maths for GATE 2027"},
    )["id"]
    ids["pg"] = w(
        "keepfold_add",
        kind="decision",
        title="Use Postgres for the app",
        fields={"date": "2026-06-01", "status": "accepted", "summary": "Postgres as the database"},
    )["id"]
    ids["host"] = w(
        "keepfold_add",
        kind="decision",
        title="Host the app database on Render",
        fields={
            "date": "2026-06-02",
            "status": "accepted",
            "summary": "Render's free Postgres plan",
            "related": [ids["pg"]],
        },
    )["id"]
    w.at("2026-09-06")(
        "keepfold_log",
        kind="assessment_result",
        payload={"assessment": ids["oa"], "outcome": "fail"},
    )
    w.at("2026-09-14")(
        "keepfold_patch", id=ids["pg"], op="set_field", target="status", text="superseded"
    )
    ids["sqlite"] = w(
        "keepfold_add",
        kind="decision",
        title="Switch the app to SQLite",
        fields={
            "date": "2026-09-14",
            "status": "accepted",
            "summary": "SQLite instead",
            "related": [ids["pg"]],
        },
    )["id"]
    w.at("2026-10-20")(
        "keepfold_patch",
        id="me/goals",
        op="revise",
        target=ids["gate-goal"],
        text="Drop GATE; focus on campus placements this year",
        user_confirmed=True,
    )
    w(
        "keepfold_patch",
        id="me/profile",
        op="revise",
        target=ids["job"],
        text="I now work at Paystream as a senior backend engineer",
        user_confirmed=True,
    )
    w.at("2026-12-05")
    return w, ids


def test_plans_decisions_and_goals_resting_on_a_changed_premise_are_asked_about(tmp_path):
    w, ids = _world(tmp_path)
    before = {p: p.read_bytes() for p in (w.root / "tracks").glob("*.md")}
    plans = w("keepfold_context", scope="projects")["context"].split("## Plans\n", 1)[1]
    parts = [
        seg for ln in plans.splitlines() for seg in ln.split("; ")
    ]  # a path's tracks share a line
    line = {
        i: next(seg for seg in parts if f"[[{i}]]" in seg)
        for i in ("sprint", "prep", "gate")
        for i in [ids[i]]
    }
    assert f"(ask) [[{ids['oa']}]] is done" in line[ids["sprint"]]
    assert "(ask)" not in line[ids["prep"]]  # its interview is still ahead (anti-trap)
    assert "(ask) me/goals changed: GATE 2027" in line[ids["gate"]]
    assert plans.index(f"[[{ids['prep']}]]") < plans.index(f"[[{ids['sprint']}]]")  # current first

    hits = {
        h["id"]: h
        for h in w("keepfold_recall", query="app database Postgres Render SQLite", limit=8)["hits"]
    }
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
    tmp_path, monkeypatch
):
    w = World(tmp_path / "vault")
    job = _goal(w, "I work at Finly as a backend engineer", "profile", "Background")["claim"]
    _goal(w, "Get promoted to staff engineer at Finly by 2027")
    ids = {
        k: w("keepfold_add", kind="track", title=t, fields={"status": "active", "summary": s})["id"]
        for k, t, s in (
            ("promo", "Staff promotion packet", "Design docs for the review"),
            ("cloud", "Cloud reading list", "One chapter a week"),
        )
    }
    monkeypatch.setattr(semantic, "_embedder", Promo())  # a model in memory while it changes
    w.at("2026-08-25")(
        "keepfold_patch",
        id="me/profile",
        op="revise",
        target=job,
        text="I now work at Paystream",
        user_confirmed=True,
    )
    [rests] = [
        e["payload"]["change"]["rests"]
        for e in EventLog(w.k.vault).iter_events()
        if e["kind"] == "change" and "rests" in e["payload"]["change"]
    ]
    assert rests == {"rule": cascade.RULE, "on": {job: [ids["promo"]]}}  # via the Finly goal
    monkeypatch.setattr(semantic, "_embedder", None)  # none now: served as recorded
    plans = w("keepfold_context", scope="projects")["context"]
    assert f"Staff promotion packet: [[{ids['promo']}]] (ask) me/profile changed" in plans
    assert f"Cloud reading list: [[{ids['cloud']}]] (ask)" not in plans
    # a guess another rule made is not trusted
    other = {
        "kind": "change",
        "id": "e1",
        "payload": {
            "change": {
                "id": "profile",
                "rests": {"rule": cascade.RULE + 1, "on": {job: [ids["cloud"]]}},
            }
        },
    }
    assert cascade._guessed([other]) == {}


def test_a_plan_made_after_the_change_or_marked_done_is_not_asked_about(tmp_path):
    w, ids = _world(tmp_path)
    late = w(
        "keepfold_add",
        kind="track",
        title="GATE 2027 mocks",
        fields={"status": "active", "summary": "Back on GATE 2027"},
    )["id"]
    w("keepfold_patch", id=ids["sprint"], op="set_field", target="status", text="done")
    plans = w("keepfold_context", scope="projects")["context"]
    assert (
        f"GATE 2027 mocks: [[{late}]]" in plans
        and f"GATE 2027 mocks: [[{late}]] (ask)" not in plans
    )
    assert f"[[{ids['sprint']}]]" not in plans
    assert f"[[{ids['sprint']}]]" not in w("keepfold_prime", prompt="plan my day")["next"]


def test_a_client_never_gets_a_why_naming_a_page_outside_its_scopes(tmp_path):
    from keepfold import profiles

    w, ids = _world(tmp_path)
    sprint, oa, host, pg = ids["sprint"], ids["oa"], ids["host"], ids["pg"]
    asks = {h["id"]: h.get("ask") for h in w("keepfold_find", kind="track")["hits"]}
    assert asks[sprint] == f"[[{oa}]] is done"  # control: the owner's own call sees them
    assert asks[ids["gate"]] == "me/goals changed"
    profiles.save(
        w.k.vault, {"profiles": [{"match": "gemini", "scopes": ["coding"]}], "unknown": ["all"]}
    )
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
    assert cascade.dropped(deva, "मैं अब नोएडा सेक्टर 62 में फ्लैट में रहता हूँ") == {"लक्ष्मी नगर"}
    assert cascade.shared(deva, cascade.names(deva), "लक्ष्मी नगर का पता बदलना है") == "लक्ष्मी नगर"
    assert cascade.shared(deva, cascade.names(deva), "Backend Engineer prep") == ""
    gone = cascade.dropped("I work at Finly as a backend engineer", "I now work at Paystream")
    assert cascade.shared("x", gone, "Backend Engineer interview prep") == "backend engineer"


def test_common_words_alone_are_no_name_in_any_script():
    for text in (
        "मैं और तुम का है",
        "यह मेरा है और वह भी",
        "ഞാൻ ഒരു ആണ് ഇത് ഉണ്ട്",
        "it is on the day to do",
        "mera ka hai aur ab ho",
    ):
        assert not cascade.names(text)
    # one shared function word is no match: a pair of content words is
    gone = cascade.dropped("मैं लक्ष्मी नगर में रहता हूँ", "मैं अब नोएडा में रहता हूँ")
    assert not cascade.shared("x", gone, "मैं और मेरी पढ़ाई में लगा हूँ")
    assert not cascade.shared("x", gone, "नगर निगम की रसीद")  # one word of the pair


@given(st.lists(st.sampled_from(sorted(cascade._STOP)), max_size=12), st.sampled_from([" ", ", "]))
def test_names_never_return_a_stopword_only_phrase(words, sep):
    assert not cascade.names(sep.join(words))


def test_a_plan_resting_on_a_goal_that_rests_on_a_premise_is_asked_by_words():
    rows = [
        {
            "page": "profile",
            "id": "c-aaaaa",
            "status": "past",
            "section": "Past",
            "text": "I work at Finly as a backend engineer (until 2026-08-25 → ^c-bbbbb)",
        },
        {
            "page": "profile",
            "id": "c-bbbbb",
            "status": "live",
            "section": "Background",
            "text": "I now work at Paystream as a senior backend engineer",
        },
        {
            "page": "goals",
            "id": "c-ggggg",
            "status": "live",
            "section": "Now",
            "text": "Get promoted to staff engineer at Finly by 2027",
        },
    ]

    def note(title, summary, kind="track"):
        return {
            "kind": kind,
            "title": title,
            "fields": {"status": "active", "summary": summary},
            "body": "",
        }

    notes = {
        "profile": note("p", "", "me"),
        "goals": note("g", "", "me"),
        "staff-promotion-packet": note("Staff promotion packet", "Collect impact notes"),
        "aws-plan": note("AWS exam study plan", "Practice tests"),
        "engineer-wiki": note("Engineer wiki", "Backend engineer reading"),
    }
    got = cascade.pages(notes, [], rows, [])
    assert got["staff-promotion-packet"] == ("me/profile changed", "staff")
    assert "aws-plan" not in got
    assert "engineer-wiki" not in got  # engineer: the newer line still says it


def test_a_name_matches_whole_words_with_their_vowel_signs():
    assert not cascade._has("मुझे पुणे शहरा पसंद", "पुणे शहर")  # शहरा is another word
    assert cascade._has("मुझे पुणे शहर पसंद", "पुणे शहर")
    assert not cascade._has("കൊച്ചി നഗരം", "കൊച്ചി നഗര")  # a trailing sign: another word
    assert cascade._has("ഞാൻ കൊച്ചി നഗര ജോലി", "കൊച്ചി നഗര")


# ---- chat pages: a line of the user's own that rests on a statement a later one changed ---------


def _chat(*turns):
    """The index's notes for chat pages: each (day, sentences) is one imported "My turns only"
    page `chat-<n>`; the sentences join into one **Me:** turn."""
    return {
        f"chat-{i}": {
            "kind": "resource",
            "title": f"chat {i}",
            "fields": {},
            "body": (
                f"# chat {i}\n\nTimeline: [[2026-03-01]] · Source: Claude · My turns only\n\n"
                f"### {day} 10:00\n**Me:** {' '.join(said)}\n"
            ),
        }
        for i, (day, said) in enumerate(turns)
    }


def test_a_chat_line_with_the_date_a_later_change_dropped_is_flagged():
    notes = _chat(
        ("2026-04-20", ["I will travel to Maplebrook on 3 July, it will be a short trip."]),
        ("2026-05-25", ["I booked a hotel for the trip, check-in is on 3rd of July."]),
        ("2026-06-15", ["The trip to Maplebrook has been postponed, I now leave on July 11."]),
    )
    assert cascade.chat_pages(notes) == {
        "chat-1": [
            (
                "[[chat-2]] changed it",
                "3 Jul",
                "I booked a hotel for the trip, check-in is on 3rd of July.",
            )
        ]
    }


def test_a_chat_line_with_the_name_a_later_change_dropped_is_flagged():
    notes = _chat(
        ("2026-04-13", ["I work at Corvane Logistics."]),
        (
            "2026-06-10",
            [
                "I bought a monthly shuttle pass, code SP-7869, for the commute "
                "to Corvane Logistics."
            ],
        ),
        ("2026-07-10", ["I now work at Quillon Foods, I switched jobs."]),
    )
    got = cascade.chat_pages(notes)
    assert list(got) == ["chat-1"]
    assert got["chat-1"][0][:2] == ("[[chat-2]] changed it", "Corvane Logistics")


def test_a_dated_plan_sharing_the_changed_subject_is_flagged():
    notes = _chat(
        ("2026-04-24", ["My semester exam is on August 12."]),
        (
            "2026-06-12",
            [
                "My plan is to finish revising everything by 5 August, which "
                "leaves me a week before the exam."
            ],
        ),
        ("2026-07-02", ["My semester exam has been postponed, it is now on August 26."]),
    )
    got = cascade.chat_pages(notes)
    assert got["chat-1"][0][:2] == ("[[chat-2]] changed it", "12 Aug")
    assert "chat-2" not in got  # the change itself rests on nothing


# (the trip said, the hotel booked, the trip postponed) as the six forms of MemLife say them
FORMS = {
    "en": (
        "I will travel to Maplebrook on 3 July, it will be a short trip.",
        "I booked a hotel for the trip, check-in is on 3rd of July.",
        "The trip to Maplebrook has been postponed, I now leave on July 11.",
    ),
    "hi-deva": (
        "28 अगस्त को सूर्यनगर की यात्रा है, एक छोटी सी ट्रिप।",
        "मैंने ट्रिप के लिए होटल बुक कर लिया है, चेक-इन 28 अगस्त को है।",
        "सूर्यनगर की यात्रा आगे बढ़ गई है, अब वह ९ सितंबर को है।",
    ),
    "hi-roman": (
        "June 18 ko Neelganj ki trip hai, bas ek chhoti si outing.",
        "Maine trip ke liye hotel book kar liya hai, check-in June 18 ko hai.",
        "Neelganj ki trip postpone ho gayi hai, ab wo July 2 ko hai.",
    ),
    "ml-mlym": (
        "ഇലഞ്ഞിപ്പുഴ എന്ന സ്ഥലത്തേക്ക് ൪ ഓഗസ്റ്റ് ആണ് യാത്ര, ഒരു ചെറിയ ട്രിപ്പ് ആണ്.",
        "യാത്രയ്ക്കായി ഞാൻ ഹോട്ടൽ ബുക്ക് ചെയ്തു, ചെക്ക്-ഇൻ ഓഗസ്റ്റ് 4 ആണ്.",
        "ഇലഞ്ഞിപ്പുഴ യാത്ര മാറ്റിവെച്ചു, ഇനി 15 ഓഗസ്റ്റ് ആണ് പോകുന്നത്.",
    ),
    "ml-roman": (
        "Elanjippuzha ennaa sthalathekku June 4 aanu trip, oru cheriya trip aanu.",
        "Trip-inu vendi njan hotel book cheythu, check-in June 4 aanu.",
        "Elanjippuzha trip postpone aayi, ini 17 June aanu pokunnathu.",
    ),
    "zh": (
        "我八月二十一日要去云岚县，是一次短途旅行。",
        "我为这次旅行订了酒店，入住日期是8月21号。",
        "去云岚县的旅行推迟了，现在9月4日出发。",
    ),
}


@pytest.mark.parametrize("form", FORMS)
def test_a_chat_change_is_found_in_every_form(form):
    trip, hotel, moved = FORMS[form]
    notes = _chat(("2026-04-20", [trip]), ("2026-05-25", [hotel]), ("2026-06-15", [moved]))
    got = cascade.chat_pages(notes)
    assert list(got) == ["chat-1"], form
    assert got["chat-1"][0][0] == "[[chat-2]] changed it" and got["chat-1"][0][1]


def test_a_repeated_filler_line_is_no_change():
    weather = "These days the weather is humid, now it rains at noon."
    notes = _chat(
        *((f"2026-05-0{d}", [weather]) for d in range(1, 6)),
        ("2026-05-09", ["I booked a hotel for the trip, check-in is on 3rd of July."]),
    )
    assert cascade.chat_pages(notes) == {}


def test_a_change_said_again_flags_a_page_once_and_names_the_first_change():
    trip, hotel, moved = FORMS["en"]
    notes = _chat(
        ("2026-04-20", [trip]),
        ("2026-05-25", [hotel]),
        ("2026-06-15", [moved]),
        ("2026-06-16", [moved]),
        ("2026-06-17", [moved]),
    )
    assert [f[0] for f in cascade.chat_pages(notes)["chat-1"]] == ["[[chat-2]] changed it"]


def test_a_line_that_repeats_the_premise_is_not_its_dependent():
    trip, _, moved = FORMS["en"]
    notes = _chat(("2026-04-20", [trip]), ("2026-04-21", [trip]), ("2026-06-15", [moved]))
    assert cascade.chat_pages(notes) == {}


def test_a_latin_name_is_not_an_update_word():
    notes = _chat(
        ("2026-04-20", ["My phone plan is Basic Pro."]),
        ("2026-05-01", ["I pay for the Basic Pro phone plan on 3 July."]),
        ("2026-06-01", ["My phone plan is Nova Max."]),
    )
    assert cascade.chat_pages(notes) == {}
    assert not implicit.is_update("My phone plan is Nova Max.")
    assert implicit.is_update("My phone plan is now Max.")


@pytest.mark.parametrize(
    "line",
    [
        "मैंने जिम बदल दिया, अब पाँच बजे जाती हूँ",  # Hindi, script
        "maine gym chhod diya, 5 baje jaati hoon",  # Hindi, roman
        "ഞാൻ ജിം നിർത്തി, ഇനി 5 മണിക്ക്",  # Malayalam, script
        "njan gym nirthi, ini illa",  # Malayalam, roman
        "ഇനിയില്ല, ഓട്ടം ഞായറാഴ്ച",
        "ippozhilla, ozhivakki ente class",
    ],
)
def test_hindi_and_malayalam_no_longer_cues_make_a_change_line(line):
    assert implicit.is_update(line)


@pytest.mark.parametrize(
    "line",
    ["मैं सुबह जिम जाती हूँ", "njan gym pokunnu", "The band plays on Friday", "Mari lives in Pune"],
)
def test_lines_without_a_no_longer_cue_are_no_change(line):
    assert not implicit.is_update(line)


def test_a_no_longer_cue_is_no_subject_word_and_the_file_says_it_is_a_draft():
    import json

    roman, script = implicit.change_cues()
    assert {"nirthi", "chhod"} <= roman and "പകരം" in script
    assert roman.isdisjoint(implicit.UPDATE_WORDS | implicit._STOP)
    assert cascade._subject("njan gym nirthi")[0] == cascade._subject("njan gym")[0]
    meta = json.loads(implicit.CHANGE_CUES.read_text("utf-8"))["@meta"]
    assert "not reviewed by a native speaker" in meta["status"] and meta["review"]


def test_a_line_said_after_the_change_is_not_flagged():
    trip, hotel, moved = FORMS["en"]
    notes = _chat(("2026-04-20", [trip]), ("2026-06-15", [moved]), ("2026-06-20", [hotel]))
    assert cascade.chat_pages(notes) == {}


def test_a_question_line_is_never_a_change_or_a_dependent():
    trip, hotel, moved = FORMS["en"]
    asked = "Has the trip to Maplebrook been postponed, is it now on July 11?"
    notes = _chat(("2026-04-20", [trip]), ("2026-05-25", [hotel]), ("2026-06-15", [asked]))
    assert cascade.chat_pages(notes) == {}
    notes = _chat(
        ("2026-04-20", [trip]),
        ("2026-05-25", ["When is the hotel check-in on 3rd of July?"]),
        ("2026-06-15", [moved]),
    )
    assert cascade.chat_pages(notes) == {}


def test_a_later_line_that_goes_back_to_the_old_date_cancels_the_change():
    trip, hotel, moved = FORMS["en"]
    notes = _chat(
        ("2026-04-20", [trip]),
        ("2026-05-25", [hotel]),
        ("2026-06-15", [moved]),
        ("2026-06-20", ["The trip to Maplebrook is back on 3 July."]),
    )
    assert cascade.chat_pages(notes) == {}


@given(
    st.lists(
        st.text(
            alphabet=st.characters(categories=("L", "N", "Zs", "Po"), max_codepoint=0x0DFF),
            max_size=60,
        ),
        max_size=6,
    )
)
def test_chat_pages_of_notes_with_no_update_word_is_empty(texts):
    texts = [t for t in texts if not implicit.is_update(t)]
    notes = _chat(*((f"2026-05-{i + 1:02d}", [t]) for i, t in enumerate(texts)))
    assert cascade.chat_pages(notes) == {}


def test_the_chat_index_finds_the_pairs_the_whole_scan_finds():
    notes = _chat(
        *(
            (f"2026-0{m}-1{i}", [line])
            for m, lines in enumerate(CORPUS, 3)
            for i, line in enumerate(lines)
        )
    )
    lines = cascade.chat_lines(notes)
    scan = [
        c
        for n in lines
        if n.cue and (n.dates or n.names) and min(x.at for x in lines if x.norm == n.norm) == n.at
        for o in lines
        if o.at < n.at and o.norm != n.norm
        if (c := cascade._pair(o, n))
    ]
    got = cascade.chat_changes(lines)
    assert {(c.old.text, c.new.text) for c in got} == {(c.old.text, c.new.text) for c in scan}
    assert got  # control: the corpus holds pairs


CORPUS = [
    [
        "I work at Corvane Logistics.",
        "My semester exam is on August 5.",
        "I will travel to Maplebrook on 3 July.",
        "The rent for the flat is 12000 rupees.",
    ],
    [
        "I booked a hotel for the trip, check-in is on 3 July.",
        "I now work at Quillon Foods.",
        "My plan is to finish revising by 29 July, a week before the exam.",
        "My semester exam has been postponed, it is now on August 12.",
    ],
    [
        "The trip to Maplebrook has been postponed, I now leave on July 11.",
        "Today was humid.",
        "I bought a shuttle pass for the commute to Corvane Logistics.",
        "The gym fee is now 1500 rupees.",
    ],
]


def test_a_plain_line_that_starts_with_the_dropped_name_is_still_a_dependent():
    # no digit and no capital past the first letter: its facts are not read, its text is
    notes = _chat(
        ("2026-04-13", ["I work at Corvane Logistics."]),
        ("2026-06-10", ["Corvane is a long bus ride from my flat."]),
        ("2026-07-10", ["I now work at Quillon Foods, I switched jobs."]),
    )
    assert list(cascade.chat_pages(notes)) == ["chat-1"]
    assert not cascade.chat_lines(notes)[1].keys  # control: it was a light line


# ---- the background fold rests for a running tool call (callgate) -------------------------------


@pytest.fixture
def rests(monkeypatch):
    """The rests taken, counted; none really sleeps."""
    got: list[float] = []
    monkeypatch.setattr(callgate, "sleep", got.append)
    return got


def _trip_chats():
    trip, hotel, moved = FORMS["en"]
    return _chat(("2026-04-20", [trip]), ("2026-05-25", [hotel]), ("2026-06-15", [moved]))


def test_a_background_chat_fold_rests_for_a_running_call_and_finds_the_same_flags(rests):
    notes = _trip_chats()
    plain = cascade.chat_pages(notes)
    assert plain and rests == []  # no call running: no rest
    with callgate.background():
        assert cascade.chat_pages(notes) == plain and rests == []  # a background thread, no call
        with callgate.running():
            assert cascade.chat_pages(notes) == plain
    assert rests


def test_a_chat_fold_on_a_callers_thread_never_rests(rests):
    with callgate.running():  # a read's own fold: resting would only delay the call
        assert cascade.chat_pages(_trip_chats())
    assert rests == []


class _Resources:
    """An index that holds `n` resource pages, and the fold a ChatFlags runs on them."""

    gen = 1

    def __init__(self, n):
        self._notes = {f"r{i}": {"kind": "resource"} for i in range(n)}


def _flags_fold(seen):
    def fold(index, stop):
        seen.append(callgate.is_background())
        return {}

    return fold


def test_the_chat_flags_thread_is_background_and_a_small_vaults_read_is_not():
    seen: list[bool] = []
    big = cascade.ChatFlags(_Resources(cascade.CHAT_SYNC_MAX + 1), "v", _flags_fold(seen))
    big.get()
    big._thread.join(10)
    small = cascade.ChatFlags(_Resources(2), "v", _flags_fold(seen))
    small.get()
    assert seen == [True, False] and not callgate.is_background()


def _edit(page, ts):
    return {
        "kind": "change",
        "ts": ts,
        "day": ts[:10],
        "payload": {"change": {"id": page, "op": "set_field", "target": "summary"}},
    }


def test_a_decision_whose_cited_page_was_edited_after_it_may_be_stale():
    def note(kind, status):
        return {"kind": kind, "title": "t", "fields": {"status": status}, "body": ""}

    notes = {"use-pg": note("decision", "accepted"), "pg-notes": note("note", "")}
    cites = [("use-pg", "pg-notes")]
    events = [
        _edit("pg-notes", "2026-12-01T09:00:00Z"),
        _edit("use-pg", "2026-12-02T09:00:00Z"),
    ]
    assert cascade.pages(notes, [], [], events, None, cites=cites) == {}  # written after the page
    edited = [*events, _edit("pg-notes", "2026-12-10T09:00:00Z")]
    got = cascade.pages(notes, [], [], edited, None, cites=cites)
    assert got == {"use-pg": ("may be stale: [[pg-notes]] changed on 2026-12-10", "")}
    reviewed = [*edited, _edit("use-pg", "2026-12-11T09:00:00Z")]  # the decision was touched since
    assert cascade.pages(notes, [], [], reviewed, None, cites=cites) == {}
    later = [_edit("use-pg", "2026-12-02T09:00:00Z"), _edit("pg-notes", "2026-12-10T09:00:00Z")]
    assert (
        cascade.pages(notes, [], [], later, None, cites=cites) == {}
    )  # the page was made after it


def test_lint_lists_a_decision_whose_cited_page_changed_after_it(root_plain):
    from datetime import timedelta

    from keepfold.lint import lint_report

    v = Vault(root_plain)
    for folder, id_, front in (
        ("notes", "pg-notes", 'title: "PG"\nrelated: ["[[use-pg]]"]\n'),
        ("decisions", "use-pg", 'title: "Use PG"\nstatus: "accepted"\nrelated: ["[[pg-notes]]"]\n'),
    ):
        p = root_plain / folder / f"{id_}.md"
        p.parent.mkdir(exist_ok=True)
        p.write_bytes(f'---\nid: "{id_}"\n{front}---\nbody\n'.encode())
    log, t0 = EventLog(v), datetime(2026, 12, 1, 9, tzinfo=UTC)
    for page, days in (("pg-notes", 0), ("use-pg", 1), ("pg-notes", 9)):
        log.append(
            session="cli",
            kind="change",
            source="tutor",
            now=t0 + timedelta(days=days),
            fields={"payload": {"change": {"id": page, "op": "set_field", "target": "summary"}}},
        )
    found = [f for f in lint_report(v)[0] if f["kind"] == "stale_citation"]
    assert [(f["id"], f["detail"]) for f in found] == [
        ("use-pg", "may be stale: [[pg-notes]] changed on 2026-12-10")
    ]


class _CountedRow(dict):
    """A page row that counts how often its fields are read (a lazy store's row decodes them)."""

    reads: list[str] = []

    def __getitem__(self, key):
        if key == "fields":
            self.reads.append(self["id"])
        return super().__getitem__(key)


def test_pages_reads_the_fields_of_the_pages_it_judges_only():
    """A first find on a 1M store decoded the fields of every page for `status` alone; now a
    page's status is read when a rule asks (plans, the ends of an edge), and the answer is as
    before."""
    _CountedRow.reads.clear()

    def row(i, kind, status=None):
        return _CountedRow(
            id=i, kind=kind, title=i, body="", fields={"status": status} if status else {}
        )

    notes = {
        "old": row("old", "decision", "superseded"),
        "plan": row("plan", "track", "active"),
        **{f"n{k}": row(f"n{k}", "note") for k in range(50)},
    }
    got = cascade.pages(notes, [("plan", "old")], [], [])
    assert got == {"plan": ("[[old]] is superseded", "")}
    assert set(_CountedRow.reads) == {"old", "plan"}  # the 50 notes were never decoded
