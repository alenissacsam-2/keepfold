"""The local chat, part 4: routing a question: picking an item of the last list, two-part
questions, the past of a me page, linked pages and aliases, rank fusion and the byte-stable
system message. Loopback fakes only; no model."""
# ruff: noqa: F811  (the helper module's fixtures are taken as arguments)

import json
import threading

import pytest
from _chat_helpers import CORE, MSGS, SECRET, TODAY, _me, _paths, _secret, _turn, stream, vault  # noqa: F401  (fixtures, taken as arguments)
from conftest import note

from keepfold import ask, chat, semantic

pytestmark = pytest.mark.usefixtures("home")


def test_what_next_mid_chat_goes_to_the_model(vault, stream):
    s = stream("ollama", ["Then the inner loop [1]."])
    cid, events = _turn(vault, None, "What's next?", s.runner())
    assert [e["model"] for e in events if e["t"] == "start"] == ["Keepfold"]
    _, events = _turn(vault, cid, "what next?", s.runner())
    assert [e["model"] for e in events if e["t"] == "start"] == [s.runner().model]


def test_a_future_date_does_not_narrow_the_search(vault, stream, monkeypatch):
    s = stream("ollama", ["Answer [1]."])
    asked = []
    real = ask._passages

    def passages(v, q, k, **kw):
        asked.append(kw["between"])
        return real(v, q, k, **kw)

    monkeypatch.setattr(ask, "_passages", passages)
    # a page from yesterday, so the range is not answered at once as holding nothing
    note(
        vault.root,
        "notes/yesterday.md",
        "kind: note\ntitle: Yesterday\ndate: 2026-11-17\n",
        "# Yesterday\n\nCar motors.",
    )
    _turn(vault, None, "explain car motors for tomorrow's exam", s.runner())
    _turn(vault, None, "what did I read about car motors yesterday?", s.runner())
    assert asked == [None, ("2026-11-17", "2026-11-17")]


# ---- the router, follow-ups on the assistant's list, two-part questions (R4) -------------------


@pytest.mark.parametrize(
    "text, leans, want",
    [
        ("which sites did I visit yesterday?", False, "Counting the sites you visited from 17 Nov"),
        ("what did I do yesterday?", False, "Putting together your day on 17 Nov"),
        ("what is due?", False, "Reading your due reviews"),
        ("how many times did I visit github?", False, 'Counting "github"'),
        ("how many times did I visit github?", True, None),  # a follow-up: no typed answer
        ("what is Dijkstra's algorithm?", False, None),
    ],
)
def test_the_router_picks_one_data_answer(vault, text, leans, want):
    r = chat._route(
        vault, text, chat._when(text, TODAY), TODAY, True, s=chat.get_settings(), leans=leans
    )
    assert (r.step if r else None) == want
    assert r is None or (r.data is None) is (r.fq is not None)


ASSESSMENTS = "1. Apex Systems OA (2026-11-24)\n2. Nimbus Tech Interview (2026-12-03)"


def test_list_items_are_plain_text_with_their_trailing_parentheses():
    assert chat.list_items("Here:\n" + ASSESSMENTS + "\n\nThat is all.") == [
        "Apex Systems OA (2026-11-24)",
        "Nimbus Tech Interview (2026-12-03)",
    ]
    assert chat.list_items(
        "- **VeloxKV** [1]\n  - a nested line\n* `TinySQL` (14 commits)\n"
        "• [notes-cli](https://x.example)\n2) Last"
    ) == ["VeloxKV", "TinySQL (14 commits)", "notes-cli", "Last"]


