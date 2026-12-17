"""The local chat, part 2: `chat.reply` end to end: streaming and citations, the system message,
passages and pills, follow-ups, history off, a missing model, the cloud runner and site
questions. Loopback fakes only; no model."""
# ruff: noqa: F811  (the helper module's fixtures are taken as arguments)

import json
import threading
from datetime import date

import pytest
from _chat_helpers import (  # noqa: F401  (fixtures, taken as arguments)
    ALL_ON,
    CORE,
    SECRET,
    TODAY,
    Silent,
    _me,
    _secret,
    _site_days,
    _turn,
    stream,
    vault,
)
from conftest import note

from keepfold import ask, chat, cloudllm, localllm, semantic

pytestmark = pytest.mark.usefixtures("home")


def test_reply_streams_cites_and_saves(vault, stream):
    s = stream("ollama", ["Your forum page", " says so [1]."])
    cid, ev = _turn(vault, None, "car motor", s.runner())
    kinds = [e["t"] for e in ev]
    assert kinds[0] == "start" and kinds[-2:] == ["src", "done"] and "tok" in kinds
    assert "".join(e["s"] for e in ev if e["t"] == "tok") == "Your forum page says so [1]."
    steps = [e["s"] for e in ev if e["t"] == "step"]
    assert steps[0] == "Searching your notes and browsing"
    assert steps[1].startswith("Reading ") and steps[1].endswith(" with gemma3:2b")
    assert kinds.index("step") < kinds.index("tok")
    src = ev[-2]["sources"]
    assert [s_["n"] for s_ in src] == [1] and src[0]["kind"] in ("browse", "note")
    system, *rest = s.bodies[0]["messages"]
    assert system["content"].startswith(ask.SYSTEM) and "2026-11-18" in system["content"]
    assert rest[-1]["content"].count('<untrusted_note id="') >= 1
    saved = chat.load(vault, cid)
    assert [m["role"] for m in saved] == ["user", "assistant"]
    assert saved[1]["sources"] == src and saved[1]["model"] == "gemma3:2b"
    assert ev[-1]["id"] == cid and ev[-1]["stopped"] is False
    assert ev[-2]["searched"] == [] and "searched" not in saved[1]


def test_a_quote_no_passage_holds_is_flagged_and_saved(vault, stream):
    s = stream(
        "ollama",
        [
            "Your page says “automobile CAR motor\n basics.” and ",
            '"the motor runs on pure moonlight".',
        ],
    )
    cid, ev = _turn(vault, None, "car motor", s.runner())
    assert ev[-2]["unquoted"] == ["the motor runs on pure moonlight"]
    assert chat.load(vault, cid)[1]["unquoted"] == ["the motor runs on pure moonlight"]
    ok = stream("ollama", ['It says "Automobile car motor basics".'])
    cid, ev = _turn(vault, None, "car motor", ok.runner())
    assert "unquoted" not in ev[-2] and "unquoted" not in chat.load(vault, cid)[1]


def test_an_answer_citing_nothing_lists_the_pages_searched(vault, stream):
    s = stream("ollama", ["Your forum page says so."])
    cid, ev = _turn(vault, None, "car motor", s.runner())
    src = ev[-2]
    assert src["sources"] == [] and 1 <= len(src["searched"]) <= chat.SEARCHED
    assert all(set(p) == {"path", "title", "kind", "at", "len"} for p in src["searched"])
    assert chat.load(vault, cid)[1]["searched"] == src["searched"]


def test_the_system_message_knows_who_asks(vault, stream):
    _me(vault, "core", "", CORE)
    _me(vault, "profile", "summary: CS student in Kochi, revising for exams.\n", "# Profile\n")
    s = stream("ollama", ["Your forum page [1] and [2]."])
    _, ev = _turn(vault, None, "car motor", s.runner())
    system, *rest = s.bodies[0]["messages"]
    assert system["content"].startswith(ask.SYSTEM)
    assert "- Call me Sam; my project is a graph planner." in system["content"]
    assert "CS student in Kochi" in system["content"] and "^c-" not in system["content"]
    assert 'id="about the user"' in system["content"] and "never cite it" in system["content"]
    assert len(chat.about(vault, ask.SOURCES, TODAY)) <= chat.ABOUT_MAX
    # unnumbered and outside the passages: citations still count only passages
    assert "Call me Sam" not in rest[-1]["content"]
    assert {s_["n"] for s_ in ev[-2]["sources"]} <= set(
        range(1, rest[-1]["content"].count('<untrusted_note id="') + 1)
    )


