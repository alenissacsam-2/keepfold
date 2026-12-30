"""Pairing a new computer over the same network, end to end, in one process: a listener on
127.0.0.1 (port 0) is device A, the test thread is device C by turns. The two devices have their own
homes (temp, file credential store); `Path.home` answers by thread, so the listener's threads always
see A's home and the test thread sees whichever device `acting` names. No real ~/.keepfold, no
fixed port. The same flow across two processes and the commands is in
tests/test_sync_lan_two_process.py."""

import contextlib
import io
import json
import threading
import time
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest
import typer
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from test_devicekeys import Device, N, R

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


def free_slot(lan) -> None:
    """Wait until the listener has ended the guest session before this one: the client is done at
    the last reply, the server frees the one guest place a moment later (a loaded runner makes
    that moment long), and a guest that comes in between is turned away."""
    end = time.monotonic() + 30
    while lan.server.limits._guest_busy and time.monotonic() < end:  # noqa: SLF001
        time.sleep(0.02)
    assert not lan.server.limits._guest_busy  # noqa: SLF001


def ask(lan, n: int = 0) -> dict:
    """Open the window and let device C ask (`guest_pair`); `{code, approver, entry}`."""
    free_slot(lan)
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
    free_slot(lan)
    with lan.acting(lan.dev_c):  # a later look (another session) must not change the code
        before = client.guest_fetch("127.0.0.1", lan.server.port, dk.own_sign_key(), stage)
    assert before == [relay.LIST_FILE]
    record = pairing.approve(lan.vault, lan.folder, kid, code)
    assert record["kid"] == kid and record["added_by"] == lan.me
    assert not relay.pending_path(lan.folder, kid).exists()
    assert pairing.lan_bound(kid, time.time()) is None  # the session is spent
    free_slot(lan)
    with lan.acting(lan.dev_c):
        got = client.guest_fetch("127.0.0.1", lan.server.port, dk.own_sign_key(), stage)
        assert {f"{kid}/snapshot.age", f"{kid}/snapshot.sig", relay.LIST_FILE} <= set(got)
        dest = pairing.join(stage, lan.tmp / "vaultC")
        joined = Vault(dest)
        assert kids(joined) == kids(lan.vault) and kid in kids(joined)
        assert next(d for d in dk.devices(joined) if d["kid"] == kid)["added_by"] == lan.me


def test_a_guest_not_yet_listed_gets_no_other_device_but_a_listed_device_gets_the_list(lan):
    entry_a = dk.my_entry("Laptop")  # the test thread is device A here
    b = Device(lan.tmp / "homeB")
    with b.on():
        entry_b = dk.enrol(lan.vault, "Secret Tablet")
    dk.approve(lan.vault, entry_b, dk.pairing_code2(entry_b, entry_a, N, R), N, R)
    asked = ask(lan)
    kid = asked["entry"]["kid"]
    assert asked["approver"] == {"kid": lan.me, "name": dk.label(lan.me)}  # the host's own entry
    seen = (lan.tmp / "stage0" / relay.LIST_FILE).read_text("utf-8")
    for secret in (entry_b["name"], entry_b["kid"], entry_b["sign_pub"], entry_b["seal_pub"]):
        assert secret not in seen
    assert lan.me in seen
    listed = srv.Session(  # a listed device (not a guest) is served the signed list as is
        SimpleNamespace(mode=channel.SYNC, peer_kid=entry_b["kid"]), lan.server, lan.tmp
    )
    assert listed._blind_list() is None  # noqa: SLF001
    pairing.approve(lan.vault, lan.folder, kid, asked["code"])
    free_slot(lan)
    with lan.acting(lan.dev_c):  # now on the list: the full list comes, names and all
        client.guest_fetch("127.0.0.1", lan.server.port, dk.own_sign_key(), lan.tmp / "stage0")
    got = dk.verify_list(relay.read_list(lan.tmp / "stage0"))
    assert {d["kid"] for d in got} == {lan.me, entry_b["kid"], kid}
    assert all(d["name"] and d["sign_pub"] for d in got)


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


# ---- the joined code (M1, 29 Dec): the guest joins only on what the real first computer shows ----


def test_the_first_computer_shows_the_joined_code_the_guest_derives_for_itself(lan):
    asked = ask(lan)
    kid = asked["entry"]["kid"]
    record = pairing.approve(lan.vault, lan.folder, kid, asked["code"])
    assert len(asked["joined"]) == 6 and asked["joined"].isdigit()
    assert record["joined_code"] == asked["joined"]
    with lan.acting(lan.dev_c):
        mine = pairing.joined_code(
            asked["code"],
            dk.own_sign_key().public_key().public_bytes_raw(),
            dk.own_seal_pub(),
            lan.me,
        )
    assert mine == asked["joined"]


