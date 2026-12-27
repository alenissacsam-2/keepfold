"""The mover of this computer's own state (keepfold.localstate_move): the move and its crash
recovery, merge-on-start, the older-process check and the announce registry, holders. Temp homes
and temp vaults only (conftest's autouse `_no_real_home`); the processes that hold or crash are
subprocesses of the test's own."""

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import textwrap
import time
from contextlib import closing
from pathlib import Path

import pytest
from conftest import _vault, git, note

from keepfold import localstate, localstate_move, pids, vault_format
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

CANARY = "zqcanary9x"
CHATS = (
    ".keepfold/browse/chat/01ARZ3NDEKTSV4RRFFQ69G5FAV.jsonl",
    "browse/chat/01ARZ3NDEKTSV4RRFFQ69G5FAV.jsonl",
)
STORES = (
    "browse/store.db",
    "chat-import.sqlite",
    "night.sqlite",
    "recall-log.jsonl",
    "browse/chat/01ARZ3NDEKTSV4RRFFQ69G5FAV.jsonl",
)
NOBODY = 2**31 - 5  # no such process
REAL_SNAPSHOT = pids.snapshot  # `calm` replaces it for every test


@pytest.fixture(autouse=True)
def calm(monkeypatch):
    """No other Keepfold runs, and the waits are short: the process list is this test's process
    alone (the real list may hold the owner's app), WAIT_HOLDERS_S is brief."""
    monkeypatch.setattr(pids, "snapshot", lambda: [(os.getpid(), 0, "python.exe")])
    monkeypatch.setattr(localstate_move, "WAIT_HOLDERS_S", 0.6)
    monkeypatch.setattr(localstate_move, "_announced", False)


@pytest.fixture
def vroot(tmp_path):
    """The vault_mini vault, stamped (so it has a vault_id)."""
    r = _vault(tmp_path, commit=True)
    vault_format.write_stamp(Vault(r), created=True)
    return r


def vid(root) -> str:
    return vault_format.state(root).stamp["vault_id"]


def make_stores(root, text="hello"):
    """All five stores at the old path, through the code that opens them (no pointer)."""
    from keepfold import logwriter, recall_log
    from keepfold.browse.store import database
    from keepfold.chat import storage
    from keepfold.chat_import.transcripts import State
    from keepfold.night.ledger import Ledger

    v = Vault(root)
    with closing(database.connect(v)) as con:
        con.execute("INSERT INTO meta VALUES ('t', ?)", (text,))
        con.commit()
    with closing(State(v)) as st:
        st.db.execute("INSERT INTO files VALUES ('k', 1, 1, ?)", (json.dumps({"s": text}),))
        st.db.commit()
    with closing(Ledger(v)) as led:
        led.put("extract", "some-page", "done")
    recall_log.log_recall(v, "keepfold_recall", text, ["some-page"])
    assert logwriter.flush(v)
    storage._save(v, "01ARZ3NDEKTSV4RRFFQ69G5FAV", [{"role": "user", "text": text}], True)


def content(p: Path):
    """What a store holds, whatever its bytes: every table's rows (SQLite) or the bytes."""
    if p.suffix not in (".db", ".sqlite"):
        return p.read_bytes()
    with closing(sqlite3.connect(p)) as con:
        names = sorted(
            r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")
        )
        return {n: sorted(map(repr, con.execute(f'SELECT * FROM "{n}"'))) for n in names}


def old_copies(root) -> dict:
    return {r: content(root / ".keepfold" / r) for r in STORES if (root / ".keepfold" / r).exists()}


def ptr(root):
    return localstate.read_ptr(root)


def dirp(root) -> Path:
    return localstate.base() / f"{vid(root)}-{localstate.root_hash(root)}"