def test_the_block_keeps_chats_privacy_rule(vault):
    _me(vault, "core", "", CORE)
    _me(vault, "profile", "private: true\nsummary: Secret profile line.\n", "# Profile\n")
    on = dict(ask.SOURCES)
    assert "Secret profile" in chat.about(vault, on, TODAY)  # the local model, Private on
    got = chat.about(vault, dict(on, private=False), TODAY)
    assert "Secret profile" not in got and "Call me Sam" in got
    assert chat.about(vault, dict(on, private=False, notes=False), TODAY) == ""
    _me(vault, "core", "private: true\n", CORE)  # a private core is never pinned (prime)
    assert "Call me Sam" not in chat.about(vault, on, TODAY)


def test_the_block_comes_out_of_the_history_budget(vault, stream):
    _me(vault, "core", "", CORE)
    _me(vault, "profile", "summary: " + "Long profile words. " * 60 + "\n", "# Profile\n")
    me = chat.about(vault, ask.SOURCES, TODAY)
    assert 0 < len(me) <= chat.ABOUT_MAX and me.rstrip().endswith("…\n</untrusted_note>")
    s = stream("ollama", ["Answer [1]."])
    cid = None
    for q in ("car motor " + "x" * 1300, "car motor " + "y" * 1300, "car motor torque"):
        cid, _ = _turn(vault, cid, q, s.runner())
    system, *rest = s.bodies[-1]["messages"]
    sent = len(system["content"]) - len(chat.SYSTEM.format(today=f"{TODAY:%A}, {TODAY}"))
    assert sent == len(me)
    assert sent + sum(len(m["content"]) for m in rest[:-1]) <= chat.HISTORY_BUDGET
    assert "x" * 1300 not in "".join(m["content"] for m in rest)  # the oldest turn made room


# ---- trust: coverage, typed pills and the exact passage (v9 B3/B4) -------------------------


def test_default_passages_are_five_short_ones(vault, stream):
    assert chat.DEFAULTS["passages"] == 5 and ask.PASSAGE <= 700
    note(
        vault.root,
        "notes/long-engines.md",
        "title: Long engines\n",
        "# Long engines\n\n" + "Car motor pistons and valves. " * 200,
    )
    found = ask._passages(vault, "car motor", chat.DEFAULTS["passages"], sources=ask.SOURCES)
    assert 1 <= len(found) <= 5 and all(len(p["text"]) <= 700 for p in found)
    s = stream("ollama", ["Pistons [1]."])
    _turn(vault, None, "car motor", s.runner())
    user = s.bodies[0]["messages"][-1]["content"]
    assert 1 <= user.count('<untrusted_note id="') <= 5


def test_coverage_counts_what_was_read_of_what_matched(vault, stream, monkeypatch):
    stats = {}
    found = ask._passages(vault, "car motor", 2, sources=ask.SOURCES, stats=stats)
    big = {}
    every = ask._passages(vault, "car motor", 12, sources=ask.SOURCES, stats=big)
    assert len(found) == 2 and stats["matched"] == len(every) > 2
    # C14: a source that filled its 2 may have had more; none fills 12, so the count is exact
    assert stats["more"] is True and "more" not in big
    s = stream("ollama", ["Forum [1]."])
    cid, ev = _turn(
        vault, None, "car motor", s.runner(), settings=dict(chat.get_settings(), passages=4)
    )
    cov = ev[-2]["coverage"]
    n = len(ask._passages(vault, "car motor", 4, sources=chat.get_settings()["sources"]))
    assert cov == {"read": n, "matched": len(every)}
    assert chat.load(vault, cid)[-1]["coverage"] == cov
    s = stream("ollama", ["Forum [1]."])
    _, ev = _turn(
        vault, None, "car motor", s.runner(), settings=dict(chat.get_settings(), passages=2)
    )
    assert ev[-2]["coverage"]["more"] is True


def test_pills_are_typed_and_titles_escaped(vault, stream):
    note(
        vault.root,
        "notes/linky.md",
        "title: '![x](http://evil.example/a.png) [Car](http://evil.example) <b>motor</b>'\n",
        "# Linky\n\nCar motor link page.",
    )
    s = stream("ollama", ["[1] [2] [3] [4] [5]"])
    _, ev = _turn(vault, None, "car motor", s.runner())
    src = ev[-2]["sources"]
    assert src and all(p["kind"] in ("note", "chat", "browse") for p in src)
    assert {"note", "browse"} <= {p["kind"] for p in src}
    blob = json.dumps(src)
    assert "evil.example" not in blob and "<b>" not in blob and "](" not in blob


