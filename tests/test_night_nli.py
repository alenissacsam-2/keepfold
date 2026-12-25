"""The night pass `nli`, the contradiction flags. Rules only (the model tier is a seam
with a fake here); every note is hashed before and after a tick, and no test reads a real vault."""

import hashlib
import time
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest
from conftest import events, note

from keepfold import receipts, tonight, undo
from keepfold.events import EventLog, void_event
from keepfold.night import health, nli, passes, record
from keepfold.night.ledger import PATH, Ledger
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

NOW = datetime(2026, 12, 11, 12, tzinfo=UTC)
TODAY = "2026-12-11"
D = date(2026, 12, 11)
FAR = 10**12  # a monotonic deadline that never comes


def tick(r, now=NOW, until=FAR, model=None):
    return nli.run(SimpleNamespace(root=r), until, now=now, model=model)


def flags(r):
    return [e for e in events(r) if (e.get("payload") or {}).get("kind") == "contradiction"]


def pend(r, today=TODAY):
    return nli.pending(Vault(r), today)


def page(r, id, body, extra="", folder="notes"):
    return note(r, f"{folder}/{id}.md", f'id: "{id}"\ntitle: "{id}"\n{extra}', body)


def chat(r, id, body, mine=True, day="2026-03-05"):
    tl = f"Timeline: [[2026-03-01]] · Source: Claude · Date: {day}"
    tl += " · My turns only" if mine else ""
    return note(
        r, f"resources/{id}.md", f'id: "{id}"\ntitle: "{id}"\n', f"# {id}\n\n{tl}\n\n{body}"
    )


def ai_page(r, id, body):
    page(r, id, body)
    EventLog(Vault(r)).append(
        session="cli",
        kind="change",
        source="tutor",
        fields={"payload": {"change": {"id": id, "kind": "note", "tool": "add", "op": "create"}}},
    )