def run_ensure(root, crash_at=None, tmp_path=None, force=True):
    """`ensure` in a subprocess (the OS lock really drops when it crashes), with the process
    list empty. Returns the finished process."""
    # TMP exists only on Windows; a per-call folder also keeps -n workers off one script file
    script = Path(tmp_path or tempfile.mkdtemp(prefix="kf-ensure-")) / "run_ensure_script.py"
    script.write_text(
        textwrap.dedent(
            """
            import sys
            from pathlib import Path
            from keepfold import localstate_move, pids
            pids.snapshot = lambda: []
            localstate_move.WAIT_HOLDERS_S = 0.3
            r = localstate_move.ensure(Path(sys.argv[1]), force=True)
            print(r["state"], r["message"])
            """
        ),
        encoding="utf-8",
    )
    env = dict(os.environ)
    if crash_at:
        env["KEEPFOLD_TEST_CRASH_AT"] = crash_at
    return subprocess.run(
        [sys.executable, str(script), str(root)],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


# ---- the simple cases ---------------------------------------------------------------------------


def test_unstamped_vault_is_skipped(tmp_path):
    r = _vault(tmp_path, commit=True)  # tests keep vaults unstamped
    make_stores(r)
    got = localstate_move.ensure(r)
    assert got["state"] == "skipped" and ptr(r) is None
    assert (r / ".keepfold" / "night.sqlite").is_file()
    assert not localstate.base().exists()


def test_new_vault_adopts(vroot):
    got = localstate_move.ensure(vroot)
    d = dirp(vroot)
    assert got["state"] == "adopted" and got["message"]
    assert ptr(vroot)["loc"] == "local" and ptr(vroot)["dir"] == d.name
    assert json.loads((d / "owner.json").read_text(encoding="utf-8"))["vault_id"] == vid(vroot)
    assert sorted(p.name for p in d.iterdir()) == ["owner.json"]  # an empty folder
    assert localstate_move.ensure(vroot)["state"] == "local"  # and nothing more to do


def test_init_adopts_a_new_vault(tmp_path, monkeypatch):
    from keepfold.cli.scaffold import init_vault

    monkeypatch.setattr(vault_format, "AUTO_STAMP", True)
    root = tmp_path / "fresh"
    init_vault(root)
    p = ptr(root)
    assert p["loc"] == "local" and (localstate.base() / p["dir"] / "owner.json").is_file()


def test_migrate_moves_all_five(vroot):
    make_stores(vroot, "héllo")
    before = old_copies(vroot)
    assert len(before) == 5
    got = localstate_move.ensure(vroot)
    d = dirp(vroot)
    assert got["state"] == "migrated", got
    assert {r: content(d / r) for r in STORES} == before  # rows and bytes
    assert not [
        p
        for p in (vroot / ".keepfold").rglob("*")
        if localstate.is_state(p.relative_to(vroot / ".keepfold").as_posix()) and p.is_file()
    ]
    assert not (d / "moved.json").exists()
    assert (ptr(vroot)["loc"], ptr(vroot)["gen"], ptr(vroot)["dir"]) == ("local", 2, d.name)
    for r in STORES:
        assert localstate.at(vroot, f".keepfold/{r}") == d / r


def test_a_second_ensure_changes_nothing(vroot):
    make_stores(vroot)
    localstate_move.ensure(vroot)
    gen = ptr(vroot)["gen"]
    assert localstate_move.ensure(vroot)["state"] == "local"
    assert ptr(vroot)["gen"] == gen


def test_triggers_leave_a_source_checkout_alone(vroot):
    make_stores(vroot)
    assert localstate_move.needed(vroot) is False  # the tests run from a source checkout
    assert localstate_move.auto(vroot)["state"] == "skipped" and ptr(vroot) is None


def test_needed_off_a_checkout(vroot, monkeypatch):
    from keepfold import migrate

    monkeypatch.setattr(migrate, "_dev", False)
    assert localstate_move.needed(vroot) is True  # stamped, no pointer
    localstate_move.ensure(vroot)
    assert localstate_move.needed(vroot) is False  # local, nothing at the old path
    make_stores(vroot)  # no: these go to the local dir now
    assert localstate_move.needed(vroot) is False
    (vroot / ".keepfold" / "recall-log.jsonl").write_text('{"ts": "1"}\n', encoding="utf-8")
    assert localstate_move.needed(vroot) is True  # a leftover to merge


# ---- crashes ------------------------------------------------------------------------------------

STEPS = [
    "M3",
    "M4",
    "M5",
    "M6a",
    *(f"M6b:{r}" for r in STORES[:3]),
    "M6c",
    "M7",
    *(f"M8:{r}" for r in STORES),
]


@pytest.mark.parametrize("step", STEPS)
def test_crash_at_each_step(vroot, step):
    """The process dies at `step`: one `recover` leaves a consistent state (the vault's copy
    intact, or the local copy complete with no original left), and the next `ensure` ends local
    with every row there."""
    make_stores(vroot, "crash")
    before = old_copies(vroot)
    done = run_ensure(vroot, crash_at=step)
    assert done.returncode == 9, done.stdout + done.stderr
    d = dirp(vroot)

    localstate_move.recover(vroot)
    p = ptr(vroot)
    leftover = {r for r in STORES if (vroot / ".keepfold" / r).exists()}
    here = {r for r in STORES if (d / r).exists()}
    assert not (d / "moved.json").exists()
    assert not list(d.rglob(".*.tmp")) if d.exists() else True
    if p["loc"] == "vault":  # rolled back: originals intact, nothing of the move left over
        assert leftover == set(STORES) and not here
        assert {r: content(vroot / ".keepfold" / r) for r in leftover} == before
        assert not d.exists()
    else:  # went through: the copies are the stores and no original remains
        assert p["loc"] == "local" and not leftover and here == set(STORES)
        assert {r: content(d / r) for r in here} == before

    got = localstate_move.ensure(vroot)
    assert got["state"] in ("migrated", "local"), got
    assert ptr(vroot)["loc"] == "local"
    assert {r: content(d / r) for r in STORES} == before
    assert not [r for r in STORES if (vroot / ".keepfold" / r).exists()]


def test_a_reader_recovers_a_crashed_move(vroot):
    """`localstate.connect` sees a dead mover and calls `recover` itself."""
    make_stores(vroot, "reader")
    assert run_ensure(vroot, crash_at="M5").returncode == 9
    assert ptr(vroot)["loc"] == "migrating"
    with closing(localstate.connect(vroot, ".keepfold/night.sqlite")) as con:
        assert con.execute("SELECT count(*) FROM items").fetchone() == (1,)
    assert ptr(vroot)["loc"] == "vault"


def test_ensure_while_another_mover_lives_is_busy(vroot):
    from keepfold import brain_host

    fd = brain_host._lock(localstate_move._lock_path(vroot))
    try:
        assert localstate_move.ensure(vroot)["state"] == "busy"
        localstate_move.recover(vroot)  # does nothing while that one lives
    finally:
        os.close(fd)
    assert localstate_move.ensure(vroot)["state"] == "adopted"


# ---- who holds the files ------------------------------------------------------------------------

HOLD = """
import os, sqlite3, sys
con = sqlite3.connect(sys.argv[1])
con.execute("PRAGMA schema_version")
print("ready", os.getpid(), flush=True)  # the venv's python.exe is a launcher: this pid is real
sys.stdin.read()
"""


def start_holder(path: Path, tmp_path) -> subprocess.Popen:
    script = tmp_path / "hold.py"
    script.write_text(HOLD, encoding="utf-8")
    p = subprocess.Popen(
        [sys.executable, str(script), str(path)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    p.holder = int(p.stdout.readline().split()[1])
    return p


def stop(p: subprocess.Popen) -> None:
    p.stdin.close()
    p.wait(20)


def test_holders_sees_a_real_handle(vroot, tmp_path):
    make_stores(vroot)
    f = vroot / ".keepfold" / "night.sqlite"
    assert localstate_move.holders([f]) == []
    p = start_holder(f, tmp_path)
    try:
        got = localstate_move.holders([f, vroot / ".keepfold" / "recall-log.jsonl"])
        assert p.holder in [pid for pid, _ in got]
        assert localstate_move.holders([vroot / ".keepfold" / "recall-log.jsonl"]) == []
    finally:
        stop(p)
    assert localstate_move.holders([f]) == []


def test_holder_blocks_and_rolls_back(vroot, tmp_path):
    make_stores(vroot, "held")
    before = old_copies(vroot)
    p = start_holder(vroot / ".keepfold" / "night.sqlite", tmp_path)
    try:
        t = time.monotonic()
        got = localstate_move.ensure(vroot)
        took = time.monotonic() - t
    finally:
        stop(p)
    assert got["state"] == "refused" and took < 5, got
    assert f"pid {p.holder}" in got["message"] and p.holder in got["pids"]
    assert "night.sqlite" in got["message"]
    q = ptr(vroot)
    assert q["loc"] == "vault" and q["why"] == got["message"] and q["tried"]
    assert old_copies(vroot) == before
    assert not dirp(vroot).exists()  # no destination files, nor a folder for them
    # and with the holder gone, a forced try moves it
    assert localstate_move.ensure(vroot, force=True)["state"] == "migrated"


def test_readonly_holder_does_not_block(vroot, monkeypatch):
    """A sync client or scanner has the files open: reported, never a reason to stay. A delete it
    stops is finished at the next start."""
    make_stores(vroot, "sync")
    before = old_copies(vroot)
    monkeypatch.setattr(localstate_move, "holders", lambda paths: [(4321, "OneDrive.exe")])
    real = localstate_move._unlink
    stuck = vroot / ".keepfold" / "night.sqlite"
    monkeypatch.setattr(localstate_move, "_unlink", lambda p: False if p == stuck else real(p))
    got = localstate_move.ensure(vroot)
    d = dirp(vroot)
    assert got["state"] == "migrated"
    assert {r: content(d / r) for r in STORES} == before
    assert stuck.exists() and list(json.loads((d / "moved.json").read_text())["files"]) == [
        "night.sqlite"
    ]
    # the next start: it is deleted, moved.json goes, and the file is not merged back in
    monkeypatch.setattr(localstate_move, "_unlink", real)
    got = localstate_move.ensure(vroot)
    assert got["state"] == "local" and not stuck.exists() and not (d / "moved.json").exists()


def test_holders_unreadable_stays_in_the_vault(vroot, monkeypatch):
    make_stores(vroot)

    def boom(paths):
        raise OSError("no")

    monkeypatch.setattr(localstate_move, "holders", boom)
    got = localstate_move.ensure(vroot)
    assert got["state"] == "refused" and "could not check" in got["message"]
    assert ptr(vroot)["loc"] == "vault" and (vroot / ".keepfold" / "night.sqlite").is_file()


def test_an_unexpected_error_rolls_the_move_back(vroot, monkeypatch):
    """Whatever the holder check raises, the pointer never stays `migrating`."""
    make_stores(vroot)

    def boom(paths):
        raise ValueError("odd")

    monkeypatch.setattr(localstate_move, "holders", boom)
    got = localstate_move.ensure(vroot)
    assert got["state"] == "refused" and "ValueError" in got["message"]
    assert ptr(vroot)["loc"] == "vault" and (vroot / ".keepfold" / "night.sqlite").is_file()


def test_offline_placeholder_is_refused(vroot, monkeypatch):
    from keepfold import sync_copies

    make_stores(vroot)
    monkeypatch.setattr(sync_copies, "can_check_attributes", lambda: True)
    monkeypatch.setattr(
        sync_copies,
        "attributes",
        lambda p: sync_copies.OFFLINE_ATTRS if Path(p).name == "night.sqlite" else 0,
    )
    got = localstate_move.ensure(vroot)
    assert got["state"] == "refused" and "night.sqlite" in got["message"]
    assert "download" in got["message"]
    assert ptr(vroot)["loc"] == "vault" and not dirp(vroot).exists()


# ---- older processes ----------------------------------------------------------------------------


def sleeper() -> subprocess.Popen:
    return subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])


@pytest.fixture
def fake_app():
    """A server that answers `/api/job` 200 as a running app does; yields its port."""
    import http.server
    import threading

    class Job(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Job)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1]
    srv.shutdown()
    srv.server_close()


