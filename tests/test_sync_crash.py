"""O4: the crash matrix. One prepared pair of devices (different pages edited, an edit both sides
made, a new page and an event on each side, a forget on A, an edit of the forgotten page on B) goes
through rounds A, B, A, B. For every numbered stop (`crashpoint.point`) of every round, a copy of
the world is stopped there, the round is run again, the rest follow, and the two vaults must end up
as the uncrashed run's: the same pages, each event once, the same forget ledger, no forgotten text.
`KEEPFOLD_SYNC_CRASH_AFTER` itself is tried in a real process at the end."""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import _vault
from sync_world import World, commit, edit, event_ids, ledger_ids, log_event, pages, pair

from keepfold import forget, session, verify_forgotten
from keepfold.sync import crashpoint, engine
from keepfold.vault import Vault

PHRASE = "Royal Enfield Hunter"
ROUNDS = ["a", "b", "a", "b"]
SETTLE = ["a", "b", "a", "b"]  # rounds after the matrix's own, so both sides finish
CLOCK = "2026-12-24T10:00:00Z"


class Crash(Exception):
    pass


@pytest.fixture(autouse=True)
def fixed(monkeypatch):
    """A fixed bundle time (conflict copies are named from it) and no git commits (one process
    per commit is the whole cost of a round here; `resolve` still reads git for its base)."""
    monkeypatch.setattr(engine, "_stamp", lambda: CLOCK)
    monkeypatch.setattr(session, "_commit", lambda *a, **k: None)


@pytest.fixture
def prepared(tmp_path):
    """The two devices after pairing and the edits of the module doc, before any round."""
    v = Vault(_vault(tmp_path / "src", commit=True, contract=True))
    v.create_note("note", "zebra", {"title": "Zebra"}, "# Zebra\n\nstripes\n")
    v.create_note("note", "bike", {"title": "Bike"}, f"# Bike\n\nI ride a {PHRASE}.\n")
    commit(v.root)
    w = pair(tmp_path / "world", v.root)
    commit(w.paths["b"])
    with w.on("a"):
        a = w.vault("a")
        edit(a, "note", "zebra", lambda t: t.replace("# Zebra\n", "# Zebra\n\nfirst\n"))
        a.create_note("note", "lion", {"title": "Lion"}, "# Lion\n\nmane\n")
        log_event(a, "lions")
        log_event(a, f"{PHRASE} on the road")
        forget.forget(a, "bike", also=(PHRASE,))
    with w.on("b"):
        b = w.vault("b")
        edit(b, "note", "zebra", lambda t: t + "\nlast\n")
        b.create_note("note", "fox", {"title": "Fox"}, "# Fox\n\ntail\n")
        log_event(b, "foxes")
        edit(b, "note", "bike", lambda t: t + "Still riding it.\n")
    return w


def signature(w: World) -> dict:
    out = {}
    for who in ("a", "b"):
        ids = event_ids(w.paths[who])
        assert len(ids) == len(set(ids)), f"{who}: an event is in the files twice"
        out[who] = {
            "pages": pages(w.paths[who]),
            "events": sorted(ids),
            "ledger": sorted(ledger_ids(w, who)),
        }
    return out


def differences(got: dict, want: dict) -> list[str]:
    """What differs between two signatures, named (pages by path, events by id)."""
    out = []
    for who in ("a", "b"):
        g, w = got[who], want[who]
        out += [f"{who} page {p}" for p in g["pages"].keys() ^ w["pages"].keys()]
        out += [
            f"{who} page {p} differs"
            for p in g["pages"].keys() & w["pages"].keys()
            if g["pages"][p] != w["pages"][p]
        ]
        out += [f"{who} event {e}" for e in set(g["events"]) ^ set(w["events"])]
        out += [f"{who} ledger" for _ in set(g["ledger"]) ^ set(w["ledger"])]
    return out


def assert_nothing_forgotten_is_left(w: World) -> None:
    for who in ("a", "b"):
        rep = verify_forgotten.verify(w.paths[who], PHRASE, home=w.dev[who].home / ".keepfold")
        assert rep["exit"] == 0, (who, rep["found"])


def arm(k: int) -> None:
    def stop(n: int) -> None:
        if n == k:
            raise Crash

    crashpoint.hook = stop


def run(w: World, order: list[str]) -> list[int]:
    """The rounds of `order`, the stops each one met."""
    met = []
    for who in order:
        w.sync(who)
        met.append(crashpoint.met)
    return met


@pytest.fixture
def reference(prepared, tmp_path):
    """(stops met by each of ROUNDS, the signature after ROUNDS and SETTLE), uncrashed."""
    w = prepared.clone(tmp_path / "ref")
    met = run(w, ROUNDS)
    run(w, SETTLE)
    sig = signature(w)
    assert_nothing_forgotten_is_left(w)
    a, b = sig["a"]["pages"], sig["b"]["pages"]
    assert a == b  # the clean run converges; so must every crashed one
    assert not [p for p in a if "bike" in p] and any("lion" in p for p in a)
    assert any("fox" in p for p in a) and not [p for p in a if "sync-conflict" in p]
    return met, sig


@pytest.mark.parametrize("index", range(len(ROUNDS)))
def test_every_crash_point_of_every_round_converges_to_the_clean_run(
    index, prepared, reference, tmp_path
):
    met, want = reference
    prefix = prepared.clone(tmp_path / f"prefix{index}")
    run(prefix, ROUNDS[:index])
    for k in range(1, met[index] + 1):
        w = prefix.clone(tmp_path / f"try{index}-{k}")
        arm(k)
        try:
            with pytest.raises(Crash):
                w.sync(ROUNDS[index])
        finally:
            crashpoint.hook = None
        run(w, ROUNDS[index:])  # the same round again, then the rest
        run(w, SETTLE)
        assert not differences(signature(w), want), f"round {index}, step {k}"
        assert_nothing_forgotten_is_left(w)


def test_the_environment_variable_ends_a_real_process_and_the_next_round_finishes(
    prepared, reference, tmp_path
):
    """KEEPFOLD_SYNC_CRASH_AFTER=k kills `keepfold sync now` (exit 86); a clean run after it
    gives the uncrashed run's vaults."""
    _, want = reference
    w = prepared.clone(tmp_path / "real")
    env = {
        **os.environ,
        "USERPROFILE": str(w.dev["a"].home),
        "HOME": str(w.dev["a"].home),
        "PYTHONPATH": os.pathsep.join(sys.path),
    }
    cmd = [
        sys.executable,
        "-m",
        "keepfold",
        "sync",
        "now",
        "--vault",
        str(w.paths["a"]),
        "--folder",
        str(w.relay),
    ]
    killed = subprocess.run(
        cmd, env={**env, crashpoint.CRASH_ENV: "3"}, capture_output=True, text=True, timeout=300
    )
    assert killed.returncode == 86, killed.stderr[-500:]
    assert f"CRASHPOINT {crashpoint.CRASH_ENV}=3" in killed.stderr
    again = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=300)
    assert again.returncode == 0, again.stderr[-500:]
    run(w, ["b", "a", "b"])
    run(w, SETTLE)
    got = signature(w)
    assert got["a"]["pages"] == want["a"]["pages"] and got["b"]["events"] == want["b"]["events"]
    assert Path(w.relay).is_dir()
