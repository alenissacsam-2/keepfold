"""keepfold.logwriter: the X-ray and recall-log rows are written after the tool answers."""

import logging
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from conftest import FakeEmbed
from test_semantic import root  # noqa: F401  (test_semantic's seeded vault)

from keepfold import logwriter, recall_log, semantic, xray
from keepfold.mcp_server import Keepfold
from keepfold.vault import Vault, VaultError

pytestmark = pytest.mark.usefixtures("home")
LOGS = (xray.RING, recall_log.FILE)


def _hold_log_writes(monkeypatch, gate: threading.Event, fail: list | None = None):
    """Vault.write_text waits on `gate` for the two log files (and raises fail's errors first)."""
    real = Vault.write_text

    def write(self, path, text):
        if Path(path).as_posix().endswith(LOGS):
            if fail:
                raise fail.pop(0)
            assert gate.wait(10)
        return real(self, path, text)

    monkeypatch.setattr(Vault, "write_text", write)


def test_reply_comes_before_a_slow_write_and_a_read_waits_for_it(root, monkeypatch):  # noqa: F811
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    gate = threading.Event()
    _hold_log_writes(monkeypatch, gate)
    c = Keepfold(Vault(root))
    got = c.keepfold_recall("vehicle")  # answers while its rows wait on the gate
    assert got["hits"] and not gate.is_set()
    assert not (root / xray.RING).exists() and not (root / recall_log.FILE).exists()
    threading.Timer(0.2, gate.set).start()
    rs = xray.rows(Vault(root))  # flush-on-read: waits for the queued rows
    assert [r["tool"] for r in rs] == ["keepfold_recall"]
    assert [r["query"] for r in recall_log.rows(Vault(root))] == ["vehicle"]


def test_rows_land_in_order_across_files(tmp_path):
    v = Vault(tmp_path)
    for n in range(30):
        xray.record(v, "keepfold_find", "c", {"found": [f"p{n}"]}, {}, n)
        recall_log.log_open(v, f"r{n}", f"p{n}")
    assert logwriter.flush(v)
    assert [r["served"]["found"] for r in xray.rows(v)] == [[f"p{n}"] for n in range(30)]
    assert [r["id"] for r in recall_log.rows(v)] == [f"p{n}" for n in range(30)]


