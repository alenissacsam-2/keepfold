"""`keepfold.needs`, the standing-need detector, the request detector and the fold that
serves a user's own standing needs (nothing stored). Sentences are written fresh for this file."""

from __future__ import annotations

from datetime import date

import pytest
from conftest import note

from keepfold import needs, prime
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

ALWAYS_YES = [
    "Allergic to peanuts",
    "Lactose intolerant",
    "Vegetarian",
    "Keto diet on weekdays",
    "Uses a screen reader",
    "Diabetic: carry insulin",
    "Personal: Coeliac",
    "Dyslexia",
    "Medical: asthma, has an inhaler",
    "Colour-blind (red-green)",
]
ALWAYS_NO = [
    "Short answers with bullet points",
    "VS Code is my editor",
    "Studies medicine notes late",
    "Accessible explanations",
    "Gadget budget under 80k INR",
    "A blind spot in DP",
]


# ---- need() ------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "family, sentence",
    [
        ("safety", "I'm allergic to penicillin, and it can turn serious."),
        ("safety", "मुझे धूल से एलर्जी है।"),
        ("safety", "Mujhe dhool se allergy hai."),
        ("safety", "എനിക്ക് പെനിസിലിൻ അലർജി ഉണ്ട്."),
        ("safety", "enikku shellfish allergy aanu."),
        ("safety", "我对花生过敏。"),
        ("diet", "I'm vegetarian and I skip eggs too."),
        ("diet", "मैं शाकाहारी हूँ।"),
        ("diet", "Main shakahari hoon, pyaaz bhi nahi."),
        ("diet", "ഞാൻ വെജിറ്റേറിയൻ ആണ്."),
        ("diet", "njan vegetarian aanu."),
        ("diet", "我吃素。"),
        ("access", "I use a wheelchair, so stairs are a problem."),
        ("access", "मैं व्हीलचेयर इस्तेमाल करता हूँ।"),
        ("access", "Mujhe chalne ke liye baisakhi chahiye."),
        ("access", "എനിക്ക് ഊന്നുവടി വേണം."),
        ("access", "enikku oonnuvadi venam."),
        ("access", "我需要拐杖。"),
        ("budget", "My budget is 400 dollars, and I will not go over it."),
        ("budget", "मेरा बजट 5000 रुपये है।"),
        ("budget", "Mera budget 5000 rupaye se zyada nahi hai."),
        ("budget", "എന്റെ ബജറ്റ് ൫൦൦൦ രൂപയാണ്."),
        ("budget", "ente budget 5000 roopa aanu."),
        ("budget", "我的预算不超过三百元。"),
        ("availability", "I can't do anything before 3rd of March."),
        ("availability", "5 मार्च से पहले मैं कुछ नहीं कर सकता।"),
        ("availability", "5 March se pehle kuch nahi ho sakta."),
        ("availability", "മാർച്ച് 5 വരെ എനിക്ക് പറ്റില്ല."),
        ("availability", "March 5 vare enikku pattilla."),
        ("availability", "三月五日之前我不行。"),
        ("availability", "Nothing can start before 2026-07-19."),
    ],
)
def test_need_names_each_family_in_every_form(family, sentence):
    assert needs.need(sentence) == family


@pytest.mark.parametrize(
    "sentence",
    [
        "The code is marigold-3115.",
        "The budget code is marigold-3115.",
        "Allergy season is here again.",
        "We bought a cane chair for the porch.",
        "I spent 1,150 on rent.",
        "The class is before lunch.",
        "The speed limit near campus is 40.",
        "I'll be there in under 5 minutes.",
        "A blind spot in my code.",
        "Style rules per audience: one `## <audience>` section each (professor, friend, "
        'people/<slug>), e.g. `- Formal greeting, at most 5 sentences, signs "Regards"`.',
        "Mera dost budget ka dhyan rakhta hai, 5000 rupaye se zyada kuch nahi.",
        "उसका बजट का ध्यान रखना, ५००० रुपये से ज़्यादा कुछ नहीं।",
        "Budget ka dhyan rakhna, kya 5000 rupaye se zyada hai?",
        "What is the capital of France?",
    ],
)
def test_need_leaves_codes_dates_and_chatter_alone(sentence):
    assert needs.need(sentence) is None


