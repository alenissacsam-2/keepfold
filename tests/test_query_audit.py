"""SEARCH2's query audit: every search path reads a question's time the same way
(keepfold.query). A matrix of question types x paths on one fixture vault: each cell asserts the
right pages come back in the right order and none outside the range. keepfold_chats has no
free-text argument, so it has no cell (its `since` is already a day)."""

import re
import threading
from datetime import UTC, date, datetime
from pathlib import PurePosixPath

import pytest
from conftest import FakeEmbed, note

from keepfold import ask, chat, localllm, query, semantic
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.mcp_server import Keepfold
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

TODAY = date(2026, 11, 29)  # a Sunday: last week is 16-22 Nov
ON = {"notes": True, "chats": True, "browsing": True, "private": True}
PAGES = {  # id: (day, title, body); "car motor" puts every page on FakeEmbed's car axis
    "car-yesterday": ("2026-11-28", "Car motor parts may break", "Tuned the car motor."),
    "car-gearbox": ("2026-11-17", "Car motor gearbox", "The car motor gearbox has five gears."),
    "car-brakes": ("2026-11-20", "Car motor brakes", "Car motor brakes need new pads."),
    "yt-review": (
        "2026-11-18",
        "Car motor review video",
        "A car motor review watched on youtube.com/watch?v=abc.",
    ),
    "car-may": ("2026-05-12", "Car motor road trip", "A car motor road trip to the hills."),
    "car-oil": ("2026-11-05", "Car motor oil change", "Changed the car motor oil."),
    "car-first": (
        "2025-01-10",
        "Car motor first drive",
        "My first car motor drive. Parts may break.",
    ),
    "youtube-api": ("2026-11-25", "Notes about the YouTube API", "Its quota and keys."),
}
LAST_WEEK = {"car-gearbox", "car-brakes", "yt-review"}
CAR = set(PAGES) - {"youtube-api"}


@pytest.fixture
def vault(root, monkeypatch):
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    monkeypatch.setattr(localllm, "find", lambda config=None, **_: None)  # no local model
    for i, (day, title, body) in PAGES.items():
        note(root, f"notes/{i}.md", f"title: {title}\ndate: {day}\n", f"# {title}\n\n{body}")
    note(
        root,
        "projects/car-plan.md",
        "title: Car motor plan\nkind: project\nstatus: active\n",
        "# Car motor plan\n\nAn undated car motor project.",
    )
    return Vault(root)


def _stem(path: str) -> str:
    return PurePosixPath(path).stem


def chat_no_model(v, text):
    events: list = []
    chat.reply(
        v,
        None,
        text,
        None,
        events.append,
        threading.Event(),
        dict(chat.get_settings(), sources=ON),
        today=TODAY,
    )
    src = next((e for e in events if e["t"] == "src"), {})
    return [_stem(p["path"]) for p in (src.get("sources") or src.get("searched") or [])]


def ask_no_model(v, text):
    return [_stem(s["path"]) for s in ask.ask(v, text, today=TODAY)["sources"]]


def _server(v):
    c = Keepfold(v)
    c.sessions._now = lambda: datetime(2026, 11, 29, 12, tzinfo=UTC)
    return c


def recall(v, text):
    return [h["id"] for h in _server(v).keepfold_recall(text)["hits"]]


def find(v, text):
    return [h["id"] for h in _server(v).keepfold_find(text)["hits"]]


def context(v, text):
    ctx = _server(v).keepfold_context(topic=text)["context"]
    related = ctx.split("## Related", 1)[1] if "## Related" in ctx else ""
    block = related.split("\n\n## ", 1)[0]  # the Related block only, not Plans' lines
    return re.findall(r"\[\[([^\]|#]+)", block)


def prime_related(v, text):
    return _server(v)._prime_select(text, related_only=True, save=False)[1]["served"]["related"]


def app_search(v, text):  # the "#" list's /api/chat/pages
    return [p["id"] for p in chat.pick_list(v, text, ON, TODAY)]


PATHS = {
    "chat": chat_no_model,
    "ask": ask_no_model,
    "recall": recall,
    "find": find,
    "context": context,
    "prime": prime_related,
    "app": app_search,
}


def days(v) -> dict:
    """Every index page's day as the paths date it (ask._note_day; "" undated)."""
    idx = Index(v, Catalog.load(v))
    paths = {i: e[0] for i, e in semantic._pages(idx).items() if i in idx._notes}
    return {i: ask._note_day(v, i, idx._notes[i], p) for i, p in paths.items()}


SOFT = {"recall"}  # for an AI app a worded question's date is a hint: other days follow


