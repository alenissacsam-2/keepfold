"""`Vault.transaction` (B3-058): several pages land together or not at all, after an error and
after a crash, and the multi-page operations (relink, catalog merge and friends) use it."""

import itertools
import json
import os
import shutil
from pathlib import Path

import pytest

from keepfold import relink
from keepfold.catalog import Catalog
from keepfold.vault import Vault, VaultError
from keepfold.vault.txn import TXN_DIR

FIXTURE = Path(__file__).parent / "fixtures" / "vault_mini"


def snapshot(root: Path) -> dict[str, bytes]:
    """Every file of the vault but git's and `.keepfold/`'s, by path."""
    skip = {".git", ".keepfold"}
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in root.rglob("*")
        if p.is_file() and not skip & set(p.relative_to(root).parts)
    }


def every_write_failure(monkeypatch, root: Path, op, at_least: int, step: int = 1) -> None:
    """Run `op` with its k-th page write failing, for k = 1, 2, ... until `op` finishes: each
    failure must leave the vault as it was (every `step`-th k, for a long `op`). `op` must write
    more than `at_least` pages."""
    before, real = snapshot(root), Vault._atomic_write
    for k in itertools.count(1, step):
        calls = []

        def failing(self, path, text, expect=None, calls=calls, k=k):
            calls.append(path)
            if len(calls) == k:
                raise VaultError("vault_locked", "injected")
            return real(self, path, text, expect)

        monkeypatch.setattr(Vault, "_atomic_write", failing)
        try:
            op()
        except VaultError as e:
            assert e.code == "vault_locked", e
            assert snapshot(root) == before, f"write {k} left the vault half changed"
            assert not (root / TXN_DIR).exists()
        else:
            break
    monkeypatch.setattr(Vault, "_atomic_write", real)
    assert k > at_least, f"only {k - 1} page writes"
    assert snapshot(root) != before


@pytest.fixture
def vault(tmp_path):
    root = tmp_path / "vault"
    shutil.copytree(FIXTURE, root)
    return Vault(root)


def three_changes(v: Vault, fail: bool = False) -> None:
    """Edit a page, create one, remove one; then raise when `fail`."""
    with v.transaction():
        v.write_text(v.root / "inbox.md", "# Inbox\n\nchanged\n")
        v.create_note("note", "fresh", {"title": "Fresh"}, "# Fresh\n")
        v.remove(v.path_for("concept", "two-pointers"))
        if fail:
            raise RuntimeError("boom")


def test_commit_lands_every_page_and_leaves_no_journal(vault):
    before = snapshot(vault.root)
    three_changes(vault)
    after = snapshot(vault.root)
    assert after["inbox.md"] == b"# Inbox\n\nchanged\n"
    assert "notes/fresh.md" in after and "concepts/two-pointers.md" not in after
    assert set(before) - set(after) == {"concepts/two-pointers.md"}
    assert not (vault.root / TXN_DIR).exists()


def test_an_error_restores_changed_created_and_removed_pages(vault):
    before = snapshot(vault.root)
    inbox = vault.root / "inbox.md"
    mtime = inbox.stat().st_mtime_ns
    with pytest.raises(RuntimeError):
        three_changes(vault, fail=True)
    assert snapshot(vault.root) == before
    assert inbox.stat().st_mtime_ns == mtime  # a restored page keeps its date
    assert not (vault.root / TXN_DIR).exists()


def test_a_transaction_inside_another_joins_it(vault):
    before = snapshot(vault.root)
    with pytest.raises(RuntimeError), vault.transaction():
        three_changes(vault)  # its own commit waits for the outer one
        assert (vault.root / TXN_DIR).exists()
        raise RuntimeError("boom")
    assert snapshot(vault.root) == before


def test_a_crash_is_undone_by_the_next_lock(vault, monkeypatch):
    before = snapshot(vault.root)
    monkeypatch.setattr(Vault, "_roll_back", lambda self: None)  # the process died instead
    with pytest.raises(RuntimeError):
        three_changes(vault, fail=True)
    monkeypatch.undo()
    assert snapshot(vault.root) != before and (vault.root / TXN_DIR).exists()
    with Vault(vault.root).lock():  # any later open of the vault
        pass
    assert snapshot(vault.root) == before
    assert not (vault.root / TXN_DIR).exists()


def test_a_torn_last_journal_line_is_skipped(vault, monkeypatch):
    before = snapshot(vault.root)
    monkeypatch.setattr(Vault, "_roll_back", lambda self: None)
    with pytest.raises(RuntimeError):
        three_changes(vault, fail=True)
    monkeypatch.undo()
    with open(vault.root / TXN_DIR / "journal.jsonl", "ab") as f:
        f.write(b'{"p": "inbox.md", "b"')  # the crash hit mid-line: that write never began
    with vault.lock():
        pass
    assert snapshot(vault.root) == before


