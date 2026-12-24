"""Import cursors (importers.cursor): a cancelled run goes on where it stopped, a rerun reads
nothing it already imported (and says so in under a second), a deleted page comes back, and
Anki and the folder import skip what is unchanged."""

import time

import pytest

from keepfold import anki, importers, more_sources, sources
from keepfold.vault import Vault

L = sources.Audience.CLOUD


def _words(n: int) -> str:
    return " ".join(f"word{n}x{i}" for i in range(40))  # past the quality gate's floor


def _src(parsed: list, count: int = 5) -> sources.Source:
    cur = importers.Cursor()

    def items():
        for n in range(count):
            if cur.same(f"k{n}", "v1"):
                yield cur.UNCHANGED
                continue
            parsed.append(n)
            yield sources.Item(f"Item {n}", "2026-12-01", _words(n), mark=(f"k{n}", "v1"))

    return sources.Source("cursory", "Cursory", "file", items, cursor=cur)


def test_a_cancelled_run_resumes_and_a_rerun_is_a_no_op(root_plain, monkeypatch):
    v = Vault(root_plain)
    real, made = Vault.create_note, []

    def cancel_at_third(self, *a, **kw):
        if len(made) == 2:
            raise KeyboardInterrupt
        made.append(a[1])
        return real(self, *a, **kw)

    parsed: list = []
    with monkeypatch.context() as m:
        m.setattr(Vault, "create_note", cancel_at_third)
        with pytest.raises(KeyboardInterrupt):
            sources.run(v, _src(parsed), L)
    assert len(made) == 2
    parsed.clear()
    r = sources.run(v, _src(parsed), L)
    assert parsed == [2, 3, 4]  # items 0 and 1 are not read again
    assert (r["imported"], r["duplicate"]) == (3, 2)
    parsed.clear()
    t0 = time.perf_counter()
    r = sources.run(v, _src(parsed), L)
    assert time.perf_counter() - t0 < 1 and parsed == []
    assert (r["imported"], r["duplicate"], r["read"]) == (0, 5, 5)
    assert len(list(sources.source_pages(v, _src([])))) == 5  # no duplicates


def test_a_deleted_page_is_imported_again(root_plain):
    v = Vault(root_plain)
    sources.run(v, _src([]), L)
    (root_plain / "resources" / "cursory-item-0.md").unlink()
    parsed: list = []
    r = sources.run(v, _src(parsed), L)
    assert parsed == [0] and r["imported"] == 1


def test_a_dry_run_leaves_the_cursor_alone(root_plain):
    v = Vault(root_plain)
    sources.run(v, _src([]), L, dry_run=True)
    assert not (root_plain / importers.CURSORS_FILE).exists()


def test_a_changed_signature_reads_the_item_again(root_plain):
    v = Vault(root_plain)
    sources.run(v, _src([], 1), L)
    cur = importers.Cursor()
    cur.bind(v, "cursory", save=False)
    assert cur.same("k0", "v1") and not cur.same("k0", "v2") and not cur.same("k1", "v1")


def test_a_folder_of_documents_is_not_read_again(root_plain, tmp_path, monkeypatch):
    folder = tmp_path / "papers"
    folder.mkdir()
    for n in range(4):
        (folder / f"p{n}.md").write_bytes(f"# P{n}\n\n{_words(n)}\n".encode())
    v = Vault(root_plain)
    first = sources.run(v, more_sources.docs_source(folder), L)
    assert first["imported"] == 4
    calls: list = []
    real = more_sources._doc_entry
    monkeypatch.setattr(
        more_sources, "_doc_entry", lambda *a, **k: calls.append(a) or real(*a, **k)
    )
    again = sources.run(v, more_sources.docs_source(folder), L)
    assert calls == [] and (again["imported"], again["duplicate"]) == (0, 4)
    (folder / "p1.md").write_bytes(f"# P1\n\n{_words(11)} changed\n".encode())
    sources.run(v, more_sources.docs_source(folder), L)
    assert len(calls) == 1  # only the changed file


def test_an_unchanged_anki_collection_is_not_opened_again(root_plain, tmp_path, monkeypatch):
    f = tmp_path / "collection.anki2"
    f.write_bytes(b"x")
    cur = importers.Cursor()
    v = Vault(root_plain)
    monkeypatch.setattr(anki, "decks", lambda *a, **k: [])
    sources.run(v, anki.source(f, cursor=cur), L)
    monkeypatch.setattr(anki, "decks", lambda *a, **k: pytest.fail("opened again"))
    r = sources.run(v, anki.source(f, cursor=importers.Cursor()), L)
    assert r["duplicate"] == 1
    f.write_bytes(b"xy")  # Anki wrote to it
    monkeypatch.setattr(anki, "decks", lambda *a, **k: [])
    assert sources.run(v, anki.source(f, cursor=importers.Cursor()), L)["duplicate"] == 0
