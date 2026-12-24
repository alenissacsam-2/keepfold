"""Spreadsheets and WhatsApp chats as importers: .csv and .xlsx become private pages (made-up
files, an .xlsx built from its XML), a row that does not fit its header is left out and counted,
a chat with others keeps only the owner's lines, the owner's first-person sentences wait in
Review, and `detect` and the CLI route both."""

import io
import zipfile

import pytest
from typer.testing import CliRunner

from keepfold import importers, sources
from keepfold.cli import app
from keepfold.importers import tabular, whatsapp
from keepfold.vault import Vault, VaultError

runner = CliRunner()
L = sources.Audience.LOCAL
NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def _xlsx(sheets: dict[str, list[list]], hidden: tuple[str, ...] = ()) -> bytes:
    """A workbook: strings go to sharedStrings, numbers stay numbers."""
    shared: list[str] = []
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        book, rels = [], []
        for i, (name, rows) in enumerate(sheets.items(), 1):
            body = []
            for r, row in enumerate(rows, 1):
                cells = []
                for c, v in enumerate(row):
                    ref = f"{chr(65 + c)}{r}"
                    if isinstance(v, str):
                        shared.append(v)
                        cells.append(f'<c r="{ref}" t="s"><v>{len(shared) - 1}</v></c>')
                    else:
                        cells.append(f'<c r="{ref}"><v>{v}</v></c>')
                body.append(f'<row r="{r}">{"".join(cells)}</row>')
            z.writestr(
                f"xl/worksheets/sheet{i}.xml",
                f'<worksheet xmlns="{NS}"><sheetData>{"".join(body)}</sheetData></worksheet>',
            )
            state = ' state="hidden"' if name in hidden else ""
            book.append(f'<sheet name="{name}" sheetId="{i}"{state} r:id="rId{i}"/>')
            rels.append(f'<Relationship Id="rId{i}" Target="worksheets/sheet{i}.xml" Type="x"/>')
        z.writestr(
            "xl/workbook.xml",
            f'<workbook xmlns="{NS}" xmlns:r="{R}"><sheets>{"".join(book)}</sheets></workbook>',
        )
        z.writestr(
            "xl/_rels/workbook.xml.rels",
            f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f"{''.join(rels)}</Relationships>",
        )
        sst = "".join(f"<si><t>{s}</t></si>" for s in shared)
        z.writestr("xl/sharedStrings.xml", f'<sst xmlns="{NS}">{sst}</sst>')
    return out.getvalue()


def _page(v: Vault, stem: str) -> str:
    return (v.root / "resources" / f"{stem}.md").read_bytes().decode("utf-8")


GRADES = [
    ["Course", "Grade", "Note"],
    ["Physics", 8.5, "good"],
    ["Maths", 9, "see [x](http://e.vil)"],
]


def test_a_workbook_becomes_a_private_page_per_visible_sheet(root_plain, tmp_path):
    f = tmp_path / "grades.xlsx"
    f.write_bytes(
        _xlsx({"Sem 1": GRADES, "Sem 2": GRADES[:2], "Secret": GRADES}, hidden=("Secret",))
    )
    v = Vault(root_plain)
    r = sources.run(v, tabular.sheets_source(f), L)
    assert r["imported"] == 2 and r["private"] == 2
    page = _page(v, "sheet-grades-sem-1")
    assert "| Course | Grade | Note |" in page and "| Physics | 8.5 | good |" in page
    assert "http" not in page  # a link in a cell is plain text
    assert "private: true" in page
    assert sources.run(v, tabular.sheets_source(f), L)["duplicate"] == 2


def test_a_csv_with_misfit_rows_leaves_them_out_and_counts_them(root_plain, tmp_path):
    f = tmp_path / "plan.csv"
    f.write_bytes("Topic;Hours\nLimits;3\nSeries;4;extra;more\nShort\n".encode("utf-8-sig"))
    v = Vault(root_plain)
    r = sources.run(v, tabular.sheets_source(f), L)
    assert r["imported"] == 1 and r["reasons"][tabular.MISFIT] == 1
    page = _page(v, "sheet-plan")
    assert "| Limits | 3 |" in page and "| Short |  |" in page and "extra" not in page
    assert "2 rows." in page


def test_a_long_sheet_shows_its_first_rows_and_says_how_many_more(root_plain, tmp_path):
    f = tmp_path / "log.csv"
    f.write_bytes(("n\n" + "\n".join(str(i) for i in range(tabular.ROWS_MAX + 7))).encode())
    v = Vault(root_plain)
    sources.run(v, tabular.sheets_source(f), L)
    assert "and 7 more rows." in _page(v, "sheet-log")