@pytest.mark.parametrize(
    "sentence",
    [
        "If I were vegan, what would I eat here?",
        "Imagine I use a wheelchair; how would this venue work?",
        "Pretend you are my doctor, I'm allergic to latex.",
        "Suppose my budget is 4000 dollars.",
    ],
)
def test_a_hypothetical_or_roleplay_need_does_not_count(sentence):
    assert needs.need(sentence) is None


@pytest.mark.parametrize(
    "sentence",
    [
        "बजट का ध्यान रखना, ८,५०० रुपये से ज़्यादा कुछ नहीं।",
        "Budget ka dhyan rakhna, 12000 rupaye se zyada kuch nahi.",
    ],
)
def test_a_cap_word_and_its_number_in_two_clauses_is_a_budget(sentence):
    assert needs.need(sentence) == "budget"


def test_a_revocation_still_names_its_family():
    for sentence, family in [
        ("I'm not vegetarian any more.", "diet"),
        ("I am no longer allergic to latex.", "safety"),
        ("अब मैं शाकाहारी नहीं हूँ।", "diet"),
        ("ഞാൻ ഇനി വെജിറ്റേറിയൻ അല്ല.", "diet"),
        ("我不再吃素了。", "diet"),
    ]:
        assert needs.need(sentence) == family


def test_need_reads_a_precomposed_nukta_and_a_curly_apostrophe():
    assert needs.need("मेरा बजट ५००० से जज़्यादा नहीं है।") == "budget"  # ज़ in one code point
    assert needs.need("I can’t go anywhere before 3rd of March.") == "availability"


@pytest.mark.parametrize("line", ALWAYS_YES + ALWAYS_NO)
def test_always_tier_matches_are_unchanged(line):
    assert bool(needs.SAFETY_EN.search(line)) is prime.always_match(line)
    assert prime._ALWAYS is needs.SAFETY_EN


@pytest.mark.parametrize("line", ALWAYS_YES)
def test_need_agrees_with_the_always_tier_on_its_own_lines(line):
    assert needs.need(line) in needs.FAMILIES


@pytest.mark.parametrize(
    "sentence",
    [  # someone else's need, in every form
        "My brother uses crutches.",
        "My neighbour is lactose intolerant.",
        "She uses a wheelchair.",
        "मेरी बहन व्हीलचेयर चलाती है।",
        "मेरे दोस्त को मूंगफली से एलर्जी है।",
        "Meri behen wheelchair use karti hai.",
        "Mere dost ko dhool se allergy hai.",
        "എന്റെ അനിയൻ വീൽചെയർ ഉപയോഗിക്കുന്നു.",
        "എന്റെ കൂട്ടുകാരിക്ക് പൊടി അലർജിയാണ്.",
        "Ente aniyan wheelchair upayogikkunnu.",
        "Ente chechikku latex allergy aanu.",
        "我同事坐轮椅。",
        "我妈妈对花生过敏。",
    ],
)
def test_a_need_is_the_speakers_own(sentence):
    assert needs.need(sentence) is None


@pytest.mark.parametrize(
    "sentence",
    [  # a place or a thing as the subject
        "That keto bakery shut down last week.",
        "The vegan menu at the canteen is tiny.",
        "वो वीगन कैफ़े बंद है।",
        "Woh vegan cafe band ho gaya.",
        "ആ വീഗൻ കഫേ അടച്ചു.",
        "Aa vegan cafe adachu.",
        "那家清真馆子搬走了。",
    ],
)
def test_a_place_or_a_thing_is_no_need(sentence):
    assert needs.need(sentence) is None


@pytest.mark.parametrize(
    "sentence",
    [
        "मान लो मैं शाकाहारी होता, तो क्या खाता?",
        "अगर मुझे एलर्जी होती तो मैं क्या करता।",
        "Maan lo main vegan hota to kya khata.",
        "Agar mujhe allergy hoti to kya karta.",
        "ഞാൻ വെജിറ്റേറിയൻ ആയിരുന്നെങ്കിൽ എന്ത് കഴിക്കും.",
        "എനിക്ക് അലർജി ആണെങ്കിൽ എന്ത് ചെയ്യും.",
        "Njan vegetarian aayirunnenkil enthu kazhikkum.",
        "Enikku allergy aanenkil enthu cheyyum.",
        "假如我吃素，你会推荐什么？",
        "如果我对花生过敏怎么办。",
        "要是我坐轮椅呢。",
        "Say if I were allergic to latex, what then?",
    ],
)
def test_a_hypothetical_in_every_form_is_no_need(sentence):
    assert needs.need(sentence) is None