def test_older_app_blocks(vroot, fake_app):
    make_stores(vroot)
    p = sleeper()
    try:
        app_json = Path.home() / ".keepfold" / "app.json"
        app_json.parent.mkdir(parents=True, exist_ok=True)
        app_json.write_text(
            json.dumps({"port": fake_app, "token": "x", "pid": p.pid}), encoding="utf-8"
        )
        got = localstate_move.ensure(vroot)
        assert (
            got["state"] == "refused"
            and p.pid in got["pids"]
            and "older Keepfold app" in got["message"]
        )
        assert ptr(vroot)["loc"] == "vault"
        app_json.write_text(
            json.dumps({"port": fake_app, "token": "x", "pid": p.pid, "ls": 1}), encoding="utf-8"
        )  # a new app reads the pointer
        assert localstate_move.ensure(vroot, force=True)["state"] == "migrated"
    finally:
        p.kill()
        p.wait(10)


def test_a_reused_pid_in_a_stale_app_json_does_not_block(vroot):
    """app.json names a live pid that no app answers for (a crash, then a reused pid)."""
    make_stores(vroot)
    p = sleeper()
    try:
        app_json = Path.home() / ".keepfold" / "app.json"
        app_json.parent.mkdir(parents=True, exist_ok=True)
        app_json.write_text(json.dumps({"port": 1, "token": "x", "pid": p.pid}), encoding="utf-8")
        assert localstate_move._older_app() is None
        assert localstate_move.ensure(vroot)["state"] == "migrated"
    finally:
        p.kill()
        p.wait(10)


FAKE_BRAIN = """
import os, sys
from pathlib import Path
from keepfold import brain_host
from keepfold import brain_proto as proto

async def compact(conn, req):
    await conn.send({"ok": True, "store": 0})  # an older brain: no `ls`

vault = Path(sys.argv[1])
el = brain_host.Election.acquire(vault)
host = brain_host.Host(el.key, {"ping": brain_host.ping_op(), "compact": compact}, v=proto.V)
host.start_thread()
el.publish(host.port)
print("ready", os.getpid(), flush=True)
sys.stdin.read()
"""


