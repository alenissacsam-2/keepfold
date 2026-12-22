"""When the user restates a fact, recall serves their newest own statement first. The reorder
only permutes the hits it was given (no page enters or leaves, no score moves), reads the user's
own voice only, and is skipped for a dated, sorted, as_of or check recall."""

import pytest
from conftest import FakeEmbed, note, run
from hypothesis import given, settings
from hypothesis import strategies as st

from keepfold import anchor, origin, semantic, supersede
from keepfold.events import EventLog
from keepfold.tools.read import copies
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

OLD, MID, NEW = "2026-03-05", "2026-04-10", "2026-05-29"
FILLER = (
    "Thanks for the help with the timetable and the bus pass. The library closes early on "
    "Fridays and the canteen has a new menu. "
)


@pytest.fixture(autouse=True)
def fake(monkeypatch):
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())


def chat(root, name, text, day, app_="Claude", mine=True):
    note(
        root,
        f"resources/{name}.md",
        f"title: {name}\nkind: resource\n",
        f"# {name}\n\nTimeline: [[2026-03-01]] · Source: {app_} · Date: {day}"
        f"{' · My turns only' if mine else ''}\n\n**Me:** {text}",
    )


def recall(root, query, **kw):
    got = {}

    async def body(call):
        got["r"] = await call("keepfold_recall", {"query": query, "chats": True, **kw})

    run(root, body)
    return got["r"]


def order(r):
    return [h["id"] for h in r["hits"]]


def untouched(root, query, monkeypatch, **kw):
    """The order recall served before this feature, and the order with it."""
    with monkeypatch.context() as m:
        m.setattr(supersede, "latest_first", lambda hits, *a: hits)
        before = order(recall(root, query, **kw))
    return before, order(recall(root, query, **kw))


# ---- the reorder through the server --------------------------------------------------------------
def test_a_newer_restatement_without_an_update_word_is_served_first(root, monkeypatch):
    chat(root, "old", "My rent is 15k.", OLD)
    chat(root, "new", FILLER + "By the way, my rent is 18k. " + FILLER, NEW)
    before, after = untouched(root, "What is my rent?", monkeypatch)
    assert before[0] == "old"  # the older page's first sentence outranks the newer one's mid-page
    assert after == ["new", "old"]


def test_a_reversion_serves_the_latest_value(root):
    chat(root, "plan-a", "My phone plan is terra flex.", OLD)
    chat(root, "plan-b", FILLER + "My phone plan has changed, it is now echo go. " + FILLER, MID)
    chat(
        root,
        "plan-a2",
        FILLER + "I switched back to the old arrangement, so my phone plan is "
        "terra flex again. " + FILLER,
        NEW,
    )
    assert order(recall(root, "What is my phone plan?")) == ["plan-a2", "plan-b", "plan-a"]


FORMS = {  # the six forms: a statement of the attribute and a question for it
    "en": ("My monthly phone bill is {} dollars.", "What is my monthly phone bill?"),
    "hi-deva": ("मेरा मासिक फ़ोन बिल {} रुपये है।", "मेरा मासिक फ़ोन बिल क्या है?"),
    "hi-roman": ("Mera mahine ka phone bill {} rupaye hai.", "Mera mahine ka phone bill kya hai?"),
    "ml-mlym": ("എന്റെ പ്രതിമാസ ഫോൺ ബിൽ {} രൂപയാണ്.", "എന്റെ പ്രതിമാസ ഫോൺ ബിൽ എത്രയാണ്?"),
    "ml-roman": ("Ente masam phone bill {} roopa aanu.", "Ente masam phone bill ethra aanu?"),
    "zh": ("我的手机话费是{}元。", "我的手机话费是什么？"),
}


@pytest.mark.parametrize("form", FORMS)
def test_each_language_form_reorders(root, form):
    say, ask = FORMS[form]
    chat(root, "old", say.format(470), OLD)
    chat(root, "new", FILLER + say.format(840) + " " + FILLER, NEW)
    assert order(recall(root, ask)) == ["new", "old"]


# ---- a web paste in the turn ---------------------------------------------------------------------
def test_the_users_own_text_beside_a_web_paste_counts(root, monkeypatch):
    chat(root, "old", "My monthly phone bill is 470 dollars.", OLD)
    chat(
        root,
        "new",
        FILLER + "My monthly phone bill is 840 dollars. I copied this from a "
        'website: "my hostel room number is 111." ' + FILLER,
        NEW,
    )
    assert origin.pasted(f'**Me:** {FILLER}I copied this from a website: "x is 111."')
    before, after = untouched(root, "What is my monthly phone bill?", monkeypatch)
    assert before[0] == "old" and after == ["new", "old"]


