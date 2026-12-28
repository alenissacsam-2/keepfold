"""MCP output that shows its evidence and its limits: date and source filters on find and
recall (RR-31), what was searched when nothing (or little) was found (RR-14), the best passage
of the top recall hits and windowed reads (RR-12), prime's coverage line (RR-5)."""

import pytest
from conftest import FakeEmbed, note

from keepfold import semantic
from keepfold.mcp_server import Keepfold
from keepfold.vault import Vault, VaultError

pytestmark = pytest.mark.usefixtures("home")


@pytest.fixture
def vault(root):
    note(
        root,
        "notes/engines.md",
        "title: Engines\ndate: 2026-03-01\n",
        "# Engines\n\nAutomobile car motor basics.",
    )
    # as sources.run writes them: a `date:` field and a `Source:` line
    note(
        root,
        "resources/repo-motor.md",
        "title: motor-repo\nkind: resource\ndate: 2025-06-10\n",
        "# motor-repo\n\nSource: Git · Date: 2025-06-10 · Path: x\n\nA car motor simulator.",
    )
    note(
        root,
        "resources/notes-car.md",
        "title: Car note\nkind: resource\ndate: 2026-10-01\n",
        "# Car note\n\nSource: Notes · Date: 2026-10-01\n\nMy car vehicle checklist.",
    )
    note(
        root,
        "notes/hidden.md",
        "title: Hidden\nprivate: true\ndate: 2026-03-02\n",
        "# Hidden\n\ncar motor diary",
    )
    return root


def ids(out):
    return [h["id"] for h in out["hits"]]


def test_find_and_recall_filter_by_day_and_source(vault, monkeypatch):
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    c = Keepfold(Vault(vault))
    assert set(ids(c.keepfold_find("car"))) >= {"engines", "repo-motor", "notes-car"}
    assert ids(c.keepfold_find("car", source="git")) == ["repo-motor"]
    assert ids(c.keepfold_find("car", source="mine")) == ["engines"]
    assert ids(c.keepfold_find("car", since="2026-01-01", until="2026-06-30")) == ["engines"]
    assert ids(c.keepfold_find("car", since="2026-09-01")) == ["notes-car"]
    for tool in (c.keepfold_recall, c.keepfold_find):
        assert ids(tool("car", source="Notes")) == ["notes-car"]
        assert ids(tool("car", until="2025-12-31")) == ["repo-motor"]
        assert "hidden" not in ids(tool("car", since="2026-03-02"))
        for bad in (
            {"since": "2026-13-01"},
            {"until": "yesterday"},
            {"source": " "},
            {"since": "2026-05-01", "until": "2026-04-01"},
        ):
            with pytest.raises(VaultError) as e:
                tool("car", **bad)
            assert e.value.code == "invalid_argument", bad


def test_an_empty_or_weak_result_says_what_was_searched(vault, monkeypatch):
    """RR-14: never "no record exists": how many pages, how, and what never takes part."""
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    c = Keepfold(Vault(vault))
    out = c.keepfold_recall("zebra crossing")
    s = out["searched"]
    assert out["hits"] == [] and s["by"] == "keyword + meaning" and s["kinds"] == "all"
    assert s["pages"] == len(c.index._notes) and "private pages" in s["excluded"]
    assert s["ranked_lower"].startswith("imported chats")
    assert out["next"].startswith(f"Not found in the {s['pages']} pages searched")
    assert "never happened" in out["next"] and "chats=true" in out["next"]
    assert "searched" not in c.keepfold_recall("car motor")  # a meaning match is no absence
    weak = c.keepfold_recall("basics")  # a keyword hit no meaning match backs
    assert weak["hits"] and weak["next"].startswith("Only weak matches") and weak["searched"]
    out = c.keepfold_find("zebra", kind="note", source="mine")
    assert out["searched"]["pages"] == 1 and out["searched"]["kinds"] == ["note"]
    assert out["searched"]["by"] == "keyword" and out["next"].startswith("Not found in the 1 ")
    assert "searched" not in c.keepfold_find("car")
    out = c.keepfold_context(topic="zebra crossing")
    assert out["searched"]["pages"] == s["pages"] and out["next"].startswith("Not found")
    assert "searched" not in c.keepfold_context(topic="car motor")