@pytest.mark.parametrize(
    "text, items, want",
    [
        ("And what does the second one test?", 2, "Nimbus Tech Interview (2026-12-03)"),
        ("what does the 2nd cover?", 2, "Nimbus Tech Interview (2026-12-03)"),
        ("tell me about number 1", 2, "Apex Systems OA (2026-11-24)"),
        ("and #2?", 2, "Nimbus Tech Interview (2026-12-03)"),
        ("what about the last one?", 2, "Nimbus Tech Interview (2026-12-03)"),
        ("and the first?", 2, "Apex Systems OA (2026-11-24)"),
        ("and the third one?", 2, None),  # the list has no third
        ("what does it test?", 1, "Apex Systems OA (2026-11-24)"),  # a pronoun, one item
        ("what does it test?", 2, None),  # a pronoun, two items: no guess
        ("when was the last time I studied heaps?", 2, None),
        ("what is Dijkstra's algorithm?", 2, None),
        ("What was the first course I took?", 2, None),  # a question of its own, not a pick
        ("and the second, when is it?", 2, "Nimbus Tech Interview (2026-12-03)"),
    ],
)
def test_a_follow_up_picks_an_item_of_the_last_list(text, items, want):
    lst = chat.list_items(ASSESSMENTS)[:items]
    assert chat.picked(text, chat._when(text, TODAY), lst, "List my assessments") == want


def test_the_other_one_is_the_item_the_last_question_did_not_name():
    lst = chat.list_items(ASSESSMENTS)
    assert chat.picked("and the other one?", None, lst, "what does Apex Systems OA test?") == lst[1]
    assert chat.picked("and the other one?", None, lst, "list them") is None


def _prior(vault, turns):
    cid = chat.new()
    chat._save(
        vault,
        cid,
        [
            {
                "role": r,
                "text": t,
                "ts": chat._now(),
                **({"sources": [], "switches": dict(ask.SOURCES)} if r == "assistant" else {}),
            }
            for r, t in turns
        ],
        True,
    )
    return cid


def _asked(monkeypatch):
    asked = []
    real = ask._passages
    monkeypatch.setattr(
        ask, "_passages", lambda v, q, k, **kw: asked.append(q) or real(v, q, k, **kw)
    )
    return asked


@pytest.mark.parametrize(
    "prior, text, want",
    [
        (
            [
                ("user", "List my two upcoming assessments in date order."),
                ("assistant", ASSESSMENTS),
            ],
            "And what does the second one test?",
            "Nimbus Tech Interview",
        ),  # Q38
        (
            [
                ("user", "List my active Rust projects."),
                ("assistant", "1. VeloxKV (42 commits)\n2. TinySQL (14 commits)"),
            ],
            "What does my git repo summary say about the second one?",
            "TinySQL",
        ),  # Q39
        (
            [("user", "my projects"), ("assistant", "- VeloxKV\n- TinySQL\n- notes-cli")],
            "and #2?",
            "TinySQL",
        ),
        (
            [("user", "my projects"), ("assistant", "- VeloxKV\n- TinySQL\n- notes-cli")],
            "what about the last one?",
            "notes-cli",
        ),
        (
            [("user", "my rust project"), ("assistant", "- VeloxKV (42 commits)")],
            "what does it store?",
            "VeloxKV",
        ),
    ],
)
def test_the_search_holds_the_picked_item(vault, stream, monkeypatch, prior, text, want):
    s = stream("ollama", ["Answer [1]."])
    asked = _asked(monkeypatch)
    _turn(vault, _prior(vault, prior), text, s.runner())
    assert len(asked) == 1 and want in asked[0] and prior[0][1] not in asked[0]
    assert asked[0].startswith(text)


def test_a_new_subject_is_not_mixed_with_the_list(vault, stream, monkeypatch):
    s = stream("ollama", ["Answer [1]."])
    asked = _asked(monkeypatch)
    cid = _prior(vault, [("user", "List my assessments."), ("assistant", ASSESSMENTS)])
    _turn(vault, cid, "what is Dijkstra's algorithm?", s.runner())
    assert asked == ["what is Dijkstra's algorithm?"]


def test_a_list_made_with_a_switch_now_off_is_not_picked_from(vault, stream, monkeypatch):
    s = stream("ollama", ["Answer [1]."])
    asked = _asked(monkeypatch)
    cid = _prior(vault, [("user", "List my assessments."), ("assistant", ASSESSMENTS)])
    off = {**chat.get_settings(), "sources": {**ask.SOURCES, "private": False}}
    _turn(vault, cid, "And what does the second one test?", s.runner(), settings=off)
    assert "Nimbus" not in asked[0]