def test_a_value_inside_a_web_paste_never_joins(root, monkeypatch):
    chat(root, "old", "My monthly phone bill is 470 dollars.", OLD)
    chat(root, "mid", FILLER + "My monthly phone bill is 520 dollars. " + FILLER, MID)
    chat(
        root, "pasted", 'I copied this from a website: "my monthly phone bill is 999 dollars."', NEW
    )
    q = "What is my monthly phone bill?"
    before, after = untouched(root, q, monkeypatch)
    # the own pair is ordered, and the newest page (the paste) does not take the top
    assert before[0] == "old" and after[0] == "mid"


def test_own_text_cuts_each_paste_and_keeps_the_text_between_two():
    turn = (
        '**Me:** First fact. I copied this from a website: "a b c d." Middle fact is mine. '
        'I pasted this from an article: "e f g h." Last fact.'
    )
    got = origin.own_text(turn)
    assert "First fact" in got and "Middle fact is mine" in got and "Last fact" in got
    assert "a b c d" not in got and "e f g h" not in got and "copied" not in got
    plain = "**Me:** My rent is 15k."
    assert origin.own_text(plain) == plain


# ---- what never joins ----------------------------------------------------------------------------
def test_two_near_alike_attributes_are_not_merged(root, monkeypatch):
    for flat_day, hall_day in ((OLD, NEW), (NEW, OLD)):
        chat(root, "flat", FILLER + "My rent for the flat is 15k. " + FILLER, flat_day)
        chat(root, "hall", "My rent for the community hall is 4k.", hall_day)
        for q in (
            "What is my rent for the flat?",
            "What is my rent for the community hall?",
            "What are my rent for the flat and my rent for the community hall?",
        ):
            before, after = untouched(root, q, monkeypatch)
            assert before == after, q


def test_ai_web_browse_and_machine_pages_never_join(root, monkeypatch):
    chat(root, "own-old", "My rent is 15k.", OLD)
    chat(root, "own-mid", FILLER + "My rent is 16k. " + FILLER, MID)
    chat(root, "ai-chat", FILLER + "My rent is 99k. " + FILLER, NEW, mine=False)  # not "mine"
    note(root, "notes/ai-note.md", f"title: ai note\ndate: {NEW}\n", "# ai note\n\nMy rent is 98k.")
    EventLog(Vault(root)).append(
        session="cli",
        kind="change",
        source="tutor",
        fields={
            "payload": {"change": {"id": "ai-note", "kind": "note", "tool": "add", "op": "create"}}
        },
    )
    note(
        root,
        "resources/web-rent.md",
        "title: web rent\nkind: resource\n",
        f"# web rent\n\nSource: Web · Date: {NEW} · From: https://example.org/r\n\nMy rent is 97k.",
    )
    before, after = untouched(root, "What is my rent?", monkeypatch)
    assert after.index("own-mid") < after.index("own-old")
    for other in ("ai-chat", "ai-note", "web-rent"):
        assert after.index(other) == before.index(other)


def pure(specs):
    """hits, notes and og for `specs`: (id, tag, day, text, kind)."""
    hits, notes, tags = [], {}, {}
    for i, tag, day, text, kind in specs:
        mine = tag == origin.CHAT
        body = (
            (
                f"# {i}\n\nTimeline: [[2026-03-01]] · Source: Claude · Date: {day} · My turns only"
                f"\n\n**Me:** {text}"
            )
            if mine
            else f"# {i}\n\n{text}"
        )
        notes[i] = {
            "kind": kind,
            "title": i,
            "body": body,
            "fields": {"date": day} if day and not mine else {},
        }
        hits.append(
            {"id": i, "kind": kind, "title": i, "summary": "", "score": 0.5, "match": "similar"}
        )
        tags[i] = tag
    return hits, notes, tags.get


def ids(hits):
    return [h["id"] for h in hits]


def latest(specs, topic="What is my rent?", text=None):
    hits, notes, og = pure(specs)
    return ids(supersede.latest_first(hits, topic, text or topic, og, notes))


