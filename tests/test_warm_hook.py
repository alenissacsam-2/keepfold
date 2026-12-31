"""The warm prime hook. `keepfold prime-hook` asks the running app's brain port first
(keepfold.brain_client) and prints its answer byte for byte; it takes today's cold path only
when the app did nothing with the prompt, and prints nothing once the op was sent and the answer
never came. Real listeners on OS-chosen ports, a temp home, vault_mini copies."""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time

import pytest

from keepfold import brain_client, brain_host, entry, flags, pids, prime, prime_hook, taint
from keepfold.app import brain, status
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

TOKEN = "t" * 43
SID = "chat-1"


def cfg(home, text: str) -> None:
    (home / ".keepfold").mkdir(exist_ok=True)
    (home / ".keepfold" / "config.yaml").write_text(text, encoding="utf-8")


def payload(prompt="How does a car motor work?", sid=SID, **kw) -> str:
    return json.dumps(
        {"session_id": sid, "hook_event_name": "UserPromptSubmit", "prompt": prompt, **kw}
    )


@pytest.fixture
def up(home, monkeypatch):
    """Start a Brain for a vault root, as the app does (app.json holds its key); closed after.
    The hook's budget is the most it may ask, and it waits long: a busy test machine must not
    turn an equal answer late or lost (the timing tests set their own)."""
    monkeypatch.setattr(brain_client, "BUDGET_MS", brain.BUDGET_MAX_MS)
    monkeypatch.setattr(brain_client, "SLACK_S", 30.0)
    cfg(home, "app: {warm_hook: true}\n")
    (home / ".keepfold" / "app.json").write_text(
        json.dumps({"port": 1, "token": TOKEN, "pid": os.getpid()}), encoding="utf-8"
    )
    made = []

    def start(root):
        made.append(brain.Brain(TOKEN, root=lambda: root))
        return made[-1]

    yield start
    for b in made:
        b.close()


@pytest.fixture
def calls(monkeypatch):
    """`mark_first` of every prime_hook.answer call: True is the cold path, False the app's."""
    seen, real = [], prime_hook.answer

    def spy(*a, **k):
        seen.append(k.get("mark_first", True))
        return real(*a, **k)

    monkeypatch.setattr(prime_hook, "answer", spy)
    return seen


def hook(monkeypatch, capsys, raw: str, vault) -> str:
    """`keepfold prime-hook`'s stdout for `raw`, run as the console script runs it."""
    monkeypatch.setenv("KEEPFOLD_VAULT", str(vault))
    monkeypatch.setattr(sys, "argv", ["keepfold", "prime-hook"])
    monkeypatch.setattr(taint, "read_stdin", lambda: raw)
    entry.main()  # returns: exit 0
    return capsys.readouterr().out


def ring_text(root, b=None) -> str:
    """The vault's ring file, once `b` (the Brain) kept its row: it lands after the answer."""
    deadline = time.monotonic() + 10
    while b is not None and not (root / prime_hook.RING).is_file() and time.monotonic() < deadline:
        time.sleep(0.02)
    while True:
        try:
            return (root / prime_hook.RING).read_text(encoding="utf-8")
        except PermissionError:
            # Windows refuses a read while the writer's os.replace swaps the file in
            if time.monotonic() > deadline:
                raise
            time.sleep(0.02)


def ring(root, b=None) -> list[dict]:
    return json.loads(ring_text(root, b))


def rows(b, n=1) -> list[str]:
    """The Brain's in-memory ring classes, once it holds `n` rows."""
    deadline = time.monotonic() + 10
    while len(b.ring) < n and time.monotonic() < deadline:
        time.sleep(0.02)
    return [r["c"] for r in b.ring]


@pytest.fixture
def two(root, tmp_path):
    """Two identical vaults: one for the cold run, one for the warm."""
    return root, shutil.copytree(root, tmp_path / "warm")


@pytest.mark.parametrize(
    "prompt",
    [
        "How does a car motor work?",
        "Explain heaps\n//pref: Replies in British English",
        "//off\nplan my week",
    ],
)
def test_warm_equals_cold(two, up, calls, monkeypatch, capsys, prompt):
    monkeypatch.setattr(brain_host, "_clock", lambda: 0.0)  # a stalled runner cannot make it "lost"
    cold_root, warm_root = two
    cold = hook(monkeypatch, capsys, payload(prompt), cold_root)  # no brain.json yet
    assert calls == [True] and cold.startswith('{"hookSpecificOutput"')
    b = up(warm_root)
    warm = hook(monkeypatch, capsys, payload(prompt), warm_root)
    assert calls == [True, False]  # answered in the app; no cold run
    assert warm == cold
    kept = ring(warm_root, b)
    assert [r["c"] for r in kept] == ["warm"] and set(kept[0]) == {"c", "ms"}
    assert [r["c"] for r in ring(cold_root)] == ["cold"]  # the cold hook's own row
    for r in (cold_root, warm_root):
        text = ring_text(r)
        assert "heaps" not in text and "week" not in text and SID not in text
    if "//pref" in prompt:
        assert "Keepfold saved" in warm
    if "//off" not in prompt:  # marked primed: a later prompt gets only what is new
        assert SID in (warm_root / prime_hook.STATE).read_text(encoding="utf-8").split()