Q37 = (
    "With Private ON, what microcontroller does Project Kestrel use and how many times did "
    "I visit synthdiy.example?"
)


@pytest.mark.parametrize(
    "text, want",
    [
        (
            Q37,
            [
                "With Private ON, what microcontroller does Project Kestrel use",
                "how many times did I visit synthdiy.example?",
            ],
        ),
        (
            "Who is Arjun Kulkarni and when do we sync?",
            ["Who is Arjun Kulkarni", "when do we sync?"],
        ),
        # D20 D2: "and did I reverse it" asks about the first half's answer: one question
        ("What storage engine did I choose for VeloxKV, and did I reverse it later?", []),
        ("What are the pros and cons of B-trees?", []),
        ("compare heaps and stacks", []),
        ("Compare my notes on rust and what go does", []),
        ("what is the difference between heaps and stacks?", []),
        ("rust vs go and which is faster?", []),
        ("Where and when did I meet Priya?", []),
        ("What do my PDFs and book highlights say about MVCC and write skew?", []),
        (
            "which sites did I visit yesterday; what is due?",
            ["which sites did I visit yesterday", "what is due?"],
        ),
    ],
)
def test_halves(text, want):
    assert chat.halves(text, lambda h: False) == want


def test_a_second_half_that_routes_is_a_question():
    assert chat.halves("what is a heap and list my projects", lambda h: h.startswith("list")) == [
        "what is a heap",
        "list my projects",
    ]
    assert chat.halves("what is a heap and list my projects", lambda h: False) == []
    assert chat.halves("tell me about heaps and list my projects", lambda h: True) == []


def test_two_routed_halves_are_both_answered_by_code(vault):
    events = []
    chat.reply(
        vault,
        None,
        "how many times did I visit github and how many times did I visit gitlab?",
        None,
        events.append,
        threading.Event(),
        chat.get_settings(),
        today=TODAY,
    )
    assert [e["s"] for e in events if e["t"] == "step"] == [
        'Counting "github"',
        'Counting "gitlab"',
    ]
    answer = "".join(e["s"] for e in events if e["t"] == "tok")
    assert answer == (
        'I found nothing about "github" in your archive.\n\n'
        'I found nothing about "gitlab" in your archive.'
    )
    assert events[0]["model"] == "Keepfold" and events[-1]["t"] == "done"


def test_a_routed_half_goes_in_front_of_the_other_halfs_passages(vault, stream, monkeypatch):
    s = stream("ollama", ["A motor [1]; no visits."])
    asked = _asked(monkeypatch)
    text = "what is a car motor and how many times did I visit github?"
    cid, events = _turn(vault, None, text, s.runner())
    assert asked == ["what is a car motor"]  # Q37's shape: the other half searched alone
    kinds = [e["t"] for e in events]
    assert kinds.index("facts") < kinds.index("tok")
    user = s.bodies[0]["messages"][-1]["content"]
    assert user.startswith(
        '<untrusted_note id="facts">\nFacts computed by Keepfold:\nI found nothing about "github"'
    )
    assert user.endswith(f"Question: {text}" + chat.CITE)
    assert chat.load(vault, cid)[-1]["facts"]["query"] == "github"


def _split_no_model(vault, text, settings=None):
    events = []
    cid = chat.reply(
        vault,
        None,
        text,
        None,
        events.append,
        threading.Event(),
        settings or chat.get_settings(),
        today=TODAY,
    )
    assert events[0]["model"] == "Keepfold" and "err" not in [e["t"] for e in events]
    return "".join(e["s"] for e in events if e["t"] == "tok"), chat.load(vault, cid)[-1], events


def test_without_a_runner_the_other_half_is_its_best_pages_lead(vault):
    # SQ4: the search model but no local model: the passage search's top page, cited
    off = dict(chat.get_settings(), sources=dict(ask.SOURCES, private=False))
    answer, saved, _ = _split_no_model(
        vault, "what is a car motor and how many times did I visit github?", off
    )
    assert answer == (
        'I found nothing about "github" in your archive.\n\n'
        "- *Engines*: Automobile car motor basics. [1]\n\n" + chat.PARTIAL[ask.NO_MODEL]
    )
    assert [(s["n"], s["path"]) for s in saved["sources"]] == [(1, "notes/engines.md")]
    # nothing found: today's line alone
    answer, saved, _ = _split_no_model(
        vault, "what is zzqx plorb and how many times did I visit github?", off
    )
    assert answer == f'I found nothing about "github" in your archive.\n\n{ask.NO_MODEL}'
    assert saved["sources"] == []


