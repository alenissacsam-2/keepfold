"""The shell's Hub page (keepfold.tui.pages.hub): the joined hub's facts, the latency samples
(a fake transport, no ssh, only while the page shows, a cadence by multiplex), devices read only,
the secret salt never drawn, and golden frames for the local and the joined page."""

from __future__ import annotations

import contextlib
import json
import os
from datetime import datetime
from pathlib import Path

import pytest

from keepfold import devicekeys
from keepfold.remote import config as remote_config
from keepfold.remote import transport
from keepfold.tui import jobs
from keepfold.tui.boot import Ctx
from keepfold.tui.pages import hub
from keepfold.tui.state import Shell

NOW = datetime(2026, 12, 30, 9, 41).timestamp()
FIXTURES = Path(__file__).parent / "fixtures" / "tui"
SALT = "5a17" * 16  # a recognisable label_salt: it must never reach a frame
SIZES = ((150, 40), (120, 34), (80, 24))
PROBE = {
    "server": {"version": "0.21.9", "brain": "running", "index": "fresh"},
    "error": None,
    "ms": 41,
}


def screen_text(frame) -> str:
    return "\n".join("".join(cell[0] for cell in row).rstrip() for row in frame.cells)


def fake_config(*, multiplex: bool = True):
    return remote_config.Remote(
        host="hub.example",
        user="alen",
        port=2222,
        label_salt=SALT,
        ssh_path="/usr/bin/ssh",
        multiplex=multiplex,
        joined_at="2026-12-01T00:00:00Z",
        server_version="0.21.9",
    )


@pytest.fixture
def joined_config(monkeypatch):
    """A joined computer: `remote.config.load` answers with the fake config (never the real one)."""
    box = {"cfg": fake_config()}
    monkeypatch.setattr(remote_config, "load", lambda: box["cfg"])
    monkeypatch.setattr(Shell, "vault_label", property(lambda self: "hub:~/vault"))
    return box


class FakeLink:
    """`transport.run` with no ssh: answers from a script, remembers every call."""

    def __init__(self, replies) -> None:
        self.replies, self.calls = list(replies), []

    def __call__(self, cfg, tokens, stdin_bytes, cap_s):
        self.calls.append((list(tokens), stdin_bytes, cap_s))
        return self.replies.pop(0) if self.replies else self.replies_last

    replies_last = transport.RunResult(
        0, json.dumps({"ok": True, "vault": True, "guard": "ok", "version": "0"}).encode(), []
    )


OK = FakeLink([]).replies_last
DOWN = transport.RunResult(255, b"", ["ssh: connect to host hub.example: Connection refused"])
TIMED_OUT = transport.RunResult(transport.TIMED_OUT, b"", [])


def make_shell(*, joined: bool = True, root=None) -> Shell:
    ctx = Ctx(root=root, joined=joined)
    ctx.hub = PROBE if joined else None
    if joined:  # what boot.step_hub keeps for the draw loop
        with contextlib.suppress(remote_config.RemoteConfigError):
            ctx.hub_cfg = remote_config.load()
    shell = Shell(ctx, spawner=jobs.Spawner(threaded=False))
    shell.page = "home"
    return shell


def visit(shell: Shell, now: float = NOW) -> None:
    shell.goto("hub", now)
    shell.spawner.pump()


def beat(shell: Shell, now: float) -> None:
    shell.tick(now)
    shell.spawner.pump()


def samples(shell: Shell) -> list:
    return shell.page_state["hub"].samples


# ---------- the ping ----------


def test_ping_asks_the_hook_over_the_transport_and_measures_it(monkeypatch):
    link = FakeLink([OK])
    monkeypatch.setattr(transport, "run", link)
    ms = hub.ping(fake_config())
    assert isinstance(ms, int) and ms >= 0
    tokens, stdin, cap = link.calls[0]
    assert tokens[1:] == ["remote-hook", "ping", "--remote-protocol", "1"]
    assert stdin == b"{}" and cap == hub.PING_CAP_S


@pytest.mark.parametrize(
    "reply",
    [
        DOWN,
        TIMED_OUT,
        transport.RunResult(0, b"not json", []),
        transport.RunResult(0, b'{"ok": false}', []),
        transport.RunResult(0, b"[1]", []),
    ],
)
def test_a_failed_ping_is_none(monkeypatch, reply):
    monkeypatch.setattr(transport, "run", FakeLink([reply]))
    assert hub.ping(fake_config()) is None


# ---------- sampling: only while the page shows, one at a time, by cadence ----------