def test_an_answer_past_its_budget_is_lost(root, home, monkeypatch):
    """Driven by the injected clock: 0 s to 100 s is far past any budget plus slack."""
    ticks = iter([0.0, 100.0])
    monkeypatch.setattr(brain_host, "_clock", lambda: next(ticks))
    monkeypatch.setattr(brain_host, "_warm", lambda r: True)
    monkeypatch.setattr(prime_hook, "answer", lambda *a, **k: ("out", None))
    cfg(home, "app: {warm_hook: true}\n")
    req = {"raw": payload(), "client": "claude", "budget_ms": 100, "vault_env": str(root)}
    got, row = brain_host.prime(root, {**req, "cwd": None, "project": None})
    assert got["ok"] and row["c"] == "lost" and row["ms"] == 100_000


def test_a_pref_is_saved_once(two, up, monkeypatch, capsys):
    """The warm path saves a //pref in the app only; the same prompt cold saves the same."""
    cold_root, warm_root = two
    prompt = "Explain heaps\n//pref: Replies in British English"
    hook(monkeypatch, capsys, payload(prompt), cold_root)
    up(warm_root)
    hook(monkeypatch, capsys, payload(prompt), warm_root)

    def count(r):
        return (r / "me" / "preferences.md").read_text(encoding="utf-8").count("British English")

    assert count(warm_root) == count(cold_root) == 1


# -- the cold path: only when the app did nothing with the prompt ------------------------------


def dead_pid() -> int:
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    assert not pids.alive(p.pid)
    return p.pid


def closed_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.mark.parametrize("case", ["no brain.json", "hook false", "dead pid", "refused", "no key"])
def test_each_fallback_runs_cold(root, home, up, calls, monkeypatch, capsys, case):
    f = brain.brain_file()
    if case != "no brain.json":
        live = up(root)
        found = json.loads(f.read_text(encoding="utf-8"))
        found.update(
            {
                "hook false": {"hook": False},
                "dead pid": {"pid": dead_pid()},
                "refused": {"port": closed_port()},
            }.get(case, {})
        )
        f.write_text(json.dumps(found), encoding="utf-8")
        if case == "no key":
            (home / ".keepfold" / "app.json").unlink()
    assert brain_client.prime(payload()) is None
    out = hook(monkeypatch, capsys, payload(), root)
    assert calls == [True] and out.startswith('{"hookSpecificOutput"')
    if case != "no brain.json":
        assert not live.ring  # the app never saw the prompt
    assert [r["c"] for r in ring(root)] == ["cold"]
    monkeypatch.setattr(brain_client, "logging_off", lambda: True)
    assert brain_client.prime(payload(sid="chat-2")) == ""  # during logoff: nothing at all
    assert hook(monkeypatch, capsys, payload(sid="chat-2"), root) == "" and calls == [True]
    assert len(ring(root)) == 1


def test_the_hook_off_in_the_app_writes_hook_false(root, home, up, calls, monkeypatch, capsys):
    cfg(home, "app: {warm_hook: false}\n")
    up(root)
    assert json.loads(brain.brain_file().read_text(encoding="utf-8"))["hook"] is False
    assert hook(monkeypatch, capsys, payload(), root) and calls == [True]


def test_a_refusal_before_anything_runs_goes_cold(two, home, up, calls, monkeypatch, capsys):
    """The app refuses a vault other than app.root, and the hook switched off since it started;
    either way it ran nothing, so the cold path is safe."""
    cold_root, warm_root = two
    b = up(warm_root)
    out = hook(monkeypatch, capsys, payload(), cold_root)  # the hook's vault is not app.root
    assert calls == [True] and out.startswith('{"hookSpecificOutput"')
    assert [r["c"] for r in ring(warm_root, b)] == ["vault"]
    assert not (warm_root / prime_hook.STATE).exists()
    cfg(home, "app: {warm_hook: false}\n")
    assert hook(monkeypatch, capsys, payload(sid="chat-2"), warm_root) and calls == [True, True]
    assert len(b.ring) == 1