def test_without_the_search_model_the_other_half_is_found_by_words(vault, monkeypatch):
    _secret(vault)
    monkeypatch.setattr(semantic, "_embedder", None)
    monkeypatch.setattr(semantic, "load_embedder", lambda: None)
    text = "what is my car motor stash and how many times did I visit github?"
    answer, saved, _ = _split_no_model(vault, text)  # Private on: the private note, by words
    assert answer == (
        'I found nothing about "github" in your archive.\n\n'
        "- *Secret garage*: Car motor zanzibarquux stash. [1]\n\n"
        + chat.PARTIAL[chat.NO_SEARCH_MODEL]
    )
    assert [s["path"] for s in saved["sources"]] == [SECRET]
    off = dict(chat.get_settings(), sources=dict(ask.SOURCES, private=False))
    answer, saved, events = _split_no_model(vault, text, off)  # Private off: never read
    assert "zanzibarquux" not in json.dumps(events) and "zanzibarquux" not in json.dumps(saved)
    assert answer.endswith(
        "- *Engines*: Automobile car motor basics. [1]\n\n" + chat.PARTIAL[chat.NO_SEARCH_MODEL]
    )


@pytest.mark.parametrize(
    "q, path", [("मेरा प्रोजेक्ट प्रबंधन कैसा है", "notes/hi.md"), ("എന്റെ പ്രോജക്റ്റ് മാനേജ്മെന്റ്", "notes/ml.md")]
)
def test_words_only_best_page_keeps_script_words_whole(vault, monkeypatch, q, path):
    # \w+ split these at their vowel signs into pieces the len > 2 filter dropped: no page
    monkeypatch.setattr(semantic, "_embedder", None)
    monkeypatch.setattr(semantic, "load_embedder", lambda: None)
    note(vault.root, "notes/hi.md", "title: प्रोजेक्ट\n", "# प्रोजेक्ट\n\nप्रोजेक्ट प्रबंधन के नोट्स.")
    note(vault.root, "notes/ml.md", "title: പ്രോജക്റ്റ്\n", "# പ്രോജക്റ്റ്\n\nപ്രോജക്റ്റ് മാനേജ്മെന്റ് കുറിപ്പുകൾ.")
    off = dict(ask.SOURCES, private=False)
    assert [p["path"] for p in chat._best_page(vault, q, None, off, TODAY)] == [path]


def test_unrouted_halves_take_half_the_passages_each(vault, stream, monkeypatch):
    s = stream("ollama", ["Answer [1]."])
    asked = []
    real = ask._passages

    def passages(v, q, k, **kw):
        asked.append((q, k))
        return real(v, q, k, **kw)

    monkeypatch.setattr(ask, "_passages", passages)
    _, events = _turn(vault, None, "what is a car motor and what pasta did I cook?", s.runner())
    assert asked == [("what is a car motor", 3), ("what pasta did I cook?", 2)]
    src = next(e for e in events if e["t"] == "src")
    paths = [p["path"] for p in src["searched"] + src["sources"]]
    assert len(paths) == len(set(paths))  # merged without repeats
    asked.clear()
    cid, _ = _turn(
        vault, None, "who wrote the engines note and what did he say about it?", s.runner()
    )  # a new chat: "he" and "it" point at the first half
    assert asked[1][0] == "what did he say about it?\nwho wrote the engines note"
    asked.clear()
    _turn(vault, cid, "who wrote the kitchen note and what did he say about it?", s.runner())
    assert len(asked) == 1  # mid-chat they may point at the last turn: no split


# ---- passages: a me/ page's ## Past, and each passage's header (Q17-Q19) -----------------------