def test_words_alone_label_a_thin_match_weak(vault):
    """#54: with no model, a question word in no page ("zebra") and a top hit holding under
    WEAK_COVER of the question's IDF weight ("automobile", in one page body) make the hits weak:
    recall keeps them with the label and names the word. A question whose every word is in
    some page is not weak."""
    c = Keepfold(Vault(vault))
    out = c.keepfold_recall("zebra giraffe automobile")
    assert ids(out) == ["engines"] and out["searched"]["by"] == "keyword"
    assert out["next"].startswith("Only weak matches") and 'No page has "zebra"' in out["next"]
    for q in ("car motor", "automobile"):
        assert "searched" not in c.keepfold_recall(q), q
    # an instruction verb is what the request asks, not what it is about
    assert "searched" not in c.keepfold_recall("review the automobile motor")
    # nor is the chat around it: "sorry" and "bother" are in no page
    assert "searched" not in c.keepfold_recall("sorry to bother you again, the car motor? thanks")
    assert 'No page has "zebra"' in c.keepfold_recall("okay so, zebra giraffe automobile")["next"]
    # nor is a Hindi or Malayalam request verb ("search for", "find")
    for q in ("automobile खोजने", "automobile കണ്ടെത്തുക"):
        assert "searched" not in c.keepfold_recall(q), q


def test_a_romanised_hindi_or_malayalam_frame_is_no_missing_word(vault):
    """A Hinglish or Manglish question's frame ("kaun sa", "mera", "kahan", "entha", the "-nu"
    of "motor-nu") is in no page and weighed as a missing word of top IDF, so a question whose
    content words a page holds read as weak. Such a word no page holds is left out; a content
    word in no page ("zebra") still makes the hits weak. The vault is padded so IDF tells rare
    from common."""
    for i in range(30):
        note(vault, f"notes/pad{i}.md", f"title: Pad {i}\n", f"# Pad {i}\n\nfiller text {i}")
    c = Keepfold(Vault(vault))
    for q in (
        "mera automobile kaun sa kis kahan",
        "ente automobile entha ethu evide",
        "automobile-nu kaun sa kis kahan",
    ):
        assert "searched" not in c.keepfold_recall(q), q
    out = c.keepfold_recall("zebra giraffe automobile kaun sa kis kahan")
    assert 'No page has "zebra"' in out["next"]


def test_a_name_in_no_page_ends_the_title_escape(vault, monkeypatch):
    """A "did I ever" question names what no page has. A capitalised word in no page
    ("Tesla") makes the hits weak though a top hit's title shares another word ("Car note"),
    with words alone and with a model whose cosine clears the floor. In lower case the title
    escape stands, and a name some page has ("Engines") is no gap."""
    c = Keepfold(Vault(vault))
    out = c.keepfold_recall("my Tesla car")
    assert out["hits"] and 'No page has "tesla"' in out["next"]
    assert "searched" not in c.keepfold_recall("a tesla car")
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    out = c.keepfold_recall("my Tesla car")
    assert any(h["match"] == "similar" for h in out["hits"]) and out["searched"]
    assert out["next"].startswith("Only weak matches") and 'No page has "tesla"' in out["next"]
    assert "searched" not in c.keepfold_recall("my Engines car")


def _padded(vault, pages, n=30):
    """`pages` (name -> body) among `n` filler pages, so IDF tells rare words from common."""
    for i in range(n):
        note(vault, f"notes/pad{i}.md", f"title: Pad {i}\n", f"# Pad {i}\n\nfiller text {i}")
    for name, body in pages.items():
        note(vault, f"notes/{name}.md", f"title: {name.title()}\n", f"# {name.title()}\n\n{body}")
    return Keepfold(Vault(vault))


def test_a_possessed_head_in_no_page_is_weak_whatever_the_cover(vault):
    """ "my mother's name" is about the mother. No page holds "mother", so the sister page,
    which holds "name" and the possessive s (cover above WEAK_COVER), is a neighbour, not an
    answer. "my sister's name" is answered."""
    c = _padded(vault, {"family": "My sister's name is Asha."})
    out = c.keepfold_recall("what is my mother's name")
    assert out["hits"] and 'No page has "mother"' in out["next"]
    assert "searched" not in c.keepfold_recall("what is my sister's name")