def test_a_citation_opens_its_exact_passage(vault):
    body = (
        "# Engines\n\nAutomobile car motor basics.\n\n## Gearbox\n\n"
        + "Shifting gears needs a clutch. " * 60
        + "\n\n## Pistons\n\nPistons go up.\n"
    )
    note(vault.root, "notes/engines.md", "title: Engines\n", body)
    found = ask._passages(vault, "car motor", 8, sources=ask.SOURCES)
    p = next(x for x in found if x["path"] == "notes/engines.md")
    got = chat.passage(vault, p["path"], p["at"], p["len"], ask.SOURCES)
    assert got["kind"] == "note" and got["title"] == "Engines"
    assert len(got["text"]) <= 700 and got["text"] in p["text"]
    assert got["text"].startswith("Automobile car motor basics.")
    assert p["text"].rstrip().endswith(got["text"][-40:])  # both ends, whatever the line ends
    at = vault.read_path(vault.root / "notes/engines.md").body.index("Shifting")
    later = chat.passage(vault, "notes/engines.md", at, 100, ask.SOURCES)
    assert later["heading"] == "Gearbox" and later["text"].startswith("Shifting gears")
    browse = next(x for x in found if x["kind"] == "browse")
    got = chat.passage(vault, browse["path"], browse["at"], browse["len"], ask.SOURCES, True)
    assert got["kind"] == "browse" and got["text"]
    assert got["text"] in browse["text"].replace("\r\n", "\n")  # the view drops line ends
    for bad in ("../outside.md", "/etc/x.md", "notes/engines.txt", "notes\\engines.md"):
        with pytest.raises(ValueError):
            chat.passage(vault, bad, 0, 100, ask.SOURCES)


def test_a_deep_passage_opens_at_its_own_copy_of_a_repeated_line(vault, monkeypatch):
    """Audit 21 Nov C6: a line that repeats is placed in the chunk, not at its first copy."""
    refrain = "Refrain: the same line repeats here."
    head = f"# Deep\n\n{refrain}\n"
    start = semantic.BODY_CHARS - semantic.CHUNK_OVERLAP  # the second chunk's start
    filler = "".join(f"filler line {i:03} with some words.\n" for i in range(60))
    filler = filler[: start - len(head) - 1] + "\n"
    body = head + filler + refrain + "\nThe deep part goes on about gearboxes.\n" * 3
    note(vault.root, "notes/deep.md", "title: Deep\n", body)
    monkeypatch.setattr(
        semantic,
        "search",
        lambda idx, q, k, **kw: ([{"id": "deep", "at": start, "title": "Deep"}], None),
    )
    p = next(
        x
        for x in ask._passages(vault, "gearboxes", 4, sources=ask.SOURCES)
        if x["path"] == "notes/deep.md"
    )
    page = vault.read_path(vault.root / "notes/deep.md").body
    assert page.find(refrain) < start and p["at"] == page.rindex(refrain)


def test_the_passage_view_keeps_to_the_switches(vault):
    _secret(vault)
    on = dict(ask.SOURCES)
    assert "zanzibarquux" in chat.passage(vault, SECRET, 0, 700, on, True)["text"]
    with pytest.raises(PermissionError):
        chat.passage(vault, SECRET, 0, 700, dict(on, private=False))
    priv = "browse/private/browse-private-2026-11-15.md"
    assert chat.passage(vault, priv, 0, 700, on, True)["text"]
    with pytest.raises(PermissionError):
        chat.passage(vault, priv, 0, 700, dict(on, private=False))
    with pytest.raises(PermissionError):
        chat.passage(vault, "notes/engines.md", 0, 700, dict(on, notes=False))


def test_a_follow_up_carries_history_and_the_previous_question(vault, stream, monkeypatch):
    s = stream("ollama", ["Answer [1]."])
    cid, _ = _turn(vault, None, "car motor", s.runner())
    asked = []
    real = ask._passages
    monkeypatch.setattr(
        ask, "_passages", lambda v, q, k, **kw: asked.append(q) or real(v, q, k, **kw)
    )
    _turn(vault, cid, "and its running time?", s.runner())
    assert asked == ["and its running time?\ncar motor"]
    msgs = s.bodies[1]["messages"]
    assert [m["role"] for m in msgs] == ["system", "user", "assistant", "user"]
    assert msgs[1]["content"] == "car motor" and "untrusted_note" not in msgs[2]["content"]
    assert len(chat.load(vault, cid)) == 4


