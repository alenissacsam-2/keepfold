"""`keepfold verify-forgotten`: a read-only scan for a string, in every form, over the vault and the
app home. The canaries are made up; no test touches a real vault or home."""

import builtins
import gzip
import json
import os
import sqlite3
import tempfile
import unicodedata
import zipfile
from pathlib import Path

import pytest
from conftest import git, note
from typer.testing import CliRunner

from keepfold import brain_proto, forget, people, verify_forgotten
from keepfold.cli import app
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")
LATIN = "Farah Siddiqui"
DEVA = "रमेश शर्मा"


def _app_home() -> Path:
    return brain_proto.home()


@pytest.fixture
def vault(tmp_path):
    r = tmp_path / "vault"
    (r / ".keepfold" / "browse").mkdir(parents=True)
    (r / "events" / "2026" / "12").mkdir(parents=True)
    (r / "notes").mkdir()
    (r / "notes" / "clean.md").write_text("nothing to see here\n", encoding="utf-8")
    return r


def by_path(report):
    return {(h["place"], h["path"], h["form"]): h for h in report["found"]}


def run_cli(*args, text=None, **kw):
    r = CliRunner().invoke(app, ["verify-forgotten", *args], input=text, **kw)
    err = getattr(r, "stderr", "") if r.stderr_bytes is not None else ""
    return r, r.output + err


def fts_db(path, text, keep_open=False):
    con = sqlite3.connect(path)
    con.execute("pragma journal_mode=wal")
    if keep_open:
        con.execute("pragma wal_autocheckpoint=0")
    con.execute("create virtual table t using fts5(body, content='')")
    con.execute("insert into t(rowid, body) values (1, ?)", (text,))
    con.commit()
    if not keep_open:
        con.close()
    return con