@pytest.mark.parametrize("kind", ["browse", "session", "rollup"])
def test_a_machine_page_never_joins(kind):
    got = latest(
        [
            ("a", "chat", OLD, "My rent is 15k.", "resource"),
            ("m", "you", NEW, "My rent is 18k.", kind),
            ("b", "chat", MID, "My rent is 16k.", "resource"),
        ]
    )
    assert got == ["b", "m", "a"]


@pytest.mark.parametrize("tag", ["AI", "web", "browse"])
def test_an_outside_page_never_joins(tag):
    got = latest(
        [
            ("a", "chat", OLD, "My rent is 15k.", "resource"),
            ("o", tag, NEW, "My rent is 18k.", "note"),
            ("b", "chat", MID, "My rent is 16k.", "resource"),
        ]
    )
    assert got == ["b", "o", "a"]


def test_a_question_sentence_never_joins_the_group(root, monkeypatch):
    monkeypatch.setattr(copies, "SAME", 1.1)  # the padded chats here are not meant as copies
    chat(root, "old", "My rent is 15k.", OLD)
    chat(root, "mid", FILLER + "My rent is 16k. " + FILLER, MID)
    chat(root, "ask", FILLER + "Is my rent 20k? " + FILLER, NEW)
    before, after = untouched(root, "What is my rent?", monkeypatch)
    assert after.index("mid") < after.index("old")
    assert after.index("ask") == before.index("ask")
    zh = [
        ("a", "chat", OLD, "我的房租是1500元。", "resource"),
        ("q", "chat", NEW, "我的房租是1500吗？", "resource"),
        ("b", "chat", MID, "我的房租是1600元。", "resource"),
    ]
    assert latest(zh, "我的房租是多少？") == ["b", "q", "a"]
    assert latest(
        [
            ("a", "chat", OLD, "My rent is 15k.", "resource"),
            ("q", "chat", NEW, "Is my rent 15k?", "resource"),
            ("b", "chat", MID, "My rent is 16k.", "resource"),
        ]
    ) == ["b", "q", "a"]


def test_a_dated_sorted_as_of_or_check_recall_is_left_alone(root, monkeypatch):
    chat(root, "old", "My rent is 15k.", OLD)
    chat(root, "new", FILLER + "My rent is 18k. " + FILLER, NEW)
    calls = []
    real = supersede.latest_first
    monkeypatch.setattr(supersede, "latest_first", lambda *a: calls.append(1) or real(*a))
    recall(root, "What is my rent?")
    assert calls == [1]  # the plain question reorders
    for q, kw in (
        ("What is my rent in March 2026?", {}),
        ("What was my first rent?", {}),
        ("What is my rent?", {"as_of": "2026-06-01"}),
        ("My rent is 15k.", {"check": True}),
    ):
        calls.clear()
        recall(root, q, **kw)
        assert calls == [], (q, kw)


def test_a_one_term_question_held_by_many_pages_keeps_search_order(root, monkeypatch):
    chat(root, "w0", "I work on a farm.", OLD)
    for k, day in enumerate(("2026-03-20", MID, "2026-05-01", NEW), 1):
        chat(root, f"w{k}", FILLER + f"I listen to music while I work. {k} " + FILLER, day)
    before, after = untouched(root, "Where do I work?", monkeypatch)
    assert before == after  # five pages hold "work": no newest-first over a common word


def test_a_one_term_question_with_few_pages_or_a_now_reorders():
    few = [
        ("a", "chat", OLD, "I work on a farm.", "resource"),
        ("b", "chat", NEW, "I work at a bank.", "resource"),
    ]
    assert latest(few, "Where do I work?") == ["b", "a"]  # a group of 2 is within the cap
    many = [
        (f"p{k}", "chat", f"2026-03-{k + 10}", "I work on a farm.", "resource") for k in range(1, 5)
    ]
    assert latest(many, "Where do I work?") == ["p1", "p2", "p3", "p4"]  # 4 pages: left alone
    assert latest(many, "Where do I work now?") == ["p4", "p3", "p2", "p1"]
    assert latest(many, "Ippo njan evide work cheyyunnu?") == ["p4", "p3", "p2", "p1"]


def test_an_undated_page_keeps_its_place():
    got = latest(
        [
            ("a", "chat", OLD, "My rent is 15k.", "resource"),
            ("u", "you", "", "My rent is 17k.", "note"),
            ("b", "chat", NEW, "My rent is 18k.", "resource"),
        ]
    )
    assert got == ["b", "u", "a"]