def test_a_bare_brain_is_not_ready(home):
    """Brain without a vault getter: hook false in brain.json, and `prime` not ready."""
    b = brain.Brain(TOKEN)
    try:
        assert json.loads(brain.brain_file().read_text(encoding="utf-8"))["hook"] is False
    finally:
        b.close()


def test_a_prompt_too_big_for_one_op_line_goes_cold(root, up):
    b = up(root)
    assert brain_client.prime(payload("x" * brain_client.OP_MAX)) is None
    assert not b.ring


# -- after the op was sent: nothing, never a second (cold) run --------------------------------


def test_a_timeout_prints_nothing_and_exits_0(root, up, calls, monkeypatch, capsys):
    monkeypatch.setattr(brain_client, "BUDGET_MS", 100)
    monkeypatch.setattr(brain_client, "SLACK_S", 0.1)

    def slow(r, req):
        time.sleep(1.5)  # far past the 0.2 s budget, so a loaded CI box still tells the two apart
        return {"ok": True, "out": "too late", "ms": 1500, "late": False}, {"c": "lost", "ms": 1500}

    monkeypatch.setattr(brain, "prime", slow)
    b = up(root)
    start = time.monotonic()
    assert hook(monkeypatch, capsys, payload(), root) == ""
    assert time.monotonic() - start < 1.2 and calls == []
    assert rows(b) == ["lost"]  # the late answer still leaves its row


def test_a_drop_after_the_op_prints_nothing(root, up, calls, monkeypatch, capsys):
    def broken(r, req):
        raise RuntimeError("boom")

    monkeypatch.setattr(brain, "prime", broken)
    up(root)
    assert hook(monkeypatch, capsys, payload(), root) == "" and calls == []
    assert "boom" not in capsys.readouterr().err


def test_a_late_warm_prime_leaves_the_chat_unmarked(root, up, monkeypatch, capsys):
    """The app answers at its budget with the nudge; the chat stays unmarked, so the next
    prompt is primed again, cheaply."""
    import threading

    gate, core = threading.Event(), prime.core
    monkeypatch.setattr(prime, "core", lambda *a: gate.wait(30) and core(*a))
    monkeypatch.setattr(brain_client, "BUDGET_MS", 300)
    b = up(root)
    out = json.loads(hook(monkeypatch, capsys, payload(), root))
    assert out["hookSpecificOutput"]["additionalContext"] == prime_hook.NUDGE
    assert rows(b) == ["late"]
    assert not (root / prime_hook.STATE).exists()
    gate.set()
    # the real prime now runs beside the freed one and took 281 of these 300 ms on a quiet
    # box: only the first prompt needs the short budget, the retry must not race it
    monkeypatch.setattr(brain_client, "BUDGET_MS", brain.BUDGET_MAX_MS)
    again = json.loads(hook(monkeypatch, capsys, payload("And the gearbox?"), root))
    assert again["hookSpecificOutput"]["additionalContext"].startswith(prime_hook.HEAD)
    assert SID in (root / prime_hook.STATE).read_text(encoding="utf-8").split()


# -- prime_hook.run's new parameters ----------------------------------------------------------


def test_mark_first_and_marking_on_success(root, monkeypatch):
    monkeypatch.setenv("KEEPFOLD_VAULT", str(root))

    def boom(*a):
        raise RuntimeError("broken")

    core = prime.core
    monkeypatch.setattr(prime, "core", boom)
    out, late = prime_hook.answer(payload(sid="warm-fail"), mark_first=False)
    assert prime_hook.NUDGE in out and late is None
    prime_hook.answer(payload(sid="cold-fail"))
    assert (root / prime_hook.STATE).read_text(encoding="utf-8").split() == ["cold-fail"]
    monkeypatch.setattr(prime, "core", core)
    out, _ = prime_hook.answer(payload(sid="warm-fail"), mark_first=False)
    assert prime_hook.HEAD in out
    assert "warm-fail" in (root / prime_hook.STATE).read_text(encoding="utf-8").split()


def test_dirs_and_vault_env_stand_in_for_the_process(root, home, tmp_path, monkeypatch):
    shut = tmp_path / "client-repo"
    shut.mkdir()
    cfg(home, f"exclude: ['{shut.as_posix()}']\n")
    raw = payload()
    for dirs in ((str(shut), None), (str(tmp_path), str(shut / "sub"))):
        assert prime_hook.answer(raw, dirs=dirs, vault_env=str(root)) == ("", None)
    assert prime_hook.answer(raw, dirs=(str(tmp_path), None), vault_env="")[0] == ""  # no vault
    assert (
        prime_hook.HEAD
        in prime_hook.answer(raw, dirs=(str(tmp_path), None), vault_env=str(root))[0]
    )
    assert prime_hook.root_for("") is None and prime_hook.root_for(str(root)) == root
    cfg(home, f"vault: '{root.as_posix()}'\n")
    assert taint._same_dir(prime_hook.root_for(str(tmp_path)), root)  # env names another