def test_a_journal_line_outside_the_vault_is_not_followed(vault, tmp_path, monkeypatch):
    """The journal comes with a synced vault: a `..` or absolute path or a non-int number is
    never opened; the sound lines are undone and the journal is set aside for doctor."""
    before = snapshot(vault.root)
    victim = tmp_path / "victim.txt"
    victim.write_text("mine", encoding="utf-8")
    monkeypatch.setattr(Vault, "_roll_back", lambda self: None)
    with pytest.raises(RuntimeError):
        three_changes(vault, fail=True)
    monkeypatch.undo()
    with open(vault.root / TXN_DIR / "journal.jsonl", "ab") as f:
        for p in ("../victim.txt", str(victim), ["x"]):
            f.write(json.dumps({"p": p, "b": None}).encode() + b"\n")
        f.write(json.dumps({"p": "inbox.md", "b": "../../x", "m": 1}).encode() + b"\n")
    with vault.lock():
        pass
    with vault.lock():
        pass
    assert snapshot(vault.root) == before and victim.read_text(encoding="utf-8") == "mine"
    assert len(list((vault.root / ".keepfold").glob("journal.jsonl.damaged-*"))) == 1


def test_a_failed_rollback_keeps_the_journal_for_the_next_lock(vault, monkeypatch):
    before = snapshot(vault.root)
    real = Vault._roll_back

    def broken(self):
        raise OSError("disk gone")

    monkeypatch.setattr(Vault, "_roll_back", broken)
    with pytest.raises(OSError):
        three_changes(vault, fail=True)
    monkeypatch.setattr(Vault, "_roll_back", real)
    with vault.lock():
        pass
    assert snapshot(vault.root) == before


def test_a_page_still_held_by_a_killed_writer_is_restored_anyway(vault, monkeypatch):
    """Windows: the crashed writer's handle can block one read of the page while it is rolled
    back; the roll back restores it all the same instead of failing the next lock."""
    before = snapshot(vault.root)
    real_read, real_roll, rolling, held = Path.read_bytes, Vault._roll_back, [], []

    def busy(self):
        if rolling and self.suffix == ".md" and TXN_DIR not in self.parts and not held:
            held.append(self)
            raise PermissionError(13, "held by a killed writer")
        return real_read(self)

    def roll(self):
        rolling.append(1)
        try:
            real_roll(self)
        finally:
            rolling.clear()

    monkeypatch.setattr(Path, "read_bytes", busy)
    monkeypatch.setattr(Vault, "_roll_back", roll)
    with pytest.raises(RuntimeError):
        three_changes(vault, fail=True)
    monkeypatch.undo()
    assert held and snapshot(vault.root) == before


# ---- the operations that write several pages ----------------------------------------------


def test_relink_apply_is_all_or_none(tmp_path, monkeypatch):
    from test_relink import _vault

    v = _vault(tmp_path)
    every_write_failure(monkeypatch, tmp_path, lambda: relink.run(v, dry_run=False), 3)


def _catalog_op(name):
    return lambda c: {
        "merge": lambda: c.merge("arrays-basics", "two-pointers"),
        "move": lambda: c.move("two-pointers", "other-area"),
        "retitle": lambda: c.retitle("two-pointers", "Two pointer scans"),
        "retire": lambda: c.retire("arrays-basics"),
        "alias": lambda: c.alias("two-pointers", "tp"),
    }[name]()


@pytest.mark.parametrize("name", ["merge", "move", "retitle", "retire", "alias"])
def test_catalog_edits_are_all_or_none(vault, monkeypatch, name):
    """catalog.yaml and the concept pages change together (a half merge made `sync` bring the
    merged concept back from its page)."""
    Catalog.load(vault).add("area", "Other area", parent="dsa")  # a place for `move`
    every_write_failure(monkeypatch, vault.root, lambda: _catalog_op(name)(Catalog.load(vault)), 1)


def test_add_with_a_raw_copy_is_all_or_none(vault, monkeypatch):
    from keepfold.tools.add import AddTools

    host = type("Host", (), {"vault": vault})()

    def op():
        AddTools._store_note(host, "note", "kept", {"title": "Kept"}, "# Kept\n", "raw words\n")

    every_write_failure(monkeypatch, vault.root, op, 1)


def test_the_saved_files_are_removed_even_if_one_stays_held_a_moment(vault, monkeypatch):
    """Found by the kill test (tests/test_vault_kill.py): right after a killed writer, Windows
    sometimes kept a file of `.keepfold/txn` held, so one rmtree left the folder."""
    real, calls = shutil.rmtree, []

    def held(path, ignore_errors=False):
        calls.append(path)
        if len(calls) < 3:
            return  # the folder stays
        real(path, ignore_errors=ignore_errors)

    monkeypatch.setattr(shutil, "rmtree", held)
    three_changes(vault)
    assert len(calls) == 3
    assert not (vault.root / TXN_DIR).exists()