@pytest.mark.parametrize(
    ("name", "data", "why"),
    [
        ("bad.csv", b"\xff\xfe\x00bad", "not UTF-8 text"),
        ("bad.xlsx", b"not a zip", "unreadable"),
        ("none.csv", b"\n\n", "empty"),
    ],
)
def test_a_file_that_is_no_sheet_is_skipped_with_its_reason(root_plain, tmp_path, name, data, why):
    (tmp_path / name).write_bytes(data)
    r = sources.run(Vault(root_plain), tabular.sheets_source(tmp_path / name), L)
    assert r["imported"] == 0 and r["reasons"][why] == 1


def test_a_folder_without_a_sheet_is_refused(tmp_path):
    (tmp_path / "a.md").write_bytes(b"hi")
    with pytest.raises(VaultError, match="no .csv, .tsv or .xlsx"):
        tabular.sheets_source(tmp_path)


CHAT = (
    "12/03/2024, 09:15 - Messages and calls are end-to-end encrypted.\n"
    "12/03/2024, 09:16 - Asha: I am studying for the GATE exam this year\n"
    "12/03/2024, 09:17 - Ravi: Do you want to meet at the library?\n"
    "12/03/2024, 09:18 - Asha: I really love physics lab sessions!\nsecond line\n"
    "13/03/2024, 10:00 - Ravi: my secret is that I like chess a lot\n"
)


def test_a_chat_with_others_keeps_only_the_owners_lines(root_plain, tmp_path):
    f = tmp_path / "WhatsApp Chat with Ravi.txt"
    f.write_bytes(CHAT.encode())
    v = Vault(root_plain)
    src = whatsapp.whatsapp_source(f, "asha")
    r = sources.run(v, src, L)
    assert r["imported"] == 2 and r["reasons"]["a system line"] == 1  # two messages of Asha's
    month = _page(v, "whatsapp-private-2024-03")
    assert "GATE exam" in month and "Ravi" not in month and "chess" not in month
    assert "library" not in month


def test_the_owners_first_person_sentences_wait_in_review(root_plain, tmp_path):
    f = tmp_path / "chat.txt"
    f.write_bytes(CHAT.encode())
    v = Vault(root_plain)
    src = whatsapp.whatsapp_source(f, "Asha")
    sources.run(v, src, L)
    assert src.staged == [
        "I am studying for the GATE exam this year",
        "I really love physics lab sessions!",
    ]
    assert whatsapp.stage(v, src.staged) == 2


def test_a_chat_with_others_needs_the_owners_name(root_plain, tmp_path):
    f = tmp_path / "chat.txt"
    f.write_bytes(CHAT.encode())
    for me in (None, "Nobody"):
        with pytest.raises(VaultError, match="--me"):
            sources.run(Vault(root_plain), whatsapp.whatsapp_source(f, me), L)


def test_a_chat_with_one_sender_is_all_the_owners(root_plain, tmp_path):
    f = tmp_path / "me.txt"
    f.write_bytes(b"12/03/2024, 09:16 - Asha: note to self about the exam date\n")
    r = sources.run(Vault(root_plain), whatsapp.whatsapp_source(f), L)
    assert r["imported"] == 1


def test_detect_tells_each_export_apart(tmp_path):
    (tmp_path / "chat").mkdir()
    (tmp_path / "chat" / "WhatsApp Chat.txt").write_bytes(CHAT.encode())
    (tmp_path / "grades.csv").write_bytes(b"a,b\n1,2\n")
    (tmp_path / "book.xlsx").write_bytes(_xlsx({"S": GRADES}))
    (tmp_path / "notes").mkdir()
    (tmp_path / "notes" / "n.md").write_bytes(b"# n\n")
    (tmp_path / "notes" / "table.csv").write_bytes(b"a,b\n1,2\n")  # Notion's databases
    assert importers.detect(tmp_path / "chat") == ["whatsapp"]
    assert importers.detect(tmp_path / "grades.csv") == ["sheets"]
    assert importers.detect(tmp_path / "book.xlsx") == ["sheets"]
    assert importers.detect(tmp_path / "notes") == ["notes"]


def test_cli_imports_a_workbook_and_a_chat(root_plain, tmp_path):
    book = tmp_path / "b.xlsx"
    book.write_bytes(_xlsx({"S": GRADES}))
    out = runner.invoke(app, ["import", str(book), "--vault", str(root_plain), "--tier", "private"])
    assert "Spreadsheet: read 1, imported 1, private 1" in out.output, out.output
    chat = tmp_path / "c.txt"
    chat.write_bytes(CHAT.encode())
    out = runner.invoke(
        app, ["import", str(chat), "--vault", str(root_plain), "--tier", "private", "--me", "Asha"]
    )
    assert "WhatsApp: read" in out.output and "2 sentences about you wait in Review" in out.output
    bad = runner.invoke(app, ["import", str(chat), "--vault", str(root_plain), "--tier", "private"])
    assert "--me" in bad.output
