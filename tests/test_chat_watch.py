"""What did I watch: `chat.watch_list` answers from the browsing store by code (YouTube,
JioHotstar and the other video services), the passage search shown as found when no local
model answers, and today's date in the model's prompt. Fixture vault only; a fake embedder;
loopback fakes; no model, no network."""

import re
import threading
from datetime import UTC, date, datetime

import pytest
from conftest import FakeEmbed, note

from keepfold import ask, chat, semantic
from keepfold.browse import store
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")
TODAY = date(2026, 11, 29)  # a Sunday
ALL_ON = {"notes": True, "chats": True, "browsing": True, "private": True}
YT = ("youtube.com", "www.youtube.com")
HS = ("jiohotstar.com", "www.jiohotstar.com")

# (day, minute, url, title, (site, host), video id, channel, category, source)
VISITS = [
    (
        "2026-11-29",
        5,
        "https://www.youtube.com/watch?v=attn0000001",
        "Attention is all you need, explained - YouTube",
        YT,
        "attn0000001",
        "Yannic Kilcher",
        None,
        "chrome/Default",
    ),
    (
        "2026-11-29",
        9,
        "https://www.youtube.com/watch?v=hindi000001",
        "तुम ही हो - पूरा गाना - YouTube",
        YT,
        "hindi000001",
        "T-Series",
        None,
        "chrome/Default",
    ),
    (
        "2026-11-29",
        30,
        "https://www.jiohotstar.com/in/shows/bigg-boss-malayalam/1271/day-90/1271090/watch",
        "Bigg Boss Malayalam Day 90 - JioHotstar",
        HS,
        None,
        "",
        None,
        "chrome/Default",
    ),
    (
        "2026-11-29",
        40,
        "https://www.youtube.com/",
        "YouTube",
        YT,
        None,
        "",
        None,
        "chrome/Default",
    ),  # the home page: no video
    (
        "2026-11-29",
        41,
        "https://www.jiohotstar.com/",
        "JioHotstar - Watch TV Shows",
        HS,
        None,
        "",
        None,
        "chrome/Default",
    ),  # the home page: nothing watched
    (
        "2026-11-28",
        7,
        "https://www.youtube.com/watch?v=mala0000001",
        "മലയാളം സിനിമ ട്രെയിലർ | Official Trailer - YouTube",
        YT,
        "mala0000001",
        "Goodwill",
        None,
        "chrome/Default",
    ),
    (
        "2026-11-28",
        8,
        "https://www.youtube.com/watch?v=mala0000001",
        "മലയാളം സിനിമ ട്രെയിലർ | Official Trailer - YouTube",
        YT,
        "mala0000001",
        "Goodwill",
        None,
        "extension",
    ),  # the same video again: listed once
    (
        "2026-11-28",
        20,
        "https://www.youtube.com/watch?v=kalho000001",
        "Kal Ho Naa Ho full song - YouTube",
        YT,
        "kalho000001",
        "Sony Music India",
        None,
        "chrome/Default",
    ),
    (
        "2026-11-28",
        25,
        "https://www.youtube.com/watch?v=depr0000001",
        "Depression symptoms explained - YouTube",
        YT,
        "depr0000001",
        "Health Talk",
        "health",
        "chrome/Default",
    ),  # a health title: private, under the `private` switch only
    (
        "2026-11-20",
        3,
        "https://www.jiohotstar.com/in/shows/kerala-crime-files/1260/episode-1/1260001/watch",
        "Kerala Crime Files S2 Episode 1 - JioHotstar",
        HS,
        None,
        "",
        None,
        "chrome/Default",
    ),
    (
        "2026-11-18",
        3,
        "https://www.youtube.com/watch?v=njan0000001",
        "Njan Prakashan comedy scenes - YouTube",
        YT,
        "njan0000001",
        "Full On Cinema",
        None,
        "chrome/Default",
    ),
    (
        "2026-05-12",
        3,
        "https://www.youtube.com/watch?v=bins0000001",
        "Binary search in 10 minutes",
        YT,
        "bins0000001",
        "NeetCode",
        None,
        "takeout/youtube",
    ),
    (
        "2026-05-20",
        3,
        "https://www.netflix.com/watch/81234567",
        "Stranger Things | Netflix",
        ("netflix.com", "www.netflix.com"),
        None,
        "",
        None,
        "chrome/Default",
    ),
    (
        "2025-12-01",
        3,
        "https://www.youtube.com/watch?v=old00000001",
        "Old lecture on graphs - YouTube",
        YT,
        "old00000001",
        "MIT OpenCourseWare",
        None,
        "takeout/youtube",
    ),
    (
        "2026-11-29",
        50,
        "https://github.com/k8s",
        "kubernetes - GitHub",
        ("github.com", "github.com"),
        None,
        "",
        None,
        "chrome/Default",
    ),
]
QUESTIONS = {
    "all": "What all YouTube videos did I watch?",
    "hotstar": "What did I watch on JioHotstar last week?",
    "yesterday": "Which YouTube videos did I watch yesterday?",
    "earliest": "What is the earliest YouTube video I watched?",
    "latest": "the latest video I watched",
    "may": "What did I watch in May?",
    "count": "How many YouTube videos did I watch this week?",
}