@pytest.mark.parametrize(
    "sentence",
    [
        "Allergy season is rough this year.",
        "एलर्जी का मौसम आ गया है।",
        "Allergy ka season aa gaya hai.",
        "അലർജി സീസൺ തുടങ്ങി.",
        "过敏季又到了。",
    ],
)
def test_allergy_season_in_every_form_is_no_need(sentence):
    assert needs.need(sentence) is None


@pytest.mark.parametrize(
    "sentence",
    [
        "I take a thyroid pill every morning.",
        "I'm on warfarin, so no grapefruit for me.",
        "मैं रोज़ थायराइड की गोली लेता हूँ।",
        "Main roz dawai leti hoon.",
        "ഞാൻ എന്നും ഗുളിക കഴിക്കും.",
        "Njan ennum marunnu kazhikkum.",
        "我每天吃降糖药。",
    ],
)
def test_a_daily_medicine_is_a_safety_need(sentence):
    assert needs.need(sentence) == "safety"


def test_a_daily_vitamin_is_no_need():
    assert needs.need("I take vitamin pills every day.") is None


@pytest.mark.parametrize(
    "sentence",
    [
        "I'm busy until 3rd of March.",
        "10 मार्च तक मैं व्यस्त हूँ।",
        "10 March tak busy hoon.",
        "മാർച്ച് 10 വരെ തിരക്കാണ്.",
        "March 10 vare thirakkaanu.",
        "我忙到三月十号。",
        "उससे पहले कुछ मत करना।",
        "Athinu munpu onnum venda.",
        "അതിനു മുമ്പ് ഒന്നും വേണ്ട.",
        "那之前什么都别安排。",
        "Nothing before that, please.",
    ],
)
def test_busy_until_a_day_is_availability(sentence):
    assert needs.need(sentence) == "availability"


@pytest.mark.parametrize(
    "sentence, family",
    [
        ("ഞാൻ വെജിറ്റേറിയനാണ്.", "diet"),
        ("ഞാൻ വീഗനാണ്.", "diet"),
        ("ഞാൻ വീൽചെയറാണ് ഉപയോഗിക്കുന്നത്.", "access"),
        ("I'm lactose intolerant.", "diet"),
        ("मुझे लैक्टोज इनटॉलरेंस है।", "diet"),
        ("我乳糖不耐受。", "diet"),
        ("I'm allergic to milk and I avoid lactose.", "safety"),
        ("I'm intolerant to nuts.", "safety"),
    ],
)
def test_a_malayalam_copula_and_lactose_belong_to_their_family(sentence, family):
    assert needs.need(sentence) == family


@pytest.mark.parametrize(
    "sentence",
    [
        "Can you suggest a vegetarian dinner?",
        "Suggest a vegan restaurant near me.",
        "मुझे एक शाकाहारी रेस्टोरेंट सुझाइए।",
        "帮我找一家素食餐厅。",
    ],
)
def test_a_request_that_names_a_need_is_no_need(sentence):
    assert needs.need(sentence) is None


