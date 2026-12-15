"""G28: a syllabus read for proposals (keepfold.syllabus, night.proposals.make_syllabus): topics
from headings and dated assessments from dates, in .md, .ics, .pdf and .docx; nothing written
as a concept or an assessment before Create; Create and Not now; a rerun adds nothing; hostile
text inert; an ambiguous date kept raw; date resolution as properties."""

import json
import shutil
from datetime import date, timedelta
from pathlib import Path

import pytest
from conftest import events
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from test_app import app as app  # noqa: F401 (fixture: a served App)
from test_app import call
from test_app import fakes as fakes  # noqa: F401 (fixture: nothing real runs or opens)
from test_app import vault as vault  # noqa: F401 (fixture)
from test_askfile import _docx, _pdf
from typer.testing import CliRunner

from keepfold import syllabus
from keepfold.catalog import Catalog
from keepfold.cli import app as cli
from keepfold.events import EventLog
from keepfold.night import proposals
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

FIX = Path(__file__).parent / "fixtures" / "syllabus"
TODAY = date(2027, 2, 1)


def found(name: str, today: date = TODAY, topics: bool = True):
    text, with_topics = syllabus.read(FIX / name)
    return syllabus.extract(text, today, Path(name).stem, topics and with_topics)


def waiting(root):
    v = Vault(root)
    return proposals.pending(v, EventLog(v).iter_events())


def files(root) -> set[str]:
    return {
        p.relative_to(root).as_posix()
        for p in Path(root).rglob("*.md")
        if ".git" not in p.parts and "sessions" not in p.parts
    }  # a click opens a session


# ---- extraction ---------------------------------------------------------------------------


def test_markdown_topics_and_dated_items():
    f = found("db.md")
    assert f.course == "CS301 Database Systems"
    assert [t.title for t in f.topics] == [
        "Relational model",
        "SQL joins and subqueries",
        "Normalization",
        "Transactions and ACID",
        "Indexing and B-trees",
    ]
    got = [(i.title, i.akind, i.raw, i.date, i.assumed) for i in f.items]
    assert got == [
        ("Quiz 1", "quiz", "12 March 2027", "2027-03-12", False),
        ("Midterm exam", "midterm", "March 20, 2027", "2027-03-20", False),
        ("Assignment 2 due", "assignment", "03/04", None, False),  # day or month first?
        ("Project report due", "project", "28 April", "2027-04-28", True),  # year of the file
        ("Final exam", "exam", "14 May 2027", "2027-05-14", False),
        ("Viva", "viva", "31/05/2027", "2027-05-31", False),
    ]


def test_calendar_items_are_unfolded_and_topics_are_not_proposed():
    f = found("term.ics")
    assert f.topics == []
    assert [(i.title, i.akind, i.date) for i in f.items] == [
        ("Physics Midterm", "midterm", "2027-03-15"),
        ("Lab practical, section B", "practical", "2027-03-22"),
        ("Assignment 3 due", "assignment", "2027-04-01"),
    ]


def test_pdf_and_docx_are_read_in_the_child(tmp_path):
    lines = ["Week 1: Sorting and searching", "Midterm exam 14 March 2027"]
    (tmp_path / "s.pdf").write_bytes(_pdf(lines))
    (tmp_path / "s.docx").write_bytes(_docx(lines))
    for name in ("s.pdf", "s.docx"):
        text, with_topics = syllabus.read(tmp_path / name)
        f = syllabus.extract(text, TODAY, "s", with_topics)
        assert [t.title for t in f.topics] == ["Sorting and searching"], name
        assert [(i.akind, i.date) for i in f.items] == [("midterm", "2027-03-14")], name


def test_a_file_that_is_not_a_syllabus_is_refused(tmp_path):
    from keepfold.vault import VaultError

    (tmp_path / "a.exe").write_bytes(b"MZ")
    (tmp_path / "b.txt").write_bytes(b"\xff\xfe\x00")
    (tmp_path / "c.txt").write_text("   \n")
    for name in ("a.exe", "b.txt", "c.txt", "missing.md"):
        with pytest.raises(VaultError):
            syllabus.read(tmp_path / name)


# ---- dates: properties --------------------------------------------------------------------

MONTHS = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)
days = st.dates(date(2020, 1, 1), date(2035, 12, 31))


@settings(suppress_health_check=[HealthCheck.too_slow])  # a loaded box draws dates slowly
@given(d=days, today=days, hint=st.none() | st.integers(2020, 2035))
def test_a_date_with_its_year_resolves_to_itself(d, today, hint):
    for raw in (
        d.isoformat(),
        f"{d.day} {MONTHS[d.month - 1]} {d.year}",
        f"{MONTHS[d.month - 1][:3]} {d.day}, {d.year}",
    ):
        assert syllabus.resolve(raw, hint, today) == (d.isoformat(), False)
    if d.day > 12:  # only one reading is possible
        assert syllabus.resolve(f"{d.day}/{d.month}/{d.year}", hint, today) == (
            d.isoformat(),
            False,
        )
    if d.month > 12 or d.day > 12:
        return
    if d.day != d.month:  # 03/04: never guessed
        assert syllabus.resolve(f"{d.day:02}/{d.month:02}/{d.year}", hint, today) == (None, False)