def test_brain_client_imports_no_ruamel(home):
    code = (
        "import json, sys\n"
        "from keepfold import brain_client\n"
        "out = brain_client.prime('{}')\n"
        "print(json.dumps({'out': out, 'mods': sorted(m for m in sys.modules if m.split('.')"
        "[0] in ('ruamel', 'yaml', 'keepfold'))}))\n"
    )
    r = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        timeout=60,
        env={**os.environ, "HOME": str(home), "USERPROFILE": str(home)},
    )
    got = json.loads(r.stdout)
    assert got == {
        "out": None,
        "mods": [
            "keepfold",
            "keepfold.brain_client",
            "keepfold.brain_proto",
            "keepfold.kfhome",  # stdlib only, by design (its docstring)
            "keepfold.pids",
        ],
    }


# -- on by default; the cold row; the Status row ----------------------------------------------


def test_the_warm_hook_is_on_by_default(root, home):
    assert flags.warm_hook() is True
    b = brain.Brain(TOKEN, root=lambda: root)
    try:
        assert json.loads(brain.brain_file().read_text(encoding="utf-8"))["hook"] is True
    finally:
        b.close()
    cfg(home, "app: {warm_hook: false}\n")
    assert flags.warm_hook() is False


def test_a_cold_row_skips_a_busy_lock_and_keeps_20(root, monkeypatch):
    lock = root / ".keepfold" / "lock"  # another live process's write, as the hook sees it
    lock.parent.mkdir(exist_ok=True)
    lock.write_text(f"{os.getppid()} {time.time():.3f} {socket.gethostname()}")
    waits, real = [], Vault.lock  # the contract is the wait asked for: wall time overruns on load

    def spy(self, timeout=5.0):
        waits.append(timeout)
        return real(self, timeout)

    with monkeypatch.context() as m:
        m.setattr(Vault, "lock", spy)
        try:
            prime_hook.ring_add(root, {"c": "cold", "ms": 5})
        finally:
            lock.unlink()
    assert waits == [0.2] and not (root / prime_hook.RING).exists()
    for i in range(25):
        prime_hook.ring_add(root, {"c": "cold", "ms": i})
    assert [r["ms"] for r in prime_hook.ring(root)] == list(range(5, 25))
    prime_hook.ring_add(root.parent / "nowhere", {"c": "cold", "ms": 1})  # no vault: no row
    assert not (root.parent / "nowhere").exists()


def put(root, classes, ms=100):
    (root / prime_hook.RING).write_text(
        json.dumps([{"c": c, "ms": ms} for c in classes]), encoding="utf-8"
    )


def test_the_status_row(root, home, up):
    assert status.prompt_row(root) is None  # nothing has run
    (root / ".keepfold").mkdir(exist_ok=True)
    ms = list(range(100, 1100, 100))  # 8 of 10 on time: still ok; p95 is the slowest of 10
    rows = (
        [{"c": "warm", "ms": m} for m in ms[:7]]
        + [{"c": "cold", "ms": 800}]
        + [{"c": "lost", "ms": m} for m in ms[8:]]
        + [{"c": "vault", "ms": 0}]
    )
    (root / prime_hook.RING).write_text(json.dumps(rows), encoding="utf-8")
    assert status.prompt_row(root) == {
        "id": "prompt",
        "label": "Prompt context",
        "state": "ok",
        "action": None,
        "value": "8 of the last 10 on time (p95 1.00 s)",
        "detail": None,
    }
    put(root, ["warm", "cold", "late", "cold-late", "lost", "vault"])
    got = status.prompt_row(root)
    assert got["state"] == "warn" and got["value"] == "2 of the last 5 on time (p95 0.10 s)"
    assert got["detail"] == "Some AI apps got your context late; Keepfold keeps trying."
    b = up(root)  # the running app's ring wins once it holds rows
    assert status.prompt_row(root)["state"] == "warn"
    b.ring.append({"c": "warm", "ms": 610})
    assert status.prompt_row(root)["value"] == "1 of the last 1 on time (p95 0.61 s)"
    cfg(home, "app: {warm_hook: false}\n")
    assert status.prompt_row(root) is None