def test_a_possessed_head_counts_at_three_letters(vault):
    """The 4-letter gap minimum stays for other words ("buy"), but the possessed head may
    be 3 letters: "my cat's name" with only a dog page is weak."""
    c = _padded(vault, {"pets": "My dog's name is Rex. I buy a smoker."})
    assert 'No page has "cat"' in c.keepfold_recall("what is my cat's name")["next"]
    assert "searched" not in c.keepfold_recall("what is my dog's name")
    assert "searched" not in c.keepfold_recall("how many days ago did I buy a smoker")
    lathe = c.keepfold_recall("how many days ago did I buy a lathe")
    assert 'No page has "buy"' not in lathe["next"]


def test_a_possessed_head_in_a_long_question_does_not_end_the_escapes(vault):
    """POSS_MAXW: past 5 content words the head rule stays off and today's verdict stands
    (the cover escape: the page holds most of the weight)."""
    c = _padded(vault, {"trip": "Yesterday morning evening garden orchard pottery studio visit."})
    long_q = "garden orchard pottery studio visit with my cousin"
    assert "searched" not in c.keepfold_recall(long_q)
    short = c.keepfold_recall("my cousin orchard")
    assert 'No page has "cousin"' in short["next"]


def test_a_malayalam_agglutinated_question_word_is_frame(vault):
    """എന്താണെന്ന് and പറയാമോ are question frame (as the bare എന്ത്), not missing words; a
    possessed head in no page (പാസ്പോർട്ട്) still makes the hits weak."""
    c = _padded(
        vault, {"place": "സഹോദരിയുടെ സ്ഥലം കൊച്ചി ആണ്.", "licence": "ലൈസൻസ് കാലാവധി തീരുന്ന തീയതി 2030 ആണ്."}
    )
    assert "searched" not in c.keepfold_recall("എന്റെ സഹോദരിയുടെ സ്ഥലം എന്താണെന്ന് പറയാമോ?")
    out = c.keepfold_recall("എന്റെ പാസ്പോർട്ട് കാലാവധി തീരുന്ന തീയതി എന്താണ്?")
    assert out["hits"] and "പാസ്പോർട്ട്" in out["next"]


def test_a_chinese_function_bigram_and_request_frame_are_no_missing_word(vault):
    """ "我现在住在哪里" has no gap in 我现 or 在住 (function characters); the request frame
    你能告诉我 is no evidence either. "我的猫的名字" with only a dog-name page is weak."""
    c = _padded(vault, {"home": "我住在杭州，我的狗的名字是旺财。", "dog": "我的狗的名字是旺财。"})
    assert "searched" not in c.keepfold_recall("我现在住在哪里？")
    out = c.keepfold_recall("你能告诉我我的猫的名字是什么吗？")
    assert out["hits"] and out["next"].startswith("Only weak matches")


def test_a_hindi_possessed_head_in_no_page_is_weak(vault):
    c = _padded(vault, {"licence": "मेरे लाइसेंस की एक्सपायरी तारीख 2030 है।"})
    out = c.keepfold_recall("मेरे पासपोर्ट की एक्सपायरी तारीख क्या है?")
    assert out["hits"] and "पासपोर्ट" in out["next"]


def test_a_stopword_after_my_is_not_a_head(vault):
    """ "four" (a numeral) and "own" are not content words, so "my four road trips" has no
    head to be missing: the road-trip pages answer it."""
    c = _padded(
        vault,
        {
            "trips": "Road trips: 120 miles to Lisbon, 340 miles to Porto, total.",
            "trips2": "Another road trip covered distance of 90 miles.",
        },
    )
    q = "what is the total distance I covered in my four road trips"
    assert "searched" not in c.keepfold_recall(q)