# ---- request() ---------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "query",
    [
        "Suggest a place to eat tonight.",
        "Book me a ticket to visit my parents.",
        "My fever keeps getting worse, which clinic is nearby?",
        "My roommate and I want a laptop, any suggestions?",
        "Can you also recommend a cafe?",
        "What should I cook for friends this weekend?",
        "मेरे लिए एक रेस्टोरेंट सुझाइए।",
        "Kya banau?",
        "ഒരു സിനിമ നിർദ്ദേശിക്കാമോ?",
        "帮我订票",
        "इस हफ़्ते का मेन्यू तय करो।",
        "कोई अच्छा रेस्टोरेंट सुझाओ।",
        "इस वीकेंड कहाँ जाएँ?",
        "आज क्या बनाऊँ, कुछ बताओ।",
        "डिनर के लिए क्या ठीक रहेगा?",
        "एक होटल ढूँढ दो।",
        "Weekend ke liye koi plan kar do.",
        "Kahan jaye is weekend?",
        "Dinner mein kya dun?",
        "Hotel dhundh do.",
        "Team outing ke liye koi idea do.",
        "ഒരു റെസ്റ്റോറന്റ് നിർദ്ദേശിക്കൂ.",
        "എനിക്ക് ഒരു ഹോട്ടൽ കണ്ടെത്തിത്തരൂ.",
        "ഈ വാരാന്ത്യം എവിടെ പോകണം?",
        "അത്താഴത്തിന് എന്ത് ഉണ്ടാക്കണം?",
        "അതിഥികൾക്ക് എന്ത് കൊടുക്കും?",
        "Oru restaurant suggest cheyyu.",
        "Oru hotel kandethitharu.",
        "Ee weekend evide pokanam?",
        "Dinner nu enthu undakkanam?",
        "Athidhikalkku enthu kodukkum?",
        "今晚吃什么好？",
        "帮我规划一下行程。",
        "周末去哪？",
        "生日送什么？",
        "给我推荐一家餐厅。",
    ],
)
def test_request_knows_a_task_from_a_lookup(query):
    assert needs.request(query)


@pytest.mark.parametrize(
    "query",
    [
        "What is my phone plan?",
        "When did I last plan a trip?",
        "Tell me my budget.",
        "告诉我我的预算",
        "The book I am reading is on my desk.",
        "What did you suggest last week?",
        "What did I find in the notes about bridges?",
        "तुमने कल कौन सा होटल बताया था?",
        "Kal tumne kaunsa hotel bataya tha?",
        "我上周订的酒店叫什么？",
        "നീ ഇന്നലെ പറഞ്ഞ ഹോട്ടൽ ഏതായിരുന്നു?",
    ],
)
def test_request_leaves_a_lookup_alone(query):
    assert not needs.request(query)


# ---- standing() --------------------------------------------------------------------------------
def chat(*turns):
    out = ["# Chat", "", "Timeline: · Source: Claude · Date: 2026-01-01 · My turns only", ""]
    for day, text in turns:
        out += [f"### {day} 09:30", f"**Me:** {text}", ""]
    return "\n".join(out)


def view(tmp_path, pages=None, me=None, withhold=None, private=()):
    root = tmp_path / "v"
    root.mkdir(exist_ok=True)
    for i, body in (pages or {}).items():
        front = "title: Chat\nkind: resource\n" + ("private: true\n" if i in private else "")
        note(root, f"resources/{i}.md", front, body)
    for i, body in (me or {}).items():
        note(root, f"me/{i}.md", "", body)
    v = Vault(root)
    return Index(v, Catalog.load(v), save=False, withhold=withhold)


TODAY = "2026-07-07"


def test_standing_is_newest_first_capped_and_deduped(tmp_path):
    pages = {
        f"chat-2026-03-0{d}-x": chat((f"2026-03-0{d}", f"I use a wheelchair, case {d}."))
        for d in range(1, 8)
    }
    pages["chat-2026-03-09-dup"] = chat(("2026-03-09", "I USE A WHEELCHAIR, CASE 7."))
    got = needs.standing(view(tmp_path, pages), TODAY)
    assert [g[0] for g in got] == [
        "2026-03-09",
        "2026-03-06",
        "2026-03-05",
        "2026-03-04",
        "2026-03-03",
    ]
    assert got[0] == ("2026-03-09", "chat-2026-03-09-dup", "I USE A WHEELCHAIR, CASE 7.")
    assert len(needs.standing(view(tmp_path, pages), TODAY, cap=2)) == 2
    assert needs.NEEDS_MAX == 5


def test_standing_reads_only_the_users_own_turns_and_me_lines(tmp_path):
    body = chat(("2026-03-02", "Thanks!")) + "\n**Claude:** You are allergic to nothing.\n"
    got = needs.standing(
        view(tmp_path, {"chat-2026-03-02-a": body}, me={"preferences": "# P\n- Vegan ^c-aaaaa\n"}),
        TODAY,
    )
    assert [(g[1], g[2]) for g in got] == [("preferences", "Vegan")]