def only(want: set, lo: str, hi: str, strict: bool = False):
    """Every page in `want` the path's cap leaves room for, and nothing dated outside [lo, hi]
    (chat and ask may add the range's other pages when room is left: `ask._dated`). The soft
    paths (SOFT) list the pages inside first and may follow with pages from other days; `strict`:
    nothing but `want` inside."""

    def check(got, path, day):
        inside = [lo <= day[i] <= hi for i in got]
        assert got and inside[0], got
        assert path in SOFT and inside == sorted(inside, reverse=True) or all(inside), got
        assert len(want & set(got)) >= min(len(want), CAPS.get(path, 5)), got
        assert not strict or {i for i, k in zip(got, inside, strict=True) if k} <= want, got

    return check


def first(want: str):
    """`want` first, the dated pages in day order, the undated last."""

    def check(got, path, day):
        assert got and got[0] == want, got
        dated = [day[i] for i in got if day[i]]
        assert dated == sorted(dated, reverse=want == "car-yesterday"), got
        assert [i for i in got if day[i]] == got[: len(dated)], got

    return check


def unfiltered(got, path, day):
    """No date read: pages from outside May 2026 come back."""
    assert got and any(not day[i].startswith("2026-05") for i in got), got


def has(want: str):
    def check(got, path, day):
        assert want in got, got

    return check


CAPS = {"prime": 3}  # PRIME_RECALLS; every other path reads 5 or more
QUESTIONS = {  # question type: (question, check)
    "plain topic": ("car motor", unfiltered),
    "yesterday": ("car motor yesterday", only({"car-yesterday"}, "2026-11-28", "2026-11-28")),
    "last week": ("car motor last week", only(LAST_WEEK, "2026-11-16", "2026-11-22")),
    "in May": ("car motor in May", only({"car-may"}, "2026-05-01", "2026-05-31")),
    "between X and Y": (
        "car motor between 3 and 10 Nov",
        only({"car-oil"}, "2026-11-03", "2026-11-10"),
    ),
    "earliest": ("earliest car motor", first("car-first")),
    "latest": ("latest car motor", first("car-yesterday")),
    "how many": ("how many car motor in May", only({"car-may"}, "2026-05-01", "2026-05-31")),
    "named service": (
        "car motor on YouTube last week",
        only({"yt-review"}, "2026-11-16", "2026-11-22", strict=True),
    ),
    "Hindi romanised": ("pichle hafte car motor", only(LAST_WEEK, "2026-11-16", "2026-11-22")),
    "Hindi script": ("पिछले हफ्ते car motor", only(LAST_WEEK, "2026-11-16", "2026-11-22")),
    "Malayalam romanised": (
        "innale car motor",
        only({"car-yesterday"}, "2026-11-28", "2026-11-28"),
    ),
    "Malayalam script": ("ഇന്നലെ car motor", only({"car-yesterday"}, "2026-11-28", "2026-11-28")),
    "what may break": ("car motor may break", unfiltered),
    "YouTube API notes": ("notes about the YouTube API", has("youtube-api")),
}


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("kind", QUESTIONS)
def test_every_path_reads_time_the_same_way(vault, kind, path):
    text, check = QUESTIONS[kind]
    check(PATHS[path](vault, text), path, days(vault))


def test_the_explain_line_says_what_was_searched(vault):
    c = _server(vault)
    assert (
        c.keepfold_recall("car motor notes on YouTube last week")["explain"]
        == "Searched: YouTube, 16-22 Nov 2026"
    )
    assert c.keepfold_context(topic="car motor yesterday")["explain"] == "Searched: 28 Nov 2026"
    assert (
        ask.ask(vault, "earliest car motor note", today=TODAY)["explain"]
        == "Searched: oldest first"
    )
    assert "explain" not in c.keepfold_find("car motor")  # nothing to say
    assert ask.results([], "car motor yesterday", TODAY).endswith("Searched: 28 Nov 2026")
    # an empty search keeps RR-14's `searched` dict as it was; `explain` is beside it
    out = c.keepfold_find("zebra crossing in May")
    assert out["explain"] == "Searched: May 2026" and isinstance(out["searched"], dict)
    assert "query" not in out["searched"] and out["searched"]["by"] == "keyword"


def test_the_app_list_explains_in_json(vault, monkeypatch):
    from keepfold.app.routes.chat import ChatRoutes

    r = ChatRoutes()
    monkeypatch.setattr(r, "_vault", lambda: vault, raising=False)
    monkeypatch.setattr(chat, "_today", lambda now=None: TODAY)
    out = r.chat_pages({"q": ["car motor yesterday"]})
    assert out["explain"] == "Searched: 28 Nov 2026"
    assert [p["id"] for p in out["pages"]] == ["car-yesterday"]
    assert "explain" not in r.chat_pages({"q": ["car motor"]})