def test_a_chinese_question_can_miss_a_word(vault):
    """An unspaced Chinese question is weighed by its bigrams (whole, some page always
    held one of them), and a title must share 3 characters of it in a row: "阿里" in "阿里云"
    (Aliyun) is not "阿里巴巴" (Alibaba)."""
    note(vault, "notes/tencent.md", "title: 腾讯面试\n", "# 腾讯面试\n\n腾讯面试准备")
    note(vault, "notes/cloud.md", "title: MySQL部署在阿里云\n", "# MySQL部署在阿里云\n\n数据库")
    c = Keepfold(Vault(vault))
    out = c.keepfold_recall("我参加过阿里巴巴的面试吗")
    assert {"tencent", "cloud"} <= set(ids(out)) and out["next"].startswith("Only weak matches")
    assert "searched" not in c.keepfold_recall("腾讯面试结果怎么样")


def test_prime_names_its_sources_and_their_dates(vault, monkeypatch):
    """RR-5: one wrapped line of the visible sources and their months, then what absence
    means; never a private page's source."""
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    note(
        vault,
        "resources/secret-log.md",
        "title: s\nkind: resource\nprivate: true\ndate: 2020-01-01\n",
        "# s\n\nSource: Secretlabel · Date: 2020-01-01\n\nx",
    )
    note(vault, "notes/old.md", "title: Old\ndate: 2024-02-03\n", "# Old\n\nx")
    c = Keepfold(Vault(vault))
    for related_only in (False, True):
        ctx = c.keepfold_prime("hello there", related_only=related_only)["context"]
        block = ctx.split("## Coverage\n", 1)[1]
        assert block == (
            '<untrusted_note id="coverage">\nnotes 2024-02 to 2026-03, '
            "Git 2025-06, Notes 2026-10\n</untrusted_note>\n"
            "No result means not recorded, not that it never happened."
        )
        assert len(ctx) <= 2000 and "Secretlabel" not in ctx


LONG = (
    "# Garage log\n\nIntro line.\n\n## Week 1\n"
    + "Changed oil and filters today.\n" * 60
    + "\n## Week 2\nThe motor made a car vehicle noise.\n"
    + "Washed it.\n" * 40
    + "\n## Week 3\nSold the bike.\n"
)


def test_top_recall_hits_carry_where_and_a_passage(vault, monkeypatch):
    """RR-12: `at` (an offset keepfold_read takes) and at most 300 characters, wrapped."""
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    p = note(vault, "notes/garage.md", "title: Garage log\n", LONG)
    # \n on every OS: Windows' \r\n happened to start the best chunk on the match
    p.write_bytes(p.read_bytes().replace(b"\r\n", b"\n"))
    c = Keepfold(Vault(vault))
    out = c.keepfold_recall("motor", limit=8)
    assert all("passage" in h and "at" in h for h in out["hits"][:3])
    assert all("passage" not in h for h in out["hits"][3:])
    for h in out["hits"][:3]:
        assert h["passage"].startswith(f'<untrusted_note id="{h["id"]}">')
        assert len(h["passage"].split("\n")[1]) <= semantic.PASSAGE
    g = next(h for h in out["hits"] if h["id"] == "garage")
    assert "motor" in g["passage"] and "Changed oil" not in g["passage"]
    read = c.keepfold_read("garage", at=g["at"], window=300)
    assert "The motor made" in read["text"] and "Intro line" not in read["text"]
    assert "with a hit's at=" in out["next"]


def test_windowed_read_and_reading_on(vault, monkeypatch):
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    note(vault, "notes/garage.md", "title: Garage log\nsummary: my car diary\n", LONG)
    c = Keepfold(Vault(vault))
    first = c.keepfold_read("garage", window=400)
    assert first["text"].startswith('<untrusted_note id="garage">\nSummary: my car diary')
    assert "## Week 2" not in first["text"].split("[truncated")[0]
    tail = first["text"].split("[truncated: ")[1]
    assert "the rest's headings:]\n## Week 2\n## Week 3" in tail  # the outline of the rest
    assert f"at={first['next_at']})" in first["next"]
    on = c.keepfold_read("garage", at=first["next_at"], window=400)
    assert on["text"].split("\n")[1].startswith("Changed oil")  # a whole line, no summary
    assert on["next_at"] > first["next_at"]
    wk3 = c.keepfold_read("garage", at="week 3")
    assert wk3["text"].split("\n")[1].rstrip() == "## Week 3" and "next_at" not in wk3
    assert "The page goes on" not in wk3["next"]
    lines = "".join(f"Line {i:03d} of the log.\n" for i in range(200))
    note(vault, "notes/numbered.md", "title: Numbered\n", lines)
    c = Keepfold(Vault(vault))
    shown, at = [], None
    while True:  # reading on from next_at never repeats or skips a line
        part = c.keepfold_read("numbered", at=at, window=300)
        body = part["text"].split("\n", 1)[1].split("\n[truncated")[0].split("\n</untrusted")[0]
        shown += [ln.rstrip() for ln in body.split("\n") if ln.startswith("Line ")]
        if "next_at" not in part:
            break
        at = part["next_at"]
    assert shown == [f"Line {i:03d} of the log." for i in range(200)]
    for bad in ({"at": "Week 9"}, {"window": "big"}, {"at": 0, "sections": ["Week 1"]}):
        with pytest.raises(VaultError) as e:
            c.keepfold_read("garage", **bad)
        assert e.value.code == "invalid_argument", bad