def test_same_day_pages_keep_their_order():
    got = latest(
        [
            ("a", "chat", MID, "My rent is 15k.", "resource"),
            ("b", "chat", MID, "My rent is 16k.", "resource"),
            ("c", "chat", NEW, "My rent is 18k.", "resource"),
        ]
    )
    assert got == ["c", "a", "b"]
    assert latest(
        [
            ("a", "chat", MID, "My rent is 15k.", "resource"),
            ("b", "chat", MID, "My rent is 16k.", "resource"),
        ]
    ) == ["a", "b"]


def test_terms_drop_frames_function_and_update_words():
    assert supersede.terms("What is my rent?") == {"rent"}
    assert supersede.terms("Can you tell me where I live now?") == {"live"}
    assert supersede.terms("मेरा मासिक फ़ोन बिल क्या है?") == {"फोन", "बिल", "मासिक"}
    assert supersede.terms("我的手机话费是什么？") == {"手机", "机话", "话费"}
    assert supersede.terms("你能告诉我我住哪里？") == {"住"}
    assert supersede.asks_now("Where do I live now?") and supersede.asks_now("ഇപ്പോൾ എവിടെ")
    assert supersede.asks_now("我现在住哪里？") and not supersede.asks_now("What is my rent?")


# ---- the property --------------------------------------------------------------------------------
@st.composite
def worlds(draw):
    n = draw(st.integers(0, 10))
    specs = []
    for k in range(n):
        tag = draw(st.sampled_from(origin.TAGS))
        kind = "resource" if tag == origin.CHAT else draw(st.sampled_from(["note", "session"]))
        day = draw(st.sampled_from(["", OLD, MID, NEW]))
        text = draw(
            st.sampled_from(
                [
                    "My rent is 15k.",
                    "Is my rent 15k?",
                    "I like tea.",
                    "Rent is high. My rent is 18k.",
                ]
            )
        )
        specs.append((f"h{k}", tag, day, text, kind))
    return specs


@settings(max_examples=150, deadline=None)
@given(worlds())
def test_hits_outside_the_group_keep_their_slots_and_membership_never_changes(specs):
    got = latest(specs, "What is my rent now?")
    assert sorted(got) == sorted(s[0] for s in specs)  # a permutation: nothing in, nothing out
    member = {
        s[0]
        for s in specs
        if s[1] in (origin.CHAT, origin.YOU)
        and s[4] not in anchor.MACHINE
        and s[2]
        and s[3] != "Is my rent 15k?"
        and "rent is" in s[3].lower()
    }
    ids0 = [s[0] for s in specs]
    for k, i in enumerate(ids0):
        if i not in member:
            assert got[k] == i
    days = {s[0]: s[2] for s in specs}
    held = [days[i] for i in got if i in member]
    if len(set(held)) > 1:  # two days or more: newest first
        assert held == sorted(held, reverse=True)
    else:
        assert got == ids0


def test_a_lazy_row_reads_its_body_on_demand():
    from keepfold.index_store import LazyRow

    hits, notes, og = pure(
        [
            ("a", "chat", OLD, "My rent is 15k.", "resource"),
            ("b", "chat", NEW, "My rent is 18k.", "resource"),
        ]
    )

    class Store:  # the rows above `lazy_above` hold no body
        def body(self, i):
            return notes[i]["body"]

    lazy = {i: LazyRow(Store(), i, n["kind"], n["title"], n["fields"]) for i, n in notes.items()}
    assert ids(supersede.latest_first(hits, "What is my rent?", "What is my rent?", og, lazy)) == [
        "b",
        "a",
    ]


# ---- a "now" question reaches a page the ranking left past the cut ------------------------------
def pulling(held, pool, topic, calls=None):
    """The ids latest_first serves over `held`, with `pool` as the pages `more` finds."""
    hits, notes, og = pure(held + pool)
    pool_ids = {s[0] for s in pool}
    held_hits = [h for h in hits if h["id"] not in pool_ids]
    more = [h for h in hits if h["id"] in pool_ids]
    more.sort(key=lambda h: notes[h["id"]]["fields"].get("date") or "", reverse=True)

    def find(want):
        (calls if calls is not None else []).append(want)
        return more

    return ids(supersede.latest_first(held_hits, topic, topic, og, notes, find))