@pytest.mark.parametrize("canary", [LATIN, DEVA])
def test_each_plant_is_found_in_its_form(vault, canary):
    (vault / "notes" / "page.md").write_text(f"met {canary} today\n", encoding="utf-8")
    side = sqlite3.connect(vault / ".keepfold" / "side.sqlite")
    side.execute("create table x(v text)")
    side.execute("insert into x values (?)", (f"hello {canary}",))
    side.commit()
    side.close()
    (vault / "u16.txt").write_bytes(canary.encode("utf-16-le"))
    (vault / "u16be.txt").write_bytes(canary.encode("utf-16-be"))
    (vault / "events" / "2026" / "12" / "e.jsonl").write_text(
        json.dumps({"q": f'say "{canary}" \\ ok'}) + "\n", encoding="utf-8"
    )
    with zipfile.ZipFile(vault / ".keepfold" / "browse" / "b.zip", "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("page/one.md", f"inside {canary}")
    (vault / ".keepfold" / "old.jsonl.gz").write_bytes(gzip.compress(f"zipped {canary}".encode()))
    (vault / ".git").mkdir()
    (vault / ".git" / "obj").write_text(canary, encoding="utf-8")  # git history is out of scope

    got = by_path(verify_forgotten.verify(vault, canary, _app_home()))

    assert ("vault", "notes/page.md", "utf-8") in got
    assert ("vault", ".keepfold/side.sqlite", "utf-8") in got
    assert ("vault", "u16.txt", "utf-16le") in got
    assert ("vault", "u16be.txt", "utf-16be") in got
    json_hit = next(h for k, h in got.items() if k[1] == "events/2026/12/e.jsonl")
    assert json_hit["form"] == ("utf-8" if canary.isascii() else "json") and json_hit["count"] == 1
    assert ("vault", ".keepfold/browse/b.zip::page/one.md", "utf-8") in got
    assert ("vault", ".keepfold/old.jsonl.gz", "utf-8") in got
    assert not [k for k in got if ".git" in k[1].split("/")]
    assert not [k for k in got if k[1] == "notes/clean.md"]
    assert all(h["offsets"] and h["count"] >= 1 for h in got.values())


def test_the_plain_json_form_is_ascii_escaped_for_non_ascii(vault):
    (vault / "e.jsonl").write_text(json.dumps(DEVA) + "\n", encoding="utf-8")  # र...
    assert b"\\u0930" in (vault / "e.jsonl").read_bytes()
    got = verify_forgotten.verify(vault, DEVA, _app_home())["found"]
    assert [(h["path"], h["form"]) for h in got] == [("e.jsonl", "json")]


def test_json_escaped_quote_and_backslash(vault):
    tricky = 'Ann "Ace" O\\Brien'
    (vault / "e.jsonl").write_text(json.dumps({"q": tricky}) + "\n", encoding="utf-8")
    assert '\\"Ace\\"' in (vault / "e.jsonl").read_text(encoding="utf-8")
    got = verify_forgotten.verify(vault, tricky, _app_home())["found"]
    assert [(h["path"], h["form"]) for h in got] == [("e.jsonl", "json")]


def test_ascii_case_and_unicode_normal_forms(vault):
    (vault / "caps.md").write_text("FARAH SIDDIQUI\n", encoding="utf-8")
    (vault / "nfd.md").write_text(unicodedata.normalize("NFD", "Zoë Müller"), encoding="utf-8")
    assert [h["path"] for h in verify_forgotten.verify(vault, LATIN, _app_home())["found"]] == [
        "caps.md"
    ]
    got = verify_forgotten.verify(vault, unicodedata.normalize("NFC", "Zoë Müller"), _app_home())[
        "found"
    ]
    assert [(h["path"], h["form"]) for h in got] == [("nfd.md", "utf-8 NFD")]


def test_a_match_split_across_chunks_is_found_once(vault, monkeypatch):
    monkeypatch.setattr(verify_forgotten, "CHUNK", 64)
    for n in (60, 61, 62, 63, 64, 100):
        (vault / "big.md").write_bytes(b"x" * n + LATIN.encode() + b"y" * 70)
        got = verify_forgotten.verify(vault, LATIN, _app_home())["found"]
        assert [(h["count"], h["offsets"]) for h in got] == [(1, [n])]


def test_the_fts_index_is_queried_on_a_copy_and_the_copy_is_deleted(vault, monkeypatch):
    fts_db(vault / ".keepfold" / "index.db", f"met {LATIN}")
    made = []
    real = tempfile.mkdtemp
    monkeypatch.setattr(tempfile, "mkdtemp", lambda *a, **k: made.append(real(*a, **k)) or made[-1])

    rep = verify_forgotten.verify(vault, LATIN, _app_home())

    assert [(t["path"], t["table"]) for t in rep["index_terms"]] == [(".keepfold/index.db", "t")]
    assert made and not any(os.path.exists(d) for d in made)
    assert verify_forgotten.verify(vault, "Nobody Here", _app_home())["index_terms"] == []


def test_the_fts_copy_includes_the_wal(vault):
    con = fts_db(vault / ".keepfold" / "index.db", f"met {LATIN}", keep_open=True)
    try:
        assert (vault / ".keepfold" / "index.db-wal").stat().st_size > 0
        rep = verify_forgotten.verify(vault, LATIN, _app_home())
    finally:
        con.close()
    assert [t["table"] for t in rep["index_terms"]] == ["t"]


def test_a_one_word_string_is_still_an_index_term_copy(vault):
    fts_db(vault / ".keepfold" / "index.db", f"met {LATIN}")
    rep = verify_forgotten.verify(vault, "Siddiqui", _app_home())
    assert [(t["table"], t["phrase"]) for t in rep["index_terms"]] == [("t", False)]
    assert rep["exit"] == 1


def _words_in_other_pages(vault):
    """Every word of 'quick fox' is in the notes and the index, but never the phrase."""
    (vault / "notes" / "a.md").write_text("the quick brown dog\n", encoding="utf-8")
    (vault / "notes" / "b.md").write_text("a lazy fox jumps\n", encoding="utf-8")
    con = sqlite3.connect(vault / ".keepfold" / "index.db")
    con.execute("create virtual table t using fts5(body, content='')")
    con.execute("insert into t(rowid, body) values (1, 'quick brown dog')")
    con.execute("insert into t(rowid, body) values (2, 'lazy fox jumps')")
    con.commit()
    con.close()


def test_a_forgotten_phrase_whose_words_sit_in_other_pages_is_not_a_copy(vault):
    _words_in_other_pages(vault)
    rep = verify_forgotten.verify(vault, "quick fox", _app_home())
    assert rep["found"] == [] and rep["index_terms"] == [] and rep["exit"] == 0


def test_the_phrase_still_in_one_page_is_a_copy_and_the_place_is_named(vault):
    _words_in_other_pages(vault)
    (vault / "notes" / "c.md").write_text("met quick fox today\n", encoding="utf-8")
    rep = verify_forgotten.verify(vault, "quick fox", _app_home())
    assert [(h["path"], h["form"]) for h in rep["found"]] == [("notes/c.md", "utf-8")]
    assert rep["exit"] == 1
    r, out = run_cli("--vault", str(vault), text="quick fox\n")
    assert r.exit_code == 1, out
    assert "notes/c.md" in out and "quick fox" not in out


def test_the_phrase_in_the_index_alone_is_a_copy(vault):
    _words_in_other_pages(vault)
    con = sqlite3.connect(vault / ".keepfold" / "index.db")
    con.execute("insert into t(rowid, body) values (3, 'quick fox')")
    con.commit()
    con.close()
    rep = verify_forgotten.verify(vault, "quick fox", _app_home())
    assert [(t["table"], t["phrase"]) for t in rep["index_terms"]] == [("t", True)]
    assert rep["exit"] == 1


def test_the_scan_changes_nothing_and_makes_no_sidecar(vault):
    fts_db(vault / ".keepfold" / "index.db", f"met {LATIN}")
    (vault / "notes" / "p.md").write_text(LATIN, encoding="utf-8")

    def tree():
        return sorted(
            (p.relative_to(vault).as_posix(), p.stat().st_size, p.stat().st_mtime_ns)
            for p in vault.rglob("*")
            if p.is_file()
        )

    before = tree()
    verify_forgotten.verify(vault, LATIN, _app_home())
    assert tree() == before
    assert not [p for p in vault.rglob("*") if p.name.endswith(("-wal", "-shm", "-journal"))]


def test_no_file_is_opened_for_writing(vault, monkeypatch):
    (vault / "p.md").write_text(LATIN, encoding="utf-8")
    modes = []
    real = builtins.open
    monkeypatch.setattr(
        builtins,
        "open",
        lambda f, mode="r", *a, **k: (modes.append(mode), real(f, mode, *a, **k))[1],
    )
    verify_forgotten.verify(vault, LATIN, _app_home())
    assert modes and set(modes) == {"rb"}


def test_the_app_home_is_scanned_but_models_and_gpu_are_skipped(vault):
    home = _app_home()
    (home / "models").mkdir(parents=True)
    (home / "gpu").mkdir()
    (home / "models" / "m.bin").write_text(LATIN, encoding="utf-8")
    (home / "gpu" / "g.bin").write_text(LATIN, encoding="utf-8")
    (home / "claude-chat").mkdir()
    (home / "claude-chat" / "c.jsonl").write_text(LATIN, encoding="utf-8")

    rep = verify_forgotten.verify(vault, LATIN, home)

    assert [(h["place"], h["path"]) for h in rep["found"]] == [("home", "claude-chat/c.jsonl")]
    skipped = {s["path"]: s["reason"] for s in rep["skipped"] if s["place"] == "home"}
    assert set(skipped) == {"models", "gpu"} and all(skipped.values())


def test_a_missing_home_is_said(vault, tmp_path):
    rep = verify_forgotten.verify(vault, LATIN, tmp_path / "nope")
    assert [s["place"] for s in rep["skipped"]] == ["home"]


def test_a_locked_file_and_an_encrypted_one_are_listed_not_skipped(vault, monkeypatch):
    (vault / "locked.db").write_bytes(b"data")
    (vault / "sealed.zip.age").write_bytes(b"age-encryption.org/v1\n-> scrypt abc\n")
    real = builtins.open

    def fake(f, mode="r", *a, **k):
        if Path(str(f)).name == "locked.db":
            raise PermissionError(13, "in use")
        return real(f, mode, *a, **k)

    monkeypatch.setattr(builtins, "open", fake)

    rep = verify_forgotten.verify(vault, LATIN, _app_home())

    assert {(u["path"], u["reason"]) for u in rep["unreadable"]} == {
        ("locked.db", "in use"),
        ("sealed.zip.age", "encrypted"),
    }
    assert rep["exit"] == 2


def test_an_encrypted_zip_member_is_listed(vault):
    p = vault / "s.zip"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("a.txt", "x")
    raw = bytearray(p.read_bytes())  # set the encrypted flag on the local and central headers
    for sig in (b"PK\x03\x04", b"PK\x01\x02"):
        i = raw.index(sig)
        raw[i + (6 if sig == b"PK\x03\x04" else 8)] |= 1
    p.write_bytes(raw)
    rep = verify_forgotten.verify(vault, LATIN, _app_home())
    assert [(u["path"], u["reason"]) for u in rep["unreadable"]] == [("s.zip::a.txt", "encrypted")]


def test_exit_codes(vault):
    assert verify_forgotten.verify(vault, LATIN, _app_home())["exit"] == 0
    (vault / "p.md").write_text(LATIN, encoding="utf-8")
    assert verify_forgotten.verify(vault, LATIN, _app_home())["exit"] == 1


def test_a_file_name_that_holds_the_string_is_found_and_masked(vault):
    (vault / "notes" / f"{LATIN}.md").write_text("x", encoding="utf-8")
    rep = verify_forgotten.verify(vault, LATIN, _app_home())
    assert [(h["form"], h["path"]) for h in rep["found"]] == [("file name", "notes/[match].md")]
    assert LATIN.lower() not in json.dumps(rep, ensure_ascii=False).lower()


# ---- the CLI ----------------------------------------------------------------------------------


def test_cli_reads_the_hidden_prompt_and_exits_1_on_a_copy(vault):
    (vault / "notes" / "p.md").write_text(LATIN, encoding="utf-8")
    r, out = run_cli("--vault", str(vault), text=LATIN + "\n")
    assert r.exit_code == 1, out
    assert "notes/p.md" in out and "utf-8" in out
    assert f"{len(LATIN)} characters" in out
    assert "Not scanned" in out and "Git history" in out


def test_cli_clean_says_no_copy_in_these_places_and_never_forgotten_everywhere(vault):
    r, out = run_cli("--stdin", "--vault", str(vault), text=LATIN + "\n")
    assert r.exit_code == 0, out
    assert "No copy of this string in these places" in out
    assert "forgotten everywhere" not in out.replace("not scanned", "")
    for gap in ("Git history", "OS backups", "cloud-sync", "AI apps", "pagefile", "freed disk"):
        assert gap.lower() in out.lower()


def test_cli_stdin_strips_one_trailing_newline_only(vault):
    (vault / "p.md").write_bytes(b"ab cd")  # exact bytes: write_text is CRLF on Windows
    assert run_cli("--stdin", "--vault", str(vault), text="ab cd\r\n")[0].exit_code == 1
    assert run_cli("--stdin", "--vault", str(vault), text="ab cd\n\n")[0].exit_code == 0


def test_cli_json_report(vault):
    (vault / "p.md").write_text(DEVA, encoding="utf-8")
    r, out = run_cli("--stdin", "--json", "--vault", str(vault), text=DEVA + "\n")
    data = json.loads(r.stdout)
    assert r.exit_code == data["exit"] == 1
    assert data["length"] == len(DEVA)
    assert [(h["path"], h["form"]) for h in data["found"]] == [("p.md", "utf-8")]
    assert {"unreadable", "skipped", "index_terms", "not_scanned"} <= set(data)


@pytest.mark.parametrize("canary", [LATIN, DEVA])
def test_no_stream_ever_holds_the_string(vault, canary):
    (vault / "notes" / f"{canary}.md").write_text(canary, encoding="utf-8")
    (vault / "u16.txt").write_bytes(canary.encode("utf-16-le"))
    fts_db(vault / ".keepfold" / "index.db", canary)
    (vault / "sealed.age").write_bytes(b"age-encryption.org/v1\n")
    for args in (["--stdin"], ["--stdin", "--json"]):
        r, out = run_cli(*args, "--vault", str(vault), text=canary + "\n")
        assert r.exit_code == 1
        assert canary.lower() not in out.lower() and canary not in r.output
        for word in canary.split():
            assert word.lower() not in out.lower()
    r, out = run_cli("--vault", str(vault), text=canary + "\n")  # the hidden prompt
    assert canary not in out and r.exit_code == 1


def test_an_unexpected_crash_does_not_print_the_string(vault, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError(f"bad {LATIN}")

    monkeypatch.setattr(verify_forgotten, "verify", boom)
    r, out = run_cli("--stdin", "--vault", str(vault), text=LATIN + "\n")
    assert r.exit_code == 2 and LATIN not in out and "RuntimeError" in out


def test_argv_input_is_refused(vault):
    r, out = run_cli("--vault", str(vault), LATIN)
    assert r.exit_code == 3 and LATIN not in out and "command line" in out
    r, out = run_cli("--vault", str(vault), "--stdin", LATIN, text="zzzz\n")
    assert r.exit_code == 3 and LATIN not in out


@pytest.mark.parametrize("text", ["", "abc", "ab\n", "रमे\n"])
def test_short_strings_are_refused(vault, text):
    r, out = run_cli("--stdin", "--vault", str(vault), text=text)
    assert r.exit_code == 3 and "at least 4 characters" in out


def test_help_documents_the_exit_codes():
    out = CliRunner().invoke(app, ["verify-forgotten", "--help"]).output
    for word in ("Exit 0", "1", "2", "--stdin", "--json"):
        assert word in out


def test_cli_a_permission_error_gives_exit_2_and_is_listed(vault, monkeypatch):
    (vault / "locked.db").write_bytes(b"data")
    real = builtins.open

    def fake(f, mode="r", *a, **k):
        if Path(str(f)).name == "locked.db":
            raise PermissionError(13, "in use")
        return real(f, mode, *a, **k)

    monkeypatch.setattr(builtins, "open", fake)
    r, out = run_cli("--stdin", "--vault", str(vault), text=LATIN + "\n")
    assert r.exit_code == 2, out
    assert "could not read: in use" in out and "locked.db" in out
    assert "No copy of this string in these places" not in out


# ---- against the real forget ------------------------------------------------------------------


def test_the_scan_matches_what_forget_says_it_left(root, home):
    v = Vault(root)
    people.add(v, LATIN, {"relation": "friend"})
    note(root, "notes/mine.md", "id: mine\ntitle: Mine\n", f"I once met {LATIN} at a fair.")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "people")
    before = verify_forgotten.verify(root, LATIN, home / ".keepfold")
    assert before["exit"] == 1 and any(h["path"].startswith("people/") for h in before["found"])

    receipt = forget.forget(Vault(root), "people/farah-siddiqui")

    after = verify_forgotten.verify(root, LATIN, home / ".keepfold")
    said = " ".join(receipt["left"])
    assert "Your own pages that still mention it" in said
    # exactly the places the receipt names: the owner's own page, nothing else
    # the owner's own page, which the receipt names, and the search copy of that page
    assert {h["path"] for h in after["found"]} <= {"notes/mine.md", ".keepfold/index.db"}
    assert "notes/mine.md" in {h["path"] for h in after["found"]} and "notes/mine.md" in said


def test_a_forget_with_nothing_left_scans_clean(root, home):
    people.add(Vault(root), LATIN, {"relation": "friend"})
    git(root, "add", "-A")
    git(root, "commit", "-qm", "people")
    assert verify_forgotten.verify(root, LATIN, home / ".keepfold")["exit"] == 1

    receipt = forget.forget(Vault(root), "people/farah-siddiqui")

    after = verify_forgotten.verify(root, LATIN, home / ".keepfold")
    assert "Your own pages that still mention it" not in " ".join(receipt["left"])
    assert after["found"] == [] and after["index_terms"] == [] and after["exit"] == 0, after
