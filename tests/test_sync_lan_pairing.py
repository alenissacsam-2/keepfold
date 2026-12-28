"""Pairing a new computer over the same network, end to end, in one process: a listener on
127.0.0.1 (port 0) is device A, the test thread is device C by turns. The two devices have their own
homes (temp, file credential store); `Path.home` answers by thread, so the listener's threads always
see A's home and the test thread sees whichever device `acting` names. No real ~/.keepfold, no
fixed port. The same flow across two processes and the commands is in
tests/test_sync_lan_two_process.py."""

import contextlib
import json
import threading
import time
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from test_devicekeys import Device

from keepfold import credstore
from keepfold import devicekeys as dk
from keepfold.sync import pairing, relay
from keepfold.sync.lan import channel, client
from keepfold.sync.lan import server as srv
from keepfold.vault import Vault, VaultError


@pytest.fixture
def lan(tmp_path, root, monkeypatch):
    """Device A listens (its vault is `root`); `acting(lan.dev_c)` makes the test thread C."""
    monkeypatch.setattr(srv, "GUEST_GAP", 0.0)  # a guest's steps follow each other at once
    dev_a, dev_c = Device(tmp_path / "homeA"), Device(tmp_path / "homeC")
    test_thread, current = threading.get_ident(), {"home": dev_a.home}

    def home(cls):
        return current["home"] if threading.get_ident() == test_thread else dev_a.home

    @contextlib.contextmanager
    def acting(dev):
        current["home"] = dev.home
        try:
            yield
        finally:
            current["home"] = dev_a.home

    with mock.patch.object(Path, "home", classmethod(home)):
        credstore.use(None)
        assert credstore.is_file()
        vault, folder = Vault(root), tmp_path / "relayA"
        pairing.setup(vault, folder, "Laptop")
        server = srv.Server(
            vault, port=0, host="127.0.0.1", folder=folder, inbox=tmp_path / "inbox"
        ).start()
        try:
            yield SimpleNamespace(
                server=server,
                vault=vault,
                folder=folder,
                me=dk.enrolled_kid(vault),
                dev_c=dev_c,
                acting=acting,
                tmp=tmp_path,
            )
        finally:
            server.stop()
            credstore.use(None)


def ask(lan, n: int = 0) -> dict:
    """Open the window and let device C ask (`guest_pair`); `{code, approver, entry}`."""
    lan.server.open_pair_window()
    with lan.acting(lan.dev_c):
        return client.guest_pair(
            "127.0.0.1", lan.server.port, dk.own_sign_key(), "Phone", lan.tmp / f"stage{n}"
        )


def other(code: str) -> str:
    return f"{(int(code) + 1) % 10**6:06d}"


def kids(vault: Vault) -> list[str]:
    return [d["kid"] for d in dk.devices(vault)]


def test_a_new_computer_asks_is_approved_with_the_session_code_and_joins(lan):
    asked = ask(lan)
    kid, code = asked["entry"]["kid"], asked["code"]
    assert len(code) == 6 and code.isdigit()
    assert lan.server.guest_codes[kid] == code  # the same session code on both screens
    assert asked["approver"]["kid"] == lan.me
    assert [(w["kid"], w["ready"], w["lan"]) for w in pairing.waiting(lan.folder)] == [
        (kid, True, True)  # nothing to wait for: no challenge, no reveal
    ]
    assert pairing.challenge(lan.vault, lan.folder, kid) == {"issued": False}
    stage = lan.tmp / "stage0"
    with lan.acting(lan.dev_c):  # a later look (another session) must not change the code
        before = client.guest_fetch("127.0.0.1", lan.server.port, dk.own_sign_key(), stage)
    assert before == [relay.LIST_FILE]
    record = pairing.approve(lan.vault, lan.folder, kid, code)
    assert record["kid"] == kid and record["added_by"] == lan.me
    assert not relay.pending_path(lan.folder, kid).exists()
    assert pairing.lan_bound(kid, time.time()) is None  # the session is spent
    with lan.acting(lan.dev_c):
        got = client.guest_fetch("127.0.0.1", lan.server.port, dk.own_sign_key(), stage)
        assert {f"{kid}/snapshot.age", f"{kid}/snapshot.sig", relay.LIST_FILE} <= set(got)
        dest = pairing.join(stage, lan.tmp / "vaultC")
        joined = Vault(dest)
        assert kids(joined) == kids(lan.vault) and kid in kids(joined)
        assert next(d for d in dk.devices(joined) if d["kid"] == kid)["added_by"] == lan.me