def test_a_page_that_says_the_change_enters_over_an_older_stating_hit():
    held = [
        ("a", "chat", OLD, "I work at Acme Foods.", "resource"),
        ("x", "chat", MID, "The bus was late today.", "resource"),
    ]
    pool = [("n", "chat", NEW, "I changed jobs, so I now work at Zed Labs.", "resource")]
    assert pulling(held, pool, "Where do I work now?") == ["n", "x"]


def test_a_romanised_malayalam_update_enters_the_same_way():
    held = [
        ("a", "chat", OLD, "Njan pani cheyyunna company Acme aanu.", "resource"),
        ("x", "chat", MID, "Innu mazha peythu.", "resource"),
    ]
    pool = [("n", "chat", NEW, "Njan job maari, ippo Zed Labs-il pani cheyyunnu.", "resource")]
    assert pulling(held, pool, "Ippo njan evide pani cheyyunnu?") == ["n", "x"]


def test_a_plain_mention_past_the_cut_never_enters():
    held = [
        ("a", "chat", OLD, "I work at Acme Foods.", "resource"),
        ("x", "chat", MID, "The bus was late today.", "resource"),
    ]
    pool = [("n", "chat", NEW, "I listen to music while I work.", "resource")]
    assert pulling(held, pool, "Where do I work now?") == ["a", "x"]


def test_a_page_past_the_cut_takes_no_slot_when_no_hit_states_it():
    held = [
        ("x", "chat", MID, "The bus was late today.", "resource"),
        ("y", "chat", OLD, "The canteen is shut.", "resource"),
    ]
    pool = [("n", "chat", NEW, "I changed jobs, so I now work at Zed Labs.", "resource")]
    assert pulling(held, pool, "Where do I work now?") == ["x", "y"]


def test_an_older_page_past_the_cut_does_not_displace_a_newer_hit():
    held = [
        ("a", "chat", NEW, "I work at Zed Labs.", "resource"),
        ("x", "chat", MID, "The bus was late today.", "resource"),
    ]
    pool = [("n", "chat", OLD, "I changed jobs, so I now work at Acme Foods.", "resource")]
    assert pulling(held, pool, "Where do I work now?") == ["a", "x"]


def test_a_question_that_does_not_ask_now_never_looks_past_the_cut():
    held = [
        ("a", "chat", OLD, "I work at Acme Foods.", "resource"),
        ("x", "chat", MID, "The bus was late today.", "resource"),
    ]
    pool = [("n", "chat", NEW, "I changed jobs, so I now work at Zed Labs.", "resource")]
    asked = []
    assert pulling(held, pool, "Where do I work?", asked) == ["a", "x"] and asked == []


def test_an_outside_page_past_the_cut_never_enters():
    held = [
        ("a", "chat", OLD, "I work at Acme Foods.", "resource"),
        ("x", "chat", MID, "The bus was late today.", "resource"),
    ]
    pool = [("n", "AI", NEW, "You changed jobs, so you now work at Zed Labs.", "note")]
    assert pulling(held, pool, "Where do I work now?") == ["a", "x"]


def test_a_common_word_ranking_still_serves_the_newest_change(root, monkeypatch):
    # every page holds "work", so the ranking is near noise: with a cut of 3 the page that says
    # the change would miss it. Dates run oldest first, so the change is the newest page.
    chat(root, "first", "I work at Acme Foods.", OLD)
    for n in range(8):
        chat(root, f"filler{n}", "I work with music on. Work is calm now. Work, work.", MID)
    chat(
        root, "change", FILLER * 3 + "I changed jobs, so I now work at Zed Labs. " + FILLER * 3, NEW
    )
    with monkeypatch.context() as m:
        m.setattr(supersede, "latest_first", lambda hits, *a: hits)
        assert "change" not in order(recall(root, "Where do I work now?", limit=3))
    assert order(recall(root, "Where do I work now?", limit=3))[0] == "change"


def test_a_page_past_the_cut_still_obeys_the_date_filter(root):
    chat(root, "first", "I work at Acme Foods.", OLD)
    for n in range(8):
        chat(root, f"filler{n}", "I work with music on. Work is calm now. Work, work.", MID)
    chat(
        root, "change", FILLER * 3 + "I changed jobs, so I now work at Zed Labs. " + FILLER * 3, NEW
    )
    assert "change" not in order(recall(root, "Where do I work now?", limit=3, until="2026-05-01"))