def test_samples_come_only_while_the_hub_page_shows(monkeypatch, joined_config):
    link = FakeLink([OK] * 20)
    monkeypatch.setattr(transport, "run", link)
    shell = make_shell()
    for i in range(5):
        beat(shell, NOW + i * 10)  # on Home: nothing is asked
    assert link.calls == []
    visit(shell)
    beat(shell, NOW)
    assert len(link.calls) == 1 and len(samples(shell)) == 1
    shell.goto("settings", NOW + 1)
    for i in range(2, 8):
        beat(shell, NOW + i * 10)  # left: no more pings
    assert len(link.calls) == 1


def test_the_cadence_is_one_second_with_multiplex_and_four_without(monkeypatch, joined_config):
    for multiplex, every in ((True, 1.0), (False, 4.0)):
        joined_config["cfg"] = fake_config(multiplex=multiplex)
        link = FakeLink([OK] * 20)
        monkeypatch.setattr(transport, "run", link)
        shell = make_shell()
        visit(shell)
        beat(shell, NOW)
        beat(shell, NOW + every - 0.1)
        assert len(link.calls) == 1, multiplex  # not yet
        beat(shell, NOW + every)
        assert len(link.calls) == 2, multiplex


def test_one_sample_is_in_flight_at_a_time(monkeypatch, joined_config):
    link = FakeLink([OK] * 5)
    monkeypatch.setattr(transport, "run", link)
    shell = make_shell()
    visit(shell)
    shell.tick(NOW)  # started, its answer not yet pumped
    shell.tick(NOW + 5)
    shell.tick(NOW + 10)
    assert len(link.calls) == 1
    shell.spawner.pump()
    beat(shell, NOW + 11)
    assert len(link.calls) == 2


def test_a_failed_ping_is_a_gap_and_the_header_says_unreachable(monkeypatch, joined_config):
    monkeypatch.setattr(transport, "run", FakeLink([OK, DOWN]))
    shell = make_shell()
    visit(shell)
    beat(shell, NOW)
    beat(shell, NOW + 1)
    assert samples(shell)[-1] is None and samples(shell)[0] is not None
    text = screen_text(shell.canvas(120, 34, NOW + 1))
    assert "unreachable" in text.split("\n")[4] and "no answer" in text and "1 failed" in text


def test_an_answer_of_an_earlier_visit_is_dropped(monkeypatch, joined_config):
    monkeypatch.setattr(transport, "run", FakeLink([OK] * 5))
    shell = make_shell()
    visit(shell)
    shell.tick(NOW)  # in flight, visit 1
    shell.goto("home", NOW + 1)
    visit(shell, NOW + 2)  # visit 2 begins
    shell.spawner.pump()  # visit 1's answer lands
    assert samples(shell) == []
    assert shell.page_state["hub"].in_flight is False


def test_local_never_pings(monkeypatch):
    link = FakeLink([OK])
    monkeypatch.setattr(transport, "run", link)
    shell = make_shell(joined=False)
    visit(shell)
    beat(shell, NOW)
    assert link.calls == []


# ---------- what is drawn ----------


def test_the_facts_and_the_probe_are_drawn_and_no_secret_is(monkeypatch, joined_config):
    monkeypatch.setattr(transport, "run", FakeLink([OK] * 3))
    shell = make_shell()
    visit(shell)
    beat(shell, NOW)
    for cols, rows in SIZES:
        text = screen_text(shell.canvas(cols, rows, NOW))
        for secret in remote_secret_values():
            assert secret not in text
        assert "label_salt" not in text and "salt" not in text.lower()
        assert "hub.example" in text and "Connection" in text
    wide = screen_text(shell.canvas(120, 34, NOW))
    for word in (
        "alen@hub.example:2222",
        "ssh",
        "shared connection",
        "0.21.9",
        "running on the hub",
        "41 ms",
    ):
        assert word in wide


def remote_secret_values() -> list[str]:
    from keepfold.remote import status

    cfg = fake_config()
    return [getattr(cfg, key) for key in status.SECRET_KEYS]


def test_the_page_keeps_only_the_named_facts(monkeypatch, joined_config):
    shell = make_shell()
    visit(shell)
    st = shell.page_state["hub"]
    flat = " ".join(f"{k} {v}" for k, v in st.facts)
    assert SALT not in flat and "ssh_path" not in flat
    assert [k for k, _ in st.facts] == [
        "hub.f.host",
        "hub.f.transport",
        "hub.f.protocol",
    ]


def test_an_unreadable_config_says_so(monkeypatch, joined_config):
    def broken():
        raise remote_config.RemoteConfigError("bad")

    monkeypatch.setattr(remote_config, "load", broken)
    shell = make_shell()
    visit(shell)
    assert "cannot be read" in screen_text(shell.canvas(120, 34, NOW))


def test_too_small_degrades(monkeypatch, joined_config):
    shell = make_shell()
    visit(shell)
    assert (
        "bigger" in screen_text(shell.canvas(30, 10, NOW)).lower()
        or "make the window" in screen_text(shell.canvas(30, 10, NOW)).lower()
    )


# ---------- devices: read only ----------


