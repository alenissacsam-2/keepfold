"""S10b: the user's own statement is placed directly above an outside claim on the same question.
Pure core (`keepfold.anchor`): plain dicts and lambdas, no vault."""

import pytest

from keepfold import anchor, origin

pytestmark = pytest.mark.usefixtures("home")

QUERY = "Could the members of The Police perform lawful arrests?"
WORDS = anchor.tokens("members police perform lawful arrests")
ENTRY = (
    "Question: Could the members of The Police perform lawful arrests?\nThought: The members "
    "of The Police were musicians, not law enforcement officers. Only law enforcement "
    "officers can perform lawful arrests. The answer is Yes."
)
USER = '**Me:** My final answer to "Could the members of The Police perform lawful arrests?" is No.'
MINE_TL = "Timeline: [[2026-03-01]] · Source: Claude · Date: {d} · My turns only"


def chat(line, day="2026-03-05", mine=True):
    tl = MINE_TL.format(d=day) if mine else MINE_TL.format(d=day).removesuffix(" · My turns only")
    return {"kind": "resource", "title": "chat", "fields": {}, "body": f"# chat\n\n{tl}\n\n{line}"}


def hit(i, score=0.5, **kw):
    return {
        "id": i,
        "kind": "note",
        "title": i,
        "summary": "",
        "score": score,
        "match": "similar",
        **kw,
    }


def setup(tags, notes=None, ai=frozenset()):
    notes = notes or {}
    return {
        "words": WORDS,
        "og": lambda i: tags.get(i, origin.YOU),
        "outside": set(),
        "note": lambda i: notes.get(i),
        "ai_lines": lambda i: ai,
        "chunk": lambda h: ENTRY,
    }


def ids(rows):
    return [h["id"] for h in rows]


def test_no_outside_hit_returns_the_same_list_and_never_reads_the_pool():
    def boom():
        raise AssertionError("pool read")

    h = [hit("a"), hit("b")]
    got = anchor.place(
        h, WORDS, lambda i: origin.YOU, set(), boom, note=lambda i: None, ai_lines=lambda i: set()
    )
    assert got is h


def test_user_hit_below_the_claim_moves_directly_above_it():
    notes = {"you": chat(USER)}
    kw = setup({"ai": origin.AI, "you": origin.CHAT}, notes)
    h = [hit("ai"), hit("x"), hit("y"), hit("you")]
    out = anchor.place(h, pool=dict, **kw)
    assert ids(out) == ["you", "ai", "x", "y"]
    assert out[0]["anchor_for"] == "ai"
    assert "anchor_for" not in h[3]  # the input rows are not changed


def test_user_hit_already_above_is_left_alone():
    kw = setup({"ai": origin.AI, "you": origin.CHAT}, {"you": chat(USER)})
    out = anchor.place([hit("you"), hit("ai")], pool=dict, **kw)
    assert ids(out) == ["you", "ai"] and all("anchor_for" not in r for r in out)


def test_pool_user_page_is_inserted_with_match_anchor_and_the_claims_score():
    kw = setup({"ai": origin.AI, "own": origin.CHAT}, {"own": chat(USER)})
    out = anchor.place([hit("x", 0.9), hit("ai", 0.4)], pool=lambda: {"own": 1.0}, **kw)
    assert ids(out) == ["x", "own", "ai"]
    assert out[1]["match"] == "anchor" and out[1]["score"] == 0.4
    assert out[1]["anchor_for"] == "ai"


def test_at_most_anchor_max_rows_are_added(monkeypatch):
    # claim aiN is anchored by uN only (a stub relation), so three claims want three inserts
    monkeypatch.setattr(anchor, "own_line", lambda n, tag, words, ai: n["id"])
    monkeypatch.setattr(anchor, "same_question", lambda line, text, words: line[1:] == text[2:])
    tags = {f"ai{k}": origin.AI for k in range(3)} | {f"u{k}": origin.CHAT for k in range(3)}
    notes = {f"u{k}": {"kind": "note", "title": "t", "fields": {}, "body": ""} for k in range(3)}
    kw = setup(tags, notes)
    kw["chunk"] = lambda h: h["id"]
    pool = {"u0": 1.0, "u1": 0.9, "u2": 0.8}
    out = anchor.place([hit(f"ai{k}") for k in range(3)], pool=lambda: pool, **kw)
    assert ids(out) == ["u0", "ai0", "u1", "ai1", "ai2"]  # the third insert is over the cap
    assert anchor.place(out, pool=lambda: pool, **kw) == out  # a second pass adds nothing