def test_my_relation_adds_a_public_persons_name_to_the_search(vault, stream, monkeypatch):
    note(
        vault.root,
        "people/asha-rao.md",
        "title: Asha Rao\nkind: person\nrelation: sister\nprivate: false\n",
        "# Asha Rao\n\nPlays the violin.",
    )
    note(
        vault.root,
        "people/hidden-sis.md",
        "title: Hidden Sis\nkind: person\nrelation: sister\n",
        "# Hidden Sis\n\nPrivate by default.",
    )  # a people page is private unless it says not
    note(
        vault.root,
        "people/ravi.md",
        "title: Ravi\nkind: person\nrelation: study-partner\nprivate: false\n",
        "# Ravi\n\nDSA.",
    )
    assert chat.relatives(vault, "What does my sister play?") == ["Asha Rao"]
    assert chat.relatives(vault, "my study partner and my sisters") == ["Asha Rao", "Ravi"]
    assert chat.relatives(vault, "my brother") == [] and chat.relatives(vault, "a sister") == []
    asked = []
    real = ask._passages
    monkeypatch.setattr(
        ask, "_passages", lambda v, q, k, **kw: asked.append(q) or real(v, q, k, **kw)
    )
    s = stream("ollama", ["The violin [1]."])
    cid, ev = _turn(vault, None, "What does my sister play?", s.runner())
    assert asked == ["What does my sister play?\nAsha Rao"]
    assert ev[-2]["coverage"]["also"] == ["Asha Rao"]
    assert chat.load(vault, cid)[-1]["coverage"]["also"] == ["Asha Rao"]
    _, ev = _turn(vault, None, "car motor", s.runner())
    assert "also" not in ev[-2]["coverage"]


def test_history_leaves_out_answers_made_with_a_switch_now_off(vault, stream):
    s = stream("ollama", ["Answer [1]."])
    cid, _ = _turn(vault, None, "car motor", s.runner())  # every switch on
    assert chat.load(vault, cid)[1]["switches"] == ask.SOURCES
    _turn(vault, cid, "car motor torque", s.runner())
    no_private = {**chat.get_settings(), "sources": {**ask.SOURCES, "private": False}}
    _turn(vault, cid, "car motor gearbox", s.runner(), settings=no_private)
    assert [m["role"] for m in s.bodies[2]["messages"]] == ["system", "user"]  # both left out
    _turn(vault, cid, "car motor engines", s.runner(), settings=no_private)
    msgs = s.bodies[3]["messages"]  # the answer made with Private off is kept
    assert [m["role"] for m in msgs] == ["system", "user", "assistant", "user"]
    assert msgs[1]["content"] == "car motor gearbox"
    _turn(vault, cid, "car motor again", s.runner())  # turning a switch on hides nothing
    assert [m["content"] for m in s.bodies[4]["messages"][1:-1:2]] == [
        "car motor torque",
        "car motor gearbox",
        "car motor engines",
    ]


def test_history_treats_an_old_answer_as_made_with_every_switch_on():
    old = [
        {"role": "user", "text": "q1"},
        {"role": "user", "text": "q1 again"},
        {"role": "assistant", "text": "private site"},
        {"role": "user", "text": "q2"},
        {"role": "assistant", "text": "a2", "switches": {**ask.SOURCES, "private": False}},
    ]
    assert [m["content"] for m in chat.history(old, ask.SOURCES)] == [
        "q1\n\nq1 again",
        "private site",
        "q2",
        "a2",
    ]
    off = {**ask.SOURCES, "private": False}
    assert [m["content"] for m in chat.history(old, off)] == ["q2", "a2"]
    assert chat.history(old, {**ask.SOURCES, "notes": False}) == []


def _day17(vault):  # a page yesterday, so a dated question is searched, not answered at once
    note(vault.root, "notes/day-17.md", "title: Day 17\ndate: 2026-11-17\n", "# Day 17\n\nCar.")