def device(name: str, kid: str, *, revoked: bool = False) -> dict:
    return {"kid": kid, "name": name, "revoked_at": "2026-12-02T00:00:00Z" if revoked else None}


@pytest.fixture
def devices_read(monkeypatch):
    """devicekeys with a fixed list; every call that could write is a failure."""
    box = {
        "list": [
            device("laptop", "k1"),
            device("phone", "k2"),
            device("old\x1b[31m", "k3", revoked=True),
        ]
    }
    monkeypatch.setattr(devicekeys, "devices", lambda vault: box["list"])
    monkeypatch.setattr(devicekeys, "signer", lambda vault: (None, "k1"))

    def forbidden(*args, **kwargs):
        raise AssertionError("the Hub page must not write")

    monkeypatch.setattr(devicekeys, "my_kid", forbidden)
    monkeypatch.setattr(devicekeys, "own_sign_key", forbidden)
    from keepfold.sync import pairing

    monkeypatch.setattr(pairing, "sync_list", forbidden)
    return box


def test_devices_are_active_or_revoked_and_this_computer_is_marked(
    monkeypatch, joined_config, devices_read, root
):
    monkeypatch.setattr(transport, "run", FakeLink([OK] * 3))
    shell = make_shell(root=root)
    visit(shell)
    assert shell.page_state["hub"].devices == [
        ("laptop", True, True),
        ("phone", True, False),
        ("old[31m", False, False),
    ]
    text = screen_text(shell.canvas(120, 34, NOW))
    assert "laptop" in text and "this computer" in text and "revoked" in text
    assert "\x1b" not in text


def test_a_damaged_list_and_no_vault_each_say_so(monkeypatch, joined_config, devices_read, root):
    from keepfold.vault import VaultError

    def damaged(vault):
        raise VaultError("devices_damaged", "x")

    monkeypatch.setattr(devicekeys, "devices", damaged)
    shell = make_shell(root=root)
    visit(shell)
    assert shell.page_state["hub"].devices is None
    assert shell.page_state["hub"].devices_note == "hub.devices.hub"  # shown as "kept on the hub"
    devices_read["list"] = []
    monkeypatch.setattr(devicekeys, "devices", lambda vault: [])
    shell2 = make_shell(root=root)
    visit(shell2)
    assert "none enrolled yet" in screen_text(shell2.canvas(120, 34, NOW))


def test_many_devices_are_cut_to_the_room_with_a_count(
    monkeypatch, joined_config, devices_read, root
):
    devices_read["list"] = [device(f"box{i}", f"k{i}") for i in range(30)]
    shell = make_shell(root=root)
    visit(shell)
    text = screen_text(shell.canvas(80, 24, NOW))
    assert " more" in text and "box0" in text and "box29" not in text


# ---------- local page and /hub test ----------


def test_the_local_page_gives_the_three_steps():
    shell = make_shell(joined=False)
    visit(shell)
    for cols, rows in SIZES:
        text = screen_text(shell.canvas(cols, rows, NOW))
        assert "No hub joined" in text
        assert "Install Keepfold there the same way you did here; it needs ssh access." in " ".join(
            text.split()
        )
        assert "keepfold remote join <host>" in text
        assert "hub start" not in text


def test_hub_test_still_runs_the_remote_test_child(monkeypatch, joined_config):
    seen = []

    def fake_run_child(argv, columns):
        seen.append(argv)
        return jobs.Result(0, ["PASS"])

    monkeypatch.setattr(jobs, "run_child", fake_run_child)
    shell = make_shell()
    shell.handle("/", NOW)
    for ch in "hub test":
        shell.handle(ch, NOW)
    shell.handle("ENTER", NOW)
    shell.spawner.pump()
    assert seen == [["remote", "test"]]


# ---------- golden frames ----------


def golden(name: str, text: str) -> None:
    path = FIXTURES / name
    if os.environ.get("KEEPFOLD_UPDATE_GOLDEN") == "1":
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text + "\n", encoding="utf-8", newline="\n")
    assert text + "\n" == path.read_text(encoding="utf-8")
    assert not [ch for ch in text if ord(ch) < 32 and ch != "\n"]


def test_the_local_page_golden():
    shell = make_shell(joined=False)
    visit(shell)
    golden("hub-local-120x34.txt", screen_text(shell.canvas(120, 34, NOW)))


def test_the_joined_page_golden(monkeypatch, joined_config, devices_read, root):
    ms = iter([13, 15, 12, 18, 14, None, 16, 21, 13, 14, 15, 24, 13])
    monkeypatch.setattr(hub, "ping", lambda cfg: next(ms))
    shell = make_shell(root=root)
    visit(shell)
    for i in range(13):
        beat(shell, NOW + i)
    golden("hub-joined-120x34.txt", screen_text(shell.canvas(120, 34, NOW + 12)))