def put_visits(v: Vault, rows=VISITS) -> None:
    with store.connect(v) as con:
        for i, (day, minute, url, title, (site, host), vid, channel, cat, src) in enumerate(rows):
            ts = datetime.fromisoformat(day).replace(hour=12, minute=minute, tzinfo=UTC).timestamp()
            con.execute(
                f"INSERT INTO visits({', '.join(store._COLS)}) VALUES "
                f"({', '.join('?' * len(store._COLS))})",
                (
                    src,
                    f"n{i}",
                    ts,
                    day,
                    url,
                    title,
                    host,
                    site,
                    cat,
                    0,
                    None,
                    None,
                    vid,
                    channel,
                    "",
                    0,
                    None,
                ),
            )
    con.close()


@pytest.fixture
def vault(root, monkeypatch):
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    note(root, "notes/engines.md", "title: Engines\n", "# Engines\n\nAutomobile car motor basics.")
    note(
        root,
        "notes/kitchen-day.md",
        "title: Kitchen day\ndate: 2026-11-28\n",
        "# Kitchen day\n\nFixed the car motor at home; the car motor runs now.",
    )
    note(
        root,
        "notes/old-motor.md",
        "title: Old motor\ndate: 2026-05-02\n",
        "# Old motor\n\nThe first car motor I took apart.",
    )
    day = "kind: browse\nprivate: true\ndate: {}\n"
    for d in ("2026-11-29", "2026-11-28"):
        note(
            root,
            f"browse/private/browse-private-{d}.md",
            day.format(d),
            f"# Browsing {d} (private)\n\n## Topics\n- YouTube videos\n",
        )
    v = Vault(root)
    put_visits(v)
    return v


def _turn(vault, text, runner, sources=ALL_ON, cid=None):
    events: list = []
    cid = chat.reply(
        vault,
        cid,
        text,
        runner,
        events.append,
        threading.Event(),
        dict(chat.get_settings(), sources=sources),
        today=TODAY,
    )
    return cid, events


def _said(events) -> str:
    out = ""
    for e in events:
        if e["t"] in ("tok", "text"):
            out = (out if e["t"] == "tok" else "") + e["s"]
    return out


def _ordinary(v: Vault, titles) -> None:
    """The local model's "ordinary" verdict on `titles`: visible, not kept local."""
    from keepfold.browse import privacy

    with store.connect(v) as con:
        store.put_verdicts(con, {privacy.text_key(t): "ordinary" for t in titles})
    con.close()


@pytest.fixture
def stream():
    from _chat_helpers import Stream

    made = []

    def make(*a, **k):
        made.append(Stream(*a, **k))
        return made[-1]

    yield make
    for s in made:
        s.close()


# ---- the watch route -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "q",
    [
        *QUESTIONS.values(),
        "which YouTube videos have I seen?",
        "what movies did I watch last month?",
        "list the shows I watched on Netflix",
    ],
)
def test_watch_questions_route(q):
    assert chat.asks_watch(q, TODAY) is not None


@pytest.mark.parametrize(
    "q",
    [
        "what should I watch tonight?",
        "suggest a good movie to watch",
        "which sites did I visit?",
        "what is a TV show?",
        "explain the attention video",
        "what did I learn about graphs?",
        "which video about transformers did I watch?",
        "how do I watch a folder for changes?",
        "what pages have I seen today?",
        "which sites have I viewed this week?",
        "maine Python ke baare mein kya dekha",
        "aaj kya dekhna chahiye",
        "ente phone evide kandu",
        "मैंने ग्राफ के बारे में क्या पढ़ा",
    ],
)
def test_other_questions_do_not(q):
    assert chat.asks_watch(q, TODAY) is None