class Person:
    """The person at the two screens of `_pair_lan`: a thread plays the first computer, approving
    the guest of the session at once (`approve=True`), and `answers(n, joined)` is what they type
    for the n-th joined-code prompt (`joined`: what the first computer showed, or None)."""

    def __init__(self, lan, monkeypatch, answers, *, approve=True):
        from keepfold.cli import devices as cli_devices

        self.lan, self.answers, self.prompts, self.joined = lan, answers, 0, None
        monkeypatch.setattr(cli_devices, "LAN_POLL", 0.2)
        monkeypatch.setattr(cli_devices.typer, "prompt", self.prompt)
        lan.server.open_pair_window()
        self.helper = threading.Thread(target=self.host, args=(approve,), daemon=True)
        self.helper.start()

    def host(self, approve):
        for _ in range(200):
            if self.lan.server.guest_codes:
                break
            time.sleep(0.05)
        kid, code = next(iter(self.lan.server.guest_codes.items()))
        for _ in range(100 if approve else 0):  # the entry reaches the relay when the guest is done
            try:
                self.joined = pairing.approve(self.lan.vault, self.lan.folder, kid, code)[
                    "joined_code"
                ]
                break
            except VaultError:
                time.sleep(0.05)

    def prompt(self, *a, **kw):
        self.prompts += 1
        typed = self.answers(self.prompts, self.joined)
        if typed is None:
            raise typer.Abort
        return typed

    def pair(self, into):
        from keepfold.cli import devices as cli_devices

        with self.lan.acting(self.lan.dev_c):
            try:
                cli_devices._pair_lan(f"127.0.0.1:{self.lan.server.port}", into, "Phone", 60)  # noqa: SLF001
            finally:
                self.helper.join(30)


def test_a_host_that_approves_at_once_cannot_make_the_guest_join_without_the_real_code(
    lan, monkeypatch
):
    """The spoofer approves whatever asks, but the person has no joined code to type: it is shown
    on their real first computer only, so every guess is wrong and nothing is restored."""
    into = lan.tmp / "vaultC"
    who = Person(lan, monkeypatch, lambda n, joined: other(joined))
    with pytest.raises(VaultError, match="did not join"):
        who.pair(into)
    assert who.prompts == pairing.MAX_TRIES  # every wrong code counted; then it stops
    assert not into.exists() and not (lan.tmp / "relayC").exists()


def test_a_wrong_joined_code_counts_and_the_right_one_joins(lan, monkeypatch):
    into = lan.tmp / "vaultC"
    who = Person(lan, monkeypatch, lambda n, joined: other(joined) if n < 3 else joined)
    who.pair(into)
    assert who.prompts == 3
    assert kids(Vault(into)) == kids(lan.vault)


def test_the_tries_for_the_joined_code_run_out_even_if_a_later_one_would_be_right(lan, monkeypatch):
    into = lan.tmp / "vaultC"
    n_ok = pairing.MAX_TRIES + 1
    who = Person(lan, monkeypatch, lambda n, joined: joined if n == n_ok else other(joined))
    with pytest.raises(VaultError):
        who.pair(into)
    assert who.prompts == pairing.MAX_TRIES and not into.exists()


def test_without_a_terminal_the_guest_refuses_to_join(lan, monkeypatch):
    into = lan.tmp / "vaultC"
    who = Person(lan, monkeypatch, lambda n, joined: None)  # nobody to type: the prompt aborts
    with pytest.raises(typer.Abort):
        who.pair(into)
    assert not into.exists()


def test_the_real_prompt_with_no_input_is_an_abort_too(lan, monkeypatch):
    from keepfold.cli import devices as cli_devices

    into = lan.tmp / "vaultC"
    real_prompt = typer.prompt
    who = Person(lan, monkeypatch, lambda n, joined: None)
    monkeypatch.setattr(cli_devices.typer, "prompt", real_prompt)  # click's own, on an empty stdin
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    with pytest.raises(typer.Abort):
        who.pair(into)
    assert not into.exists()


def test_pair_lan_refuses_under_local_model_only(lan, monkeypatch):
    from keepfold.cli import devices as cli_devices

    monkeypatch.setattr("keepfold.taint.local_model_only", lambda cfg=None: True)
    with lan.acting(lan.dev_c), pytest.raises(VaultError, match="Local model only"):
        cli_devices._pair_lan(  # noqa: SLF001
            f"127.0.0.1:{lan.server.port}", lan.tmp / "vaultC", "Phone", 1
        )
    assert not lan.server.guest_codes


