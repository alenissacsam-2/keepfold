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
    with w.on("a"):  # B's round (a moment after the visit) left its bundle for A
        for _ in range(40):
            client.sync_peers(w.vault("a"), folder=w.relay, addrs=[peer.addr])
            if b_ev in event_ids(w.paths["a"]):
                break
            time.sleep(0.5)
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
        client.guest_fetch("127.0.0.1", peer.port, key, folder_c)  # the list, nothing else yet
        assert (folder_c / relay.LIST_FILE).is_file()
        b_kid = dk.devices(w.vault("b"))[1]["kid"]
        asked = pairing.request(folder_c, "Phone 2", b_kid)
        pending = relay.pending_path(folder_c, asked["entry"]["kid"]).read_bytes()
        shown_c = client.guest_request("127.0.0.1", peer.port, key, pending)
    kid_c = asked["entry"]["kid"]
    assert len(shown_c) == 6 and shown_c.isdigit()
    assert peer.cmd(f"code {kid_c}") == f"CODE {shown_c}"  # both screens show the same session code
    assert peer.cmd(f"approve {kid_c} {asked['code']}") == "OK"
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