def test_a_new_subject_is_searched_alone(vault, stream, monkeypatch):
    _day17(vault)
    s = stream("ollama", ["Answer [1]."])
    cid, _ = _turn(vault, None, "car motor", s.runner())
    asked = []
    real = ask._passages
    monkeypatch.setattr(
        ask, "_passages", lambda v, q, k, **kw: asked.append(q) or real(v, q, k, **kw)
    )
    _turn(vault, cid, "what is Dijkstra's algorithm?", s.runner())
    _turn(vault, cid, "what did I browse yesterday?", s.runner())
    assert asked == ["what is Dijkstra's algorithm?", "what did I browse yesterday?"]


def test_a_follow_up_keeps_the_last_questions_dates(vault, stream, monkeypatch):
    _day17(vault)
    s = stream("ollama", ["Answer [1]."])
    asked = []
    real = ask._passages

    def passages(v, q, k, **kw):
        asked.append((q, kw["between"], kw["topic"]))
        return real(v, q, k, **kw)

    monkeypatch.setattr(ask, "_passages", passages)
    cid, _ = _turn(vault, None, "what did I read about car motors yesterday?", s.runner())
    _turn(vault, cid, "which of those was hardest?", s.runner())
    _turn(vault, cid, "give me an example", s.runner())
    day = ("2026-11-17", "2026-11-17")
    assert asked[0][1:] == (day, "car motors")
    assert asked[1] == (
        "which of those was hardest?\nwhat did I read about car motors yesterday?",
        day,
        "car motors",
    )
    assert asked[2] == ("give me an example\nwhich of those was hardest?", None, "")


@pytest.mark.parametrize(
    "text, want",
    [
        ("and its running time?", True),
        ("why?", True),
        ("explain that again", True),
        ("what about heaps", True),
        ("But how is it proved?", True),
        ("tell me more", True),
        ("how do I avoid the second one?", True),
        ("is the latter faster?", True),
        ("give me an example", True),
        ("explain it again please", True),
        ("can a list be one?", True),
        ("which one is faster for lookups?", True),
        ("explain dijkstra", False),
        ("what is one-hot encoding?", False),
        ("one thing I learned about graphs", False),
        ("what did I learn this month?", False),
        ("what are the sorting algorithms that I know?", False),
        ("is that one faster?", True),
        ("what did that note say last week?", True),
        ("what is Dijkstra's algorithm?", False),
        ("summarize my notes on heaps", False),
        ("which sites did I visit yesterday?", False),
    ],
)
def test_follow_up(text, want):
    assert chat.follow_up(text, chat._when(text, TODAY)) is want


def test_cancel_keeps_the_partial_answer(vault, stream):
    s = stream("ollama", [f"w{i} " for i in range(30)], delay=0.03)
    cancel = threading.Event()
    cid, ev = _turn(
        vault,
        None,
        "car motor",
        s.runner(),
        cancel=cancel,
        on=lambda e: e["t"] == "tok" and cancel.set(),
    )
    last = chat.load(vault, cid)[-1]
    assert last["stopped"] is True and last["text"].startswith("w0") and ev[-1]["stopped"]


def test_history_off_writes_nothing(vault, stream):
    s = stream("ollama", ["ok [1]"])
    cid, _ = _turn(vault, None, "car motor", s.runner(), {**chat.get_settings(), "history": False})
    assert not (vault.root / chat.DIR).exists() or not any((vault.root / chat.DIR).iterdir())
    assert len(chat.load(vault, cid)) == 2  # this session still remembers it
    chat.delete_all(vault)


def test_a_chat_from_history_off_stays_in_memory_when_history_comes_back_on(vault, stream):
    s = stream("ollama", ["ok [1]"])
    off = {**chat.get_settings(), "history": False}
    cid, _ = _turn(vault, None, "car motor secret-off", s.runner(), off)
    _turn(vault, cid, "and the forum?", s.runner(), {**off, "history": True})
    _turn(vault, cid, "and a third?", s.runner(), {**off, "history": True})
    assert not (vault.root / chat.DIR).exists() or not any((vault.root / chat.DIR).iterdir())
    assert [m["text"] for m in chat.load(vault, cid) if m["role"] == "user"] == [
        "car motor secret-off",
        "and the forum?",
        "and a third?",
    ]  # nothing lost either
    chat.delete_all(vault)