# Hindi and Malayalam, romanised and in script: "dekha" and "kandu" are both "saw" and
# "watched", and the "I" is often left out ("kal kya dekha")
INDIC = {
    "yesterday": [
        "kal maine YouTube pe kya dekha",
        "कल मैंने यूट्यूब पर क्या देखा",
        "kal maine YouTube pe kya watch kiya",
        "innale njan YouTube-il enthokke kandu",
        "ഇന്നലെ ഞാൻ യൂട്യൂബിൽ എന്തൊക്കെ കണ്ടു",
    ],
    "hotstar": [
        "pichle hafte maine JioHotstar pe kya dekha",
        "kazhinja aazhcha njan JioHotstar-il enthokke kandu",
    ],
    "count": [
        "is hafte maine kitne YouTube videos dekhe",
        "ee aazhcha njan ethra YouTube video kandu",
    ],
    "earliest": [
        "sabse pehle maine YouTube pe kya dekha",
        "aadyamayi njan YouTube-il kandathu",
        "ആദ്യമായി ഞാൻ യൂട്യൂബിൽ കണ്ടത്",
    ],
}


@pytest.mark.parametrize("k,q", [(k, q) for k, qs in INDIC.items() for q in qs])
def test_hindi_and_malayalam_get_the_same_answer(vault, k, q):
    assert _said(_turn(vault, q, None)[1]) == _said(_turn(vault, QUESTIONS[k], None)[1])


@pytest.mark.parametrize(
    "q",
    [
        "kal kya dekha",
        "innale enthokke kandu",
        "कल क्या देखा",
        "पिछले हफ्ते मैंने कौन से वीडियो देखे",
        "kaun si film dekhi",
        "കഴിഞ്ഞ ആഴ്ച കണ്ട സിനിമകൾ",
    ],
)
def test_the_i_may_be_left_out(q):  # and "which videos", "which film" in both
    assert chat.asks_watch(q, TODAY) is not None


MALAYALAM = [
    "**2 Malayalam videos** you watched from 23 Nov to 29 Nov, newest first:",
    "- **Bigg Boss Malayalam Day 90** · JioHotstar",
    "- **മലയാളം സിനിമ ട്രെയിലർ Official Trailer** · Goodwill · YouTube",
]
LANG = {
    "Malayalam videos I watched this week": MALAYALAM,
    "ഈ ആഴ്ച ഞാൻ കണ്ട മലയാളം വീഡിയോകൾ": MALAYALAM,
    "is hafte maine kaun se Hindi videos dekhe": [
        "**1 Hindi video** you watched from 23 Nov to 29 Nov, newest first:",
        "- **तुम ही हो - पूरा गाना** · T-Series · YouTube",
    ],
}


@pytest.mark.parametrize("q", LANG)
def test_a_language_named_filters_by_the_title(vault, q):
    # the title's script or the language's name; "Kal Ho Naa Ho", a Hindi song titled in
    # English letters, is not told apart
    said = _said(_turn(vault, q, None)[1])
    for line in LANG[q]:
        assert line in said.splitlines(), (line, said)
    assert "Kal Ho" not in said and "Attention" not in said


def test_no_match_says_how_a_language_is_told(vault):
    said = _said(_turn(vault, "Hindi videos I watched yesterday", None)[1])
    assert said.splitlines() == [
        "No Hindi videos you watched are stored on 28 Nov.",
        "A video counts as Hindi by a title in its script or one that names it.",
    ]


def test_a_topic_keeps_script_words_whole():  # not split at their vowel signs
    assert chat.topic("मैंने गाना सुना", (0, 0)).split() == ["मैंने", "गाना", "सुना"]


def test_jiohotstar_is_a_video_site():
    from keepfold.browse import sites

    assert sites.site_category("jiohotstar.com", {}) == "video"
    # the built-in table wins over an old label, so the stored rows count at once
    assert (
        sites.site_category("jiohotstar.com", {"jiohotstar.com": {"category": "news"}}) == "video"
    )