def digest(r):
    return {
        str(p.relative_to(r)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(r.rglob("*.md"))
        if ".keepfold" not in p.parts
    }


def answer(r, pid, tool="dismiss", **over):
    change = {
        "tool": tool,
        "id": "contra",
        "kind": "contra",
        "op": "dismiss",
        "target": pid,
        "hash": pid,
        "confirm": "clicked",
        "producer": "night_contra",
        **over,
    }
    return EventLog(Vault(r)).append(
        session="cli",
        kind="change",
        source="self",
        fields={"payload": {"note": "patched", "change": change}},
    )


def edit(r, id, old, new, folder="notes"):
    p = r / folder / f"{id}.md"
    p.write_text(p.read_text(encoding="utf-8").replace(old, new), encoding="utf-8", newline="\n")
    time.sleep(0.01)  # a new mtime: the page is changed


# ---- registration and Tier R, pure --------------------------------------------------------


def test_pass_registered():
    assert "nli" in passes._passes and health.PASSES["nli"]


@pytest.mark.parametrize(
    "a, b",
    [
        ("Priya works at Acme Corp in Berlin.", "Priya does not work at Acme Corp in Berlin."),
        (
            "Priya prefers Python over Go at Acme Corp.",
            "Priya prefers Go over Python at Acme Corp.",
        ),
        ("Priya ने Acme Corp में काम किया", "Priya ने Acme Corp में काम नहीं किया"),
        ("Priya Acme Corp mein kaam karti hai", "Priya Acme Corp mein kaam nahi karti hai"),
        ("我在 Acme Corp 工作", "我不在 Acme Corp 工作"),
    ],
)
def test_polarity_in_en_hi_zh(a, b):
    assert nli.clash(a, b, None, None, D) == "rule:polarity"
    assert nli.clash(b, a, None, None, D) == "rule:polarity"


@pytest.mark.parametrize(
    "a, b",
    [
        ("I paid 450 rupees for the Kindle.", "I paid 500 rupees for the Kindle."),
        ("I sleep 6-7 hours at Acme Corp.", "I sleep 8 hours at Acme Corp."),
        ("Priya ने Acme Corp में 3 साल काम किया", "Priya ने Acme Corp में 5 साल काम किया"),
        ("我在 Acme Corp 工作了 3 年", "我在 Acme Corp 工作了 5 年"),
    ],
)
def test_number_clash_in_en_hi_zh(a, b):
    assert nli.clash(a, b, None, None, D) == "rule:number"


@pytest.mark.parametrize(
    "a, b",
    [
        ("The Acme Corp exam is on 12 March 2027.", "The Acme Corp exam is on 14 March 2027."),
        ("Acme Corp 考试在 2027年3月12日", "Acme Corp 考试在 2027年3月14日"),
    ],
)
def test_date_clash_in_en_zh(a, b):
    assert nli.clash(a, b, None, None, D) == "rule:date"


@pytest.mark.parametrize(
    "a, b",
    [
        ("Priya used to work at Acme Corp.", "Priya works at Acme Corp."),
        ("Priya no longer works at Acme Corp.", "Priya works at Acme Corp."),
        ("Priya worked at Acme Corp in Berlin.", "Priya does not work at Acme Corp in Berlin."),
        ("I paid about 450 rupees for the Kindle.", "I paid 460 rupees for the Kindle."),
        ("I sleep 6-8 hours at Acme Corp.", "I sleep 7 hours at Acme Corp."),
        ("The Acme Corp exam is on 12 March 2027.", "The Acme Corp exam is in March 2027."),
        ("Priya works at Acme Corp in Berlin.", "Priya works at Acme Corp in Berlin."),
        ("Priya works at Acme Corp in Berlin.", "Priya works at Initech in Berlin."),
    ],
)
def test_no_flag_for_change_over_time_ranges_overlap_or_other_subjects(a, b):
    assert nli.clash(a, b, None, None, D) is None


def test_a_relative_date_resolves_against_its_own_page():
    a, b = "We met Priya at Acme Corp yesterday.", "We met Priya at Acme Corp on 2026-03-01."
    assert nli.clash(a, b, date(2026, 3, 5), None, D) == "rule:date"  # Mar 4 against Mar 1
    assert nli.clash(a, b, date(2026, 3, 2), None, D) is None  # Mar 1 is Mar 1
    assert nli.clash(a, b, None, None, D) is None  # an undated page's "yesterday" names no day
    c = "We met Priya at Acme Corp today."  # two relative dates differ only as their pages do
    assert nli.clash(a, c, date(2026, 3, 5), date(2026, 3, 9), D) is None


# The four defects the contra bench found (docs/benchmarks/contra.md), one test each


def test_d1_a_year_beside_a_count_is_no_count():
    a, b = "Orlo sold 14 kites in 2025.", "Orlo sold 29 kites in 2026."
    assert nli.clash(a, b, None, None, D) is None  # two years: two periods, not a number clash
    assert nli.clash("In 2025, Orlo sold 14 kites.", "In 2026, Orlo sold 29 kites.") is None
    assert nli.clash("Orlo's 2025 total was 14 kites.", "Orlo's 2026 total was 29 kites.") is None
    assert nli.clash("Orlo sold 14 kites in 2025.", "Orlo sold 29 kites.") is None
    assert nli.clash("Orlo sold 14 kites in 2025.", "Orlo sold 29 kites in 2025.") == "rule:number"
    # a lone 4-digit number is a count, even in the year range
    one, two = "Orlo owns 2000 kites at Acme.", "Orlo owns 2050 kites at Acme."
    assert nli.clash(one, two, None, None, D) == "rule:number"
    one, two = "Orlo sold 2000 kites in 2025.", "Orlo sold 2050 kites in 2025."
    assert nli.clash(one, two, None, None, D) == "rule:number"


@pytest.mark.parametrize(
    "a, b",
    [
        ("Pelli has 7 kites at home.", "Pelli doesn't have 7 kites at home."),
        ("Pelli has 7 kites at home.", "Pelli does not have 7 kites at home."),
        ("Pelli was carrying 7 kites at Acme.", "Pelli wasn't carrying 7 kites at Acme."),
        ("Those kites were Pelli's at Acme.", "Those kites weren't Pelli's at Acme."),
        ("Pelli can carry 7 kites at Acme.", "Pelli cannot carry 7 kites at Acme."),
        ("Pelli will bring 7 kites to Acme.", "Pelli won't bring 7 kites to Acme."),
        ("Pelli is selling 7 kites at Acme.", "Pelli isn't selling 7 kites at Acme."),
        ("The kites are at Acme with Pelli.", "The kites aren't at Acme with Pelli."),
    ],
)
def test_d2_an_auxiliary_agrees_under_negation(a, b):
    assert nli.clash(a, b, None, None, D) == "rule:polarity"
    assert nli.clash(b, a, None, None, D) == "rule:polarity"


def test_d2_a_different_auxiliary_is_another_claim():
    assert (
        nli.clash(
            "Pelli is happy with 7 kites at Acme.",
            "Pelli was not happy with 7 kites at Acme.",
            None,
            None,
            D,
        )
        is None
    )
    assert (
        nli.clash(
            "Pelli can carry 7 kites at Acme.", "Pelli won't carry 7 kites at Acme.", None, None, D
        )
        is None
    )
    assert (
        nli.clash("Pelli has 7 kites at Acme.", "Pelli had 7 kites at Acme.", None, None, D) is None
    )


@pytest.mark.parametrize(
    "a, b",
    [
        ("പെല്ലിയുടെ കടയിൽ 7 പട്ടങ്ങൾ ഉണ്ട്.", "പെല്ലിയുടെ കടയിൽ 7 പട്ടങ്ങൾ ഇല്ല."),
        ("പെല്ലി ക്ലബ്ബിൽ 7 പട്ടങ്ങൾ ഇഷ്ടമാണ്.", "പെല്ലി ക്ലബ്ബിൽ 7 പട്ടങ്ങൾ ഇഷ്ടമല്ല."),
        ("പെല്ലി ആഴ്ചതോറും 7 പട്ടങ്ങൾ വിൽക്കുന്നു.", "പെല്ലി ആഴ്ചതോറും 7 പട്ടങ്ങൾ വിൽക്കുന്നില്ല."),
        ("പെല്ലി ചന്തയിൽ 7 പട്ടങ്ങൾ കൊണ്ടുപോയി.", "പെല്ലി ചന്തയിൽ 7 പട്ടങ്ങൾ കൊണ്ടുപോയില്ല."),
        ("പെല്ലി മേളയ്ക്ക് 7 പട്ടങ്ങൾ കൊണ്ടുവരും.", "പെല്ലി മേളയ്ക്ക് 7 പട്ടങ്ങൾ കൊണ്ടുവരില്ല."),
        ("Pellyude kadayil 7 pattangal und.", "Pellyude kadayil 7 pattangal illa."),
        ("Clubbil Pelli 7 pattangal ishtamaanu.", "Clubbil Pelli 7 pattangal ishtamalla."),
        (
            "Pelli aazhchathorum 7 pattangal vilkkunnu.",
            "Pelli aazhchathorum 7 pattangal vilkkunnilla.",
        ),
        ("Pelli chanthayil 7 pattangal kondupoyi.", "Pelli chanthayil 7 pattangal kondupoyilla."),
        ("Pelli melaykku 7 pattangal konduvarum.", "Pelli melaykku 7 pattangal konduvarilla."),
    ],
)
def test_d3_malayalam_negation_replaces_the_verb(a, b):
    assert nli.clash(a, b, None, None, D) == "rule:polarity"
    assert nli.clash(b, a, None, None, D) == "rule:polarity"


def test_d3_malayalam_other_objects_or_two_negations_are_no_clash():
    assert (
        nli.clash("പെല്ലിയുടെ കടയിൽ 7 പട്ടങ്ങൾ ഉണ്ട്.", "പെല്ലിയുടെ കടയിൽ 7 ചട്ടികൾ ഇല്ല.", None, None, D)
        is None
    )
    assert (
        nli.clash(
            "Pelli chanthayil 7 pattangal kondupoyilla.",
            "Pelli chanthayil 7 pattangal konduvarilla.",
            None,
            None,
            D,
        )
        is None
    )
    assert (
        nli.clash(
            "Pelli aazhchathorum 7 pattangal vilkkunnilla.",
            "Pelli aazhchathorum 7 pattangal vilkkunnu.",
            None,
            None,
            D,
        )
        == "rule:polarity"
    )


@pytest.mark.parametrize(
    "a, b",
    [
        ("凯拉的店里有10个钟。", "凯拉的店里没有10个钟。"),
        ("图书馆有凯拉捐赠的10个钟。", "图书馆没有凯拉捐赠的10个钟。"),
        ("凯拉当时在市场上拿10个钟。", "凯拉当时在市场上没拿10个钟。"),
    ],
)
def test_d4_zh_meiyou_is_the_negated_you(a, b):
    assert nli.clash(a, b, None, None, D) == "rule:polarity"
    assert nli.clash(b, a, None, None, D) == "rule:polarity"


def test_d4_zh_relative_days_read_against_the_page_date():
    a, b = "凯拉昨天入职，是20名新员工之一。", "凯拉在2026-03-22入职，是20名新员工之一。"
    assert nli.clash(a, b, date(2026, 3, 30), None, D) == "rule:date"  # yesterday is Mar 29
    assert nli.clash(a, b, date(2026, 3, 23), None, D) is None  # yesterday is Mar 22
    assert nli.clash(a, b, None, None, D) is None  # an undated page's 昨天 names no day
    a = "凯拉前天入职，是20名新员工之一。"
    assert nli.clash(a, b, date(2026, 3, 30), None, D) == "rule:date"
    assert nli.clash(a, b, date(2026, 3, 24), None, D) is None  # the day before: Mar 22
    a = "凯拉今天入职，是20名新员工之一。"
    assert nli.clash(a, b, date(2026, 3, 22), None, D) is None
    assert nli.clash(a, b, date(2026, 3, 25), None, D) == "rule:date"


def test_d4_an_iso_date_inside_a_han_run_is_read():
    assert (
        nli.clash("凯拉的护照在2026-04-03签发。", "凯拉的护照在2026-04-19签发。", None, None, D)
        == "rule:date"
    )
    assert (
        nli.clash("凯拉的护照在2026-04-03签发。", "凯拉的护照在2026年4月3日签发。", None, None, D)
        is None
    )


def test_statements_need_a_subject_a_size_and_no_question_or_code():
    n = {
        "kind": "note",
        "title": "t",
        "fields": {},
        "body": (
            "# Heading with Acme Corp and 3 things\n"
            "- Priya works at Acme Corp in Berlin.\n"
            "- Where does Priya work at Acme Corp?\n"
            "- Acme 3.\n"
            "- It rained a lot today again.\n"
            "```\nPriya works at Acme Corp in Berlin and Munich.\n```\n"
            "> Priya works at Acme Corp in Munich.\n"
            "    Priya works at Acme Corp in Paris.\n"
            "- Priya paid 450 rupees for a Kindle.  Priya works at Acme Corp in Berlin.\n"
        ),
    }
    got = nli.statements(n, "t", frozenset(), lambda i: set())
    assert [s.text for s in got] == [
        "Priya works at Acme Corp in Berlin.",
        "Priya paid 450 rupees for a Kindle.",
    ]
    assert all(s.own and len(s.h) == 16 for s in got)


def test_at_most_40_statements_a_page_and_the_owners_own_first(root_plain):
    body = "\n".join(f"- Priya paid {i + 100} rupees for item {i}." for i in range(60))
    n = {"kind": "note", "title": "t", "fields": {}, "body": body}
    assert len(nli.statements(n, "t", frozenset(), lambda i: set())) == nli.MAX_STMTS


# ---- the pass ------------------------------------------------------------------------------


def pair(
    r, a="Priya works at Acme Corp in Berlin.", b="Priya does not work at Acme Corp in Berlin."
):
    page(r, "aa-one", f"# one\n\n{a}")
    page(r, "bb-two", f"# two\n\n{b}")


def test_a_clash_between_two_pages_is_one_flag_with_ids_and_hashes_only(root_plain):
    r = root_plain
    pair(r)
    before = digest(r)
    out = tick(r)
    assert out["flags"] == 1 and out["pages"] >= 2
    (e,) = flags(r)
    p = e["payload"]
    assert e["kind"] == "log" and e["source"] == "night" and e["session"] == "import"
    assert e["key"] == record.event_key("nli", [p["pid"]])
    assert set(p) == {"kind", "pid", "ext", "a", "b", "by"} and p["by"] == "rule:polarity"
    assert {p["a"]["page"], p["b"]["page"]} == {"aa-one", "bb-two"}
    assert "Priya" not in str(e)  # no note text in an event
    assert digest(r) == before  # no note changed
    (f,) = pend(r)
    assert f["by"] == "rule:polarity" and f["a"]["own"] and f["a"]["origin"] == "you"
    assert {f["a"]["page"], f["b"]["page"]} == {"aa-one", "bb-two"}
    assert "Berlin" in f["a"]["text"] and f["a"]["title"] in ("aa-one", "bb-two")


def test_number_and_date_clashes_are_flags_too(root_plain):
    r = root_plain
    assert {"rule:polarity", "rule:date", "rule:number"} == nli.SHIP  # Go on every form
    page(r, "aa-pay", "I paid 450 rupees for the Kindle.")
    page(r, "bb-pay", "I paid 500 rupees for the Kindle.")
    page(r, "cc-exam", "The Acme Corp exam is on 12 March 2027.")
    page(r, "dd-exam", "The Acme Corp exam is on 14 March 2027.")
    tick(r)
    assert {f["by"] for f in pend(r)} == {"rule:number", "rule:date"}


def test_used_to_is_a_change_over_time_not_a_flag(root_plain):
    pair(
        root_plain,
        "Priya used to work at Acme Corp in Berlin.",
        "Priya works at Acme Corp in Berlin.",
    )
    assert tick(root_plain)["flags"] == 0 and not flags(root_plain)


def test_a_page_is_never_paired_with_itself(root_plain):
    page(
        root_plain,
        "aa-one",
        "Priya works at Acme Corp in Berlin.\n\nPriya does not work at Acme Corp in Berlin.",
    )
    assert tick(root_plain)["flags"] == 0


def test_two_me_pages_are_left_to_the_review_conflicts(root_plain):
    r = root_plain
    page(r, "likes", "# Likes\n\n- Priya works at Acme Corp in Berlin.", folder="me")
    page(r, "dislikes", "# Dislikes\n\n- Priya does not work at Acme Corp in Berlin.", folder="me")
    assert tick(r)["flags"] == 0
    page(r, "bb-two", "Priya does not work at Acme Corp in Berlin.")  # a note against a me/ line
    assert tick(r)["flags"] >= 1


def test_private_pages_are_read_but_their_flag_is_never_an_event(root_plain):
    r = root_plain  # the rest is in tests/test_night_nli_private.py
    page(r, "aa-one", "Priya works at Acme Corp in Berlin.")
    page(r, "bb-two", "Priya does not work at Acme Corp in Berlin.", extra="private: true\n")
    out = tick(r)
    assert out["flags"] == 1 and not flags(r) and pend(r) == []
    assert Ledger(Vault(r)).get("nli", "bb-two") is None  # a private page has no night.sqlite row


def test_outside_against_outside_is_not_flagged_but_own_against_outside_is(root_plain):
    r = root_plain
    ai_page(r, "ai-one", "Priya works at Acme Corp in Berlin.")
    ai_page(r, "ai-two", "Priya does not work at Acme Corp in Berlin.")
    assert tick(r)["flags"] == 0
    page(r, "mine", "Priya does not work at Acme Corp in Berlin.")
    assert tick(r)["flags"] >= 1
    f = next(x for x in pend(r) if x["a"]["page"] == "mine")
    assert f["a"]["own"] and not f["b"]["own"] and f["b"]["origin"] == "AI"


def test_chat_turns_are_own_only_on_my_turns_pages_without_a_web_paste(root_plain):
    r = root_plain
    page(r, "ai-one", "Priya works at Acme Corp in Berlin.")
    EventLog(Vault(r)).append(
        session="cli",
        kind="change",
        source="tutor",
        fields={
            "payload": {"change": {"id": "ai-one", "kind": "note", "tool": "add", "op": "create"}}
        },
    )
    chat(r, "chat-all", "**Me:** Priya does not work at Acme Corp in Berlin.", mine=False)
    assert tick(r)["flags"] == 0  # a chat that keeps both speakers is not the owner's word
    chat(r, "chat-me", "**Me:** Priya does not work at Acme Corp in Berlin.")
    assert tick(r)["flags"] == 1
    assert pend(r)[0]["a"]["origin"] == "chat"
    chat(
        r,
        "chat-paste",
        '**Me:** I copied this from a web page: "Priya works at Acme Corp in '
        'Berlin. Priya does not work at Acme Corp in Munich."',
    )
    assert tick(r)["flags"] == 0


def test_the_flag_is_logged_once_across_ticks_and_a_ledger_rebuild(root_plain):
    r = root_plain
    pair(r)
    tick(r)
    pid = flags(r)[0]["payload"]["pid"]
    assert tick(r)["pages"] == 0  # nothing changed: nothing read
    edit(r, "aa-one", "# one", "# one again")  # changed page, same line: same pid
    assert tick(r)["pages"] >= 1 and len(flags(r)) == 1
    (r / PATH).unlink()
    for ext in ("-wal", "-shm"):
        (r / (PATH + ext)).unlink(missing_ok=True)
    tick(r)
    assert [e["payload"]["pid"] for e in flags(r)] == [pid]


def test_an_edited_line_retires_the_flag(root_plain):
    r = root_plain
    pair(r)
    tick(r)
    assert len(pend(r)) == 1
    edit(r, "bb-two", "does not work", "still works")
    assert pend(r) == []
    tick(r)
    assert len(flags(r)) == 1  # nothing new either


def test_a_flag_leaves_when_a_page_turns_private_or_the_flag_is_old(root_plain):
    r = root_plain
    pair(r)
    tick(r)
    assert len(pend(r)) == 1
    assert pend(r, "2027-01-12") == []  # past OPEN_DAYS
    edit(r, "bb-two", 'title: "bb-two"\n', 'title: "bb-two"\nprivate: true\n')
    assert pend(r) == []


def test_a_dismissed_pair_never_flags_again_even_after_a_ledger_rebuild(root_plain):
    r = root_plain
    pair(r)
    tick(r)
    pid = flags(r)[0]["payload"]["pid"]
    answer(r, pid)
    assert pend(r) == [] and nli.answered(EventLog(Vault(r)).iter_events()) == {pid: "dismiss"}
    (r / PATH).unlink()
    for ext in ("-wal", "-shm"):
        (r / (PATH + ext)).unlink(missing_ok=True)
    edit(r, "aa-one", "# one", "# one again")
    out = tick(r)
    assert out["pages"] >= 2 and out["flags"] == 0 and len(flags(r)) == 1
    answer(r, pid, tool="decide", op="keep_both")  # both hold: the same
    assert nli.answered(EventLog(Vault(r)).iter_events())[pid] == "keep_both"


@pytest.mark.parametrize(
    "over",
    [
        {"confirm": None},
        {"producer": "night_pages"},
        {"id": "night"},
        {"tool": "patch"},
        {"hash": "x" * 16},
    ],
)
def test_only_the_owners_click_answers(root_plain, over):
    r = root_plain
    pair(r)
    tick(r)
    pid = flags(r)[0]["payload"]["pid"]
    answer(r, pid, **over)
    assert len(pend(r)) == 1
    log = EventLog(Vault(r))
    ev = answer(r, pid)
    void_event(log, session="cli", event_id=ev["id"], reason="undo", source="self")
    assert len(pend(r)) == 1  # an undone click answers nothing


def test_the_tick_stops_at_its_deadline_and_resumes(root_plain):
    r = root_plain
    pair(r)
    out = tick(r, until=0)
    assert out["pages"] == 0 and out["left"] >= 2 and not flags(r)
    assert tick(r)["flags"] == 1


def test_new_flags_and_open_flags_are_capped(root_plain, monkeypatch):
    r = root_plain
    for i in range(4):
        page(r, f"a{i}-pay", f"I paid {450 + i} rupees for the Kindle {chr(65 + i)} book.")
        page(r, f"b{i}-pay", f"I paid {900 + i} rupees for the Kindle {chr(65 + i)} book.")
    monkeypatch.setattr(nli, "MAX_NEW", 2)
    assert tick(r)["flags"] == 2
    assert tick(r)["flags"] == 0  # the night's cap is spent
    assert tick(r, now=NOW + timedelta(days=1))["flags"] == 2
    monkeypatch.setattr(nli, "MAX_OPEN", 4)
    assert tick(r, now=NOW + timedelta(days=2))["flags"] == 0
    assert len(pend(r, "2026-12-13")) == 4


def test_a_page_holds_at_most_two_open_flags(root_plain):
    r = root_plain
    page(
        r, "aa-one", "Priya works at Acme Corp in Berlin.\n\nPriya paid 450 rupees for the Kindle."
    )
    page(r, "bb-two", "Priya does not work at Acme Corp in Berlin.")
    page(
        r,
        "cc-three",
        "Priya does not work at Acme Corp in Berlin.\n\nPriya paid 500 rupees for the Kindle.",
    )
    page(r, "dd-four", "Priya paid 600 rupees for the Kindle.")
    tick(r)
    pages = [x["page"] for f in pend(r) for x in (f["a"], f["b"])]
    assert pages and max(pages.count(p) for p in set(pages)) <= nli.MAX_PER_PAGE


def test_every_note_stays_byte_for_byte(root_plain):
    r = root_plain
    pair(r)
    ai_page(r, "ai-one", "Priya paid 450 rupees for the Kindle.")
    page(r, "mine", "Priya paid 500 rupees for the Kindle.")
    chat(r, "chat-me", "**Me:** The Acme Corp exam is on 14 March 2027.")
    before = digest(r)
    tick(r)
    tick(r, now=NOW + timedelta(days=1))
    assert digest(r) == before


# ---- the Tier M seam -----------------------------------------------------------------------


class Fake:
    revision = "abc123"

    def __init__(self, verdict=True):
        self.verdict, self.seen = verdict, []

    def __call__(self, pairs):
        self.seen += pairs
        return [self.verdict] * len(pairs)


def reworded(r):
    page(r, "aa-one", "Priya left Acme Corp in Berlin for good.")
    page(r, "bb-two", "Priya stayed at Acme Corp in Berlin for good.")


def test_without_a_model_a_reworded_clash_is_not_flagged(root_plain):
    reworded(root_plain)
    assert tick(root_plain)["flags"] == 0


def test_the_model_sees_the_gated_pairs_the_rules_left_and_flags_as_nli(root_plain):
    r = root_plain
    reworded(r)
    m = Fake()
    out = tick(r, model=m)
    assert out["flags"] == 1 and out["model_pairs"] == len(m.seen) >= 1
    p = flags(r)[0]["payload"]
    assert p["by"] == "nli" and p["ext"].endswith(".abc123")
    pair(r)  # a pair a rule decides never goes to the model
    m2 = Fake(False)
    tick(r, model=m2)
    assert all("not" not in b for _, b in m2.seen)


def test_a_model_that_says_no_or_fails_flags_nothing_and_never_stops_the_rules(root_plain):
    r = root_plain
    reworded(r)
    assert tick(r, model=Fake(False))["flags"] == 0

    def broken(pairs):
        raise RuntimeError("model gone")

    page(r, "cc-pay", "I paid 450 rupees for the Kindle.")
    page(r, "dd-pay", "I paid 500 rupees for the Kindle.")
    out = tick(r, now=NOW + timedelta(days=1), model=broken)
    assert out["model_failed"] == 1 and out["flags"] == 1  # the rules still ran


def test_a_new_model_revision_checks_the_pages_again(root_plain):
    r = root_plain
    reworded(r)
    assert tick(r)["pages"] >= 2
    assert tick(r)["pages"] == 0
    assert tick(r, model=Fake())["pages"] >= 2


def test_the_model_pair_cap(root_plain, monkeypatch):
    r = root_plain
    reworded(r)
    monkeypatch.setattr(nli, "MODEL_PAIRS", 1)
    m = Fake(False)
    tick(r, model=m)
    assert len(m.seen) == 1


# ---- the rest of the vault ignores the flags -----------------------------------------------


def test_the_ledger_rebuild_accepts_the_payload_kind_and_holds_no_nli_rows(root_plain):
    r = root_plain
    pair(r)
    tick(r)
    (r / PATH).unlink()
    led = Ledger(Vault(r))
    try:
        assert led.items("nli") == [] and led.meta("schema") is not None
    finally:
        led.close()


def test_receipts_tonight_and_undo_treat_a_flag_as_bookkeeping(root_plain):
    r = root_plain
    pair(r)
    tick(r)
    (e,) = flags(r)
    assert not receipts.writes(e)
    assert tonight._what(e) is None
    assert undo.night_events(events(r), e["day"]) == [
        x
        for x in undo.night_events(events(r), e["day"])
        if x["payload"].get("kind") != "contradiction"
    ]
    assert not any(
        (x.get("payload") or {}).get("kind") == "contradiction"
        for x in undo.night_events(events(r), e["day"])
    )


# ---- properties ----------------------------------------------------------------------------

from hypothesis import given, settings  # noqa: E402
from hypothesis import strategies as st  # noqa: E402

_LINE = st.builds(
    lambda no, n, unit, tail: (
        f"Priya {'does not pay' if no else 'pays'} {n} {unit} at Acme Corp {tail}."
    ),
    st.booleans(),
    st.integers(1, 5000),
    st.sampled_from(["rupees", "dollars"]),
    st.sampled_from(["monthly", "each year", ""]),
)


@settings(max_examples=200, deadline=None)
@given(_LINE, _LINE)
def test_a_clash_reads_the_same_either_way_round_and_never_for_equal_lines(a, b):
    assert nli.clash(a, b, None, None, D) == nli.clash(b, a, None, None, D)
    assert nli.clash(a, a, None, None, D) is None


@settings(max_examples=100, deadline=None)
@given(
    st.text("abcdef0123456789", min_size=16, max_size=16),
    st.text("abcdef0123456789", min_size=16, max_size=16),
    st.sampled_from(["p-one", "p-two"]),
    st.sampled_from(["q-one", "q-two"]),
)
def test_the_pid_is_the_same_whichever_side_is_first(h1, h2, p1, p2):
    s = nli.Stmt(p1, "x", h1, True, False, frozenset(), frozenset())
    t = nli.Stmt(p2, "y", h2, False, False, frozenset(), frozenset())
    assert nli.pid_of(s, t) == nli.pid_of(t, s) and len(nli.pid_of(s, t)) == 16


def test_a_rule_kind_left_out_of_ship_only_feeds_the_model(root_plain, monkeypatch):
    r = root_plain
    pair(r)
    monkeypatch.setattr(nli, "SHIP", frozenset())
    assert tick(r)["flags"] == 0  # no model: the rule alone flags nothing
    page(r, "cc-x", "Priya works at Acme Corp in Berlin.")  # a changed page checks again
    m = Fake()
    assert tick(r, model=m)["flags"] >= 1
    assert flags(r)[-1]["payload"]["by"] == "nli"


def test_metadata_lines_are_never_statements():
    n = {
        "kind": "note",
        "title": "t",
        "fields": {},
        "body": (
            "Timeline: · Source: Calendar · Date: 2026-11-04 · Acme Corp 3 meetings\n"
            "Source: Calendar · Date: 2026-11-04 · Priya meets Acme Corp in Berlin\n"
            "When: 4 Nov 2026 Who: Priya and Acme Corp in Berlin today\n"
            "- Priya works at Acme Corp in Berlin.\n"
        ),
    }
    got = nli.statements(n, "t", frozenset(), lambda i: set())
    assert [s.text for s in got] == ["Priya works at Acme Corp in Berlin."]


def test_d051_english_illa_words_are_not_malayalam_negation():
    assert nli.clash("Pelli has a gorilla.", "Pelli has a gori.", None, None, D) is None
    assert nli.clash("Pelli has a vanilla.", "Pelli has a vanil.", None, None, D) is None


# P1-070, a draft for a native reader: Hindi and Malayalam "no" words, the is/are and yes words
# they answer, and the frequency words (always/never) that are no part of the fact
@pytest.mark.parametrize(
    "a, b",
    [
        ("मुझे दही पसंद नहीं", "मुझे दही पसंद है"),
        ("मुझे दही पसंद नहीं है", "मुझे दही बहुत पसंद है"),
        ("वह कभी देर से नहीं आता", "वह अक्सर देर से आता है"),
        ("मैं कभी चाय नहीं पीता", "मैं हमेशा चाय पीता हूँ"),
        ("मुझे चाय नहीं चाहिए", "मुझे चाय चाहिए"),
        ("ഞാൻ ഒരിക്കലും ചായ കുടിക്കില്ല", "ഞാൻ എപ്പോഴും ചായ കുടിക്കും"),
        ("എനിക്ക് ചായ വേണ്ട", "എനിക്ക് ചായ വേണം"),
        ("എനിക്ക് ഒരു കാർ ഉണ്ട്", "എനിക്ക് ഒരു കാർ ഇല്ല"),
    ],
)
def test_p1_070_hindi_and_malayalam_negation_and_frequency_words(a, b):
    assert nli.clash(a, b, None, None, D) == "rule:polarity"
    assert nli.clash(b, a, None, None, D) == "rule:polarity"


@pytest.mark.parametrize(
    "a, b",
    [
        ("मुझे दही पसंद है", "मुझे चाय पसंद नहीं है"),  # another object
        ("मैं हमेशा चाय पीता हूँ", "मैं हमेशा कॉफ़ी पीता हूँ"),  # another thing
        ("मुझे दही पसंद नहीं है", "मुझे दही बिना चीनी पसंद नहीं है"),  # two negations
        ("मुझे दही पसंद है", "मुझे दही पसंद नहीं था"),  # another tense
        ("എനിക്ക് ചായ വേണ്ട", "എനിക്ക് കാപ്പി വേണം"),  # another object
        ("ഞാൻ എപ്പോഴും ചായ കുടിക്കും", "ഞാൻ എപ്പോഴും കാപ്പി കുടിക്കും"),
    ],
)
def test_p1_070_the_new_words_flag_no_other_pair(a, b):
    assert nli.clash(a, b, None, None, D) is None
    assert nli.clash(b, a, None, None, D) is None