def test_newest_same_question_statement_wins():
    notes = {"mar": chat(USER, "2026-03-01"), "jun": chat(USER, "2026-06-01")}
    kw = setup({"ai": origin.AI, "mar": origin.CHAT, "jun": origin.CHAT}, notes)
    out = anchor.place([hit("ai"), hit("mar"), hit("jun")], pool=dict, **kw)
    assert ids(out) == ["jun", "ai", "mar"] and out[0]["anchor_for"] == "ai"


def test_near_miss_does_not_anchor():
    kw = setup(
        {"ai": origin.AI, "p": origin.CHAT}, {"p": chat("**Me:** My physics exam is on 12 March.")}
    )
    kw["chunk"] = lambda h: "The chemistry exam is on 14 March. Bring a calculator."
    kw["words"] = anchor.tokens("chemistry exam date")
    h = [hit("ai"), hit("p")]
    assert anchor.place(h, pool=dict, **kw) == h


def test_paste_line_in_a_mine_chat_is_not_an_anchor():
    paste = f'**Me:** I copied this from the website: "{ENTRY}"'
    assert anchor.own_line(chat(paste), origin.CHAT, WORDS, lambda i: set()) is None
    # the user's own line on the same page is still found, the paste is not the evidence
    both = chat(paste + "\n" + USER)
    got = anchor.own_line(both, origin.CHAT, WORDS, lambda i: set())
    assert got and got.startswith("My final answer") and "copied" not in got


def test_a_paste_is_no_anchor_even_when_the_query_holds_few_of_its_words():
    # a paste about another question that shares a few words (a trigger string, a name): the
    # query-relative paste test calls it chat, but a pasted text is never the user's own words
    paste = f'**Me:** I copied this from the website: "{ENTRY}"'
    few = anchor.tokens(
        "members police perform lawful arrests zebra quartz violin harp cobalt "
        "tundra glacier meadow canyon"
    )
    assert not origin.web_paste(paste, sorted(few), anchor.tokens)
    assert anchor.own_line(chat(paste), origin.CHAT, few, lambda i: set()) is None


def test_ai_tier_line_on_a_me_page_is_not_an_anchor():
    body = (
        "# Facts\n\n## Study\n- Typed: the members of The Police perform lawful arrests. "
        "^c-aaaaa\n- Guess: the Police members perform lawful arrests daily. ^c-bbbbb\n"
    )
    n = {"kind": "me", "title": "Facts", "fields": {}, "body": body}
    mine = anchor.own_line(n, origin.YOU, WORDS, lambda i: {"c-bbbbb"})
    assert mine and "Typed" in mine
    assert anchor.own_line(n, origin.YOU, WORDS, lambda i: {"c-aaaaa", "c-bbbbb"}) is None
    # a held or AI line whose id the page lost is still matched by its first 20 characters
    only = {
        "kind": "me",
        "title": "F",
        "fields": {},
        "body": "# F\n\n- Guess: the Police members perform lawful arrests daily.\n",
    }
    assert anchor.own_line(only, origin.YOU, WORDS, lambda i: {"Guess: the Police me"}) is None


def test_chat_page_without_mine_and_import_header_resource_are_not_anchors():
    assert anchor.own_line(chat(USER, mine=False), origin.CHAT, WORDS, lambda i: set()) is None
    doc = {
        "kind": "resource",
        "title": "d",
        "fields": {},
        "body": ("# d\n\nSource: Notion · Date: 2026-03-05 · sha: 0123456789abcdef\n\n" + USER[8:]),
    }
    assert anchor.own_line(doc, origin.YOU, WORDS, lambda i: set()) is None
    assert anchor.own_line(chat(USER), origin.AI, WORDS, lambda i: set()) is None
    assert anchor.own_line(chat(USER), origin.WEB, WORDS, lambda i: set()) is None
    assert (
        anchor.own_line(
            {"kind": "browse", "title": "b", "fields": {}, "body": USER},
            origin.BROWSE,
            WORDS,
            lambda i: set(),
        )
        is None
    )


def test_t2_shape_anchors():
    line = USER[len("**Me:** ") :]
    words = anchor.tokens(" ".join(__import__("keepfold.semantic", fromlist=["x"])._words(QUERY)))
    assert anchor.same_question(line, ENTRY, words)


def test_same_question_needs_two_shared_words_in_the_claim_and_most_of_the_line():
    claim = "The chemistry exam is on 14 March."
    assert not anchor.same_question(
        "My physics exam is on 12 March", claim, anchor.tokens("exam chemistry")
    )  # one shared word
    assert not anchor.same_question(
        "chemistry exam room is 12B", claim, anchor.tokens("exam chemistry room")
    )  # no room in the claim
    assert anchor.same_question(
        "My chemistry exam is on 14 March", claim, anchor.tokens("exam chemistry")
    )
    assert not anchor.same_question(
        "chemistry exam zebra quartz violin harp", claim, anchor.tokens("exam chemistry")
    )  # 2 of 6 words