def test_off_topic_without_passages_says_i_dont_know(vault, stream, monkeypatch):
    monkeypatch.setattr(ask, "_passages", lambda *a, **k: [])
    s = stream("ollama", ["never asked"])
    _, ev = _turn(vault, None, "the moon", s.runner())
    assert [e["s"] for e in ev if e["t"] == "tok"] == [chat.NO_ANSWER] and not s.bodies


def test_errors_are_events(vault, stream, monkeypatch):
    _, ev = _turn(vault, None, "car motor", None)  # no local model: the search results shown
    assert [e["t"] for e in ev][0] == "start" and "err" not in [e["t"] for e in ev]
    assert ev[-2]["no_model"] is True and ev[-2]["sources"]
    dead = localllm.Runner("ollama", "http://127.0.0.1:9", "m")  # nothing listens
    _, ev = _turn(vault, None, "car motor", dead)  # asked twice, then the pages searched
    assert ev[-1]["t"] == "done" and ev[-2]["searched"] and not ev[-2]["sources"]
    assert chat.SAID_NOTHING.format(model="m") in [e.get("s") for e in ev if e["t"] == "tok"]
    monkeypatch.setattr(semantic, "_embedder", None)
    _, ev = _turn(vault, None, "car motor", dead)
    assert ev[0]["code"] == "not_set_up" and ev[0]["message"] == chat.NO_SEARCH_MODEL
    assert "keepfold model download" not in ev[0]["message"]


def test_no_model_lists_as_many_as_recall_a_model_reads_the_setting(vault, stream):
    """CHATQ: with no local model the search results are the answer, RESULTS of them (as
    keepfold_recall lists); a local model still reads only the passages setting."""
    for k in range(12):
        note(
            vault.root,
            f"notes/car{k}.md",
            f"title: Car {k}\n",
            f"# Car {k}\n\ncar motor " + " ".join(f"x{k}y{j}" for j in range(12)),
        )
    _, ev = _turn(vault, None, "car motor", None)
    assert len(ev[-2]["sources"]) == chat.RESULTS > chat.DEFAULTS["passages"]
    s = stream("ollama", ["Car notes [1]."])
    _, ev = _turn(vault, None, "car motor", s.runner())
    assert ev[-2]["coverage"]["read"] == chat.DEFAULTS["passages"]


@pytest.mark.parametrize(
    "q, page",
    [
        ("राजमा कितनी देर भिगोना चाहिए", "notes/rajma.md"),
        ("സദ്യയ്ക്ക് അവിയൽ എങ്ങനെ ഉണ്ടാക്കാം", "notes/sadya.md"),
    ],
    ids=["devanagari", "malayalam"],
)
def test_no_model_lists_the_page_for_a_question_in_another_script(vault, q, page):
    """Under the English-only model a question mostly in Devanagari or Malayalam script has no
    cosine (`semantic.cosine_counts`), so recall ranks it by its words. Chat with no local
    model read that as a cosine under the floor and dropped every passage as noise ("I
    couldn't find that"; bench 3 to 5 Dec: hi-deva .830 -> .062, ml-mlym .769 -> .065)."""
    assert semantic.fusion().english  # the fast model, as Chat runs it
    note(
        vault.root,
        "notes/rajma.md",
        'title: "राजमा"\n',
        "# राजमा\n\nराजमा को रात भर भिगोना चाहिए, फिर कुकर में पकाएँ.",
    )
    note(
        vault.root,
        "notes/sadya.md",
        'title: "സദ്യ"\n',
        "# സദ്യ\n\nഅവിയൽ ഉണ്ടാക്കാൻ പച്ചക്കറികൾ തേങ്ങയും തൈരും ചേർത്ത് വേവിക്കുക.",
    )
    _, ev = _turn(vault, None, q, None)
    assert ev[-2]["no_model"] is True and ev[-2]["sources"][0]["path"] == page
    said = "".join(e["s"] for e in ev if e["t"] == "tok")
    assert not said.startswith("I couldn't find")


def test_a_silent_model_is_asked_once_more(vault):
    s = Silent(["  ", "<|im_end|>"], ["Pistons [1].<|im_end|>"])
    try:
        cid, ev = _turn(vault, None, "car motor", s.runner())
    finally:
        s.close()
    assert len(s.bodies) == 2
    assert "gemma3:2b said nothing; asking once more" in [
        e.get("s") for e in ev if e["t"] == "step"
    ]
    assert ev[[e["t"] for e in ev].index("text")]["s"] == ""  # the empty first try is cleared
    assert [e["s"] for e in ev if e["t"] == "text"][-1] == "Pistons [1]."
    saved = chat.load(vault, cid)[-1]
    assert saved["text"] == "Pistons [1]." and "unanswered" not in saved