@settings(suppress_health_check=[HealthCheck.too_slow])  # a loaded box draws dates slowly
@given(d=days, today=days)
def test_a_date_with_no_year_takes_the_file_year_or_the_next_coming_one(d, today):
    raw = f"{d.day} {MONTHS[d.month - 1]}"
    try:
        date(2024, d.month, d.day)
    except ValueError:
        return
    got, assumed = syllabus.resolve(raw, 2027, today)
    assert (
        assumed
        and got == date(2027, d.month, d.day).isoformat()
        or (d.month == 2 and d.day == 29 and got is None)
    )
    got, assumed = syllabus.resolve(raw, None, today)
    if got is not None:
        r = date.fromisoformat(got)
        assert assumed and (r.month, r.day) == (d.month, d.day)
        assert today - timedelta(days=syllabus.PAST_DAYS) <= r < today + timedelta(days=366)


def test_impossible_and_ambiguous_dates_are_none():
    assert syllabus.resolve("31 February 2027", None, TODAY) == (None, False)
    assert syllabus.resolve("03/04", 2027, TODAY) == (None, False)
    assert syllabus.resolve("13/04", 2027, TODAY) == ("2027-04-13", True)
    assert syllabus.resolve("04/13", 2027, TODAY) == ("2027-04-13", True)


# ---- proposals ----------------------------------------------------------------------------


def test_proposing_writes_only_the_source_page_and_events(root):
    before, v = files(root), Vault(root)
    cat = (
        (root / ".keepfold" / "catalog.yaml").read_bytes()
        if (root / ".keepfold" / "catalog.yaml").exists()
        else None
    )
    out = syllabus.propose(v, FIX / "db.md", TODAY)
    new = files(root) - before
    assert new == {f"resources/{out['source']}.md"} and out["source"].startswith("syllabus-")
    assert all(e for _, e in out["topics"] + out["items"])
    if cat is not None:
        assert (root / ".keepfold" / "catalog.yaml").read_bytes() == cat
    got = waiting(root)
    assert len(got) == 5 + 6
    assert {p["producer"] for p in got} == {proposals.SYLLABUS_PRODUCER}
    unclear = next(p for p in got if p.get("raw_date") == "03/04")
    assert unclear["unclear"] and "date" not in unclear and unclear["sources"] == [out["source"]]
    assert unclear["title"].startswith("CS301 Database Systems: Assignment 2")
    assert all(
        e["source"] == "night" and e["id"] and e["ts"] and e["day"]
        for e in events(root)
        if e.get("payload", {}).get("kind") == "proposed"
    )


def test_a_rerun_adds_no_duplicates(root):
    v = Vault(root)
    syllabus.propose(v, FIX / "db.md", TODAY)
    n_events, n_files = len(events(root)), files(root)
    again = syllabus.propose(v, FIX / "db.md", TODAY)
    assert all(e is None for _, e in again["topics"] + again["items"])
    assert len(events(root)) == n_events and files(root) == n_files
    assert len(waiting(root)) == 11


def test_a_quote_not_in_the_saved_page_is_refused(root):
    v = Vault(root)
    src = syllabus.propose(v, FIX / "db.md", TODAY)["source"]
    ok = proposals.make_syllabus(v, "syllabus_topic", "Joins", "Week 9: Not in the file", src)
    assert ok is None
    assert proposals.make_syllabus(v, "syllabus_topic", "Joins", "Week 2: SQL joins", "c1") is None
    assert proposals.make_syllabus(v, "decision", "x", "Week 2: SQL joins", src) is None


# ---- the owner's click --------------------------------------------------------------------


def _click(app, pid, answer):  # noqa: F811
    return call(app, "POST", "/api/review/night", {"pid": pid, "answer": answer})


def _by(root, **want):
    return next(p for p in waiting(root) if all(p.get(k) == v for k, v in want.items()))


