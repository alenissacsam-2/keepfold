"""P2a: the LAN channel handshake and frames over `socket.socketpair()`: temp homes with the file
credential store (`test_devicekeys.Device`), no real ~/.keepfold, no network, no fixed ports. Both
ends run in threads, so `Path.home` is patched per thread (a thread-local) instead of by
`Device.on()`, which would be process-wide."""

import contextlib
import os
import shutil
import socket
import threading
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
from test_devicekeys import Device

from keepfold import credstore
from keepfold import devicekeys as dk
from keepfold.sync.lan import channel as ch
from keepfold.sync.lan.channel import ChannelError
from keepfold.vault import Vault

_TL = threading.local()
SEAL = bytes(range(32))  # a guest's seal public key: any 32 bytes do for the wire
R_I = b"\x42" * 32


def _kid(key: Ed25519PrivateKey) -> str:
    return dk.kid_of(key.public_key().public_bytes_raw())


@pytest.fixture
def w(tmp_path):
    """Devices a, b, c all on one list; vaults va, vb, vc are copies of it; `x` is an outsider key
    that is on no list. Afterwards `Path.home` answers per thread (`_TL.home`)."""
    dev = {n: Device(tmp_path / f"home{n}") for n in "abc"}
    shared = tmp_path / "vault_a"
    shared.mkdir()
    shared_vault = Vault(shared)
    with dev["a"].on():
        entry_a = dk.enrol(shared_vault, "Laptop")
    for n in "bc":
        with dev[n].on():
            entry = dk.enrol(shared_vault, n)
            n, r = os.urandom(16), os.urandom(32)
            code = dk.pairing_code2(entry, entry_a, n, r)
        with dev["a"].on():
            dk.approve(shared_vault, entry, code, n, r)
    vaults = {"a": shared_vault}
    for n in "bc":
        shutil.copytree(shared, tmp_path / f"vault_{n}")
        vaults[n] = Vault(tmp_path / f"vault_{n}")
    keys = {n: dev[n].sign_key() for n in "abc"}
    keys["x"] = Ed25519PrivateKey.generate()
    _TL.home = dev["a"].home
    with mock.patch.object(Path, "home", classmethod(lambda cls: _TL.home)):
        credstore.use(None)
        assert credstore.is_file()
        yield SimpleNamespace(
            dev=dev,
            vault=vaults,
            key=keys,
            kid={n: _kid(k) for n, k in keys.items()},
            home={n: dev[n].home for n in "abc"},
        )
        credstore.use(None)


