"""P2b: two computers sync over a real TCP connection. Device B listens in a child process
(tests/lan_peer.py, 127.0.0.1, a free port); device A runs in this process. Temp homes, temp relay
folders (each device has its own local relay), no real ~/.keepfold, no fixed port."""

import queue
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from sync_world import event_ids, log_event, pair
from test_devicekeys import Device

from keepfold import devicekeys as dk
from keepfold.sync import pairing, relay
from keepfold.sync.lan import channel, client
from keepfold.vault import Vault

pytestmark = pytest.mark.slow
PEER = Path(__file__).with_name("lan_peer.py")


class Peer:
    """The child process: `port`, and `cmd` for the stdin commands."""

    def __init__(self, home, vault, folder):
        self.proc = subprocess.Popen(
            [sys.executable, str(PEER), str(home), str(vault), str(folder)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )
        self.lines: queue.Queue = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()
        first = self.lines.get(timeout=60)
        assert first.startswith("PORT "), first
        self.port = int(first.split()[1])
        self.addr = f"127.0.0.1:{self.port}"

    def _read(self):
        for line in self.proc.stdout:
            self.lines.put(line.strip())

    def cmd(self, text: str) -> str:
        self.proc.stdin.write(text + "\n")
        self.proc.stdin.flush()
        return self.lines.get(timeout=60)

    def stop(self):
        try:
            self.cmd("quit")
            self.proc.wait(20)
        except Exception:  # noqa: BLE001  (a stuck child is killed below)
            pass
        finally:
            self.proc.kill()
            self.proc.stdout.close()
            self.proc.stdin.close()


@pytest.fixture
def world(tmp_path, root):
    """A (here) and B (the child) paired; each has its own local relay, so only the LAN carries."""
    w = pair(tmp_path / "world", root)
    relay_b = tmp_path / "relayB"
    peer = None
    try:
        with w.on("a"):
            a_event = log_event(w.vault("a"), "from a")
        with w.on("b"):
            b_event = log_event(w.vault("b"), "from b")
        peer = Peer(w.dev["b"].home, w.paths["b"], relay_b)
        yield w, peer, relay_b, a_event["id"], b_event["id"]
    finally:
        if peer is not None:
            peer.stop()


def wait_for(check, seconds=30):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.2)
    return False


def test_events_arrive_on_both_sides_over_the_connection(world):
    w, peer, _, a_ev, b_ev = world
    with w.on("a"):
        first = client.sync_peers(w.vault("a"), folder=w.relay, addrs=[peer.addr])
    assert first and "Same network" in first[0], first
    assert wait_for(lambda: a_ev in event_ids(w.paths["b"])), "B never applied A's event"
    assert event_ids(w.paths["b"]).count(a_ev) == 1
    assert peer.cmd("idle") == "OK"  # B's round after the visit is over: its bundle is out
    with w.on("a"):  # a visit takes it; one can fail on a loaded runner (busy peer): wait by clock
        wait_for(
            lambda: (
                client.sync_peers(w.vault("a"), folder=w.relay, addrs=[peer.addr])
                and b_ev in event_ids(w.paths["a"])
            ),
            seconds=120,
        )
    assert event_ids(w.paths["a"]).count(b_ev) == 1
    with w.on("a"):  # nothing new: a repeat changes nothing
        client.sync_peers(w.vault("a"), folder=w.relay, addrs=[peer.addr])
    assert event_ids(w.paths["a"]).count(b_ev) == 1 and event_ids(w.paths["b"]).count(a_ev) == 1