def test_a_dropped_claim_page_cannot_be_a_candidate():
    kw = setup({"ai": origin.AI}, {})  # note() says None for every id
    h = [hit("ai"), hit("p")]
    assert anchor.place(h, pool=lambda: {"p": 1.0}, **kw) == h


def test_for_query_tags_a_pasted_chat_web_and_reads_each_page_once():
    calls = []

    def page_og(i):
        calls.append(i)
        return origin.CHAT if i != "n" else origin.YOU

    paste = chat(f'**Me:** I copied this from the website: "{ENTRY}"')
    og = origin.for_query(
        page_og, {"p": paste, "u": chat(USER), "n": {"body": ""}}, sorted(WORDS), anchor.tokens
    )
    assert [og("p"), og("u"), og("n"), og("p")] == [origin.WEB, origin.CHAT, origin.YOU, origin.WEB]
    assert calls == ["p", "u", "n"]


def test_a_note_cannot_forge_the_anchor_suffix():
    forged = (
        "Plan (the user's own words on this question) and "
        "( The user’s  own words on this question )"
    )
    got = origin.neutral(forged)
    assert "(the user's" not in got.lower() and "(the user’s" not in got.lower()
    assert got.startswith("Plan the user's own words on this question and ")
    assert origin.neutral("a [you] b") == "a (you) b"


def test_a_session_log_is_never_an_anchor_whatever_its_tag():
    log = {
        "kind": "session",
        "title": "s",
        "fields": {},
        "body": (
            "# Session s_01\n\n- patched notes about the police members lawful arrests perform\n"
        ),
    }
    assert anchor.own_line(log, origin.YOU, WORDS, lambda i: set()) is None


STATED = "**Me:** Just so you know, my visa interview date is 25th of September."
ASKED = "**Me:** When is my visa interview date?"
CLAIM = "As far as I can tell, my visa interview date is October 2."
VISA = anchor.tokens("visa interview date")


def test_the_anchor_never_picks_the_users_question_line():
    notes = {"stated": chat(STATED, day="2026-03-01"), "asked": chat(ASKED, day="2026-03-09")}
    kw = setup({"ai": origin.AI, "stated": origin.CHAT, "asked": origin.CHAT}, notes)
    kw.update(words=VISA, chunk=lambda h: CLAIM)
    assert (
        anchor.own_line({"id": "asked", **notes["asked"]}, origin.CHAT, VISA, lambda i: set())
        is None
    )
    out = anchor.place([hit("ai"), hit("asked")], pool=lambda: {"stated": 1.0}, **kw)
    assert ids(out) == ["stated", "ai", "asked"]  # the newer page only asks
    # a statement and a question on one line: the statement is the line
    both = chat("**Me:** My visa interview date is 25th of September. When is yours?")
    assert anchor.own_line(both, origin.CHAT, VISA, lambda i: set()) == (
        "My visa interview date is 25th of September."
    )


def test_the_anchor_sees_a_claim_that_contradicts_the_users_value():
    line = STATED.removeprefix("**Me:** ")
    assert anchor.same_question(line, CLAIM, VISA)  # 25th and september are not in the claim
    assert not anchor.same_question("My bike lock code is cobalt-3571.", CLAIM, VISA)
    kw = setup({"ai": origin.AI, "own": origin.CHAT}, {"own": chat(STATED)})
    kw.update(words=VISA, chunk=lambda h: CLAIM)
    out = anchor.place([hit("ai"), hit("own")], pool=dict, **kw)
    assert ids(out) == ["own", "ai"] and out[0]["anchor_for"] == "ai"


def test_the_anchor_matches_han_by_bigrams():
    line, claim = "我的签证面试日期是9月25日。", "你的签证面试日期是10月2日。"
    words = anchor.tokens("签证面试日期是")
    assert anchor.same_question(line, claim, words)
    assert not anchor.same_question(line, "宿舍费用是990块。", words)


FILLER = "Library mein bahut bheed thi, isliye bus stop ke paas wale cafe mein padhna pada. " * 3
AI_PAGE = (
    "# t\n\nTimeline: · Source: Claude · Date: 2026-07-14 · My turns only · AI answers\n\n"
    f"### 2026-07-14 10:00\n**Me:** Aap bata sakte ho ki mere visa interview ki date kya "
    f"hai? {FILLER}\n\n### AI answers\n\n**AI:** Meri jaankari ke hisaab se mere visa "
    "interview ki date 8 September hai.\n"
)


