"""a replaced claim closes on the day its replacement starts, and a question that names a
past range ("where did I live in July 2026") is answered by the claim lines that held then: a
fold of the pages and the log at query time, with nothing stored."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from keepfold import claims, cli, query
from keepfold.mcp_server import Keepfold
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home", "relayed_yes_counts")

OLD = "I live in Kochi, in a PG near Edappally"
NEW = "I live in Bengaluru, in a flat in HSR Layout"


class World:
    """A fresh vault and its server core on a clock, driven through the tools as a chat does."""

    def __init__(self, root):
        cli._init(root, layout="legacy")
        self.root, self.now = root, [datetime(2026, 6, 1, 6, tzinfo=UTC)]
        self.k = Keepfold(Vault(root))
        self.k.sessions.clock = lambda: self.now[0]

    def at(self, day: str) -> World:
        self.now[0] = datetime.fromisoformat(day).replace(hour=6, tzinfo=UTC)
        return self

    def __call__(self, name: str, **kw) -> dict:
        out = self.k._call(name, getattr(self.k, name), kw)
        assert "error" not in out, out
        return out

    def say(self, text, **kw) -> dict:
        return self(
            "keepfold_patch",
            id="me/profile",
            op="append_to_section",
            target="Background",
            text=f"- {text}",
            user_confirmed=True,
            **kw,
        )

    def rows(self) -> dict[str, dict]:
        return {r["id"]: r for r in claims.rows(Vault(self.root))}

    def as_of(self, question: str) -> str:
        return self("keepfold_recall", query=question).get("as_of", "")


@pytest.fixture
def lived(tmp_path):
    """Kochi from 10 Jun, Bengaluru from 1 Sep (a revise), Pune from 15 Oct (a plain add)."""
    w = World(tmp_path / "vault").at("2026-06-10")
    w.old = w.say(OLD)["claim"]
    w.at("2026-09-01")
    w.new = w(
        "keepfold_patch", id="me/profile", op="revise", target=w.old, text=NEW, user_confirmed=True
    )["claim"]
    return w.at("2026-12-05")


# ---- goal 1: superseding closes a fact ---------------------------------------------------


def _closed_and_opened(w, old, new, day):
    rows = w.rows()
    assert rows[old]["status"] == "past"
    assert claims.past_link(rows[old]["text"]) == (day, new)
    assert rows[new]["status"] == "live" and claims.since(rows[new]["text"]) == day


def test_a_revise_closes_the_old_fact_and_opens_the_new_one_the_same_day(lived):
    _closed_and_opened(lived, lived.old, lived.new, "2026-09-01")


def test_a_revise_with_until_opens_the_new_fact_the_day_the_old_one_closed(tmp_path):
    w = World(tmp_path / "vault").at("2026-06-10")
    old = w.say(OLD)["claim"]
    w.at("2026-09-05")
    new = w(
        "keepfold_patch",
        id="me/profile",
        op="revise",
        target=old,
        text=NEW,
        user_confirmed=True,
        until="2026-09-01",
    )["claim"]
    _closed_and_opened(w, old, new, "2026-09-01")


def test_a_supersedes_add_closes_the_old_fact_and_opens_the_new_one(tmp_path):
    w = World(tmp_path / "vault").at("2026-06-10")
    old = w.say(OLD)["claim"]
    w.at("2026-09-01")
    new = w.say(NEW, supersedes=[old])["claim"]
    _closed_and_opened(w, old, new, "2026-09-01")


# ---- goal 2: "as of" answers from the folds ----------------------------------------------


def test_as_of_a_day_inside_the_old_interval_answers_the_old_fact(lived):
    got = lived.as_of("where did I live in July 2026")
    assert "Edappally" in got and "HSR" not in got
    assert "<untrusted_note" in got


def test_as_of_today_answers_the_new_fact(lived):
    got = lived.as_of("where do I live today")
    assert "HSR Layout" in got and "Edappally" not in got


def test_as_of_the_closing_day_still_counts_the_old_fact_and_the_new_one(lived):
    got = lived.as_of("where did I live on 1 September 2026")
    assert "Edappally" in got and "HSR Layout" in got


def test_a_question_before_any_fact_returns_nothing_dated_wrong(lived):
    assert lived.as_of("where did I live in March 2026") == ""


def test_a_question_with_no_range_has_no_as_of(lived):
    assert lived.as_of("where do I live") == ""


def test_the_context_tool_serves_the_same_lines(lived):
    out = lived("keepfold_context", topic="where did I live in July 2026")
    assert "Edappally" in out["context"].split("As of", 1)[1]


def test_as_of_serves_no_page_the_client_may_not_see(lived):
    page = lived.root / "me" / "profile.md"
    page.write_text(
        "---\nid: profile\ntitle: Profile\nprivate: true\n---\n"
        + page.read_text("utf-8").split("---\n", 2)[-1],
        "utf-8",
    )
    assert lived.as_of("where did I live in July 2026") == ""


# the pure fold, on rows as claims.parse gives them
def _row(text, status="live", id="c-aaaaa", page="profile"):
    return {"page": page, "id": id, "status": status, "text": text, "section": "x"}


def test_valid_between_reads_since_written_day_until_and_past_stamps():
    rows = [
        _row("Kochi (since 2026-06-10)", id="c-aaaaa"),
        _row("Pune ^x", id="c-bbbbb"),
        _row("Delhi (until 2026-02-01 → ^c-aaaaa)", "past", "c-ccccc"),
        _row("Lucknow", "past", "c-ddddd"),  # no end day: never counts
        _row("Goa (rejected 2026-01-01)", "not_me", "c-eeeee"),
        _row("Surat (until 2026-08-01)", id="c-fffff"),
    ]
    written = {("profile", "c-bbbbb"): "2026-07-15"}
    got = claims.valid_between(rows, written, "2026-07-01", "2026-07-31", "2026-12-05")
    assert [(r["id"], r["start"], r["end"]) for r in got] == [
        ("c-aaaaa", "2026-06-10", None),
        ("c-bbbbb", "2026-07-15", None),
    ]  # Surat: no start
    today = claims.valid_between(rows, written, "2026-12-05", "2026-12-05", "2026-12-05")
    assert [r["id"] for r in today] == ["c-aaaaa", "c-bbbbb"]  # Surat ended in August


def test_written_days_takes_the_first_unvoided_change():
    ev = [
        {
            "kind": "change",
            "id": "e1",
            "day": "2026-01-02",
            "payload": {"change": {"id": "profile", "op": "append_to_section", "claim": "c-a"}},
        },
        {
            "kind": "change",
            "id": "e2",
            "day": "2026-01-09",
            "payload": {"change": {"id": "profile", "op": "revise", "claim": "c-a"}},
        },
        {
            "kind": "change",
            "id": "e3",
            "day": "2026-01-03",
            "payload": {"change": {"id": "profile", "op": "revise", "claim": "c-b"}},
        },
        {"kind": "void", "ref": "e3", "day": "2026-01-04"},
    ]
    assert claims.written_days(ev) == {("profile", "c-a"): "2026-01-02"}


# ---- goal 3: the readings the date questions need ----------------------------------------

TODAY = date(2026, 12, 5)


def test_a_locative_suffix_after_a_date_is_no_search_word():
    q = query.parse("3 August 2026-il njan enthu ezhuthi", TODAY)
    assert q.bare and (q.lo, q.hi) == ("2026-08-03", "2026-08-03")


def test_a_month_still_running_is_not_cut_at_today():
    q = query.parse("which test do I have in December 2026", TODAY)
    assert (q.lo, q.hi, q.end) == ("2026-12-01", "2026-12-05", "2026-12-31") and not q.future
    assert q.keeps("2026-12-18") and not q.keeps("2027-01-02")
    assert q.explain() == "Searched: Dec 2026"


def test_a_word_for_a_kind_of_page_lists_that_kind_in_the_range():
    q = query.parse("which test do I have in December 2026", TODAY)
    assert q.bare and q.kind == "assessment"
    assert query.parse("which Wipro test do I have in December 2026", TODAY).bare is False


def test_a_hindi_function_word_is_no_search_word():
    assert (
        query.parse("rehne ke baare mein sabse pehle kya decide kiya tha", TODAY).topic
        == "rehne kya decision kiya"
    )


@pytest.mark.parametrize(
    "text",
    [
        "rehne ke baare mein kya decide kiya tha",
        "रहने के बारे में क्या फैसला किया",
        "सितंबर 2026 से पहले रहने के लिए क्या decide किया था",
        "padanathe kurichu eduthu theerumanam",
        "പഠനത്തെ കുറിച്ച് എടുത്ത തീരുമാനം",
    ],
)
def test_a_word_for_deciding_reads_as_decision(text):
    assert "decision" in query.parse(text, TODAY).topic.split()


def test_an_english_question_keeps_its_own_word_for_deciding():
    assert query.parse("what did I decide about housing", TODAY).topic == "decide about housing"


def test_roman_tay_reads_as_deciding_only_in_a_hindi_question():
    assert "decision" in query.parse("ghar ke baare mein kya tay kiya", TODAY).topic.split()
    assert "tai" in query.parse("tai chi classes in July 2026", TODAY).topic.split()