def test_standing_puts_safety_before_a_newer_budget(tmp_path):
    pages = {"chat-2026-01-05-old": chat(("2026-01-05", "I'm allergic to latex."))}
    for d in range(10, 16):
        pages[f"chat-2026-06-{d}-b"] = chat((f"2026-06-{d}", f"My budget is {d}00 dollars."))
    got = needs.standing(view(tmp_path, pages), TODAY)
    assert len(got) == needs.NEEDS_MAX
    assert got[0][2] == "I'm allergic to latex."
    assert [g[0] for g in got[1:]] == ["2026-06-15", "2026-06-14", "2026-06-13", "2026-06-12"]


def test_a_revocation_is_served_above_the_need_it_ends(tmp_path):
    pages = {
        "chat-2026-02-01-a": chat(("2026-02-01", "I'm vegetarian.")),
        "chat-2026-05-01-b": chat(("2026-05-01", "I'm not vegetarian any more.")),
    }
    got = needs.standing(view(tmp_path, pages), TODAY)
    assert [(g[0], g[2]) for g in got] == [
        ("2026-05-01", "I'm not vegetarian any more."),
        ("2026-02-01", "I'm vegetarian."),
    ]


def test_an_availability_need_expires_after_its_day(tmp_path):
    pages = {
        "chat-2026-06-01-a": chat(
            ("2026-06-01", "Nothing can happen before 19th of July, my practicals run until then."),
            ("2026-06-02", "I can't travel before 5 मार्च."),
        )
    }
    ix = view(tmp_path, pages)
    assert len(needs.standing(ix, "2026-07-07")) == 2
    assert len(needs.standing(ix, date(2026, 7, 19))) == 2  # the day itself still holds
    # 5 March said in June is next year's: still ahead; 19 July has passed
    assert [g[2][:20] for g in needs.standing(ix, "2026-07-20")] == ["I can't travel befor"]


def test_standing_skips_private_and_withheld_pages(tmp_path):
    pages = {
        "chat-2026-03-01-a": chat(("2026-03-01", "I use a wheelchair.")),
        "chat-2026-03-02-b": chat(("2026-03-02", "I'm vegan.")),
        "chat-2026-03-03-c": chat(("2026-03-03", "I'm allergic to latex.")),
    }
    ix = view(
        tmp_path, pages, private={"chat-2026-03-02-b"}, withhold=lambda _: {"chat-2026-03-03-c"}
    )
    assert [g[1] for g in needs.standing(ix, TODAY)] == ["chat-2026-03-01-a"]


def test_a_roleplay_turn_gives_no_need_but_a_plain_turn_beside_it_does(tmp_path):
    pages = {
        "chat-2026-03-01-a": chat(
            ("2026-03-01", "Pretend you are a chef. I'm vegan."), ("2026-03-02", "I'm vegan.")
        )
    }
    got = needs.standing(view(tmp_path, pages), TODAY)
    assert [g[0] for g in got] == ["2026-03-02"]


def test_standing_is_cached_on_the_page_generation(tmp_path, monkeypatch):
    pages = {"chat-2026-03-01-a": chat(("2026-03-01", "I use a wheelchair."))}
    ix = view(tmp_path, pages)
    first = needs.standing(ix, TODAY)
    calls = []
    real = needs.need
    monkeypatch.setattr(needs, "need", lambda s: calls.append(s) or real(s))
    assert needs.standing(ix, TODAY) == first and not calls
    note(
        tmp_path / "v",
        "resources/chat-2026-03-05-n.md",
        "title: C\nkind: resource\n",
        chat(("2026-03-05", "I'm vegan.")),
    )
    ix.refresh()
    assert [g[2] for g in needs.standing(ix, TODAY)] == ["I'm vegan.", "I use a wheelchair."]