def test_a_weak_match_never_comes_before_the_pages_clearly_about_it(vault, root):
    # newer than every car page and half about cooking: over the meaning floor (cosine .71 on
    # FakeEmbed's axes), yet only "car" of the question's words, so under 0.75 of the best
    note(
        root,
        "notes/pasta.md",
        "title: Night out\ndate: 2026-11-29\n",
        "# Night out\n\nA car and pasta.",
    )
    got = [
        h["id"] for h in _server(Vault(root)).keepfold_recall("latest car motor", limit=12)["hits"]
    ]
    assert got[0] == "car-yesterday" and got[-1] == "pasta", got  # still listed, after them
    for path in (chat_no_model, ask_no_model):  # Chat's search and `keepfold ask` too
        got = path(Vault(root), "latest car motor")
        assert got[0] == "car-yesterday" and "pasta" not in got[: got.index("car-first")], got


def _episodes(root):
    # ten YouTube visits in January, more than any cap, none naming what the question says
    for n in range(10):
        note(
            root,
            f"notes/ep-{n}.md",
            f"title: Episode {n}\ndate: 2026-01-{n + 1:02d}\n",
            f"# Episode {n}\n\nyoutube.com/watch?v=ep{n}",
        )


def test_the_first_show_on_a_service_is_its_oldest_page(vault, root):
    _episodes(root)
    assert query.parse("the first show I watched on YouTube", TODAY).bare
    assert not query.parse("first-order logic notes", TODAY).bare  # "first" names a topic
    assert recall(Vault(root), "the first show I watched on YouTube")[0] == "ep-0"
    assert recall(Vault(root), "the latest show I watched on YouTube")[0] == "youtube-api"


@pytest.mark.parametrize(
    "q",
    [
        "innale njan enthokke kandu",
        "kal raat maine kya dekha",
        "कल मैंने क्या देखा",
        "ഇന്നലെ ഞാൻ എന്തൊക്കെ കണ്ടു",
        "kal maine kya padha",
    ],
)
def test_a_plain_hindi_or_malayalam_question_lists_its_day(vault, q):
    # "what did I see yesterday" in either language names no topic: its day's pages, as English
    assert query.parse(q, TODAY).bare
    assert recall(vault, q) == ["car-yesterday"] == recall(vault, "what did I do yesterday")


@pytest.mark.parametrize(
    "q",
    [
        "which videos did I watch last week",
        "पिछले हफ्ते मैंने कौन से वीडियो देखे",
        "കഴിഞ്ഞ ആഴ്ച കണ്ട സിനിമകൾ",
        "pichle hafte kaun si movies dekhi",
    ],
)
def test_watched_videos_list_their_range(vault, q):
    # "videos" with a watch verb is what is asked for, not a topic: the week's pages
    assert query.parse(q, TODAY).bare
    assert set(recall(vault, q)) == set(recall(vault, "what did I do last week")) >= LAST_WEEK


@pytest.mark.parametrize("path", [recall, find, context, prime_related])
@pytest.mark.parametrize("q", ["which videos did I watch last week", "पिछले हफ्ते मैंने कौन से वीडियो देखे"])
def test_a_watch_question_lists_the_videos_first(vault, path, q):
    # the week's newest pages are notes; the YouTube page leads only when the question watches
    assert path(vault, q)[0] == "yt-review" != path(vault, "what did I do last week")[0]


@pytest.mark.parametrize(
    "q",
    [
        "kal maine Python ke baare mein kya dekha",
        "innale car motor",
        "कल मैंने गाना सुना",
        "cooking videos I watched last week",
        "my latest video",
        "last week's movies",
    ],
)
def test_a_topic_in_hindi_or_malayalam_is_still_searched(q):
    assert not query.parse(q, TODAY).bare


def test_the_oldest_of_a_range_comes_first_past_the_newest_few(vault, root):
    _episodes(root)
    assert find(Vault(root), "earliest in January")[:2] == ["ep-0", "ep-1"]
    assert find(Vault(root), "latest in January")[0] == "ep-9"


def test_a_range_picks_from_every_match_not_the_top_twenty(vault, root):
    for k in range(25):  # words and meaning: they outrank the one page in the range
        note(
            root,
            f"notes/may-{k}.md",
            f"title: Automobile {k}\ndate: 2026-05-{k % 28 + 1:02d}\n",
            f"# Automobile {k}\n\nAn automobile note.",
        )
    note(
        root,
        "notes/october.md",
        "title: Vehicle diary\ndate: 2026-10-12\n",
        "# Vehicle diary\n\nA vehicle by meaning only.",
    )  # no word of the question
    v = Vault(root)
    assert "october" in recall(v, "what did I learn about automobile last month")
    c = _server(v)
    assert [
        h["id"]
        for h in c.keepfold_recall("automobile", since="2026-10-01", until="2026-10-31")["hits"]
    ] == ["october"]