def test_pair_lan_without_host_turns_discovery_on_and_says_so_before_it_broadcasts(
    lan, monkeypatch, capsys
):
    from keepfold import taint
    from keepfold.cli import devices as cli_devices
    from keepfold.sync.lan import discover

    sent = []
    monkeypatch.setattr(discover, "find_pair_windows", lambda port, **kw: sent.append(port) or [])
    assert not srv.settings().discover
    with lan.acting(lan.dev_c):
        with pytest.raises(VaultError, match="No computer"):
            cli_devices._pair_lan(None, lan.tmp / "vaultC", "Phone", 1)  # noqa: SLF001
        assert srv.settings().discover is True
        assert taint.config()["sync"]["lan"]["discover"] is True
    assert sent == [srv.settings().port]  # the probe went out, after the switch was on
    out = capsys.readouterr().out
    assert out.count("lan discover off") == 1


def test_pair_lan_with_a_host_leaves_discovery_off(lan, monkeypatch, capsys):
    from keepfold.cli import devices as cli_devices

    monkeypatch.setattr(cli_devices, "_lan_target", lambda host: ("127.0.0.1", 1))
    monkeypatch.setattr(client, "guest_pair", mock.Mock(side_effect=channel.ChannelError("x")))
    with lan.acting(lan.dev_c):
        with pytest.raises(VaultError):
            cli_devices._pair_lan("127.0.0.1:1", lan.tmp / "vaultC", "Phone", 1)  # noqa: SLF001
        assert not srv.settings().discover
    assert "lan discover off" not in capsys.readouterr().out


def test_pair_lan_without_host_under_local_model_only_sends_nothing_and_changes_nothing(
    lan, monkeypatch
):
    from keepfold.cli import devices as cli_devices
    from keepfold.sync.lan import discover

    monkeypatch.setattr("keepfold.taint.local_model_only", lambda cfg=None: True)
    monkeypatch.setattr(discover, "find_pair_windows", mock.Mock(side_effect=AssertionError))
    with lan.acting(lan.dev_c):
        with pytest.raises(VaultError, match="Local model only"):
            cli_devices._pair_lan(None, lan.tmp / "vaultC", "Phone", 1)  # noqa: SLF001
        assert not srv.settings().discover


def test_pair_window_listens_with_the_switch_off_and_stops_when_it_ends(lan, monkeypatch):
    from typer.testing import CliRunner

    from keepfold.cli import app
    from keepfold.cli import devices as cli_devices

    made = []
    real = srv.Server

    def spy(*a, **kw):
        made.append(
            real(
                *a,
                **{**kw, "host": "127.0.0.1", "port": 0},
                folder=lan.folder,
                inbox=lan.tmp / "inbox",
            )
        )
        return made[-1]

    monkeypatch.setattr(srv, "Server", spy)
    monkeypatch.setattr(cli_devices.time, "sleep", mock.Mock(side_effect=KeyboardInterrupt))
    assert not srv.settings().listen
    r = CliRunner().invoke(app, ["devices", "pair-window", "--vault", str(lan.vault.root)])
    assert r.exit_code == 0, r.output
    assert "listens only while the window is open" in r.output
    assert len(made) == 1 and made[0]._stop.is_set()  # noqa: SLF001


def test_pair_window_refuses_under_local_model_only_and_never_listens(lan, monkeypatch):
    from typer.testing import CliRunner

    from keepfold.cli import app

    monkeypatch.setattr("keepfold.taint.local_model_only", lambda cfg=None: True)
    monkeypatch.setattr(srv, "Server", mock.Mock(side_effect=AssertionError))
    r = CliRunner().invoke(app, ["devices", "pair-window", "--vault", str(lan.vault.root)])
    assert r.exit_code != 0 and "Local model only" in r.output


def test_sync_lan_discover_off_and_on_set_the_switch_without_editing_config(lan):
    from typer.testing import CliRunner

    from keepfold.cli import app

    with lan.acting(lan.dev_c):
        for word, want in (("on", True), ("off", False)):
            r = CliRunner().invoke(app, ["sync", "lan", "discover", word])
            assert r.exit_code == 0, r.output
            assert srv.settings().discover is want
    help_ = CliRunner().invoke(app, ["sync", "lan", "discover", "--help"]).output
    assert all(len(line) <= 80 for line in help_.splitlines())
