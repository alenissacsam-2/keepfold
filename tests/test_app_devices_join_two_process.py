"""A new computer joins over the network from the app, between two real processes on loopback. The
first computer A (tests/lan_peer.py: enrolled, Same network on, a pairing window open, answering
probes on 127.0.0.1 only) and the new computer B (tests/app_peer.py: a fresh app with its own home
and no notes folder) talk over real TCP and UDP. The test drives B's routes: look, join, the
session code, then A approves, then the joined code is typed. Temp homes, no real ~/.keepfold, no
broadcast, no fixed port. Timing: B looks every 1 s (joining.POLL) for A's approval and a window
admits 20 visits, so the whole walk stays far below that."""

import http.client
import json
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from test_devicekeys import Device
from test_sync_lan_two_process import Peer

from keepfold import devicekeys as dk
from keepfold.sync import pairing
from keepfold.vault import Vault

pytestmark = pytest.mark.slow
APP = Path(__file__).with_name("app_peer.py")
JOIN, CODE, LOOK = "/api/devices/lan/join", "/api/devices/lan/join/code", "/api/devices/lan/look"


class App:
    """The child app: `call` over HTTP with its token, and `until` a join state."""

    def __init__(self, home, first_port):
        self.proc = subprocess.Popen(
            [sys.executable, str(APP), str(home), str(first_port)],
            stdin=subprocess.DEVNULL,  # see app_peer.py: no pipe a read can block on
            stdout=subprocess.PIPE,
            text=True,
        )
        lines: queue.Queue = queue.Queue()
        threading.Thread(target=self._read, args=(lines,), daemon=True).start()
        _, port, _, self.token = lines.get(timeout=60).split()
        self.port = int(port)

    def _read(self, lines):
        for line in self.proc.stdout:
            lines.put(line.strip())

    def call(self, method, path, body=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        headers = {"Host": f"127.0.0.1:{self.port}", "X-Keepfold-Token": self.token}
        data = json.dumps(body).encode() if body is not None else None
        if data:
            headers["Content-Type"] = "application/json"
        c.request(method, path, body=data, headers=headers)
        r = c.getresponse()
        js = json.loads(r.read())
        c.close()
        return r.status, js

    def until(self, state, seconds=45):
        end, view = time.monotonic() + seconds, {}
        while time.monotonic() < end:
            view = self.call("GET", JOIN)[1]
            if view["state"] == state:
                return view
            time.sleep(0.2)
        raise AssertionError(f"never {state}: {view}")

    def stop(self):
        self.proc.kill()
        self.proc.wait(20)
        self.proc.stdout.close()


@pytest.fixture
def two(tmp_path, root):
    """A listening with an open window and B's fresh app; yields (A's peer, B's app, A's device,
    B's device)."""
    dev_a, dev_b = Device(tmp_path / "homeA"), Device(tmp_path / "homeB")
    with dev_a.on():
        pairing.setup(Vault(root), tmp_path / "relayA", "Laptop")
    peer = app = None
    try:
        peer = Peer(dev_a.home, root, tmp_path / "relayA")
        assert peer.cmd("responder") == "OK" and peer.cmd("window") == "OK"
        app = App(dev_b.home, peer.port)
        yield peer, app, dev_a, dev_b
    finally:
        for p in (app, peer):
            if p is not None:
                p.stop()


def look_join_approve(peer, app) -> tuple[dict, str]:
    """Look finds A; join it; B shows a session code; A approves. -> (view, joined code)"""
    st, js = app.call("POST", LOOK, {})
    assert st == 200 and js["discover_turned_on"] is True, js
    assert [f["host"] for f in js["found"]] == [peer.addr], js
    assert app.call("POST", JOIN, {"host": peer.addr})[0] == 200
    shown = app.until("code")
    assert len(shown["code"]) == 6 and shown["code"].isdigit() and shown["error"] == ""
    ok = peer.cmd("approve-any")  # the person on A, typing the code both screens show
    assert ok.startswith("OK ") and len(ok.split()[1]) == 6, ok
    app.until("approved")
    return shown, ok.split()[1]


def test_a_new_computer_joins_from_the_app_over_loopback(two, root):
    peer, app, dev_a, dev_b = two
    shown, joined = look_join_approve(peer, app)
    dest = dev_b.home / "Keepfold"
    assert shown["tries_left"] == pairing.MAX_TRIES and not dest.exists()
    wrong = f"{(int(joined) + 1) % 10**6:06d}"
    st, js = app.call("POST", CODE, {"code": wrong})
    assert st == 400 and "4 tries left" in js["error"]
    assert app.call("POST", CODE, {"code": joined})[0] == 200
    assert app.until("joined")["tries_left"] == pairing.MAX_TRIES - 1
    with dev_a.on():
        theirs = [d["kid"] for d in dk.devices(Vault(root))]
    with dev_b.on():
        mine = [d["kid"] for d in dk.devices(Vault(dest))]
    assert len(theirs) == 2 and mine == theirs, (theirs, mine)


def test_wrong_joined_codes_are_counted_and_never_join(two, tmp_path):
    peer, app, _, dev_b = two
    _, joined = look_join_approve(peer, app)
    wrong = f"{(int(joined) + 1) % 10**6:06d}"
    for left in range(pairing.MAX_TRIES - 1, 0, -1):
        assert app.call("POST", CODE, {"code": wrong})[0] == 400
        assert app.call("GET", JOIN)[1]["tries_left"] == left
    st, js = app.call("POST", CODE, {"code": wrong})
    assert st == 400 and "did not join" in js["error"]
    assert app.until("failed")["tries_left"] == 0
    assert app.call("POST", CODE, {"code": joined})[0] == 400  # the join is over
    assert not (dev_b.home / "Keepfold").exists()