def test_a_third_device_pairs_over_the_connection_and_is_refused_once_revoked(world, tmp_path):
    w, peer, relay_b, a_ev, _ = world
    with w.on("a"):  # A and B know each other; B's relay holds the device list
        client.sync_peers(w.vault("a"), folder=w.relay, addrs=[peer.addr])
    assert wait_for(lambda: a_ev in event_ids(w.paths["b"]))
    assert peer.cmd("idle") == "OK"  # B's round after the visit is over
    dev_c, folder_c, vault_c = Device(tmp_path / "homeC"), tmp_path / "foldC", tmp_path / "vaultC"
    with dev_c.on():
        key = dk.own_sign_key()
        with pytest.raises(channel.ChannelError):  # no window yet: the peer closes at once
            client.guest_fetch("127.0.0.1", peer.port, key, folder_c)
    assert not (folder_c / relay.LIST_FILE).exists()
    assert peer.cmd("window") == "OK"
    with dev_c.on():
        asked = client.guest_pair("127.0.0.1", peer.port, key, "Phone 2", folder_c)
        assert (folder_c / relay.LIST_FILE).is_file()
    kid_c, shown_c = asked["entry"]["kid"], asked["code"]
    assert len(shown_c) == 6 and shown_c.isdigit()
    assert peer.cmd(f"code {kid_c}") == f"CODE {shown_c}"  # both screens show the same session code
    approved = peer.cmd(f"approve {kid_c} {shown_c}")  # the code of that session, typed there
    assert approved == f"OK {asked['joined']}"  # the first computer then shows the joined code
    with dev_c.on():
        client.guest_fetch("127.0.0.1", peer.port, key, folder_c)
        assert (folder_c / kid_c / "snapshot.age").is_file()
        pairing.join(folder_c, vault_c)
        relay_c = tmp_path / "relayC"
        lines = client.sync_peers(Vault(vault_c), folder=relay_c, addrs=[peer.addr])
    assert lines and "Same network" in lines[0], lines
    assert peer.cmd(f"revoke {kid_c}") == "OK"
    with dev_c.on():
        refused = client.sync_peers(Vault(vault_c), folder=relay_c, addrs=[peer.addr])
    assert refused and "refused or dropped" in refused[0], refused


def test_a_stranger_with_no_device_key_gets_nothing(world):
    _, peer, _, _, _ = world
    with socket.create_connection(("127.0.0.1", peer.port), timeout=5) as s:
        s.sendall(channel.MAGIC + bytes([0]) + b"\0" * 48)
        s.settimeout(5)
        try:
            data = s.recv(100)
        except OSError:
            data = b""
    assert len(data) in (0, 32 + 16 + 16 + 64 + 16)  # at most the responder's own M2, never a file


def test_the_pair_command_joins_a_new_computer_over_the_window(world, tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from keepfold.cli import app
    from keepfold.cli import devices as cli_devices

    w, peer, _, a_ev, _ = world
    with w.on("a"):  # B's relay now holds the device list
        client.sync_peers(w.vault("a"), folder=w.relay, addrs=[peer.addr])
    assert wait_for(lambda: a_ev in event_ids(w.paths["b"]))
    assert peer.cmd("idle") == "OK"
    # 17 looks 4 s apart (above the 3 s guest gap) give a slow PC 68 s; a window admits 20
    monkeypatch.setattr(cli_devices, "LAN_POLL", 4.0)
    assert peer.cmd("window") == "OK"
    approved = {}
    helper = threading.Thread(target=lambda: approved.update(ok=peer.cmd("approve-any")))
    helper.start()  # the person on the first computer, typing the code both screens show

    def joined_code(*_a, **_k):  # ... and then reading the joined code off that screen
        helper.join(90)
        return approved["ok"].split()[1]

    monkeypatch.setattr(cli_devices.typer, "prompt", joined_code)
    dev_c, vault_c = Device(tmp_path / "homeC"), tmp_path / "vaultC"
    with dev_c.on():
        shown = CliRunner().invoke(
            app,
            ["devices", "pair", "--lan", "--host", peer.addr, "--into", str(vault_c)]
            + ["--name", "Phone 3", "--wait", "120"],
        )
        helper.join(90)
        assert shown.exit_code == 0, shown.output
        assert "Code: " in shown.output and "vault restored to" in shown.output, shown.output
        assert approved["ok"].startswith("OK ") and len(approved["ok"].split()[1]) == 6
        assert len(dk.devices(Vault(vault_c))) == 3