WANT = {
    "all": [
        "**8 YouTube videos** you watched in everything Keepfold has stored, newest first:",
        "**29 Nov** [1]",
        "- **तुम ही हो - पूरा गाना** · T-Series · YouTube",
        "- **Kal Ho Naa Ho full song** · Sony Music India · YouTube",
        "**1 Dec 2025**",
        "- **Old lecture on graphs** · MIT OpenCourseWare · YouTube",
    ],
    "hotstar": [
        "**1 JioHotstar video** you watched from 16 Nov to 22 Nov, newest first:",
        "- **Kerala Crime Files S2 Episode 1** · JioHotstar",
    ],
    "yesterday": [
        "**3 YouTube videos** you watched on 28 Nov, newest first:",
        "**28 Nov** [1]",
        "- **മലയാളം സിനിമ ട്രെയിലർ Official Trailer** · Goodwill · YouTube",
    ],
    "earliest": [
        "The earliest YouTube video you watched is **Old lecture on graphs** · MIT "
        "OpenCourseWare · YouTube, on 1 Dec 2025."
    ],
    "latest": [
        "The latest video you watched is **Bigg Boss Malayalam Day 90** · JioHotstar, "
        "on 29 Nov [1]."
    ],
    "may": [
        "**2 videos** you watched from 1 May to 31 May, newest first:",
        "- **Stranger Things** · Netflix",
        "- **Binary search in 10 minutes** · NeetCode · YouTube",
    ],
    "count": ["You watched **5 YouTube videos** from 23 Nov to 29 Nov:"],
}


@pytest.mark.parametrize("k", QUESTIONS)
def test_every_question_is_answered_by_code_without_a_model(vault, k):
    _, ev = _turn(vault, QUESTIONS[k], None)
    said = _said(ev)
    assert not [e for e in ev if e["t"] == "err"]
    assert ev[0]["model"] == "Keepfold" and ev[1]["s"].startswith("Listing what you watched")
    for line in WANT[k]:
        assert line in said.splitlines(), (line, said)
    assert "- YouTube" not in said and "| Netflix" not in said  # the service tail is cut
    assert "github" not in said and "Engines" not in said  # no other site, no note
    assert said.count("Attention is all") <= 1 and said.count("മലയാളം") <= 1  # once a day
    src = ev[-2]
    assert src["t"] == "src" and src["certainty"] == "exact"
    assert [s["n"] for s in src["sources"]] == sorted(
        {int(n) for n in re.findall(r"\[(\d+)\]", said)}
    )


def test_sources_are_the_day_pages_and_a_service_filters(vault):
    _, ev = _turn(vault, QUESTIONS["all"], None)
    assert [s["path"] for s in ev[-2]["sources"]] == [
        "browse/private/browse-private-2026-11-29.md",
        "browse/private/browse-private-2026-11-28.md",
    ]
    assert "Bigg Boss" not in _said(ev)  # YouTube only
    assert "YouTube" not in _said(_turn(vault, QUESTIONS["hotstar"], None)[1])


def test_the_home_and_browse_pages_are_not_watched(vault):
    said = _said(_turn(vault, "what did I watch today?", None)[1])
    assert "**3 videos** you watched on 29 Nov, newest first:" in said
    assert "Watch TV Shows" not in said and "- **YouTube**" not in said


def test_privacy_gates_as_the_site_list(vault, home):
    _ordinary(vault, [v[3] for v in VISITS if v[7] is None])
    (home / ".keepfold").mkdir(exist_ok=True)
    (home / ".keepfold" / "config.yaml").write_text(
        "browse:\n  visible_to_claude: true\n", encoding="utf-8"
    )
    no_private = {**ALL_ON, "private": False}
    said = _said(_turn(vault, QUESTIONS["yesterday"], None, no_private)[1])
    assert "Depression" not in said and "**2 YouTube videos**" in said  # health: private
    assert "Depression" in _said(_turn(vault, QUESTIONS["yesterday"], None)[1])
    off = {**ALL_ON, "private": False, "browsing": False}
    _, ev = _turn(vault, QUESTIONS["yesterday"], None, off)
    assert _said(ev).startswith("Browsing is switched off") and ev[-2]["certainty"] == "none"
    (home / ".keepfold" / "config.yaml").write_text(
        "browse:\n  visible_to_claude: true\n  deny_domains: [jiohotstar.com]\n"
        "  private_domains: [youtube.com]\n",
        encoding="utf-8",
    )
    said = _said(_turn(vault, "what did I watch today?", None)[1])
    assert "Bigg Boss" not in said and "Attention" in said  # denied: never listed
    said = _said(_turn(vault, "what did I watch today?", None, no_private)[1])
    assert said.startswith("No videos you watched are stored on 29 Nov.")  # a private domain