def test_older_brain_blocks(vroot, tmp_path):
    from importlib.metadata import version

    make_stores(vroot)
    script = tmp_path / "fake_brain.py"
    script.write_text(FAKE_BRAIN, encoding="utf-8")
    p = subprocess.Popen(
        [sys.executable, str(script), str(vroot)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        ready = p.stdout.readline().split()
        assert ready[0] == "ready"
        got = localstate_move.ensure(vroot)
        assert got["state"] == "refused", got
        assert got["pids"] == [int(ready[1])]
        assert f"pid {ready[1]}" in got["message"] and version("keepfold") in got["message"]
        assert ptr(vroot)["loc"] == "vault"
    finally:
        stop(p)
    assert localstate_move.ensure(vroot, force=True)["state"] == "migrated"


def test_this_process_being_the_brain_does_not_block(vroot, monkeypatch):
    """The brain's own start-up thread asks `ensure`: it is new code, so it never refuses itself."""
    from keepfold import brain_proto as proto

    files = proto.paths(proto.vault_key(vroot))
    files.json.parent.mkdir(parents=True, exist_ok=True)
    files.json.write_text(
        json.dumps({"pid": os.getpid(), "port": 1, "v": proto.V}), encoding="utf-8"
    )
    assert localstate_move._brain_blocks(vroot) is None


def rows(*procs):
    return [(os.getpid(), 0, "python.exe"), *procs]


def test_unannounced_process_blocks(vroot, monkeypatch):
    make_stores(vroot)
    p = sleeper()
    try:
        both = rows((p.pid, 1, "keepfold.exe"))
        monkeypatch.setattr(pids, "snapshot", lambda: both)
        got = localstate_move.ensure(vroot)
        assert got["state"] == "refused" and p.pid in got["pids"], got
        assert ptr(vroot)["loc"] == "vault"
        # once it has a registry entry, it is announced: nothing blocks
        live = localstate_move._live_dir()
        live.mkdir(parents=True, exist_ok=True)
        from keepfold.vault import lockfile

        (live / f"{p.pid}.json").write_text(
            json.dumps({"pid": p.pid, "born": lockfile._born(p.pid), "v": "9", "ls": 1}),
            encoding="utf-8",
        )
        assert localstate_move.ensure(vroot, force=True)["state"] == "migrated"
    finally:
        p.kill()
        p.wait(10)


def test_a_shell_of_an_announced_process_does_not_block(vroot, monkeypatch):
    """`keepfold.exe` (the uv tool shim) runs the Python child that announces: the shim is
    covered by its child's entry."""
    make_stores(vroot)
    child = sleeper()
    try:
        from keepfold.vault import lockfile

        live = localstate_move._live_dir()
        live.mkdir(parents=True, exist_ok=True)
        (live / f"{child.pid}.json").write_text(
            json.dumps({"pid": child.pid, "born": lockfile._born(child.pid), "v": "9", "ls": 1}),
            encoding="utf-8",
        )
        shim = os.getpid() + 7_000_000  # a pid of its own (the shim is not alive: no `alive` test)
        monkeypatch.setattr(
            pids,
            "snapshot",
            lambda: rows((shim, 1, "keepfold.exe"), (child.pid, shim, "python.exe")),
        )
        assert localstate_move._keepfold_pids(pids.snapshot()) == {}
    finally:
        child.kill()
        child.wait(10)


def test_a_process_that_ends_between_the_scans_does_not_block(vroot, monkeypatch):
    make_stores(vroot)
    calls = []

    def snapshot():  # the first scan sees it; every later one does not
        calls.append(1)
        return rows((4_000_001, 1, "keepfold.exe")) if len(calls) == 1 else rows()

    monkeypatch.setattr(pids, "snapshot", snapshot)
    assert localstate_move.ensure(vroot)["state"] == "migrated"


def test_python_under_a_keepfold_shim_counts(vroot):
    """Windows names: the shim's python child has no keepfold in its own name."""
    if sys.platform != "win32":
        pytest.skip("image names are a Windows rule")
    found = localstate_move._keepfold_pids(
        rows((900001, 1, "keepfold.exe"), (900002, 900001, "python.exe"), (900003, 1, "python.exe"))
    )
    assert set(found) == {900001, 900002}


def test_posix_command_lines(vroot, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    found = localstate_move._keepfold_pids(
        [
            (900001, 1, "/usr/bin/python3 -m keepfold mcp"),
            (900002, 1, "/home/a/.local/bin/keepfold brain --vault /v"),
            (900003, 1, "/usr/bin/python3 other.py"),
            (900004, 1, "vim notes-on-keepfolds.md"),
        ]
    )
    assert set(found) == {900001, 900002}


def test_announce_writes_and_registry_prunes(vroot):
    from keepfold.vault import lockfile

    live = localstate_move._live_dir()
    live.mkdir(parents=True)
    p = sleeper()
    try:
        (live / "dead.json").write_text(json.dumps({"pid": NOBODY, "born": 1.0}), encoding="utf-8")
        (live / f"{p.pid}.json").write_text(
            json.dumps({"pid": p.pid, "born": lockfile._born(p.pid) - 500}), encoding="utf-8"
        )  # a reused pid: another start time
        (live / "good.json").write_text(
            json.dumps({"pid": p.pid, "born": lockfile._born(p.pid)}), encoding="utf-8"
        )
        localstate_move.announce()
        me = json.loads((live / f"{os.getpid()}.json").read_text(encoding="utf-8"))
        assert me["pid"] == os.getpid() and me["ls"] == localstate.PROTOCOL and me["v"]
        names = sorted(f.name for f in live.glob("*.json"))
        assert names == sorted(["good.json", f"{os.getpid()}.json"])
        assert set(localstate_move._live_entries()) == {os.getpid(), p.pid}
        localstate_move.announce()  # once per process
    finally:
        p.kill()
        p.wait(10)


# ---- copies and moves of vaults ----------------------------------------------------------------


def test_copied_vault_starts_fresh(vroot, tmp_path):
    make_stores(vroot)
    localstate_move.ensure(vroot)
    a_dir, a_ptr = dirp(vroot), ptr(vroot)
    b = tmp_path / "copy"
    shutil.copytree(vroot, b)
    got = localstate_move.ensure(b)
    assert got["state"] == "fresh", got
    assert dirp(b) != a_dir and dirp(b).name == f"{vid(b)}-{localstate.root_hash(b)}"
    assert (dirp(b) / "owner.json").is_file() and not [
        p for p in dirp(b).iterdir() if p.name != "owner.json"
    ]
    assert ptr(vroot) == a_ptr and (a_dir / "night.sqlite").is_file()  # A is untouched
    assert (vroot / ".keepfold" / "format.json").read_bytes() == (
        b / ".keepfold" / "format.json"
    ).read_bytes()
    assert vid(b) == vid(vroot)


def test_copied_premigration_vault_migrates_own_copy(vroot, tmp_path):
    make_stores(vroot, "both")
    b = tmp_path / "copy"
    shutil.copytree(vroot, b)
    before = old_copies(b)
    assert localstate_move.ensure(vroot)["state"] == "migrated"
    got = localstate_move.ensure(b)
    assert got["state"] == "migrated", got
    assert dirp(b) != dirp(vroot) and dirp(b).is_dir() and dirp(vroot).is_dir()
    assert {r: content(dirp(b) / r) for r in STORES} == before
    assert not [r for r in STORES if (b / ".keepfold" / r).exists()]


def test_moved_vault_renames_dir(vroot, tmp_path):
    make_stores(vroot, "moved")
    before = old_copies(vroot)
    localstate_move.ensure(vroot)
    old_dir, old_ptr = dirp(vroot), localstate.ptr_path(vroot)
    assert old_ptr.is_file()
    b = tmp_path / "elsewhere"
    os.replace(vroot, b)
    got = localstate_move.ensure(b)
    assert got["state"] == "renamed", got
    d = dirp(b)
    assert d.is_dir() and not old_dir.exists()
    assert json.loads((d / "owner.json").read_text(encoding="utf-8"))["root"] == os.path.realpath(b)
    assert ptr(b)["loc"] == "local" and ptr(b)["dir"] == d.name
    assert not old_ptr.exists()
    assert {r: content(localstate.at(b, f".keepfold/{r}")) for r in STORES} == before


def test_a_copy_does_not_take_an_unmounted_originals_folder(vroot, tmp_path):
    """The original's owner.json names a root whose drive is missing: not a move."""
    make_stores(vroot)
    localstate_move.ensure(vroot)
    a_dir = dirp(vroot)
    gone = tmp_path / "no-such-drive" / "vault"  # its parent is missing too
    owner = json.loads((a_dir / "owner.json").read_text(encoding="utf-8"))
    (a_dir / "owner.json").write_text(json.dumps({**owner, "root": str(gone)}), encoding="utf-8")
    b = tmp_path / "copy"
    shutil.copytree(vroot, b)
    got = localstate_move.ensure(b)
    assert got["state"] == "adopted", got
    assert a_dir.is_dir() and (a_dir / "night.sqlite").is_file()  # A's folder is where it was
    assert dirp(b).is_dir() and dirp(b) != a_dir
    assert json.loads((a_dir / "owner.json").read_text(encoding="utf-8"))["root"] == str(gone)


def test_restore_in_place_starts_fresh_dir(vroot):
    make_stores(vroot)
    localstate_move.ensure(vroot)
    old_dir = dirp(vroot)
    stamp = vroot / ".keepfold" / "format.json"
    new_id = "01ARZ3NDEKTSV4RRFFQ69G5FAZ"
    stamp.write_text(
        stamp.read_text(encoding="utf-8").replace(vid(vroot), new_id), encoding="utf-8"
    )
    got = localstate_move.ensure(vroot)
    assert got["state"] == "adopted" and vid(vroot) == new_id
    assert ptr(vroot)["dir"].startswith(new_id) and ptr(vroot)["dir"] != old_dir.name
    assert old_dir in localstate.dirs(vroot) and old_dir != localstate.state_dir(vroot)  # an orphan


def test_lost_pointer_is_found_again(vroot):
    make_stores(vroot)
    localstate_move.ensure(vroot)
    d = dirp(vroot)
    localstate.ptr_path(vroot).unlink()
    got = localstate_move.ensure(vroot)
    assert got["state"] == "adopted" and ptr(vroot)["dir"] == d.name
    assert (d / "night.sqlite").is_file()


def test_refusal_retry_throttle(vroot, monkeypatch):
    make_stores(vroot)
    calls = []

    def older(root):
        calls.append(1)
        raise localstate_move._Wait("an older Keepfold is running (pid 1, version 0)", [1])

    monkeypatch.setattr(localstate_move, "_older_process", older)
    assert localstate_move.ensure(vroot)["state"] == "refused" and len(calls) == 1
    again = localstate_move.ensure(vroot)  # within the hour: not even asked
    assert again["state"] == "refused" and len(calls) == 1 and "older Keepfold" in again["message"]
    assert localstate_move.ensure(vroot, force=True)["state"] == "refused" and len(calls) == 2
    p = ptr(vroot)
    p["tried"] -= localstate_move.RETRY_S + 1  # an hour later
    localstate.write_ptr(vroot, loc="vault", why=p["why"], tried=p["tried"])
    assert localstate_move.ensure(vroot)["state"] == "refused" and len(calls) == 3


# ---- merge-on-start -----------------------------------------------------------------------------


@pytest.fixture
def local(vroot):
    """A vault that has been moved (nothing in it yet): leftovers are written at the old path."""
    assert localstate_move.ensure(vroot)["state"] == "adopted"
    return vroot


def old_db(root, rel: str, ddl: list[str] | str, rows: list[tuple[str, tuple]] = ()) -> Path:
    """A leftover SQLite store at the old path (what an older Keepfold would have written)."""
    p = root / ".keepfold" / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(p)) as con:
        for sql in [ddl] if isinstance(ddl, str) else ddl:
            con.executescript(sql) if ";" in sql and sql.count(";") > 1 else con.execute(sql)
        for sql, args in rows:
            con.execute(sql, args)
        con.commit()
    return p


def test_merge_recall_log(local, monkeypatch):
    from keepfold import recall_log

    monkeypatch.setattr(recall_log, "CAP", 4)
    d = dirp(local)
    (d / "recall-log.jsonl").write_text(
        "".join(f'{{"ts":"2026-01-0{n}T00:00:00Z","q":"local{n}"}}\n' for n in (2, 4, 6)),
        encoding="utf-8",
    )
    old = local / ".keepfold" / "recall-log.jsonl"
    old.write_text(
        "".join(f'{{"ts":"2026-01-0{n}T00:00:00Z","q":"old{n}"}}\n' for n in (1, 3, 5)),
        encoding="utf-8",
    )
    got = localstate_move.ensure(local)
    assert got["state"] == "merged" and "older Keepfold" in got["message"], got
    qs = [json.loads(line)["q"] for line in (d / "recall-log.jsonl").read_text().splitlines()]
    assert qs == ["old3", "local4", "old5", "local6"]  # by ts, the newest CAP
    assert not old.exists()
    assert localstate_move.ensure(local)["state"] == "local"


RUN = "INSERT INTO runs(pass,day,started,ended,outcome,counts) VALUES ('extract',?,1,2,'ok','{}')"


def night_ddl() -> list[str]:
    from keepfold.night import ledger

    return list(ledger._TABLES)


def test_merge_night(local, monkeypatch):
    from keepfold.night import ledger

    monkeypatch.setattr(ledger, "RUNS_MAX", 3)
    v = Vault(local)
    with closing(ledger.Ledger(v)) as led:
        led.put("extract", "page-a", "done")
        led.run("extract", "2026-01-01", 1.0, 2.0, "ok", {"n": 1})
        led.run("extract", "2026-01-02", 1.0, 2.0, "ok", {"n": 2})
        led.set_meta("local-only", 5)
    old_db(
        local,
        "night.sqlite",
        night_ddl(),
        [
            ("INSERT INTO items(pass,item,state,tries) VALUES ('extract','page-a','skip',0)", ()),
            ("INSERT INTO items(pass,item,state,tries) VALUES ('extract','page-b','done',0)", ()),
            (RUN, ("2026-01-03",)),
            (RUN, ("2026-01-04",)),
            ("INSERT INTO meta VALUES ('local-only', '9')", ()),
            ("INSERT INTO meta VALUES ('old-only', '7')", ()),
        ],
    )
    got = localstate_move.ensure(local)
    assert got["state"] == "merged", got
    with closing(ledger.Ledger(v)) as led:
        states = dict(led.db.execute("SELECT item, state FROM items"))
        assert states == {"page-a": "done", "page-b": "done"}  # local wins on a clash
        days = [r[0] for r in led.db.execute("SELECT day FROM runs ORDER BY id")]
        assert days == ["2026-01-02", "2026-01-03", "2026-01-04"]  # appended, trimmed to RUNS_MAX
        assert led.meta("local-only") == 5 and led.meta("old-only") == 7
    assert not (local / ".keepfold" / "night.sqlite").exists()


def test_an_old_store_is_opened_hardened(local, monkeypatch):
    """The stores of a synced vault run no unsafe function of their own schema."""
    from keepfold.night import ledger

    seen = []
    real = localstate_move._harden

    def spy(con):
        seen.append(con.execute("PRAGMA trusted_schema").fetchone()[0])  # it is on until hardened
        out = real(con)
        seen.append(con.execute("PRAGMA trusted_schema").fetchone()[0])
        return out

    monkeypatch.setattr(localstate_move, "_harden", spy)
    old = old_db(
        local,
        "night.sqlite",
        [*night_ddl(), "CREATE VIEW hostile AS SELECT load_extension('x') AS r"],
    )
    with closing(sqlite3.connect(old)) as con:
        real(con)
        with pytest.raises(sqlite3.DatabaseError, match="unsafe"):
            con.execute("SELECT * FROM hostile").fetchall()
        if hasattr(con, "setconfig"):
            with pytest.raises(sqlite3.DatabaseError):  # defensive: the schema is not writable
                con.execute("PRAGMA writable_schema=ON")
                con.execute("UPDATE sqlite_master SET name = name")
    with closing(ledger.Ledger(Vault(local))) as led:
        localstate_move._attached(led.db, old, [])
    assert seen == [1, 0]
    localstate_move._copy_db(old, local / "copy.sqlite")
    assert seen == [1, 0, 1, 0]


def test_merging_the_same_old_stores_twice_adds_nothing(local):
    """A merge that crashed before its delete, or whose delete was held, runs again."""
    from keepfold.night import ledger

    v = Vault(local)
    with closing(ledger.Ledger(v)) as led:
        led.run("extract", "2026-01-02", 1.0, 2.0, "ok", {"n": 2})
    old = old_db(local, "night.sqlite", night_ddl(), [(RUN, ("2026-01-03",))])
    for _ in range(2):
        localstate_move._merge_night(v, old)
    with closing(ledger.Ledger(v)) as led:
        assert [r[0] for r in led.db.execute("SELECT day FROM runs ORDER BY id")] == [
            "2026-01-02",
            "2026-01-03",
        ]
    d = dirp(local) / "recall-log.jsonl"
    d.write_text('{"ts":"2","q":"a"}\n', encoding="utf-8")
    src = local / ".keepfold" / "recall-log.jsonl"
    src.write_text('{"ts":"1","q":"b"}\n{"ts":"2","q":"a"}\n', encoding="utf-8")
    for _ in range(2):
        localstate_move._merge_recall(v, src, d)
    assert d.read_text(encoding="utf-8").splitlines() == [
        '{"ts":"1","q":"b"}',
        '{"ts":"2","q":"a"}',
    ]


def test_merge_chat_import(local):
    from keepfold.chat_import.transcripts import State

    forgot = json.dumps({"adopted": "forgotten"})
    mark = lambda s: json.dumps({"s": s})  # noqa: E731
    v = Vault(local)
    with closing(State(v)) as st, st.db:
        for key, m, data in (
            ("k1", 5, mark("local")),  # old is later: old wins
            ("k2", 1, forgot),  # local forgot it: stays forgotten
            ("k3", 10, mark("local")),  # old forgot it: the mark wins
            ("k5", 8, mark("local")),  # local is later: stays
        ):
            st.db.execute("INSERT INTO files VALUES (?, ?, 1, ?)", (key, m, data))
    old_db(
        local,
        "chat-import.sqlite",
        "CREATE TABLE files (key TEXT PRIMARY KEY, mtime_ns INTEGER, size INTEGER, data TEXT)",
        [
            ("INSERT INTO files VALUES ('k1', 9, 2, ?)", (mark("old"),)),
            ("INSERT INTO files VALUES ('k2', 99, 2, ?)", (mark("old"),)),
            ("INSERT INTO files VALUES ('k3', 1, 2, ?)", (forgot,)),
            ("INSERT INTO files VALUES ('k4', 3, 2, ?)", (mark("old"),)),
            ("INSERT INTO files VALUES ('k5', 2, 2, ?)", (mark("old"),)),
        ],
    )
    assert localstate_move.ensure(local)["state"] == "merged"
    with closing(State(v)) as st:
        got = {k: json.loads(d) for k, d in st.db.execute("SELECT key, data FROM files")}
    assert got == {
        "k1": {"s": "old"},
        "k2": {"adopted": "forgotten"},
        "k3": {"adopted": "forgotten"},
        "k4": {"s": "old"},
        "k5": {"s": "local"},
    }
    assert not (local / ".keepfold" / "chat-import.sqlite").exists()


def test_merge_local_chats(local):
    chats = local / ".keepfold" / "browse" / "chat"
    chats.mkdir(parents=True)
    ours = dirp(local) / "browse" / "chat"
    ours.mkdir(parents=True)

    def put(folder, name, n):
        (folder / f"{name}.jsonl").write_text(
            "".join(f'{{"n":{i}}}\n' for i in range(n)), encoding="utf-8"
        )

    put(ours, "A", 2)
    put(chats, "A", 3)  # the later save (more lines): the old copy wins
    put(chats, "B", 1)  # missing here: moved
    put(ours, "C", 3)
    put(chats, "C", 1)  # the local one is longer: stays
    assert localstate_move.ensure(local)["state"] == "merged"
    count = lambda n: len((ours / f"{n}.jsonl").read_text().splitlines())  # noqa: E731
    assert (count("A"), count("B"), count("C")) == (3, 1, 3)
    assert not chats.exists() or not list(chats.iterdir())


def test_merge_browse_store(local):
    from keepfold.browse.store import database

    visit = (
        "INSERT INTO visits(source, native, ts, day, url, title, host, site) "
        "VALUES (?, ?, ?, ?, 'https://a.example/', 't', 'a.example', 'a.example')"
    )
    v = Vault(local)
    with closing(database.connect(v)) as con:
        con.execute(visit, ("chrome", "1", 1.0, "2026-01-01"))
        con.execute("INSERT INTO sources(key, id_cursor) VALUES ('chrome', 5)")
        con.commit()
    old_db(
        local,
        "browse/store.db",
        database._DDL,
        [
            (visit, ("chrome", "1", 1.0, "2026-01-01")),  # the same visit
            (visit, ("chrome", "2", 2.0, "2026-01-02")),
            ("INSERT INTO sources(key, id_cursor) VALUES ('chrome', 99)", ()),
            ("INSERT INTO verdicts VALUES ('h1', 'keep')", ()),
        ],
    )
    got = localstate_move.ensure(local)
    assert got["state"] == "merged", got
    with closing(database.connect(v)) as con:
        assert [r[0] for r in con.execute("SELECT native FROM visits ORDER BY native")] == [
            "1",
            "2",
        ]
        assert con.execute("SELECT day FROM dirty ORDER BY day").fetchall() == [
            ("2026-01-01",),
            ("2026-01-02",),
        ]
        assert con.execute("SELECT id_cursor FROM sources").fetchall() == [
            (5,)
        ]  # the local cursor stays
        assert con.execute("SELECT label FROM verdicts").fetchall() == [("keep",)]
    assert not (local / ".keepfold" / "browse" / "store.db").exists()


def test_merge_copies_a_store_this_device_lacks(local):
    old = old_db(
        local,
        "chat-import.sqlite",
        "CREATE TABLE files (key TEXT PRIMARY KEY, mtime_ns INTEGER, size INTEGER, data TEXT)",
        [("INSERT INTO files VALUES ('k', 1, 1, '{}')", ())],
    )
    assert localstate_move.ensure(local)["state"] == "merged"
    assert content(dirp(local) / "chat-import.sqlite") == {"files": ["('k', 1, 1, '{}')"]}
    assert not old.exists()


def test_merge_reapplies_forget(local):
    """A leftover written before a forget cannot bring the forgotten text back."""
    from keepfold import forget

    pid = f"{CANARY}-note"
    note(local, f"notes/{pid}.md", f"title: Note {CANARY}\n", f"# Note {CANARY}\n\nA car.")
    git(local, "add", "-A")
    git(local, "commit", "-qm", "note")
    v = Vault(local)
    forget.forget(v, pid)
    leftover = old_db(
        local,
        "chat-import.sqlite",
        "CREATE TABLE files (key TEXT PRIMARY KEY, mtime_ns INTEGER, size INTEGER, data TEXT)",
        [("INSERT INTO files VALUES ('k', 1, 1, ?)", (json.dumps({"s": f"Note {CANARY}"}),))],
    )
    assert CANARY.encode() in leftover.read_bytes()
    assert localstate_move.ensure(local)["state"] == "merged"
    mine = dirp(local) / "chat-import.sqlite"
    assert mine.is_file() and CANARY.encode() not in mine.read_bytes()
    assert not leftover.exists()


def test_merge_skipped_while_old_process_runs(local, monkeypatch):
    old = local / ".keepfold" / "recall-log.jsonl"
    old.write_text('{"ts":"2026-01-01T00:00:00Z","q":"old"}\n', encoding="utf-8")
    p = sleeper()
    try:
        both = rows((p.pid, 1, "keepfold.exe"))
        monkeypatch.setattr(pids, "snapshot", lambda: both)
        got = localstate_move.ensure(local)
        assert got["state"] == "refused" and p.pid in got["pids"], got
        assert old.exists() and not (dirp(local) / "recall-log.jsonl").exists()
        q = ptr(local)
        assert q["loc"] == "local" and q["why"] and q["tried"]
        assert (
            localstate_move.ensure(local)["state"] == "refused"
        )  # not asked again within the hour
    finally:
        p.kill()
        p.wait(10)
    monkeypatch.setattr(pids, "snapshot", lambda: rows())
    got = localstate_move.ensure(local, force=True)  # it ended: the next start merges
    assert got["state"] == "merged" and not old.exists()
    q = ptr(local)
    assert q["loc"] == "local" and not q["why"] and not q["tried"]


def test_a_changed_original_is_kept_for_the_merge(vroot, monkeypatch):
    """An original that changed after it was copied is never deleted unmerged."""
    make_stores(vroot, "late")
    real = localstate_move._print

    def late_write(p):
        if p.name == "recall-log.jsonl" and p.parent.name == ".keepfold":
            out = real(p)  # the fingerprint taken at M6c...
            p.write_bytes(p.read_bytes() + b'{"ts":"9","q":"later"}\n')  # ...and then it changes
            return out
        return real(p)

    monkeypatch.setattr(localstate_move, "_print", late_write)
    assert localstate_move.ensure(vroot)["state"] == "migrated"
    monkeypatch.setattr(localstate_move, "_print", real)
    assert (vroot / ".keepfold" / "recall-log.jsonl").is_file()  # kept
    got = localstate_move.ensure(vroot)  # and merged at the next start
    assert got["state"] == "merged"
    assert b"later" in (dirp(vroot) / "recall-log.jsonl").read_bytes()


def test_a_row_in_the_wal_keeps_the_original(tmp_path):
    """A WAL commit leaves the main file's fingerprint alone: the original stays for the merge."""
    live, old = tmp_path / "live", tmp_path / "old"
    live.mkdir()
    old.mkdir()
    con = sqlite3.connect(live / "night.sqlite")
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("CREATE TABLE t (x)")
    con.commit()
    con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    fp = localstate_move._print(live / "night.sqlite")
    con.execute("INSERT INTO t VALUES ('late')")
    con.commit()  # in the -wal; the main file is as it was
    assert localstate_move._print(live / "night.sqlite") == fp
    for name in ("night.sqlite", "night.sqlite-wal"):  # what a dead process leaves: no handle
        shutil.copyfile(live / name, old / name)
    os.utime(old / "night.sqlite", ns=(fp[1], fp[1]))  # the fingerprint still matches
    con.close()
    assert (old / "night.sqlite-wal").stat().st_size > 0
    assert localstate_move._delete_listed(old, {"night.sqlite": fp}) == {}
    assert (old / "night.sqlite").is_file() and (old / "night.sqlite-wal").is_file()
    with closing(sqlite3.connect(old / "night.sqlite")) as c:
        assert c.execute("SELECT x FROM t").fetchall() == [("late",)]


# ---- the rest of the plan's rows ----------------------------------------------------------------


def test_forget_after_a_move_scrubs_the_new_place(vroot):
    from keepfold import forget, logwriter, recall_log
    from keepfold.chat import storage
    from keepfold.chat_import.transcripts import State
    from keepfold.night.ledger import Ledger

    pid = f"{CANARY}-note"
    note(vroot, f"notes/{pid}.md", f"title: Note {CANARY}\n", f"# Note {CANARY}\n\nA car.")
    git(vroot, "add", "-A")
    git(vroot, "commit", "-qm", "note")
    v = Vault(vroot)
    with closing(State(v)) as st:
        st.db.execute(
            "INSERT INTO files VALUES ('k', 1, 1, ?)", (json.dumps({"s": f"Note {CANARY}"}),)
        )
        st.db.commit()
    with closing(Ledger(v)) as led:
        led.put("extract", pid, "done")
    recall_log.log_recall(v, "keepfold_recall", f"{CANARY} car", [pid])
    assert logwriter.flush(v)
    storage._save(
        v, "01ARZ3NDEKTSV4RRFFQ69G5FAV", [{"role": "user", "text": f"Note {CANARY}"}], True
    )
    assert localstate_move.ensure(vroot)["state"] == "migrated"
    d = dirp(vroot)

    def holding(folder):
        return sorted(
            p.relative_to(folder).as_posix()
            for p in folder.rglob("*")
            if p.is_file() and CANARY.encode() in p.read_bytes()
        )

    assert {"chat-import.sqlite", "recall-log.jsonl"} <= set(holding(d))
    forget.forget(v, pid)
    assert holding(d) == [] and holding(vroot / ".keepfold") == []


def test_compact_answer_has_ls(vroot):
    import anyio

    from keepfold import brain_host

    sent = []

    class Conn:
        async def send(self, obj):
            sent.append(obj)

    anyio.run(brain_host.compact_op(vroot), Conn(), {})
    assert sent[0]["ok"] is True and sent[0]["ls"] == localstate.PROTOCOL == 1


def test_the_brain_starts_the_move_and_never_fails_on_it(vroot, monkeypatch):
    import logging

    from keepfold import brain_host

    calls = []
    monkeypatch.setattr(
        localstate_move, "auto", lambda root, **kw: calls.append(root) or {"state": "migrated"}
    )
    log = logging.getLogger("test-brain")
    brain_host._local_state(vroot, log)
    assert calls == [vroot]

    def boom(root, **kw):
        raise RuntimeError("x")

    monkeypatch.setattr(localstate_move, "auto", boom)
    brain_host._local_state(vroot, log)  # swallowed


def test_app_start_job(vroot, monkeypatch):
    import types

    from keepfold.app.server import lifecycle

    started = []

    class Jobs:
        def start(self, name, section, fn, **kw):
            job = types.SimpleNamespace(say=lambda line: None)
            started.append((name, fn(job)))
            return {"job": name}

    monkeypatch.setattr(localstate_move, "needed", lambda root: True)
    monkeypatch.setattr(
        localstate_move, "auto", lambda root, say=None: {"state": "migrated", "message": "done"}
    )
    app = types.SimpleNamespace(root=vroot, jobs=Jobs())
    assert lifecycle.start_local_move(app) == {
        "job": "Moving this computer's data out of the vault"
    }
    assert started == [("Moving this computer's data out of the vault", {"ok": True})]
    monkeypatch.setattr(localstate_move, "needed", lambda root: False)
    assert lifecycle.start_local_move(app) is None  # nothing to do: no job
    assert lifecycle._move_state(vroot, print) is None
    monkeypatch.setattr(localstate_move, "needed", lambda root: True)
    assert lifecycle._move_state(vroot, print)["state"] == "migrated"  # a running job's end


def test_the_entry_announces_in_the_background(monkeypatch):
    from keepfold import entry

    seen = []
    monkeypatch.setattr(localstate_move, "announce", lambda **kw: seen.append(kw))
    entry._announce()
    assert seen == [{"background": True}]


def test_migrate_command_reports_part(vroot, monkeypatch, fake_app):
    from typer.testing import CliRunner

    from keepfold.cli import app

    make_stores(vroot, "cli")
    r = CliRunner().invoke(app, ["migrate", "--vault", str(vroot)])
    assert r.exit_code == 0, r.output
    assert (
        "This computer's data for" in r.output
        and "moved this computer's own data" in r.output.lower()
    )
    assert ptr(vroot)["loc"] == "local"
    # a refusal is exit 2 ("blocked"), and `--json` carries the part
    p = sleeper()
    try:
        (Path.home() / ".keepfold").mkdir(parents=True, exist_ok=True)
        (Path.home() / ".keepfold" / "app.json").write_text(
            json.dumps({"port": fake_app, "token": "x", "pid": p.pid}), encoding="utf-8"
        )
        other = vroot.parent / "other"
        shutil.copytree(vroot, other)
        shutil.rmtree(other / ".keepfold" / "night.sqlite", ignore_errors=True)
        (other / ".keepfold" / "recall-log.jsonl").write_text('{"ts":"1"}\n', encoding="utf-8")
        r = CliRunner().invoke(app, ["migrate", "--json", "--vault", str(other)])
        assert r.exit_code == 2, r.output
        part = json.loads(r.output)["local_state"][0]
        assert (
            part["state"] == "blocked"
            and part["local_state"] == "refused"
            and p.pid in part["pids"]
        )
    finally:
        p.kill()
        p.wait(10)


def test_pids_snapshot_and_the_tidy_use_it(monkeypatch):
    rows_ = REAL_SNAPSHOT()
    mine = [r for r in rows_ if r[0] == os.getpid()]
    assert mine and mine[0][1] == os.getppid() and mine[0][2]
    from keepfold.session import upkeep

    monkeypatch.setattr(pids, "snapshot", REAL_SNAPSHOT)
    names = upkeep._process_names()
    assert names and any("python" in n.casefold() for n in names)
    monkeypatch.setattr(pids, "snapshot", lambda: [(1, 0, "git.exe"), (2, 1, "python.exe")])
    assert upkeep._git_running() is True


def test_never_real_home(vroot, home):
    make_stores(vroot)
    localstate_move.announce()
    localstate_move.ensure(vroot)
    for p in (
        localstate_move._live_dir(),
        localstate_move._lock_path(vroot),
        dirp(vroot),
        localstate.ptr_path(vroot),
    ):
        assert p.resolve().is_relative_to(home.resolve()), p


def test_a_damaged_store_stays_in_the_vault(vroot):
    """A store file that is no database cannot be copied checked: the move rolls back and the
    stores stay where they are (opening it sets it aside, and the next try goes on)."""
    make_stores(vroot, "damaged")
    (vroot / ".keepfold" / "chat-import.sqlite").write_bytes(b"not a database at all" * 50)
    before = {r: (vroot / ".keepfold" / r).read_bytes() for r in STORES}
    got = localstate_move.ensure(vroot)
    assert got["state"] == "refused" and "could not be copied" in got["message"], got
    assert ptr(vroot)["loc"] == "vault" and not dirp(vroot).exists()
    assert {r: (vroot / ".keepfold" / r).read_bytes() for r in STORES} == before