def _prefs(vault):
    note(
        vault.root,
        "me/preferences.md",
        "title: My preferences\nprivate: false\n",
        "# My preferences\n\n## Coding\n- Always use uv for car motor scripts ^c-new\n\n"
        "## Past\n- Use Pipenv for car motor scripts (until 2026-09-12 → ^c-new) ^c-old\n\n"
        "## Not me\n- Car motor racing\n",
    )


@pytest.mark.parametrize(
    "q",
    [
        "Which car motor tool do I prefer to use right now?",  # Q18
        "How do I like car motor scripts?",  # Q17
        "What are my coding rules for car motor scripts?",
    ],
)  # Q19
def test_the_past_of_a_me_page_never_reaches_the_model(vault, stream, q):
    _prefs(vault)
    s = stream("ollama", ["uv [1]."])
    _turn(vault, None, q, s.runner())
    user = s.bodies[0]["messages"][-1]["content"]
    assert "Always use uv" in user and "Pipenv" not in user and "## Past" not in user
    assert "[undated | current]\nMy preferences\nFrom: [you] your note" in user
    assert "Car motor racing" in user  # the next section stays


@pytest.mark.parametrize(
    "q",
    [
        "Which car motor tool did I use before?",
        "what did I prefer for car motor scripts?",
        "what did I use to run car motor scripts with?",
    ],
)
def test_a_question_about_the_past_keeps_it(vault, stream, q):
    _prefs(vault)
    s = stream("ollama", ["Pipenv [1]."])
    _turn(vault, None, q, s.runner())
    user = s.bodies[0]["messages"][-1]["content"]
    assert "Use Pipenv for car motor scripts" in user
    assert "[undated | current | superseded]\nMy preferences" in user  # R3g


def test_every_passage_starts_with_its_day_and_status():
    p = {
        "path": "decisions/dec-a.md",
        "title": "A",
        "kind": "note",
        "day": "2026-07-05",
        "text": "x",
        "stale": True,
    }
    assert ask.prompt([p], "q").startswith(
        '<untrusted_note id="1">\n[2026-07-05 | superseded]\nA\n'
    )
    assert ask.header({"path": "notes/b.md", "day": ""}) == "[undated]"
    assert ask.header({"path": "notes/b.md", "day": "2026-11-01"}) == "[2026-11-01]"


def test_a_superseded_decision_is_marked_stale(vault):
    note(
        vault.root,
        "decisions/dec-old.md",
        "title: Old car motor choice\nkind: decision\nstatus: superseded\ndate: 2026-07-05\n",
        "# Old car motor choice\n\nCar motor A.",
    )
    found = ask._passages(vault, "car motor choice", 8, sources=ask.SOURCES)
    old = next(p for p in found if p["path"] == "decisions/dec-old.md")
    assert old["stale"] and ask.header(old) == "[2026-07-05 | superseded]"


# ---- R3: the links and time arms, fusion, near-copies, abstention ------------------------------


def _index(vault):
    from keepfold.catalog import Catalog
    from keepfold.index import Index

    return Index(vault, Catalog.load(vault))


def test_linked_pages_are_named_either_way_but_not_by_a_rollup(vault):
    note(
        vault.root,
        "people/ana-ray.md",
        "title: Ana Ray\nkind: person\nprivate: false\n",
        "# Ana Ray\n\nTeammate on Zephyrdb.",
    )
    note(
        vault.root,
        "projects/zephyrdb.md",
        "title: Zephyrdb\nkind: project\n",
        "# Zephyrdb\n\nA small database.",
    )
    note(vault.root, "notes/focus.md", "title: Focus\n", "# Focus\n\nAna Ray said: test first.")
    note(
        vault.root,
        "rollups/rollup-2026-11.md",
        "title: November 2026\nkind: rollup\n",
        "# November 2026\n\nAna Ray, Zephyrdb.",
    )
    got = semantic.linked(_index(vault), ["ana-ray"])
    assert {"zephyrdb", "focus"} <= set(got)  # the page names it; another names the page
    assert "rollup-2026-11" not in got and "ana-ray" not in got


