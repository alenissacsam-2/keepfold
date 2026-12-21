"""Problem sheets (keepfold.sheets): a CSV, a Markdown list or pasted links filed as a track, the
`keepfold sheet import` command and the `sheet` progress of a dashboard path phase."""

import json
import socket
from datetime import UTC, datetime

import pytest
from typer.testing import CliRunner

from keepfold import dashboard, sheets
from keepfold.cli import app
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")
runner = CliRunner()
NOW = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
CSV = (
    "title,url,topic,difficulty\n"
    "Two Sum,https://leetcode.com/problems/two-sum/,Arrays,Easy\n"
    '"3Sum, again",https://leetcode.com/problems/3sum/,Arrays,Medium\n'
    "Course Schedule,https://leetcode.com/problems/course-schedule/,Graphs,Medium\n"
)
MARKDOWN = (
    "# My list\n\n## Arrays\n- [Two Sum](https://leetcode.com/problems/two-sum/description/)\n"
    "- [ ] 3Sum https://www.leetcode.com/problems/3sum\n\n## Graphs\n"
    "1. Course Schedule - https://leetcode.com/problems/course-schedule/?envType=x\n"
)
LINKS = "https://leetcode.com/problems/two-sum/\nnot a link\nhttps://codeforces.com/problemset/problem/4/A\n"


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("a sheet import must not touch the network")

    monkeypatch.setattr(socket, "socket", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


@pytest.fixture
def vault(tmp_path):
    root = tmp_path / "vault"
    (root / "events").mkdir(parents=True)
    return Vault(root)


def steps(vault, track="dsa"):
    return [ln for ln in vault.read("track", track).body.splitlines() if ln.startswith("- [")]


def test_a_csv_makes_the_track_the_problem_pages_and_a_heading_per_topic(vault):
    r = sheets.import_sheet(vault, CSV, "dsa", title="DSA sheet")
    assert (r.added, r.already, r.problems_created, r.track_created) == (3, 0, 3, True)
    track = vault.read("track", "dsa")
    assert (track.fields["path"], track.fields["status"]) == ("placement", "active")
    assert track.fields["title"] == "DSA sheet"
    assert (
        "## Arrays\n- [ ] [[leetcode-two-sum]] Two Sum\n- [ ] [[leetcode-3sum-again]]" in track.body
    )
    assert "## Graphs\n- [ ] [[leetcode-course-schedule]] Course Schedule" in track.body
    page = vault.read("problem", "leetcode-two-sum")
    assert dict(page.fields) == {
        "id": "leetcode-two-sum",
        "title": "Two Sum",
        "url": "https://leetcode.com/problems/two-sum/",
        "platform": "leetcode",
        "difficulty": "easy",
        "topic": "Arrays",
        "status": "todo",
    }


def test_a_markdown_list_reads_links_checkboxes_and_numbered_lines(vault):
    r = sheets.import_sheet(vault, MARKDOWN, "dsa", path="dsa")
    assert (r.added, r.problems_created) == (3, 3)
    body = vault.read("track", "dsa").body
    assert body.index("## Arrays") < body.index("[[leetcode-3sum]]") < body.index("## Graphs")
    assert vault.read("track", "dsa").fields["path"] == "dsa"
    assert "My list" not in body.replace("# DSA", "")  # a # line is a title, not a topic


def test_pasted_links_make_problems_with_no_topic_and_skip_other_lines(vault):
    r = sheets.import_sheet(vault, LINKS, "dsa")
    assert (r.added, r.problems_created) == (2, 2)
    assert vault.read("problem", "codeforces-4-a").fields["platform"] == "codeforces"
    assert "## Steps\n- [ ] [[leetcode-two-sum]] two sum" in vault.read("track", "dsa").body


def test_a_second_import_adds_nothing_duplicates_nothing_and_never_unticks(vault):
    sheets.import_sheet(vault, CSV, "dsa")
    vault.check_item("track", "dsa", "Arrays", "[[leetcode-two-sum]]")
    before = vault.read("track", "dsa").body
    r = sheets.import_sheet(vault, CSV, "dsa")
    assert (r.added, r.already, r.problems_created, r.track_created) == (0, 3, 0, False)
    assert vault.read("track", "dsa").body == before and "- [x] [[leetcode-two-sum]]" in before
    more = CSV + "Word Ladder,https://leetcode.com/problems/word-ladder/,Graphs,Hard\n"
    r = sheets.import_sheet(vault, more, "dsa")
    assert (r.added, r.already) == (1, 3)
    body = vault.read("track", "dsa").body
    assert body.index("[[leetcode-course-schedule]]") < body.index("[[leetcode-word-ladder]]")
    assert body.count("[[leetcode-two-sum]]") == 1


def test_a_problem_page_that_has_the_link_is_reused_and_a_taken_id_gets_a_number(vault):
    vault.create_note(
        "problem", "lc-1", {"title": "Two Sum", "url": "https://leetcode.com/problems/two-sum"}, ""
    )
    vault.create_note("concept", "leetcode-3sum-again", {"title": "x"}, "")
    r = sheets.import_sheet(vault, CSV, "dsa")
    assert (r.added, r.problems_created) == (3, 2)
    assert "[[lc-1]] Two Sum" in vault.read("track", "dsa").body
    assert vault.read("problem", "leetcode-3sum-again-2").fields["title"] == "3Sum, again"


def test_text_is_made_plain_and_a_bad_track_id_is_refused(vault):
    text = "## [Evil](x) ## topic\n- [A [b] title](https://x.com/problems/a-b)\n"
    sheets.import_sheet(vault, text, "t1")
    body = vault.read("track", "t1").body
    assert "(Evil)" in body and "[A" not in body and body.count("[[") == 1
    with pytest.raises(Exception, match="not a page id"):
        sheets.import_sheet(vault, CSV, "Bad Id")


def test_the_dashboard_phase_carries_the_sheets_progress(vault):
    sheets.import_sheet(vault, CSV, "dsa", title="DSA sheet")
    vault.check_item("track", "dsa", "Arrays", "[[leetcode-two-sum]]")
    vault.set_field("problem", "leetcode-3sum-again", "status", "solved")
    vault.create_note(
        "track",
        "plain",
        {"title": "Plain", "status": "active", "path": "other"},
        "## Steps\n- [ ] read\n",
    )
    rows = {r["id"]: r for r in dashboard.build_data(vault, now=NOW)["paths"]}
    sheet = rows["placement"]["phases"][0]["sheet"]
    assert sheet == {
        "done": 2,
        "total": 3,
        "topics": [
            {"topic": "Arrays", "done": 2, "total": 2},
            {"topic": "Graphs", "done": 0, "total": 1},
        ],
    }
    assert rows["other"]["phases"][0]["sheet"] is None


def test_the_cli_prints_counts_and_json_and_refuses_a_missing_file(vault, tmp_path):
    f = tmp_path / "list.csv"
    f.write_text(CSV, encoding="utf-8")
    args = ["sheet", "import", str(f), "--track", "dsa", "--vault", str(vault.root)]
    out = runner.invoke(app, args)
    assert out.exit_code == 0 and "dsa: 3 added, 0 already there, 3 new problem pages" in out.output
    again = runner.invoke(app, [*args, "--json"])
    assert json.loads(again.stdout) == {
        "track": "dsa",
        "track_created": False,
        "added": 0,
        "already": 3,
        "problems_created": 0,
        "skipped": [],
    }
    missing = runner.invoke(
        app,
        ["sheet", "import", str(tmp_path / "nope"), "--track", "dsa", "--vault", str(vault.root)],
    )
    assert missing.exit_code == 1 and "Cannot read" in missing.output