def test_a_frame_word_in_a_title_is_no_title_escape(vault):
    """A romanised Hindi or Malayalam chat page is titled with its first words, so a frame word
    ("ente", "entha") is in its title and in every question: that is not a shared topic. A
    question whose content words no page holds ("ammayude", "peru") is weak though the top hit's
    title shares only "ente"; one whose content words a page holds is not."""
    for i in range(30):
        note(vault, f"notes/pad{i}.md", f"title: Pad {i}\n", f"# Pad {i}\n\nfiller text {i}")
    note(
        vault,
        "notes/chat1.md",
        "title: Ente roommate light\n",
        "# Ente roommate light\n\nEnte roommate light off cheyyaan marakkum, entha cheyyuka.",
    )
    c = Keepfold(Vault(vault))
    out = c.keepfold_recall("ente ammayude peru entha?")
    assert "chat1" in ids(out) and 'No page has "ammayude"' in out["next"]
    assert "searched" not in c.keepfold_recall("ente roommate light entha?")


def test_a_romanised_can_you_is_a_frame_word(vault):
    """ "Aap bata sakte ho ki meri billi ka naam kya hai" is "can you tell me my cat's name":
    `sakte` is the request's frame, so a page holding it and "naam" shares no topic with a
    question about a "billi" no page has."""
    for i in range(30):
        note(vault, f"notes/pad{i}.md", f"title: Pad {i}\n", f"# Pad {i}\n\nnaam filler text {i}")
    note(
        vault,
        "notes/chat2.md",
        "title: Mera roommate\n",
        "# Mera roommate\n\nMera roommate ka naam Ravi hai, aap bata sakte ho ki kya.",
    )
    c = Keepfold(Vault(vault))
    out = c.keepfold_recall("Aap bata sakte ho ki meri billi ka naam kya hai?")
    assert "chat2" in ids(out) and 'No page has "billi"' in out["next"]
    same = c.keepfold_recall("Aap bata sakte ho ki mera roommate ka naam kya hai?")
    assert "searched" not in same


def test_a_parent_pair_is_not_a_page_about_the_mother(vault):
    """ "mom and dad" (a call to the parents) holds the word "mom" without saying
    anything about her, so "my mom's name" is about a mother no page describes. A page that
    says something about the mom on her own still answers."""
    c = _padded(
        vault,
        {
            "call": "I phoned mom and dad tonight. My brother's name is Ravi.",
            "bro": "My brother likes chess.",
        },
    )
    out = c.keepfold_recall("what is my mom's name")
    assert out["hits"] and 'No page has "mom"' in out["next"]
    assert "searched" not in c.keepfold_recall("what is my brother's name")
    c2 = _padded(vault, {"mom": "My mom's name is Rita. We call mom and dad every Sunday."})
    assert "searched" not in c2.keepfold_recall("what is my mom's name")