def test_an_unvetted_title_needs_the_private_switch(vault):
    said = _said(_turn(vault, QUESTIONS["yesterday"], None, {**ALL_ON, "private": False})[1])
    assert said.startswith("No videos you watched on YouTube are stored on 28 Nov.")


def test_a_two_part_question_still_splits(vault, stream):
    s = stream("ollama", ["Pistons [1]."])
    _, ev = _turn(
        vault, "what is a car motor and which YouTube videos did I watch yesterday?", s.runner()
    )
    steps = [e["s"] for e in ev if e["t"] == "step"]
    assert steps[0] == "Listing what you watched from 28 Nov"
    user = s.bodies[0]["messages"][-1]["content"]
    facts = user.split("</untrusted_note>")[0]
    assert facts.startswith('<untrusted_note id="facts">') and "Kal Ho Naa Ho" in facts
    assert not re.search(r"\[\d+\]", facts)  # the list's own [n] are not the passages'
    assert "Question: what is a car motor" in user


def test_two_watch_halves_number_their_day_pages_in_turn(vault):
    _, ev = _turn(
        vault,
        "which YouTube videos did I watch yesterday and what did I watch on JioHotstar today?",
        None,
    )
    said = _said(ev)
    assert "**28 Nov** [1]" in said and "on 29 Nov [2]." not in said and "**29 Nov** [2]" in said
    assert [s["path"][-13:] for s in ev[-2]["sources"]] == ["2026-11-28.md", "2026-11-29.md"]


# ---- no local model: the search results -----------------------------------------------------


def test_no_model_shows_the_search_results(vault):
    cid, ev = _turn(vault, "car motor", None)
    assert not [e for e in ev if e["t"] == "err"] and ev[0]["model"] == "Keepfold"
    said = _said(ev).splitlines()
    assert said[0] == ask.SHOWN.format(why="") and said[1] == ""
    assert any(
        "**Engines** · note" in ln and "Automobile car motor basics." in ln for ln in said
    ), said
    src = ev[-2]
    assert src["no_model"] is True and len(src["sources"]) == len(said) - 2
    saved = chat.load(vault, cid)[-1]
    assert saved["no_model"] is True and saved["model"] == "Keepfold"


def test_no_model_results_keep_the_dates_and_the_order(vault):
    said = _said(_turn(vault, "car motor in May", None)[1])
    # a person reads the list: a worded date keeps it to those days
    assert "**Old motor** · note · 2 May 2026" in said and "Kitchen day" not in said
    assert "other dates follow" not in said
    for q, top in (
        ("the earliest note about car motor", "Old motor"),
        ("the latest note about car motor", "Kitchen day"),
    ):
        lines = [
            ln
            for ln in _said(_turn(vault, q, None)[1]).splitlines()
            if "Old motor" in ln or "Kitchen day" in ln
        ]
        assert top in lines[0], (q, lines)


def test_a_refused_setting_says_why_and_still_shows_results(vault):
    def refuse():
        raise ValueError("localllm: only a loopback runner is allowed")

    said = _said(_turn(vault, "car motor", refuse)[1])
    assert said.startswith(
        "No local model answered, so these are the pages Keepfold's search "
        "found (localllm: only a loopback runner is allowed):"
    )


# ---- today's date in the model's prompt -----------------------------------------------------


def test_the_prompt_states_today(vault, stream):
    s = stream("ollama", ["Pistons [1]."])
    _turn(vault, "car motor", s.runner())
    system, *_, user = s.bodies[0]["messages"]
    assert "Today is Sunday, 2026-11-29." in system["content"]
    assert (
        "Today is Sunday, 29 November 2026 (2026-11-29). Yesterday was Saturday, 28 "
        "November 2026 (2026-11-28). Time zone: UTC" in user["content"]
    )  # SEARCH2: and the zone
    assert re.search(r"Time zone: UTC[+-]\d\d:\d\d[^\n]*\.\nQuestion: car motor", user["content"])