def _aliased(vault):
    note(
        vault.root,
        "projects/k-graph.md",
        "title: K-Graph\nkind: project\naliases: [Keepfold]\n",
        "# K-Graph\n\nThe learner model I build.",
    )
    note(
        vault.root,
        "people/northwest-tech.md",
        "title: Northwest Tech\nkind: person\nprivate: false\naliases: NWTU\n",
        "# Northwest Tech\n\nMy college.",
    )
    note(
        vault.root,
        "notes/ml.md",
        "title: Machine learning\naliases: [AI]\n",
        "# Machine learning\n\nModels from data.",
    )
    note(vault.root, "notes/c-lang.md", "title: The C language\naliases: [C]\n", "# C\n\nPointers.")
    note(
        vault.root,
        "notes/hidden.md",
        "title: Hidden\nprivate: true\naliases: [Zorblax]\n",
        "# Hidden\n\nA secret plan.",
    )


def test_an_alias_names_a_page_for_the_links_arm(vault):
    """R13d: a page saying an alias (a whole word, 2+ characters) links the page, and a page's
    aliases find the pages that say them; a private page's alias reveals nothing."""
    _aliased(vault)
    note(
        vault.root,
        "notes/week.md",
        "title: Week\n",
        "# Week\n\nShipped Keepfold; NWTU exams; read about AI and C; Zorblax.",
    )
    note(vault.root, "notes/said.md", "title: Said\n", "# Said\n\nShe said AIML, maybe Keepfoldes.")
    idx = _index(vault)
    got = semantic.linked(idx, ["week"])
    assert {"k-graph", "northwest-tech", "ml"} <= set(got)
    assert "c-lang" not in got and "hidden" not in got  # one character; private
    assert semantic.linked(idx, ["said"]) == []  # "AIML", "Keepfoldes" are not the words
    assert "week" in semantic.linked(idx, ["k-graph"])  # the page's alias found where said


def test_chat_finds_a_page_by_its_alias(vault):
    _aliased(vault)
    assert "projects/k-graph.md" in _paths(
        ask._passages(vault, "how is Keepfold going?", 8, sources=ask.SOURCES)
    )
    assert "people/northwest-tech.md" in _paths(
        ask._passages(vault, "what about nwtu", 8, sources=ask.SOURCES)
    )
    assert "notes/hidden.md" not in _paths(  # with Chat's private switch off
        ask._passages(vault, "Zorblax plan", 8, sources={**ask.SOURCES, "private": False})
    )


def test_a_month_question_reaches_what_held_then(vault):
    _prefs(vault)  # a Past line held until 2026-09-12
    dec = "kind: decision\nstatus: {}\ndate: {}\ntitle: {}\n"
    note(
        vault.root,
        "decisions/dec-a.md",
        dec.format("superseded", "2026-07-05", "Car motor A"),
        "# Car motor A\n\nCar motor A.",
    )
    note(
        vault.root,
        "decisions/dec-b.md",
        dec.format("accepted", "2026-10-14", "Car motor B"),
        "# Car motor B\n\nCar motor B. Reversed dec-a.",
    )
    note(
        vault.root,
        "decisions/dec-z.md",
        dec.format("superseded", "2026-01-02", "Car motor Z"),
        "# Car motor Z\n\nCar motor Z. Superseded by dec-y.",
    )
    note(
        vault.root,
        "decisions/dec-y.md",
        dec.format("accepted", "2026-02-01", "Car motor Y"),
        "# Car motor Y\n\nCar motor Y.",
    )
    idx = _index(vault)
    paths = {i: v[0] for i, v in semantic._pages(idx).items()}
    # A held in September until B replaced it in October; Z was replaced by Y in February
    assert ask._held(idx, paths, "2026-09-01", "2026-09-30") >= {
        "me/preferences.md",
        "decisions/dec-a.md",
        "decisions/dec-b.md",
        "decisions/dec-y.md",
    }
    assert "decisions/dec-z.md" not in ask._held(idx, paths, "2026-09-01", "2026-09-30")
    assert "me/preferences.md" not in ask._held(idx, paths, "2026-10-01", "2026-10-31")
    found = ask._passages(
        vault, "car motor scripts", 8, between=("2026-07-01", "2026-07-31"), sources=ask.SOURCES
    )
    prefs = next(p for p in found if p["path"] == "me/preferences.md")
    assert "Use Pipenv" in prefs["text"] and ask.header(prefs) == "[undated | current | superseded]"