def test_a_worded_questions_date_is_a_hint_other_days_follow(vault, root):
    note(
        root,
        "notes/zebra.md",
        "title: Zebra crossing\ndate: 2026-05-12\n",
        "# Zebra crossing\n\nA zebra crossing story.",
    )
    v = Vault(root)
    q = "zebra crossing last week"  # the only match is from May, outside last week
    out = _server(v).keepfold_recall(q)
    assert [h["id"] for h in out["hits"]] == ["zebra"] and out["hits"][0]["outside"] is True
    assert "outside the dates" in out["text"] and "other dates follow" in out["explain"]
    # the no-model Chat and ask lists are read by a person: the date stays hard, none found
    assert ask_no_model(v, q) == [] and chat_no_model(v, q) == []
    said = ask.ask(v, q, today=TODAY)
    assert said["answer"].startswith(ask.SHOWN_NONE.format(why=""))
    assert "other dates follow" not in said["explain"]
    events: list = []
    chat.reply(
        v,
        None,
        q,
        None,
        events.append,
        threading.Event(),
        dict(chat.get_settings(), sources=ON),
        today=TODAY,
    )
    text = "".join(e["s"] for e in events if e["t"] == "tok")
    assert "I couldn't find that in Keepfold" in text and "16-22 Nov" in text, text
    assert "Zebra" not in text, text
    # in-range pages come first, marked ones after
    ids = recall(v, "car motor last week")
    assert set(ids[:3]) == LAST_WEEK
    # an explicit since/until, a bare question and a named service stay hard
    assert (
        _server(v).keepfold_recall("zebra crossing", since="2026-11-16", until="2026-11-22")["hits"]
        == []
    )
    assert "zebra" not in recall(v, "what did I do last week")
    assert "zebra" not in recall(v, "zebra crossing on YouTube")


# ---- as-of: a worded question's day, no page dated that day ------------------------------------
def chat_page(root, day, *turns, title="Rent"):
    body = ["# Chat", "", f"Timeline: · Source: Claude · Date: {day} · My turns only", ""]
    for d, text in turns:
        body += [f"### {d} 09:30", f"**Me:** {text}", ""]
    front = f"title: {title}\nkind: resource\n"
    note(root, f"resources/chat-{day}-rent.md", front, "\n".join(body))


def asof_vault(root, monkeypatch, *pages):
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    monkeypatch.setattr(localllm, "find", lambda config=None, **_: None)
    for day, text, *title in pages:
        chat_page(root, day, (day, text), title=(title or ["Rent"])[0])
    return Vault(root)


OLD = ("2026-05-10", "my rent for the flat is $2300")
NEW = ("2026-06-19", "rent for the flat is now $1,750, rent for the flat changed, rent flat")


def served(v, q):
    out = _server(v).keepfold_recall(q)
    return [(h["id"], h.get("outside")) for h in out["hits"]]


def test_a_dated_question_serves_the_value_held_that_day_before_a_later_one(root, monkeypatch):
    v = asof_vault(root, monkeypatch, OLD, NEW)
    assert served(v, "What was my rent for the flat on June 18?") == [
        ("chat-2026-05-10-rent", True),
        ("chat-2026-06-19-rent", True),
    ]


def test_a_dated_question_lists_a_later_chat_whose_relative_day_lands_in_range(root, monkeypatch):
    v = asof_vault(
        root,
        monkeypatch,
        ("2026-03-05", "the rent for the flat was $1200"),
        ("2026-03-12", "last Tuesday the rent for the flat was $900"),
        ("2026-03-25", "rent for the flat is now $1,750, rent for the flat changed"),
    )
    got = [i for i, _ in served(v, "What was my rent for the flat on 10 March?")]
    assert got[:2] == ["chat-2026-03-12-rent", "chat-2026-03-05-rent"]  # held, newest first


def test_a_weak_old_page_does_not_jump_the_held_order(root, monkeypatch):
    weak = ("2026-06-01", "we should flat out ask", "Chat")  # newer than OLD, a fifth of the best
    v = asof_vault(root, monkeypatch, OLD, weak, NEW)
    got = [i for i, _ in served(v, "What was my rent for the flat on June 18?")]
    assert got == ["chat-2026-05-10-rent", "chat-2026-06-19-rent", "chat-2026-06-01-rent"]


def test_a_hindi_month_day_question_serves_the_held_value(root, monkeypatch):
    v = asof_vault(
        root,
        monkeypatch,
        ("2026-05-10", "मेरा फ्लैट का किराया ₹2300 है"),
        ("2026-06-19", "फ्लैट का किराया अब ₹1750 है, फ्लैट का किराया बदला, किराया"),
    )
    assert [i for i, _ in served(v, "जून 18 को फ्लैट का किराया क्या था?")] == [
        "chat-2026-05-10-rent",
        "chat-2026-06-19-rent",
    ]