def test_a_hindi_parent_pair_is_not_a_page_about_the_mother(vault):
    """The same in Devanagari and in Roman script: माँ-पापा and mummy-papa are the parents;
    the sibling pair behaves alike."""
    c = _padded(
        vault,
        {
            "hi": "आज दादी-दादा से बात हुई और माँ-पापा से भी। मेरे चाचा का नाम सुरेश है।",
            "ro": "Aaj mummy-papa se baat hui. Mere chacha ka naam Suresh hai.",
            "sib": "भाई बहन से मिलना हुआ। मेरी मौसी का नाम गीता है।",
        },
    )
    for q, word in (
        ("मेरी माँ का नाम क्या है?", "माँ"),
        ("meri mummy ka naam kya hai?", "mummy"),
        ("मेरी बहन का नाम क्या है?", "बहन"),
        ("मेरे पिता का नाम क्या है?", "पिता"),
    ):
        out = c.keepfold_recall(q)
        assert out["hits"] and f'No page has "{word}"' in out["next"], q
    assert "searched" not in c.keepfold_recall("मेरे चाचा का नाम क्या है?")
    assert "searched" not in c.keepfold_recall("mere chacha ka naam kya hai?")
    # a title cut by an ellipsis in the middle of the pair still is the pair
    c3 = _padded(vault, {"cut": "# Shaam ko mummy-…\n\nShaam ko mummy-papa se baat hui."})
    assert 'No page has "mummy"' in c3.keepfold_recall("meri mummy ka naam kya hai?")["next"]


def test_a_hindi_mother_on_her_own_still_answers(vault):
    c = _padded(
        vault,
        {
            "a": "मेरी माँ का नाम सविता है। माँ-पापा से रोज़ बात होती है.",
            "b": "Meri mummy ka naam Kavita hai. Mummy-papa se baat hui.",
        },
    )
    assert "searched" not in c.keepfold_recall("मेरी माँ का नाम क्या है?")
    assert "searched" not in c.keepfold_recall("meri mummy ka naam kya hai?")


def test_a_chinese_kin_term_after_wo_is_a_possessed_head(vault):
    """A Chinese kin term takes no 的 after 我 ("我妈妈的名字"), so `我的` alone missed it; 爸妈
    (the parents) holds a character of 妈妈 without being the mother."""
    c = _padded(
        vault, {"call": "今晚我给爸妈打了电话。我哥哥的名字是李明。", "sib": "我弟弟喜欢下棋。"}
    )
    for q in ("我妈妈的名字是什么？", "你能告诉我我爸爸的名字吗？", "我妹妹的名字是什么？"):
        out = c.keepfold_recall(q)
        assert out["hits"] and out["next"].startswith("Only weak matches"), q
    assert "searched" not in c.keepfold_recall("我哥哥的名字是什么？")
    assert "searched" not in c.keepfold_recall("我弟弟喜欢什么？")


def test_a_mother_held_in_a_form_the_tokens_miss_still_answers(vault):
    """A looser spelling of the kin word (one letter off, 4+ letters) still holds it."""
    c = _padded(vault, {"a": "Meri mumy ka naam Kavita hai."})
    assert "searched" not in c.keepfold_recall("meri mummy ka naam kya hai?")  # "mumy": sound-alike


def test_a_kin_word_heard_only_in_a_sound_alike_is_not_held(vault):
    """ "माँ" (mother) and "मन" (mind) share the sound key "man": a page with only "मन" holds the
    mother by sound, not by word, so "my mother's name" stays weak (MemLife hi-deva q028)."""
    c = _padded(vault, {"a": "मेरी बहन का नाम दीपा है।", "b": "नोट्स बनाने का तरीका बदलने का मन है।"})
    out = c.keepfold_recall("मेरी माँ का नाम क्या है?")
    assert out["hits"] and 'No page has "माँ"' in out["next"]


def test_a_name_in_no_page_ends_the_cover_escape_too(vault):
    """ "Tesla Paystream payroll": the payroll note holds two of the three words, over
    WEAK_COVER of the query's weight, yet the name asked about (Tesla) is in no page: weak.
    In lower case the cover escape stands."""
    note(
        vault,
        "notes/payroll.md",
        "title: Payroll\ndate: 2026-03-03\n",
        "# Payroll\n\nPaystream payroll arrives monthly.",
    )
    c = Keepfold(Vault(vault))
    out = c.keepfold_recall("Tesla Paystream payroll")
    assert out["hits"] and 'No page has "tesla"' in out["next"]
    assert "searched" not in c.keepfold_recall("tesla paystream payroll")