def run(*sides):
    """Run each (home, fn(sock)) on its own thread against a socketpair (two sides); each result
    is what `fn` returned or the exception it raised. Also returns the two raw sockets."""
    s1, s2 = socket.socketpair()
    out: list = [None, None]

    def go(i, home, fn, sock):
        _TL.home = home
        try:
            out[i] = fn(sock)
        except BaseException as e:  # a failing side reports its error, never hangs the test
            out[i] = e

    threads = [
        threading.Thread(target=go, args=(i, h, f, s), daemon=True)
        for i, ((h, f), s) in enumerate(zip(sides, (s1, s2), strict=True))
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(15)
        assert not t.is_alive()
    return out[0], out[1], s1, s2


def sync(w, i="a", r="b", **kw):
    """A real handshake: device `i` initiates, device `r` answers."""
    return run(
        (w.home[i], lambda s: ch.initiate(s, w.vault[i])),
        (w.home[r], lambda s: ch.respond(s, w.vault[r], **kw)),
    )


def code(e) -> str:
    assert isinstance(e, ChannelError), e
    return e.code


def refused_later(c) -> None:
    """The initiator sends M3 last, so it cannot know the responder's verdict yet: it holds a
    channel whose first read fails because the responder closed (no frame ever arrives)."""
    assert isinstance(c, ch.Channel)
    assert _err(c.recv).code in ("closed", "io")


def pair_up(w, i="a", r="b"):
    ci, cr, s1, s2 = sync(w, i, r)
    assert isinstance(ci, ch.Channel) and isinstance(cr, ch.Channel)
    return ci, cr, s1, s2


# ---- raw peers that speak the wire format by hand ---------------------------------------------


def hello(mode=0, commit=b"") -> tuple[bytes, X25519PrivateKey]:
    secret = X25519PrivateKey.generate()
    pub = secret.public_key().public_bytes_raw()
    return ch.MAGIC + bytes([mode]) + pub + b"n" * 16 + commit, secret


def raw_initiator(
    sock, kid: str, key, *, mode=0, pub=b"", sig_over=None, m1=None, label=None, reveal=None
):
    """An initiator written out by hand: claims `kid`, signs with `key` (or sends `sig_over`).
    Mode 1 commits to (pub, SEAL, R_I) in M1 and reveals `reveal` = (pub, seal, r) instead of that
    when given. Returns (m1, m3, sig); the responder's answer is read, nothing is verified."""
    secret = None
    if m1 is None:
        m1, secret = hello(mode, ch._commit(pub, SEAL, R_I) if mode else b"")
    sock.sendall(m1)
    m2 = ch._read_exact(sock, ch._lens(mode)[0], ch.time.monotonic() + 5)
    dh = ch._x25519(secret, m2[:32])
    th2 = sha256(m1 + m2[:48]).digest()
    rpub, rseal, r = reveal or (pub, SEAL, R_I)
    extra = rseal + r if mode else b""
    msg = ch._message(label or ch._LABEL_I, sha256(m1 + m2).digest(), kid.encode(), extra)
    sig = sig_over or key.sign(msg)
    body = kid.encode() + (rpub + rseal + r if mode else pub) + sig
    m3 = ch._seal(ch._hkdf(dh, th2, b"kflan1 hs I"), 0, body)
    sock.sendall(m3)
    return m1, m3, sig


def raw_responder(sock, claim: str, key, signed: str, *, mode=0, pub=b"", label=None):
    """A responder written out by hand: names kid `claim` but signs the message of kid `signed`
    (with the signature label of `label`, a role swap, when given)."""
    m1 = ch._read_exact(sock, ch._M1_LEN + (32 if mode else 0), ch.time.monotonic() + 5)
    secret = X25519PrivateKey.generate()
    e_r, n_r = secret.public_key().public_bytes_raw(), b"r" * 16
    dh = ch._x25519(secret, m1[7:39])
    th2 = sha256(m1 + e_r + n_r).digest()
    seal = SEAL if mode else b""
    sig = key.sign(ch._message(label or ch._LABEL_R, th2, signed.encode(), seal))
    sock.sendall(
        e_r
        + n_r
        + ch._seal(ch._hkdf(dh, th2, b"kflan1 hs R"), 0, claim.encode() + pub + seal + sig)
    )
    ch._read_exact(sock, ch._lens(mode)[1], ch.time.monotonic() + 5)  # drain M3 if it comes


def read_frame(sock) -> bytes:
    head = ch._read_exact(sock, 4, ch.time.monotonic() + 5)
    return head + ch._read_exact(sock, int.from_bytes(head, "big"), ch.time.monotonic() + 5)


# ---- the happy path ---------------------------------------------------------------------------


def test_handshake_and_frames_both_ways(w):
    ci, cr, _, _ = pair_up(w)
    assert (ci.peer_kid, cr.peer_kid) == (w.kid["b"], w.kid["a"])
    assert ci.listed and cr.listed and ci.mode == cr.mode == 0
    assert ci.peer_sign_pub == w.key["b"].public_key().public_bytes_raw()
    ci.send(b"hello")
    assert cr.recv() == b"hello"
    cr.send(b"")
    assert ci.recv() == b""
    for n in range(5):  # the counters advance in step in both directions
        ci.send(b"x" * n)
        cr.send(b"y" * n)
        assert cr.recv() == b"x" * n and ci.recv() == b"y" * n


def test_a_big_frame_passes(w):
    ci, cr, _, _ = pair_up(w)
    big = bytes(range(256)) * 4096 * 2  # 2 MiB
    t = threading.Thread(target=lambda: ci.send(big), daemon=True)
    t.start()
    assert cr.recv() == big
    t.join(5)


def test_two_sessions_have_different_keys(w):
    k1 = pair_up(w)[0]._k
    k2 = pair_up(w)[0]._k
    assert k1.send != k2.send and k1.recv != k2.recv and k1.send != k1.recv


def test_either_device_can_initiate(w):
    ci, cr, _, _ = pair_up(w, "c", "a")
    assert (ci.peer_kid, cr.peer_kid) == (w.kid["a"], w.kid["c"])


def test_a_reflection_is_refused_with_the_self_code(w):
    # device a talking to itself: the initiator sees its own kid in M2 and says so
    ci, cr, _, _ = run(
        (w.home["a"], lambda s: ch.initiate(s, w.vault["a"])),
        (w.home["a"], lambda s: ch.respond(s, w.vault["a"])),
    )
    assert code(ci) == "self" and isinstance(cr, ChannelError)


# ---- who is let in ----------------------------------------------------------------------------


def test_a_kid_not_on_the_list_is_refused(w):
    """An outsider that knows b's key and is willing to talk: b's list does not have it."""
    live = {w.kid["b"]: w.key["b"].public_key().public_bytes_raw()}
    ident = ch._Identity(w.key["x"], w.kid["x"], live, frozenset())

    def outsider(s):
        try:
            return ch._initiate(s, ident, 0, ch.time.monotonic() + 5)
        except ChannelError as e:
            s.close()
            return e

    ci, cr, s1, _ = run(
        (w.home["a"], outsider), (w.home["b"], lambda s: ch.respond(s, w.vault["b"]))
    )
    assert code(cr) == "unknown_peer"
    refused_later(ci)
    assert s1.fileno() == -1


def test_a_responder_not_on_the_initiators_list_is_refused(w):
    x = w.kid["x"]
    ident = ch._Identity(
        w.key["x"], x, {w.kid["a"]: w.key["a"].public_key().public_bytes_raw()}, frozenset()
    )
    ci, cr, _, _ = run(
        (w.home["a"], lambda s: ch.initiate(s, w.vault["a"])),
        (w.home["b"], lambda s: ch._respond(s, lambda: ident, False, ch.time.monotonic() + 5)),
    )
    assert code(ci) == "unknown_peer" and isinstance(cr, ChannelError)


def test_a_revoked_initiator_is_refused(w):
    with w.dev["a"].on():  # the responder (a) revokes b; b has not heard
        dk.revoke(w.vault["a"], w.kid["b"])
    ci, cr, _, _ = sync(w, "b", "a")
    assert code(cr) == "revoked"
    refused_later(ci)


def test_a_revoked_responder_is_refused(w):
    with w.dev["a"].on():
        dk.revoke(w.vault["a"], w.kid["b"])
    ci, cr, _, _ = sync(w, "a", "b")
    assert code(ci) == "revoked" and isinstance(cr, ChannelError)


def test_an_unenrolled_device_cannot_start(w):
    other = Vault(Path(w.vault["a"].root).parent / "empty")
    other.root.mkdir()
    ci, cr, _, _ = run(
        (w.home["a"], lambda s: ch.initiate(s, other)),
        (w.home["b"], lambda s: ch.respond(s, w.vault["b"])),
    )
    assert code(ci) == "not_enrolled"
    assert isinstance(cr, ChannelError)  # the socket was closed under it


@pytest.mark.parametrize("who", ["x", "c"])
def test_a_bad_signature_is_refused(w, who):
    """Claims b's kid with a key that is not b's (an outsider's, or another listed device's)."""
    _, cr, _, _ = run(
        (w.home["b"], lambda s: raw_initiator(s, w.kid["b"], w.key[who])),
        (w.home["a"], lambda s: ch.respond(s, w.vault["a"])),
    )
    assert code(cr) == "bad_signature"


def test_a_signature_replayed_from_an_earlier_session_is_refused(w):
    _, first, _, _ = run(
        (w.home["b"], lambda s: raw_initiator(s, w.kid["b"], w.key["b"])),
        (w.home["a"], lambda s: ch.respond(s, w.vault["a"])),
    )
    assert isinstance(first, ch.Channel)  # session one was good
    # (m1, m3, sig) of session one, captured by an eavesdropper
    m1, m3, old_sig = None, None, None

    def capture(s):
        nonlocal m1, m3, old_sig
        m1, m3, old_sig = raw_initiator(s, w.kid["b"], w.key["b"])

    run((w.home["b"], capture), (w.home["a"], lambda s: ch.respond(s, w.vault["a"])))
    # a. a fresh session with fresh ephemerals, the old signature in it: the signature fails
    _, cr, _, _ = run(
        (w.home["b"], lambda s: raw_initiator(s, w.kid["b"], None, sig_over=old_sig)),
        (w.home["a"], lambda s: ch.respond(s, w.vault["a"])),
    )
    assert code(cr) == "bad_signature"

    # b. the whole of session one's M1 and M3 sent again: the responder's new ephemeral makes the
    # handshake key different, so M3 does not even decrypt
    def verbatim(s):
        s.sendall(m1)
        ch._read_exact(s, ch._lens(0)[0], ch.time.monotonic() + 5)
        s.sendall(m3)

    _, cr, _, _ = run((w.home["b"], verbatim), (w.home["a"], lambda s: ch.respond(s, w.vault["a"])))
    assert code(cr) == "bad_tag"


@pytest.mark.parametrize(
    ("claim", "signer", "signed"),
    [
        ("b", "c", "b"),  # claims b, signed by another listed device
        ("c", "b", "b"),  # b's honest signature (of its own kid) under c's name
        ("b", "b", "c"),  # b's key over a message naming c, sent under b's name
    ],
)
def test_misbinding_a_responder_under_another_kid_is_refused(w, claim, signer, signed):
    ci, _, _, _ = run(
        (w.home["a"], lambda s: ch.initiate(s, w.vault["a"])),
        (
            w.home["b"],
            lambda s: raw_responder(s, w.kid[claim], w.key[signer], w.kid[signed]),
        ),
    )
    assert code(ci) == "bad_signature"


def test_an_m2_relayed_with_a_changed_kid_does_not_decrypt(w):
    """A man in the middle that edits the kid inside M2 breaks the AEAD tag."""
    s_i, s_m = socket.socketpair()
    s_m2, s_r = socket.socketpair()

    def middle():
        m1 = ch._read_exact(s_m, ch._M1_LEN, ch.time.monotonic() + 5)
        s_m2.sendall(m1)
        m2 = bytearray(ch._read_exact(s_m2, ch._lens(0)[0], ch.time.monotonic() + 5))
        m2[48] ^= 1  # a byte of the encrypted kid
        s_m.sendall(bytes(m2))

    t = threading.Thread(target=middle, daemon=True)
    t.start()
    r = threading.Thread(
        target=lambda: _swallow(w.home["b"], lambda: ch.respond(s_r, w.vault["b"])), daemon=True
    )
    r.start()
    with pytest.raises(ChannelError) as e:
        ch.initiate(s_i, w.vault["a"])
    assert e.value.code == "bad_tag"
    t.join(5)
    s_m.close()
    s_m2.close()
    r.join(10)


def _swallow(home, fn):
    _TL.home = home
    with contextlib.suppress(ChannelError):
        fn()


# ---- mode 1: a guest -------------------------------------------------------------------------


def test_a_guest_is_refused_when_no_window_is_open(w):
    ci, cr, s1, s2 = run(
        (
            w.home["a"],
            lambda s: ch.initiate(s, None, mode=1, guest_key=w.key["x"], guest_seal_pub=SEAL),
        ),
        (w.home["b"], lambda s: ch.respond(s, w.vault["b"])),
    )
    assert code(cr) == "no_window" and isinstance(ci, ChannelError)
    assert s2.fileno() == -1


def test_a_guest_is_let_in_while_the_window_is_open(w):
    ci, cr, _, _ = run(
        (
            w.home["a"],
            lambda s: ch.initiate(s, None, mode=1, guest_key=w.key["x"], guest_seal_pub=SEAL),
        ),
        (w.home["b"], lambda s: ch.respond(s, w.vault["b"], pair_window_open=True)),
    )
    assert isinstance(ci, ch.Channel) and isinstance(cr, ch.Channel)
    assert cr.peer_kid == w.kid["x"] and cr.mode == 1 and not cr.listed
    assert ci.peer_kid == w.kid["b"] and not ci.listed  # a guest has no list to match
    assert ci.peer_sign_pub == w.key["b"].public_key().public_bytes_raw()
    ci.send(b"pending entry")
    assert cr.recv() == b"pending entry"


@pytest.mark.parametrize("claim", ["b", "made-up"])  # another device's kid, and a made-up one
def test_a_guest_kid_must_be_the_hash_of_its_key(w, claim):
    x_pub = w.key["x"].public_key().public_bytes_raw()
    kid = w.kid["b"] if claim == "b" else "0" * 16
    _, cr, _, _ = run(
        (w.home["a"], lambda s: raw_initiator(s, kid, w.key["x"], mode=1, pub=x_pub)),
        (w.home["b"], lambda s: ch.respond(s, w.vault["b"], pair_window_open=True)),
    )
    assert code(cr) == "handshake"


def test_a_guest_cannot_use_a_listed_kid_with_a_different_key(w):
    """Claiming b's kid with its own key fails the hash check; the list check backs it up."""
    pub_x = w.key["x"].public_key().public_bytes_raw()
    _, cr, _, _ = run(
        (w.home["c"], lambda s: raw_initiator(s, w.kid["c"], w.key["x"], mode=1, pub=pub_x)),
        (w.home["b"], lambda s: ch.respond(s, w.vault["b"], pair_window_open=True)),
    )
    assert code(cr) == "handshake"


def test_a_revoked_kid_is_not_a_guest(w):
    with w.dev["a"].on():
        dk.revoke(w.vault["a"], w.kid["c"])
    pub_c = w.key["c"].public_key().public_bytes_raw()
    _, cr, _, _ = run(
        (w.home["c"], lambda s: raw_initiator(s, w.kid["c"], w.key["c"], mode=1, pub=pub_c)),
        (w.home["a"], lambda s: ch.respond(s, w.vault["a"], pair_window_open=True)),
    )
    assert code(cr) == "revoked"


def test_a_guest_with_a_bad_signature_is_refused(w):
    pub_x = w.key["x"].public_key().public_bytes_raw()
    _, cr, _, _ = run(
        (w.home["a"], lambda s: raw_initiator(s, w.kid["x"], w.key["c"], mode=1, pub=pub_x)),
        (w.home["b"], lambda s: ch.respond(s, w.vault["b"], pair_window_open=True)),
    )
    assert code(cr) == "bad_signature"


def test_a_responder_that_does_not_hold_its_named_key_is_refused_by_a_guest(w):
    pub_b = w.key["b"].public_key().public_bytes_raw()
    ci, _, _, _ = run(
        (
            w.home["a"],
            lambda s: ch.initiate(s, None, mode=1, guest_key=w.key["x"], guest_seal_pub=SEAL),
        ),
        (
            w.home["b"],
            lambda s: raw_responder(s, w.kid["b"], w.key["c"], w.kid["b"], mode=1, pub=pub_b),
        ),
    )
    assert code(ci) == "bad_signature"


# ---- the frames -------------------------------------------------------------------------------


def dead(c: ch.Channel, s) -> None:
    """A failed channel is closed for good: nothing in, nothing out, the socket is shut."""
    assert s.fileno() == -1
    for fn in (c.recv, lambda: c.send(b"x")):
        with pytest.raises(ChannelError) as e:
            fn()
        assert e.value.code == "closed"


def test_a_flipped_ciphertext_byte_closes(w):
    ci, cr, s1, s2 = pair_up(w)
    ci.send(b"secret page text")
    raw = bytearray(read_frame(s2))
    raw[10] ^= 1
    s1.sendall(bytes(raw))
    with pytest.raises(ChannelError) as e:
        cr.recv()
    assert e.value.code == "bad_tag"
    dead(cr, s2)


def test_a_flipped_tag_byte_closes(w):
    ci, cr, s1, s2 = pair_up(w)
    ci.send(b"x")
    raw = bytearray(read_frame(s2))
    raw[-1] ^= 0x80
    s1.sendall(bytes(raw))
    assert code(_err(cr.recv)) == "bad_tag"


def _err(fn):
    with pytest.raises(ChannelError) as e:
        fn()
    return e.value


def test_a_dropped_frame_is_a_counter_gap(w):
    ci, cr, s1, s2 = pair_up(w)
    ci.send(b"one")
    read_frame(s2)  # taken off the wire: never arrives
    ci.send(b"two")
    assert code(_err(cr.recv)) == "bad_tag"
    dead(cr, s2)


def test_a_replayed_frame_is_refused(w):
    ci, cr, s1, s2 = pair_up(w)
    ci.send(b"pay")
    raw = read_frame(s2)
    s1.sendall(raw)
    assert cr.recv() == b"pay"
    s1.sendall(raw)  # the same frame again: its counter is spent
    assert code(_err(cr.recv)) == "bad_tag"


def test_reordered_frames_are_refused(w):
    ci, cr, s1, s2 = pair_up(w)
    ci.send(b"one")
    ci.send(b"two")
    first, second = read_frame(s2), read_frame(s2)
    s1.sendall(second + first)
    assert code(_err(cr.recv)) == "bad_tag"


def test_a_frame_from_the_other_direction_is_refused(w):
    """Each direction has its own key, so a frame cannot be bounced back."""
    ci, cr, s1, s2 = pair_up(w)
    ci.send(b"ping")
    s2.sendall(read_frame(s2))  # reflected to the sender
    assert code(_err(ci.recv)) == "bad_tag"


def test_an_oversized_frame_closes_before_its_body_is_read(w):
    ci, cr, s1, s2 = pair_up(w)
    s1.sendall((ch.MAX_FRAME + 1).to_bytes(4, "big"))  # no body follows: it must not wait for one
    assert code(_err(cr.recv)) == "frame"
    dead(cr, s2)


def test_a_frame_shorter_than_a_tag_closes(w):
    ci, cr, s1, s2 = pair_up(w)
    s1.sendall((ch.TAG - 1).to_bytes(4, "big") + b"z" * 8)
    assert code(_err(cr.recv)) == "frame"


def test_the_biggest_allowed_frame_is_not_cut_off_by_the_length_check(w):
    ci, cr, s1, s2 = pair_up(w)
    s1.sendall(ch.MAX_FRAME.to_bytes(4, "big"))
    s1.shutdown(socket.SHUT_WR)  # the body never comes: closed, not "frame"
    assert code(_err(cr.recv)) == "closed"


def test_sending_more_than_a_frame_may_hold_is_refused(w):
    ci, cr, s1, s2 = pair_up(w)
    assert code(_err(lambda: ci.send(bytes(ch.MAX_PAYLOAD + 1)))) == "too_big"
    dead(ci, s1)


def test_a_peer_that_hangs_up_closes(w):
    ci, cr, s1, s2 = pair_up(w)
    s1.close()
    assert code(_err(cr.recv)) == "closed"


def test_close_is_idempotent_and_final(w):
    ci, cr, s1, s2 = pair_up(w)
    ci.close()
    ci.close()
    dead(ci, s1)
    assert code(_err(cr.recv)) == "closed"


def test_a_spent_counter_closes_instead_of_wrapping(w):
    ci, cr, _, s2 = pair_up(w)
    ci._n[0] = 1 << 64
    assert code(_err(lambda: ci.send(b"x"))) == "exhausted"


# ---- the handshake edges ---------------------------------------------------------------------


def test_a_silent_peer_times_out(w):
    _, cr, _, s2 = run(
        (w.home["a"], lambda s: None),  # connects and says nothing
        (w.home["b"], lambda s: ch.respond(s, w.vault["b"], timeout=0.3)),
    )
    assert code(cr) == "timeout" and s2.fileno() == -1


def test_a_peer_that_drips_bytes_cannot_stretch_the_deadline(w):
    def drip(s):
        for b in hello()[0]:
            s.sendall(bytes([b]))
            ch.time.sleep(0.1)

    t0 = ch.time.monotonic()
    _, cr, _, _ = run(
        (w.home["a"], drip), (w.home["b"], lambda s: ch.respond(s, w.vault["b"], timeout=0.5))
    )
    assert code(cr) == "timeout" and ch.time.monotonic() - t0 < 4


def test_the_handshake_deadline_is_ten_seconds():
    assert ch.HANDSHAKE_TIMEOUT == 10.0


@pytest.mark.parametrize("m1", [b"KFLAN2" + b"\0" * 49, b"KFLAN1\x02" + b"\0" * 48, b"junk"])
def test_a_bad_first_message_is_refused(w, m1):
    def send(s):
        s.sendall(m1.ljust(ch._M1_LEN, b"\0"))

    _, cr, _, _ = run((w.home["a"], send), (w.home["b"], lambda s: ch.respond(s, w.vault["b"])))
    assert code(cr) == "handshake"


def test_a_low_order_ephemeral_key_is_refused(w):
    def send(s):
        s.sendall(ch.MAGIC + b"\0" + b"\0" * 32 + b"n" * 16)  # the zero point

    _, cr, _, _ = run((w.home["a"], send), (w.home["b"], lambda s: ch.respond(s, w.vault["b"])))
    assert code(cr) == "handshake"


def test_a_corrupt_m3_is_refused(w):
    def junk(s):
        s.sendall(hello()[0])
        ch._read_exact(s, ch._lens(0)[0], ch.time.monotonic() + 5)
        s.sendall(b"\x07" * ch._lens(0)[1])

    _, cr, _, _ = run((w.home["a"], junk), (w.home["b"], lambda s: ch.respond(s, w.vault["b"])))
    assert code(cr) == "bad_tag"


def test_errors_carry_a_code_and_no_peer_data(w):
    """A real failure (b is revoked, a connects): one short code, none of the peer's data."""
    with w.dev["a"].on():
        dk.revoke(w.vault["a"], w.kid["b"])
    _, cr, _, _ = sync(w, "b", "a")
    assert isinstance(cr, ChannelError) and cr.code == "revoked"
    assert str(cr) == "revoked" and cr.args == ("revoked",)
    pub_b = w.key["b"].public_key().public_bytes_raw()
    for text in (str(cr), repr(cr)):
        assert w.kid["b"] not in text and pub_b.hex() not in text


# ---- more edges: hands in the middle, odd sockets, the counters --------------------------------


def mitm(w, i_home, i_fn, r_home, r_fn, *, edit=None, mode_i=0, mode_r=0):
    """Initiator and responder on two socketpairs with a relay between them. `edit` maps "m1", "m2"
    or "m3" to a function that changes that message in transit. Returns both results."""
    s_i, s_m1 = socket.socketpair()
    s_m2, s_r = socket.socketpair()
    edit = edit or {}
    out: list = [None, None]

    def middle():
        far = ch.time.monotonic() + 5
        with contextlib.suppress(ChannelError, OSError):
            m1 = ch._read_exact(s_m1, ch._M1_LEN + 32 * mode_i, far)
            s_m2.sendall(edit.get("m1", bytes)(m1))
            m2 = ch._read_exact(s_m2, ch._lens(mode_r)[0], far)
            s_m1.sendall(edit.get("m2", bytes)(m2))
            m3 = ch._read_exact(s_m1, ch._lens(mode_i)[1], far)
            s_m2.sendall(edit.get("m3", bytes)(m3))
        s_m1.close()
        s_m2.close()

    def go(i, home, fn, sock):
        _TL.home = home
        try:
            out[i] = fn(sock)
        except BaseException as e:
            out[i] = e

    threads = [
        threading.Thread(target=middle, daemon=True),
        threading.Thread(target=go, args=(0, i_home, i_fn, s_i), daemon=True),
        threading.Thread(target=go, args=(1, r_home, r_fn, s_r), daemon=True),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(15)
        assert not t.is_alive()
    return out


def flip(i):
    def edit(m: bytes) -> bytes:
        b = bytearray(m)
        b[i] ^= 1
        return bytes(b)

    return edit


def test_a_tampered_m3_is_refused(w):
    ci, cr = mitm(
        w,
        w.home["a"],
        lambda s: ch.initiate(s, w.vault["a"]),
        w.home["b"],
        lambda s: ch.respond(s, w.vault["b"]),
        edit={"m3": flip(3)},
    )
    assert code(cr) == "bad_tag"
    refused_later(ci)


def test_a_tampered_m2_nonce_is_refused(w):
    """nR is outside the AEAD body: changing it changes th2, so M2's tag fails at the initiator."""
    ci, _ = mitm(
        w,
        w.home["a"],
        lambda s: ch.initiate(s, w.vault["a"]),
        w.home["b"],
        lambda s: ch.respond(s, w.vault["b"]),
        edit={"m2": flip(40)},
    )
    assert code(ci) == "bad_tag"


def test_a_flipped_m1_mode_byte_is_refused(w):
    """Mode 0 turned into mode 1 on the way (the guest commitment padded in): the two ends hold
    different M1s, so nothing decrypts."""

    def to_guest(m1: bytes) -> bytes:
        return m1[:6] + b"\x01" + m1[7:] + bytes(32)

    ci, _ = mitm(
        w,
        w.home["a"],
        lambda s: ch.initiate(s, w.vault["a"]),
        w.home["b"],
        lambda s: ch.respond(s, w.vault["b"], pair_window_open=True),
        edit={"m1": to_guest},
        mode_r=1,
    )
    assert code(ci) == "bad_tag"
    _, cr = mitm(  # and with no window the guest mode is refused outright
        w,
        w.home["a"],
        lambda s: ch.initiate(s, w.vault["a"]),
        w.home["b"],
        lambda s: ch.respond(s, w.vault["b"]),
        edit={"m1": to_guest},
        mode_r=1,
    )
    assert code(cr) == "no_window"


def test_a_signature_of_the_other_role_is_refused(w):
    """The initiator's signature made under the responder's label, and the reverse."""
    _, cr, _, _ = run(
        (w.home["b"], lambda s: raw_initiator(s, w.kid["b"], w.key["b"], label=ch._LABEL_R)),
        (w.home["a"], lambda s: ch.respond(s, w.vault["a"])),
    )
    assert code(cr) == "bad_signature"
    ci, _, _, _ = run(
        (w.home["a"], lambda s: ch.initiate(s, w.vault["a"])),
        (
            w.home["b"],
            lambda s: raw_responder(s, w.kid["b"], w.key["b"], w.kid["b"], label=ch._LABEL_I),
        ),
    )
    assert code(ci) == "bad_signature"


class Stuck:
    """A socket whose sends time out."""

    closed = False

    def sendall(self, data):
        raise TimeoutError

    def recv(self, n):
        raise TimeoutError

    def settimeout(self, value):
        pass

    def close(self):
        self.closed = True


def test_the_initiator_has_a_deadline_too(w):
    ci, _, _, _ = run(
        (w.home["a"], lambda s: ch.initiate(s, w.vault["a"], timeout=0.3)),
        (w.home["b"], lambda s: ch.time.sleep(1.5)),  # takes the call and never answers
    )
    assert code(ci) == "timeout"


def test_a_send_that_times_out_closes(w):
    sock = Stuck()
    with pytest.raises(ChannelError) as e:
        ch.initiate(sock, w.vault["a"])
    assert e.value.code == "timeout" and sock.closed
    ci, _, _, _ = pair_up(w)
    ci._sock = sock = Stuck()  # an open channel whose peer stopped reading
    assert code(_err(lambda: ci.send(b"x"))) == "timeout" and sock.closed
    assert code(_err(lambda: ci.send(b"x"))) == "closed"


def test_a_peer_that_drips_a_frame_cannot_stretch_the_idle_timeout(w):
    ci, cr, s1, s2 = pair_up(w)
    ci.send(b"slow")
    frame = read_frame(s2)  # taken off the wire, to be dripped back

    def drip():
        for b in frame:
            try:
                s1.sendall(bytes([b]))
            except OSError:
                return
            ch.time.sleep(0.2)

    with mock.patch.object(ch, "IDLE_TIMEOUT", 0.5):
        t = threading.Thread(target=drip, daemon=True)
        t0 = ch.time.monotonic()
        t.start()
        assert code(_err(cr.recv)) == "timeout"
    assert ch.time.monotonic() - t0 < 3
    t.join(5)


def test_a_spent_receive_counter_closes_instead_of_wrapping(w):
    ci, cr, _, s2 = pair_up(w)
    ci.send(b"x")
    cr._n[1] = 1 << 64
    assert code(_err(cr.recv)) == "exhausted"
    dead(cr, s2)


def test_a_device_never_talks_to_itself(w):
    ci, cr, _, _ = sync(w, "a", "a")  # the same list, the same key: our own kid played back
    assert code(ci) == "self" and isinstance(cr, ChannelError)
    _, cr, _, _ = run(  # a valid signature of our own key does not matter either
        (w.home["a"], lambda s: raw_initiator(s, w.kid["a"], w.key["a"])),
        (w.home["a"], lambda s: ch.respond(s, w.vault["a"])),
    )
    assert code(cr) == "self"  # a reflection: the client leaves it out of the report (LANSELF)


def test_a_spoofer_naming_our_kid_must_prove_it_before_it_counts_as_a_reflection(w):
    """Mode 0 (L1, 29 Dec): `self` is silent, so it needs a signature that verifies with our own
    listed key. A stranger's key under our kid is a refused peer, on either side."""
    _, cr, _, _ = run(
        (w.home["a"], lambda s: raw_initiator(s, w.kid["a"], w.key["x"])),
        (w.home["a"], lambda s: ch.respond(s, w.vault["a"])),
    )
    assert code(cr) == "bad_signature"
    ci, _, _, _ = run(
        (w.home["a"], lambda s: ch.initiate(s, w.vault["a"])),
        (w.home["b"], lambda s: raw_responder(s, w.kid["a"], w.key["x"], w.kid["a"])),
    )
    assert code(ci) == "bad_signature"
    # the true reflection stays quiet, on both sides
    ci, cr, _, _ = sync(w, "a", "a")
    assert code(ci) == "self" and isinstance(cr, ChannelError)


def test_no_key_shows_in_a_repr(w):
    ci, _, _, _ = pair_up(w)
    for k in (ci._k.send, ci._k.recv):
        assert k.hex() not in repr(ci._k)
    ident = ch._identity(w.vault["a"])
    assert "Ed25519PrivateKey" not in repr(ident)
    assert w.key["a"].private_bytes_raw().hex() not in repr(ident)


def test_the_verified_list_is_read_once_until_the_file_changes(w):
    ch._CACHE.clear()
    with mock.patch.object(dk, "devices", wraps=dk.devices) as read:
        first = ch._public_list(w.vault["a"])
        assert ch._public_list(w.vault["a"]) is first and read.call_count == 1  # no new read
        with w.dev["a"].on():
            dk.revoke(w.vault["a"], w.kid["c"])  # the file changes: size and mtime move
        live, revoked, _ = ch._public_list(w.vault["a"])
        assert read.call_count == 2
        assert w.kid["c"] in revoked and w.kid["c"] not in live
        assert w.kid["c"] not in first[1]


def test_the_cache_holds_no_private_key(w):
    ch._CACHE.clear()
    ident = ch._identity(w.vault["a"])
    assert ch._CACHE
    raw = w.key["a"].private_bytes_raw()

    def walk(x):
        yield x
        if isinstance(x, tuple | list):
            for y in x:
                yield from walk(y)
        elif isinstance(x, dict):
            for y in (*x.keys(), *x.values()):
                yield from walk(y)

    assert not any(v is ident.key or v == raw for v in walk(list(ch._CACHE.values())))


def test_garbage_costs_no_signer_and_no_list_check(w):
    """A stranger that sends junk, or a guest refused for want of a window, reaches neither the
    device key nor an Ed25519 check of the list."""
    with (
        mock.patch.object(dk, "signer", wraps=dk.signer) as signer,
        mock.patch.object(dk, "verify_list", wraps=dk.verify_list) as checked,
    ):
        for m1 in (b"junk".ljust(ch._M1_LEN, b"\0"), hello(1, bytes(32))[0]):
            _, cr, _, _ = run(
                (w.home["a"], lambda s, m1=m1: s.sendall(m1)),
                (w.home["b"], lambda s: ch.respond(s, w.vault["b"])),
            )
            assert code(cr) in ("handshake", "no_window")
        assert signer.call_count == 0 and checked.call_count == 0
        ci, _, _, _ = pair_up(w)  # a real handshake does reach them
        assert signer.call_count > 0


# ---- mode 1: the short authentication string --------------------------------------------------


def seal_of(w, n: str) -> bytes:
    return bytes.fromhex(
        next(d for d in dk.devices(w.vault[n]) if d["kid"] == w.kid[n])["seal_pub"]
    )


def guest(w, window=True, *, key="x", seal=SEAL, to="b", frm="a"):
    """A real mode 1 session: a guest with `key` and `seal` asks device `to` for pairing."""
    return run(
        (
            w.home[frm],
            lambda s: ch.initiate(s, None, mode=1, guest_key=w.key[key], guest_seal_pub=seal),
        ),
        (w.home[to], lambda s: ch.respond(s, w.vault[to], pair_window_open=window)),
    )


def test_both_screens_show_the_same_code_and_each_side_has_the_others_seal_key(w):
    ci, cr, _, _ = guest(w)
    assert isinstance(ci, ch.Channel) and isinstance(cr, ch.Channel)
    assert ci.sas() == cr.sas() and len(ci.sas()) == 6 and ci.sas().isdigit()
    assert ci.peer_seal_pub == seal_of(w, "b") and cr.peer_seal_pub == SEAL
    ci.send(b"pending entry")
    assert cr.recv() == b"pending entry"
    ci2, cr2, _, _ = pair_up(w)  # sync: no code, no seal key
    assert ci2.peer_seal_pub is None and code(_err(ci2.sas)) == "handshake"


def test_a_guest_that_is_on_the_list_reads_as_listed(w):
    seal_c = seal_of(w, "c")
    ci, cr, _, _ = run(
        (
            w.home["c"],
            lambda s: ch.initiate(s, None, mode=1, guest_key=w.key["c"], guest_seal_pub=seal_c),
        ),
        (w.home["b"], lambda s: ch.respond(s, w.vault["b"], pair_window_open=True)),
    )
    assert cr.listed and not ci.listed and cr.peer_kid == w.kid["c"]
    assert ci.sas() == cr.sas() and cr.peer_seal_pub == seal_c


def test_a_guest_needs_both_keys(w):
    for kw in ({}, {"guest_seal_pub": b"short"}):
        with pytest.raises(ChannelError) as e:
            ch.initiate(Stuck(), None, mode=1, guest_key=w.key["x"], **kw)
        assert e.value.code == "not_enrolled"


def test_a_man_in_the_middle_gets_two_different_codes(w):
    """The attacker (device c's list and key stand in for his) runs one session with the guest and
    one with the real device, substituting its own keys in each: nothing links the two transcripts,
    so the two screens show different codes."""
    seal_m = bytes(reversed(range(32)))
    g, m_resp, _, _ = guest(w, to="c", frm="a")  # guest <-> attacker
    m_guest, r, _, _ = guest(w, key="x", seal=seal_m, to="b", frm="a")  # attacker <-> real device
    assert g.sas() == m_resp.sas() and m_guest.sas() == r.sas()
    assert g.sas() != r.sas()  # 1 in a million of failing by chance
    assert g.peer_seal_pub == seal_of(w, "c") != seal_of(w, "b")  # the guest was given his key
    assert r.peer_seal_pub == seal_m


@pytest.mark.parametrize("what", ["r", "seal", "sign_pub"])
def test_a_reveal_that_does_not_match_the_commitment_is_refused(w, what):
    """The guest committed in M1; whatever it shows in M3 must be exactly that."""
    pub_x = w.key["x"].public_key().public_bytes_raw()
    reveal = {
        "r": (pub_x, SEAL, b"\x43" * 32),
        "seal": (pub_x, bytes(32), R_I),
        "sign_pub": (w.key["c"].public_key().public_bytes_raw(), SEAL, R_I),
    }[what]
    _, cr, _, _ = run(
        (
            w.home["a"],
            lambda s: raw_initiator(s, w.kid["x"], w.key["x"], mode=1, pub=pub_x, reveal=reveal),
        ),
        (w.home["b"], lambda s: ch.respond(s, w.vault["b"], pair_window_open=True)),
    )
    assert code(cr) == "handshake"


def test_a_guest_whose_keys_match_the_commitment_is_let_in(w):
    """The same raw guest with nothing changed: the refusals above come from the reveal alone."""
    pub_x = w.key["x"].public_key().public_bytes_raw()
    _, cr, _, _ = run(
        (w.home["a"], lambda s: raw_initiator(s, w.kid["x"], w.key["x"], mode=1, pub=pub_x)),
        (w.home["b"], lambda s: ch.respond(s, w.vault["b"], pair_window_open=True)),
    )
    assert isinstance(cr, ch.Channel) and cr.peer_seal_pub == SEAL


def test_any_changed_transcript_byte_changes_the_code():
    m1, m3 = bytes(range(ch._M1_LEN + 32)), bytes(range(7, 7 + ch._lens(1)[1]))
    m2 = bytes(range(3, 3 + ch._lens(1)[0]))
    base = ch._sas_digest(m1, m2, m3, R_I)
    seen = {base}
    for which, msg in enumerate((m1, m2, m3, R_I)):
        for i in range(len(msg)):
            parts = [m1, m2, m3, R_I]
            parts[which] = msg[:i] + bytes([msg[i] ^ 1]) + msg[i + 1 :]
            seen.add(ch._sas_digest(*parts))
    assert len(seen) == 1 + len(m1) + len(m2) + len(m3) + len(R_I)
    assert ch._sas(m1, m2, m3, R_I) == f"{int.from_bytes(base[:4], 'big') % 10**6:06d}"


def test_a_kid_that_collides_with_a_listed_one_but_has_another_key_is_refused(w):
    """The guest's key hashes to c's kid (made so here) but is not c's key: the list check, which
    is behind the hash check, still refuses it."""
    pub_x = w.key["x"].public_key().public_bytes_raw()
    real = dk.kid_of
    with mock.patch.object(dk, "kid_of", lambda p: w.kid["c"] if p == pub_x else real(p)):
        _, cr, _, _ = run(
            (w.home["a"], lambda s: raw_initiator(s, w.kid["c"], w.key["x"], mode=1, pub=pub_x)),
            (w.home["b"], lambda s: ch.respond(s, w.vault["b"], pair_window_open=True)),
        )
    assert code(cr) == "unknown_peer"