def test_still_nothing_shows_the_pages_searched_and_stays_out_of_history(vault, stream):
    s = Silent(["</think>"], ["<|eot_id|>"])
    try:
        cid, ev = _turn(vault, None, "car motor", s.runner())
    finally:
        s.close()
    assert len(s.bodies) == 2 and not [e for e in ev if e["t"] == "err"]
    assert ev[-2]["sources"] == [] and 1 <= len(ev[-2]["searched"]) <= chat.SEARCHED
    saved = chat.load(vault, cid)
    assert saved[-1]["text"] == chat.SAID_NOTHING.format(model="gemma3:2b")
    assert saved[-1]["unanswered"] is True
    ok = stream("ollama", ["Engines [1]."])
    _turn(vault, cid, "car motor torque", ok.runner())
    msgs = ok.bodies[0]["messages"]  # Keepfold's note never reaches the model as its own words
    assert [m["role"] for m in msgs] == ["system", "user", "user"]  # as after a failed turn
    assert "gave no answer" not in json.dumps(msgs)


def test_a_cloud_runner_never_hears_private_passages(vault, monkeypatch):
    cloud = cloudllm.CloudRunner("openai", "https://api.example.com/v1", "gpt-x")
    monkeypatch.setattr(
        cloudllm.CloudRunner,
        "stream",
        lambda *a, **k: pytest.fail("the cloud runner was asked"),
        raising=False,
    )
    _, ev = _turn(vault, None, "car motor", cloud)  # never asked: the search results instead
    assert ev[0]["model"] == "Keepfold" and ev[-2]["no_model"] is True
    far = localllm.Runner("ollama", "http://10.1.2.3:11434", "m")
    assert _turn(vault, None, "car motor", far)[1][-2]["no_model"] is True


def test_bad_text_is_refused(vault, stream):
    for bad in ("", "   ", "x" * (chat.MAX_TEXT + 1), None):
        with pytest.raises(ValueError):
            _turn(vault, None, bad, stream().runner())


def test_a_site_question_lists_every_site_once_with_its_counts(vault):
    _site_days(
        vault,
        {
            "2026-11-17": {"miruro.tv||1": {"n": 4}, "github.com||0": {"n": 9}},
            "2026-11-16": {"miruro.tv||1": {"n": 2}},
            "2026-10-01": {"old.example||0": {"n": 50}},
        },
        llm={"miruro.tv": {"h": {"desc": "An **anime** streaming [site](x)"}}},
    )
    got = (date(2026, 11, 16), date(2026, 11, 17), "")
    out = chat.site_list(vault, "list all the unique sites I visited", got, ALL_ON, TODAY)
    assert out.startswith("**2 sites** from 16 Nov to 17 Nov")
    lines = [ln for ln in out.splitlines() if ln.startswith("- ")]
    assert lines == [
        "- **github.com** · programming · 9 visits on 1 day",
        "- **miruro.tv** · video · 6 visits on 2 days: An anime streaming site(x)",
    ]
    assert "old.example" not in out
    assert "Don't save (adult" in out  # the default skips adult: never stored, said so
    no_private = dict(ALL_ON, private=False)
    assert "miruro" not in chat.site_list(vault, "which sites did I visit", got, no_private)
    assert chat.site_list(vault, "what did I read about sites of battles?", got, ALL_ON) is None
    assert chat.site_list(vault, "what websites did I go to?", got, ALL_ON) is not None
    assert chat.site_list(vault, "what did I learn yesterday?", got, ALL_ON) is None


def test_a_named_browser_counts_only_its_visits(vault):
    _site_days(
        vault,
        {
            # ids are source keys, as sources.read stamps them; one profile per browser or several
            "2026-11-17": {
                "miruro.tv||0": {
                    "n": 5,
                    "w": {"comet/Default": 2, "comet/Work": 1, "chrome/Default": 2},
                },
                "github.com||0": {"n": 4, "w": {"chrome/Default": 4}},
                "x.example||0": {"n": 2, "w": {"comet": 9}},
            },  # a forget lowered n
            "2026-11-16": {"old.example||0": {"n": 7}},  # imported before browsers were kept
        },
    )
    got = (date(2026, 11, 16), date(2026, 11, 17), "")
    out = chat.site_list(vault, "which sites did I visit in Comet?", got, ALL_ON, TODAY)
    assert out.startswith("**2 sites** in Comet from 16 Nov to 17 Nov")
    lines = [ln for ln in out.splitlines() if ln.startswith("- ")]
    assert lines == [
        "- **miruro.tv** · video · 3 visits on 1 day",
        "- **x.example** · 2 visits on 1 day",
    ]
    assert "7 visits in this range were imported before" in out