def test_a_journal_line_without_b_is_unsound_not_a_wedge(vault):
    """`{"p": ...}` alone once passed `_sound` and made `_roll_back` raise KeyError on every open:
    it is set aside like any other line that is not ours, and the vault opens."""
    before = snapshot(vault.root)
    (vault.root / TXN_DIR).mkdir(parents=True)
    (vault.root / TXN_DIR / "journal.jsonl").write_text('{"p":"inbox.md"}\n', encoding="utf-8")
    with vault.lock():
        pass
    assert not (vault.root / TXN_DIR).exists() and snapshot(vault.root) == before
    assert len(list((vault.root / ".keepfold").glob("journal.jsonl.damaged-*"))) == 1


@pytest.mark.parametrize(
    "line",
    [
        {"p": "inbox.md", "b": 999, "m": 1},
        {"p": "inbox.md", "b": -1, "m": 1},
        {"p": "inbox.md", "b": 0, "m": 1},
        {"p": "inbox.md", "b": True, "m": 1},
        {"p": "inbox.md", "b": 1, "m": -(1 << 70)},
        {"p": "inbox.md", "b": 1, "m": 1 << 70},
    ],
)
def test_a_journal_line_with_a_field_out_of_range_is_unsound_not_a_wedge(vault, line):
    """`b` 999 passed `_sound` (an int) though no such copy exists: `_roll_back` raised on every
    open. Every field it uses is checked, and the line is set aside."""
    before = snapshot(vault.root)
    (vault.root / TXN_DIR).mkdir(parents=True)
    (vault.root / TXN_DIR / "1.bin").write_bytes(b"x")
    (vault.root / TXN_DIR / "journal.jsonl").write_text(json.dumps(line) + "\n", encoding="utf-8")
    with vault.lock():
        pass
    assert not (vault.root / TXN_DIR).exists() and snapshot(vault.root) == before
    assert len(list((vault.root / ".keepfold").glob("journal.jsonl.damaged-*"))) == 1


@pytest.mark.parametrize("b", [None, 1])
def test_a_journal_line_naming_a_folder_is_unsound_not_a_wedge(vault, b):
    """SECREV7 M2: `{"p": "notes", "b": null}` passed `_sound`, and `_roll_back` could not remove
    the folder on any lock: the vault stayed wedged. A folder, or a file as a parent, is no
    page: the line is set aside."""
    (vault.root / "notes").mkdir(exist_ok=True)
    (vault.root / "inbox.md").write_text("x", encoding="utf-8")
    before = snapshot(vault.root)
    (vault.root / TXN_DIR).mkdir(parents=True)
    (vault.root / TXN_DIR / "1.bin").write_bytes(b"x")
    lines = [{"p": "notes", "b": b, "m": 1 if b else None}, {"p": "inbox.md/a.md", "b": None}]
    (vault.root / TXN_DIR / "journal.jsonl").write_text(
        "".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8"
    )
    with vault.lock():
        pass
    assert not (vault.root / TXN_DIR).exists() and snapshot(vault.root) == before
    assert (vault.root / "notes").is_dir()
    assert len(list((vault.root / ".keepfold").glob("journal.jsonl.damaged-*"))) == 1


def test_a_page_dated_before_1970_is_restored(vault):
    """SECREV7 L2: a negative saved date was unsound, so the half-written page stayed."""
    page = vault.root / "inbox.md"
    page.write_text("old", encoding="utf-8")
    os.utime(page, ns=(-5_000_000_000, -5_000_000_000))
    before = page.stat().st_mtime_ns
    with pytest.raises(RuntimeError), vault.transaction():
        vault._atomic_write(page, "new")
        raise RuntimeError("crash")
    assert page.read_text(encoding="utf-8") == "old"
    assert page.stat().st_mtime_ns == before


def test_a_journal_copy_that_is_a_link_is_not_followed(vault, tmp_path):
    """SECREV7 L6: `1.bin` as a link to a file outside the vault was written into the page."""
    secret = tmp_path / "secret.txt"
    secret.write_text("secret", encoding="utf-8")
    (vault.root / TXN_DIR).mkdir(parents=True)
    try:
        (vault.root / TXN_DIR / "1.bin").symlink_to(secret)
    except OSError:
        pytest.skip("no symlink right here")
    (vault.root / "notes").mkdir(exist_ok=True)
    (vault.root / "notes" / "a.md").write_text("mine", encoding="utf-8")
    line = {"p": "notes/a.md", "b": 1, "m": 0}
    (vault.root / TXN_DIR / "journal.jsonl").write_text(json.dumps(line) + "\n", encoding="utf-8")
    with vault.lock():
        pass
    assert (vault.root / "notes" / "a.md").read_text(encoding="utf-8") == "mine"