def test_a_wrong_code_is_refused_counted_and_spends_the_session(lan):
    asked = ask(lan)
    kid = asked["entry"]["kid"]
    with pytest.raises(VaultError) as e:
        pairing.approve(lan.vault, lan.folder, kid, other(asked["code"]))
    assert e.value.code == "pairing_code"
    assert pairing._tries()[kid]["n"] == 1  # noqa: SLF001
    assert kid not in kids(lan.vault)
    with pytest.raises(VaultError) as e:  # the right code of the spent session is no use either
        pairing.approve(lan.vault, lan.folder, kid, asked["code"])
    assert e.value.code == "pairing_challenge" and kid not in kids(lan.vault)


def test_five_wrong_codes_lock_the_guest_like_a_folder_request(lan):
    for n in range(pairing.MAX_TRIES):
        asked = ask(lan, n)
        kid = asked["entry"]["kid"]
        with pytest.raises(VaultError) as e:
            pairing.approve(lan.vault, lan.folder, kid, other(asked["code"]))
        assert e.value.code == "pairing_code"
    assert not relay.pending_path(lan.folder, kid).exists()  # the entry is deleted
    again = ask(lan, 9)
    with pytest.raises(VaultError) as e:
        pairing.approve(lan.vault, lan.folder, kid, again["code"])
    assert e.value.code == "pairing_locked" and kid not in kids(lan.vault)


def test_the_folder_codes_play_no_part_for_a_guest_of_a_session(lan):
    asked = ask(lan)
    kid = asked["entry"]["kid"]
    with lan.acting(lan.dev_c):  # the code the folder way would show for this request
        request = pairing._load_request()  # noqa: SLF001
    folder_code = dk.pairing_code2(
        request["entry"], request["target"], bytes(32), bytes.fromhex(request["r"])
    )
    assert folder_code != asked["code"]  # (a 1 in a million clash would only make this flaky)
    with pytest.raises(VaultError) as e:
        pairing.approve(lan.vault, lan.folder, kid, folder_code)
    assert e.value.code == "pairing_code"


def test_an_entry_with_other_keys_than_the_handshake_proved_is_refused(lan):
    lan.server.open_pair_window()
    with lan.acting(lan.dev_c):
        key, entry = dk.own_sign_key(), dk.my_entry("Phone")
        link = client._guest_link("127.0.0.1", lan.server.port, key)  # noqa: SLF001
    kid = entry["kid"]
    try:
        forged = {**entry, "seal_pub": "ab" * 32}  # the copy of the vault would go to this key
        at = pairing._now_iso(time.time())  # noqa: SLF001
        doc = {"v": 2, "entry": forged, "to": lan.me, "at": at, "commit": "c" * 64}
        data = json.dumps(doc).encode()
        assert link.put(
            f"{relay.PENDING_DIR}/{kid}.json", len(data), sha256(data).hexdigest(), [data]
        )
        link.done()
        code = srv.session_code(link.ch)
    finally:
        link.ch.close()
    assert [w["kid"] for w in pairing.waiting(lan.folder)] == [kid]
    with pytest.raises(VaultError) as e:
        pairing.approve(lan.vault, lan.folder, kid, code)
    assert e.value.code == "pairing_changed" and kid not in kids(lan.vault)


def test_a_guest_is_refused_while_no_window_is_open(lan):
    with lan.acting(lan.dev_c), pytest.raises(channel.ChannelError):
        client.guest_pair(
            "127.0.0.1", lan.server.port, dk.own_sign_key(), "Phone", lan.tmp / "stage"
        )
    assert not list(lan.folder.glob("pending/*"))
    assert lan.server.guest_codes == {} and not pairing._lan_records()  # noqa: SLF001


def test_a_second_guest_is_refused_while_one_is_pairing(lan):
    lan.server.open_pair_window()
    with lan.acting(lan.dev_c):
        first = client._guest_link("127.0.0.1", lan.server.port, dk.own_sign_key())  # noqa: SLF001
    try:
        first.manifest()  # answered: the first guest's session runs and holds the one place
        with lan.acting(lan.dev_c), pytest.raises(channel.ChannelError):
            client.guest_pair(
                "127.0.0.1",
                lan.server.port,
                Ed25519PrivateKey.generate(),
                "Tablet",
                lan.tmp / "second",
            )
    finally:
        first.ch.close()
    assert not list(lan.folder.glob("pending/*"))