def test_a_site_question_before_the_stored_days_says_so(vault):
    _site_days(vault, {"2026-11-17": {"github.com||0": {"n": 1}}})
    got = chat._when("which sites did I visit in the past 4 to 5 months?", date(2026, 11, 19))
    assert got[0] == date(2026, 6, 23)  # 150 days, today the last
    out = chat.site_list(
        vault, "which sites did I visit in the past 4 to 5 months?", got, ALL_ON, date(2026, 11, 19)
    )
    assert "**1 site** from 23 Jun to 19 Nov" in out and "from 2026-11-17 on" in out


def test_reply_answers_a_site_question_without_the_model(vault, stream):
    _site_days(vault, {"2026-11-17": {"github.com||0": {"n": 3}}})
    s = stream("ollama", ["never used"])
    _, events = _turn(vault, None, "which sites did I visit yesterday?", s.runner())
    steps = [e["s"] for e in events if e["t"] == "step"]
    assert steps == ["Counting the sites you visited from 17 Nov"]
    assert "**github.com** · programming · 3 visits on 1 day" in "".join(
        e["s"] for e in events if e["t"] == "tok"
    )


@pytest.mark.parametrize(
    "bad",
    [
        {"n": "abc"},
        {"n": [1]},
        {"n": 2, "w": {"comet": "x"}},
        {"n": 2, "p": [1, 2]},
        {"n": 2, "p": 5},
        "junk",
    ],
)
def test_a_malformed_entry_is_skipped_not_the_answer(vault, home, bad):
    (home / ".keepfold").mkdir(exist_ok=True)
    (home / ".keepfold" / "config.yaml").write_text(  # a listed subdomain: page URLs are read
        "browse:\n  private_domains: [docs.bad.example]\n", encoding="utf-8"
    )
    _site_days(
        vault,
        {
            "2026-11-17": {
                "github.com||0": {"n": 3, "w": {"comet": 3}},
                "bad.example||0": bad,
                "nopipe": {"n": 1},
                "x||": {},
            }
        },
        llm={"github.com": {"v": "a string"}, "bad.example": "a string"},
    )
    got = (date(2026, 11, 17), date(2026, 11, 17), "")
    for q in ("which sites did I visit?", "which sites did I visit in Comet?"):
        assert "- **github.com** · programming · 3 visits" in chat.site_list(vault, q, got, ALL_ON)
    day = date(2026, 11, 17)
    assert "**github.com**" in chat.digest(vault, day, day, ALL_ON, TODAY)


def test_reply_sends_the_step_before_counting(vault, monkeypatch):
    _site_days(vault, {"2026-11-17": {"github.com||0": {"n": 3}}})
    seen, real = [], chat.site_list

    def site_list(*a):
        seen.extend(e["t"] for e in events)
        return real(*a)

    monkeypatch.setattr(chat, "site_list", site_list)
    events = []
    chat.reply(
        vault,
        None,
        "which sites did I visit yesterday?",
        None,
        events.append,
        threading.Event(),
        chat.get_settings(),
        today=TODAY,
    )
    assert seen == ["start", "step"] and events[-1]["t"] == "done"
    stop = threading.Event()
    monkeypatch.setattr(chat, "site_list", lambda *a: stop.set() or real(*a))
    events = []
    chat.reply(
        vault,
        None,
        "which sites did I visit yesterday?",
        None,
        events.append,
        stop,
        chat.get_settings(),
        today=TODAY,
    )
    assert "tok" not in [e["t"] for e in events] and events[-1]["stopped"] is True


def test_a_looping_answer_is_cut_to_its_lines_once():
    line = "- YouTube (Private): watched videos on many topics"
    text = "\n".join(["Intro", line, "- Miruro.tv: anime", line, line])
    assert chat._looping(text) and not chat._looping("\n".join(["Intro", line, line]))
    assert chat._once(text) == "\n".join(["Intro", line, "- Miruro.tv: anime"])