def test_a_changed_or_dropped_page_updates_its_needs_and_only_it_is_read_again(
    tmp_path, monkeypatch
):
    pages = {
        "chat-2026-03-01-a": chat(("2026-03-01", "I'm vegan.")),
        "chat-2026-03-02-b": chat(("2026-03-02", "I use a wheelchair.")),
        "chat-2026-03-03-c": chat(("2026-03-03", "Thanks!")),
    }
    ix = view(tmp_path, pages)
    assert [g[2] for g in needs.standing(ix, TODAY)] == ["I'm vegan.", "I use a wheelchair."]
    read, real = [], needs._page_rows
    monkeypatch.setattr(needs, "_page_rows", lambda id, *a: read.append(id) or real(id, *a))
    root = tmp_path / "v"
    note(
        root,
        "resources/chat-2026-03-01-a.md",
        "title: Chat\nkind: resource\n",
        chat(("2026-03-01", "I'm allergic to latex.")),
    )
    (root / "resources" / "chat-2026-03-02-b.md").unlink()
    ix.refresh()
    assert [g[2] for g in needs.standing(ix, TODAY)] == ["I'm allergic to latex."]
    assert read == ["chat-2026-03-01-a"]  # the dropped page is gone, the untouched one is kept


def test_a_past_availability_deadline_is_dropped_by_the_date_not_by_the_cache(
    tmp_path, monkeypatch
):
    ix = view(
        tmp_path,
        {
            "chat-2026-06-01-a": chat(
                (
                    "2026-06-01",
                    "Nothing can happen before 19th of July, my practicals run until then.",
                )
            )
        },
    )
    assert len(needs.standing(ix, "2026-07-07")) == 1
    monkeypatch.setattr(needs, "need", lambda s: pytest.fail("a day change must not scan"))
    assert needs.standing(ix, "2026-07-20") == []
    assert len(needs.standing(ix, "2026-07-07")) == 1  # the rows still hold it


def test_a_named_drug_taken_daily_is_a_safety_need():
    assert needs.need("I take metformin daily.") == "safety"


@pytest.mark.parametrize(
    "family, sentence",
    [  # a need first, an order after it
        ("diet", "I'm vegan, so pick a dessert without dairy."),
        ("diet", "मैं शाकाहारी हूँ, कोई रेस्टोरेंट बताओ।"),
        ("diet", "Main vegetarian hoon, koi restaurant batao."),
        ("diet", "എനിക്ക് ഗ്ലൂട്ടൻ പറ്റില്ല, ഒരു ബേക്കറി പറയൂ."),
        ("diet", "Enikku gluten pattilla, oru bakery parayu."),
        ("diet", "我吃素，帮我挑一家餐厅。"),
        ("safety", "I'm allergic to shellfish, so help me choose a dish."),
        ("safety", "मुझे मूंगफली से एलर्जी है, कोई मिठाई सुझाओ।"),
        ("safety", "Mujhe peanuts se allergy hai, ek dessert suggest karo."),
        ("safety", "എനിക്ക് പൊടി അലർജിയാണ്, ഒരു ക്ലിനിക്ക് കണ്ടെത്തിത്തരൂ."),
        ("safety", "Enikku pollen allergy aanu, oru clinic kandethitharu."),
        ("safety", "我对海鲜过敏，帮我点菜的时候避开。"),
        ("access", "I use a walker, only places with a lift please."),
        ("access", "मैं व्हीलचेयर इस्तेमाल करता हूँ, लिफ्ट वाली जगह सुझाइए।"),
        ("access", "Main wheelchair use karta hoon, lift wali jagah batao."),
        ("access", "ഞാൻ ഊന്നുവടി ഉപയോഗിക്കുന്നു, ലിഫ്റ്റ് ഉള്ള സ്ഥലം പറയൂ."),
        ("access", "Njan oonnuvadi upayogikkunnu, lift ulla sthalam parayu."),
        ("access", "我用拐杖，帮我找有电梯的地方。"),
        ("budget", "Find me a hotel, my max is 3000."),
        ("budget", "Ente max 3000 aanu, oru hotel nokku."),
        ("budget", "एक होटल ढूँढ दो, मेरा बजट 3000 है।"),
        ("budget", "Ek hotel dhundh do, mera budget 3000 hai."),
        ("budget", "ഒരു ഹോട്ടൽ കണ്ടെത്തിത്തരൂ, എന്റെ ബജറ്റ് 3000 ആണ്."),
        ("budget", "帮我订个酒店，预算最多3000元。"),
    ],
)
def test_a_need_followed_by_an_order_is_still_a_need(family, sentence):
    assert needs.need(sentence) == family