def test_a_failed_write_is_kept_and_logged_by_type_only(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(logwriter, "RETRY_S", (0.01, 0.05))
    gate = threading.Event()
    gate.set()
    _hold_log_writes(monkeypatch, gate, [OSError("Secret page text"), PermissionError("x")])
    v = Vault(tmp_path)
    with caplog.at_level(logging.WARNING, "keepfold.logwriter"):
        xray.record(v, "keepfold_recall", "c", {"recalled": ["a"]}, {}, 1)
        xray.record(v, "keepfold_recall", "c", {"recalled": ["b"]}, {}, 1)
        logwriter.at_exit()  # waits through the retries (a reader's flush would not)
    assert [r["served"]["recalled"] for r in xray.rows(v)] == [["a"], ["b"]]
    said = caplog.text
    assert "OSError" in said and "Secret" not in said and "not written at exit" not in said


def test_a_vault_that_refuses_writes_drops_its_rows_and_never_stalls_a_reader(
    tmp_path, monkeypatch
):
    def refuse(self, path, text):
        raise VaultError("vault_too_new", "Secret page text")

    monkeypatch.setattr(Vault, "write_text", refuse)
    v = Vault(tmp_path)
    xray.record(v, "keepfold_find", "c", {"found": ["a"]}, {}, 1)
    assert logwriter.flush(v) and xray.rows(v) == []


def test_a_reader_holding_the_vault_lock_does_not_wait(tmp_path):
    v = Vault(tmp_path)
    with v.lock():
        xray.record(v, "keepfold_find", "c", {"found": ["a"]}, {}, 1)
        assert logwriter.flush(v) is False  # at once: the writer needs this lock
    assert [r["served"] for r in xray.rows(v)] == [{"found": ["a"]}]


def test_one_vault_failing_never_holds_up_or_cuts_short_another(tmp_path, monkeypatch):
    """A vault another process keeps locked (its rows wait for a retry) neither delays another
    vault's rows nor makes that vault's reader go on before its rows land (CI, 5 Dec: one test's
    held lock left later tests in the worker reading empty X-ray files)."""
    a, b = Vault(tmp_path / "a"), Vault(tmp_path / "b")
    (tmp_path / "b").mkdir()
    held, release = threading.Event(), threading.Event()

    def hold():
        with a.lock(timeout=1):
            held.set()
            release.wait(30)

    t = threading.Thread(target=hold)
    t.start()
    try:
        assert held.wait(5)
        monkeypatch.setattr(Vault, "lock", _quick_lock(Vault.lock))
        xray.record(a, "keepfold_find", "c", {"found": ["a"]}, {}, 1)
        assert logwriter.flush(a, timeout=60) is False  # a's write failed: its reader goes on
        xray.record(b, "keepfold_find", "c", {"found": ["b"]}, {}, 1)
        assert logwriter.flush(b, timeout=60)  # a is retried last and its back-off wakes for b
        assert [r["served"] for r in xray.rows(b)] == [{"found": ["b"]}]
    finally:
        release.set()
        t.join(10)
    logwriter.at_exit()  # a reader of a still goes on at once; exit waits through the retry
    assert [r["served"] for r in xray.rows(a)] == [{"found": ["a"]}]


def _quick_lock(real):
    """Vault.lock with a 0.2 s wait: the writer's try on a held vault fails fast."""

    def lock(self, timeout=5.0):
        return real(self, timeout=min(timeout, 0.2))

    return lock


EXIT = """
import sys, time
sys.path.insert(0, {src!r})
from pathlib import Path
from keepfold import recall_log, xray
from keepfold.vault import Vault
real = Vault.write_text
def slow(self, path, text):
    time.sleep(0.3)
    return real(self, path, text)
Vault.write_text = slow
v = Vault(Path({root!r}))
for n in range(5):
    xray.record(v, "keepfold_find", "c", {{"found": [str(n)]}}, {{}}, n)
    recall_log.log_open(v, "r", str(n))
"""


def test_process_exit_flushes_queued_rows(tmp_path):
    src = str(Path(__file__).resolve().parents[1] / "src")
    subprocess.run(
        [sys.executable, "-c", EXIT.format(src=src, root=str(tmp_path))], check=True, timeout=60
    )
    v = Vault(tmp_path)
    assert [r["served"]["found"] for r in xray.rows(v)] == [[str(n)] for n in range(5)]
    assert [r["id"] for r in recall_log.rows(v)] == [str(n) for n in range(5)]


def test_a_hook_row_waits_out_this_process_own_short_lock(root, monkeypatch):  # noqa: F811
    """The cold prompt hook writes its outcome row right after its answer, while this process's
    writer may hold the vault lock for the answer's X-ray rows: the row waits, not skips.
    The lock is let go when the row's first try has failed, not after a timer: a timer a stalled
    runner ran late (CI Windows, 13 and 27 Dec) outlived the row's 0.2 s wait."""
    from keepfold import prime_hook
    from keepfold.vault import Vault

    v, held, go = Vault(root), threading.Event(), threading.Event()
    real = Vault._steal_if_stale  # asked after each failed try to take the lock file

    def refused(self, path):
        go.set()
        return real(self, path)

    monkeypatch.setattr(Vault, "_steal_if_stale", refused)

    def hold():
        with v.lock():
            held.set()
            go.wait(5)

    t = threading.Thread(target=hold)
    t.start()
    held.wait(5)
    prime_hook.ring_add(root, {"c": "cold", "ms": 5})
    t.join()
    assert [r["c"] for r in prime_hook.ring(root)][-1:] == ["cold"]


def test_a_row_rewritten_while_the_writer_waits_for_the_lock_lands_rewritten(tmp_path, monkeypatch):
    """The writer took its batch and waits for the vault lock; `rewrite` (under that lock)
    replaces one row and drops another: only the new line is written, the old ones never."""
    entered, real = threading.Event(), logwriter._write
    monkeypatch.setattr(logwriter, "_write", lambda b: entered.set() or real(b))
    v = Vault(tmp_path)
    with v.lock():
        recall_log.log_open(v, "r1", "secret-page")
        recall_log.log_open(v, "r2", "gone-page")
        assert entered.wait(10)  # its batch holds both rows; the lock keeps it waiting
        n = logwriter.rewrite(
            v, lambda ln: None if "gone-page" in ln else ln.replace("secret-page", "kept")
        )
    assert n == 2
    logwriter.at_exit()
    assert [r["id"] for r in recall_log.rows(v)] == ["kept"]


def test_rows_are_written_as_the_caller_that_queued_them(tmp_path, monkeypatch):
    """On a business vault the read gate asks who writes. The writer thread runs each vault's
    rows as the caller that queued them, so a team member's own log rows land."""
    from test_seams import Allow, register

    from keepfold import seams

    register(monkeypatch, "test_seams:Allow")
    Allow.asked = []
    try:
        v = Vault(tmp_path)
        seams.mark(v.root, {"team": "t-test", "kind": "space"})
        with seams.acting_as("alice"):
            xray.record(v, "keepfold_find", "c", {"found": ["p1"]}, {}, 1)
            assert logwriter.flush(v)
            assert [r["served"]["found"] for r in xray.rows(v)] == [["p1"]]
        assert (v.root, "write", "alice") in Allow.asked
    finally:
        seams.filter.cache_clear()