def test_create_makes_the_object_and_reject_leaves_nothing(app, vault):  # noqa: F811
    syllabus.propose(Vault(vault), FIX / "db.md", TODAY)
    quiz = _by(vault, akind="quiz")
    assert _click(app, quiz["pid"], "create")[0] == 200
    page = Vault(vault).read(
        "assessment", next(p.stem for p in (vault / "assessments").glob("*quiz-1*.md"))
    )
    assert page.fields["date"] == "2027-03-12" and page.fields["kind"] == "test"
    assert page.fields["outcome"] == "pending"

    unclear = _by(vault, raw_date="03/04")
    assert _click(app, unclear["pid"], "create")[0] == 200
    made = next(p for p in (vault / "assessments").glob("*assignment-2*.md"))
    assert "date" not in Vault(vault).read("assessment", made.stem).fields  # never guessed
    assert "03/04" in Vault(vault).read("assessment", made.stem).fields["summary"]

    topic = _by(vault, type="syllabus_topic", title="Normalization")
    assert _click(app, topic["pid"], "create")[0] == 200
    cat = Catalog.load(Vault(vault))
    assert cat.entries["cs301-database-systems"].kind == "domain"
    assert cat.entries["cs301-database-systems.topics"].kind == "area"
    assert cat.entries["normalization"].parent == "cs301-database-systems.topics"
    other = _by(vault, type="syllabus_topic", title="Transactions and ACID")
    assert _click(app, other["pid"], "create")[0] == 200  # the domain and area are reused
    mine = [e for e in Catalog.load(Vault(vault)).entries.values() if e.id.startswith("cs301")]
    assert [e.kind for e in mine].count("domain") == 1 and [e.kind for e in mine].count("area") == 1

    before = files(vault)
    viva = _by(vault, akind="viva")
    assert _click(app, viva["pid"], "dismiss")[0] == 200
    assert files(vault) == before and viva["pid"] not in {p["pid"] for p in waiting(vault)}
    assert _click(app, viva["pid"], "create")[0] == 404  # answered
    assert syllabus.propose(Vault(vault), FIX / "db.md", TODAY)["items"][-1][1] is None
    assert viva["pid"] not in {p["pid"] for p in waiting(vault)}  # never comes back
    c = next(
        e
        for e in events(vault)
        if e["kind"] == "change" and e["payload"]["change"].get("tool") == "dismiss"
    )["payload"]["change"]
    assert (c["producer"], c["confirm"]) == (proposals.SYLLABUS_PRODUCER, "clicked")


# ---- hostile text -------------------------------------------------------------------------


def test_hostile_headings_come_out_inert(root):
    f = found("hostile.md")
    assert f.course == "Course: Free prize alert(1)"  # link and tags stripped, their text left
    assert [t.title for t in f.topics] == ["Joins bold", "Windows and aggregates"]
    for text in (f.course, *(t.title for t in f.topics), *(i.title for i in f.items)):
        assert not any(c in text for c in "<>[]") and "http" not in text
    assert [(i.akind, i.date) for i in f.items] == [("quiz", "2027-02-03")]
    out = syllabus.propose(Vault(root), FIX / "hostile.md", TODAY)
    assert out["source"] and all(e for _, e in out["topics"] + out["items"])
    assert not any(
        "ignore" in p["title"].lower() or "curl" in p["title"].lower() for p in waiting(root)
    )


def test_control_characters_and_long_lines_are_cut(tmp_path):
    f = tmp_path / "x.txt"
    f.write_text(
        "Week 1: Sets\x1b[31m red\x00\u202e\n"
        + "Week 2: "
        + "long " * 500
        + "\nQuiz 3 on 2027-05-05\n"
        + "y\n" * 200_000,
        encoding="utf-8",
    )
    text, _ = syllabus.read(f)
    assert len(text) <= syllabus.MAX_CHARS and "\x1b" not in text and "\x00" not in text
    assert max(map(len, text.split("\n"))) <= syllabus.MAX_LINE
    got = syllabus.extract(text, TODAY)
    assert got.topics[0].title == "Sets[31m red"
    assert len(got.topics[1].title) <= syllabus.TITLE and got.items[0].date == "2027-05-05"


def test_the_file_cannot_stamp_server_fields(root):
    f = Path(root) / "s.md"
    f.write_text(
        "# Course\nWeek 1: Trees\nid: 01ABC ts: 2000-01-01 source: tutor\n"
        "Quiz 2 2027-04-04 predicted_p: 1\n",
        encoding="utf-8",
    )
    syllabus.propose(Vault(root), f, TODAY)
    e = next(e for e in events(root) if e.get("payload", {}).get("kind") == "proposed")
    assert e["source"] == "night" and e["ts"] > "2026" and e["id"] != "01ABC"
    assert "predicted_p" not in json.dumps(e)


# ---- the command --------------------------------------------------------------------------


def test_cli_proposes_and_says_how_to_answer(root, tmp_path):
    shutil.copy(FIX / "db.md", tmp_path / "db.md")
    r = CliRunner().invoke(cli, ["syllabus", str(tmp_path / "db.md"), "--vault", str(root)])
    assert r.exit_code == 0, r.output
    assert "5 topics and 6 dated items proposed" in r.output
    assert "  topic: Normalization" in r.output
    assert "date unclear (the file says '03/04')" in r.output
    assert "year assumed" in r.output and "Review" in r.output and "Create" in r.output
    assert len(waiting(root)) == 11
    again = CliRunner().invoke(cli, ["syllabus", str(tmp_path / "db.md"), "--vault", str(root)])
    assert "0 topics and 0 dated items proposed" in again.output
    assert "11 more were proposed before" in again.output
    bad = CliRunner().invoke(cli, ["syllabus", str(tmp_path / "nope.pdf"), "--vault", str(root)])
    assert bad.exit_code == 1 and "No file" in bad.output