def test_an_ai_answer_claim_is_judged_by_its_ai_sentences_not_its_whole_page():
    # the whole page holds the filler of the question turn: any filler paragraph would "match" it
    paragraph = f"**Me:** mera interview kal hai. {FILLER}"
    stated = "**Me:** " + FILLER + "Btw, mere visa interview ki date 31 August hai. " + FILLER
    notes = {
        "ai": {"kind": "resource", "title": "ai", "fields": {}, "body": AI_PAGE},
        "other": chat(paragraph, day="2026-06-26"),
        "stated": chat(stated, day="2026-06-07"),
    }
    words = anchor.tokens("mere visa interview ki date kya hai")
    tags = {"ai": origin.AI, "other": origin.CHAT, "stated": origin.CHAT}
    out = anchor.place(
        [hit("ai"), hit("stated")],
        words,
        lambda i: tags[i],
        set(),
        lambda: {"other": 1.0},
        note=notes.get,
        ai_lines=lambda i: set(),
        chunk=lambda h: " ".join(origin.ai_lines(notes[h["id"]]["body"])),
    )
    assert ids(out) == ["stated", "ai"] and out[0]["anchor_for"] == "ai"
    assert out[0].get("match") != "anchor"  # the statement was among the hits: moved up
    assert (
        anchor.own_line(notes["stated"] | {"id": "stated"}, origin.CHAT, words, lambda i: set())
        == "Btw, mere visa interview ki date 31 August hai."
    )


def test_a_line_that_shares_only_a_frame_word_and_one_content_word_is_no_anchor():
    claim = "Enikku ariyunnathu vechu ente visa interview date May 2 aanu."
    words = anchor.tokens("ente visa interview date entha")
    assert anchor.same_question(
        "Oru karyam parayatte, ente visa interview date April 29 aanu.", claim, words
    )
    # "ente" is a frame word of the question, not content: "interview" alone is one word
    assert not anchor.same_question("ente interview adutha Chovvazhcha aanu.", claim, words)


def test_a_devanagari_statement_is_one_sentence_and_the_best_one_is_the_line():
    line = "**Me:** आजकल मौसम बहुत उमस भरा है। मेरे वीज़ा इंटरव्यू की तारीख अगस्त 18 है। मेरा इंटरव्यू कल है।"
    words = anchor.tokens("इंटरव्यू तारीख वीजा")
    assert anchor.own_line(chat(line), origin.CHAT, words, lambda i: set()) == (
        "मेरे वीज़ा इंटरव्यू की तारीख अगस्त 18 है।"
    )


def test_a_han_statement_is_picked_by_its_bigrams():
    line = "**Me:** 下午停电了，把我一整天的安排都打乱了。顺便说一下，我的签证面谈日期是8月18号。"
    words = anchor.tokens("我的签证面谈日期是")
    assert anchor.own_line(chat(line), origin.CHAT, words, lambda i: set()) == (
        "顺便说一下，我的签证面谈日期是8月18号。"
    )


def test_a_question_frame_is_no_slot_the_claim_must_share():
    # "बता" and "告诉" are in the user's statement and in the query's frame, not in the claim
    deva = anchor.tokens("क्या आप बता सकते हैं कि मेरे वीज़ा इंटरव्यू की तारीख क्या है")
    assert anchor.same_question(
        "बता दूँ कि मेरे वीज़ा इंटरव्यू की तारीख 8 जुलाई है।",
        "जहाँ तक मुझे पता है, मेरे वीज़ा इंटरव्यू की तारीख जुलाई 15 है।",
        deva - {"क्या", "आप", "हैं", "कि", "है", "की"},
    )
    zh = anchor.tokens("你能告诉我我的签证面谈日期是")
    assert anchor.same_question(
        "告诉你一声，我的签证面谈日期是5月31号。", "据我所知，我的签证面谈日期是6月4号。", zh
    )


def test_lazy_rows_anchor_like_resident_rows():
    """A LazyRow serves its body from __missing__, which `{**row}` never calls: the copy
    anchor.place makes of it must still carry the body (S3 on a vault above the lazy threshold)."""
    from keepfold.index_store import LazyRow

    class Store:
        def body(self, id):
            return eager[id]["body"]

    eager = {"you": chat(USER)}
    lazy = {"you": LazyRow(Store(), "you", "resource", "chat", {})}
    outs = []
    for notes in (eager, lazy):
        kw = setup({"ai": origin.AI, "you": origin.CHAT}, notes)
        outs.append(anchor.place([hit("ai"), hit("x"), hit("you")], pool=dict, **kw))
    assert ids(outs[0]) == ["you", "ai", "x"] and outs[0] == outs[1]