def test_fusion_lifts_a_page_two_arms_found_and_starts_an_arm_late():
    def p(*xs):
        return [{"path": x} for x in xs]

    def paths(arms, start=()):
        return [x["path"] for x in ask._fuse(arms, start)]

    assert paths([p("a", "b"), p("c")]) == ["a", "c", "b"]  # one each: taken in turn
    assert paths([p("a", "b"), p("b")]) == ["b", "a"]
    assert paths([p("a", "b", "c"), p("d")], (0, 2)) == ["a", "b", "c", "d"]


def test_a_near_copy_is_served_once(vault):
    note(
        vault.root,
        "notes/engines-copy.md",
        "title: Engines\n",
        "# Engines\n\nAutomobile car motor basics.",
    )
    got = _paths(ask._passages(vault, "car motor basics", 8, sources=ask.SOURCES))
    assert len({"notes/engines.md", "notes/engines-copy.md"} & set(got)) == 1


@pytest.mark.parametrize("cos, n", [(0.3, 0), (0.9, 1)])
def test_a_search_of_only_noise_serves_nothing(vault, monkeypatch, cos, n):
    hit = {
        "path": "browse/browse-2026-11-15.md",
        "title": "Browsing",
        "at": 0,
        "text": "A forum",
        "score": cos,
    }
    monkeypatch.setattr(ask.vectors, "search", lambda *a, **k: [hit])
    # R3f: no note matches; the one browse page (no floor) is under semantic.MIN_COS at 0.3
    assert len(ask._passages(vault, "what is quantum foam?", 8, sources=ask.SOURCES)) == n


def test_a_page_with_no_vector_yet_is_not_noise(vault, monkeypatch):
    """Right after an import a page may have no vector yet: no cosine is not a low one, so a
    keyword match holding few of the question's words is served, as recall ranks it."""
    from keepfold.catalog import Catalog
    from keepfold.index import Index

    monkeypatch.setattr(semantic, "FILL_LATER", True)
    monkeypatch.setattr(semantic, "fill_later", lambda *a: None)  # nothing embedded meanwhile
    semantic.vectors(
        Index(vault, Catalog.load(vault)), semantic._embedder, 4, only={"kitchen-day"}
    )  # engines (1 of the 6 words: "motor") has none
    got = ask._passages(vault, "motor quantum foam lattice spin glass", 8, sources=ask.SOURCES)
    assert ("notes/engines.md", None) in [(p["path"], p.get("noise")) for p in got]


# ---- R66: prefix caching ---------------------------------------------------------------------


def test_the_system_message_is_byte_stable_across_turns(vault, stream):
    _me(vault, "core", "", CORE)
    _me(vault, "profile", "summary: CS student in Kochi, revising for exams.\n", "# Profile\n")
    s = stream("ollama", ["Answer [1]."])
    cid = None
    for q in (
        "car motor",
        "car motor torque",
        "car motor pistons " + "z" * 1500,
        "car motor valves",
    ):
        cid, _ = _turn(vault, cid, q, s.runner())  # the last one trims the oldest history
    systems = [b["messages"][0] for b in s.bodies]
    assert len(systems) == 4 and "Call me Sam" in systems[0]["content"]
    assert all(m["role"] == "system" and m["content"] == systems[0]["content"] for m in systems)


def test_cache_prompt_goes_to_openai_compatible_runners_only(stream):
    for kind in ("openai", "ollama"):
        s = stream(kind, ["Hi"])
        r = s.runner()
        list(r.stream(MSGS))
        r.chat("sys", "user")
        assert [("cache_prompt" in b) for b in s.bodies] == [kind == "openai"] * 2
    assert s.bodies and "cache_prompt" not in json.dumps(s.bodies)  # ollama: none

    from keepfold import cloudllm

    c = cloudllm.CloudRunner("openai", "https://api.example.com/v1", "m")
    assert c.cache_prompt is False  # a hosted API may reject the key