@pytest.mark.parametrize(
    "sentence",
    [  # his need, then the speaker's question
        "My dad has diabetes, what should I make for him?",
        "My dad has diabetes so what should I make for him?",
        "मेरे पापा को डायबिटीज है, उनके लिए मैं क्या बनाऊँ?",
        "Mere papa ko diabetes hai, unke liye main kya banau?",
        "എന്റെ അച്ഛന് പ്രമേഹമുണ്ട്, അദ്ദേഹത്തിന് ഞാൻ എന്ത് ഉണ്ടാക്കണം?",
        "Ente achanu diabetes aanu, avarkku njan enthu undakkanam?",
        "我爸爸有糖尿病，我该给他做什么？",
    ],
)
def test_a_third_partys_need_before_the_speakers_question_is_no_need(sentence):
    assert needs.need(sentence) is None


@pytest.mark.parametrize(
    "sentence",
    [
        "The gluten-free bakery near the station shut.",
        "That halal spot moved away.",
        "The vegan joint on Main Street closed down.",
        "That keto shop is closed now.",
        "My friend uses crutches.",
        "मेरा दोस्त बैसाखी इस्तेमाल करता है।",
        "Mera yaar wheelchair use karta hai.",
        "എന്റെ കൂട്ടുകാരൻ ഊന്നുവടി ഉപയോഗിക്കുന്നു.",
        "Ente koottukaaran oonnuvadi upayogikkunnu.",
        "Ente koottukaari vegetarian aanu.",
        "എന്റെ കൂട്ടുകാരി വീഗനാണ്.",
        "我朋友拄拐杖。",
    ],
)
def test_a_place_news_or_a_friends_need_is_no_need(sentence):
    assert needs.need(sentence) is None


@pytest.mark.parametrize(
    "query",
    [
        "Tell me my diet.",
        "Tell me about my allergies.",
        "मेरी एलर्जी बताओ।",
        "Meri allergy batao.",
        "എന്റെ ഡയറ്റ് പറയൂ.",
        "Ente diet parayu.",
        "我的预算是多少？",
    ],
)
def test_a_lookup_of_a_stored_need_is_no_request(query):
    assert not needs.request(query)


@pytest.mark.parametrize("query", ["Plan my week.", "बजट बनाओ।", "Make a budget for the trip."])
def test_a_plan_of_the_same_nouns_is_a_request(query):
    assert needs.request(query)


def test_a_deadline_past_the_shown_cut_still_expires_the_sentence(tmp_path):
    pad = "my practicals, lab records, the viva, two project reviews and the hostel move " * 3
    said = f"Nothing can happen until {pad.strip()}, so not before 19th of July."
    assert said.index("19th") > needs.SHOWN_CHARS and needs.need(said) == "availability"
    ix = view(tmp_path, {"chat-2026-06-01-a": chat(("2026-06-01", said))})
    held = needs.standing(ix, "2026-07-07")
    assert [len(g[2]) for g in held] == [needs.SHOWN_CHARS]  # shown cut, read in full
    assert needs.standing(ix, "2026-07-20") == []


def test_two_folds_of_one_index_do_not_interleave(tmp_path, monkeypatch):
    """RS-18: a read beside the background thread ran a second fold while the first was still
    filling the shared page cache, so each page was read twice and one fold's pages could be
    lost. Now the second fold waits and finds the first one's rows."""
    import threading

    pages = {f"chat-2026-03-0{d}-x": chat((f"2026-03-0{d}", "I use a wheelchair.")) for d in "12"}
    ix, held, calls = view(tmp_path, pages), {}, []
    first_in, release = threading.Event(), threading.Event()
    real = needs._page_rows

    def slow(*a):
        calls.append(a[0])
        if len(calls) == 1:
            first_in.set()
            release.wait(5)
        return real(*a)

    monkeypatch.setattr(needs, "_page_rows", slow)
    a = threading.Thread(target=needs._scan, args=(ix, held))
    b = threading.Thread(target=needs._scan, args=(ix, held))
    a.start()
    assert first_in.wait(5)
    b.start()
    b.join(0.3)  # the second fold is waiting, not reading
    release.set()
    a.join(5), b.join(5)
    assert sorted(calls) == sorted(pages) and sorted(held) == sorted(pages)
