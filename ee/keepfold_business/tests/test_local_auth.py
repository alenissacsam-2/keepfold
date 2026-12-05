"""Local accounts (B4, G8): scrypt passwords, RFC 6238 TOTP shown once and sealed at rest, codes
used once, lockout, per-IP limits, and one refusal for every failure."""

from __future__ import annotations

import base64
import time

import kit
import pytest
from keepfold_business import audit, local_auth
from keepfold_business.store import db_path

PW = "correct horse battery"


@pytest.fixture(autouse=True)
def fast_scrypt(monkeypatch):
    monkeypatch.setattr(local_auth, "SCRYPT_N", 2 ** 10)


@pytest.fixture
def ann(team_root):
    st = kit.store(team_root)
    uid = kit.user(st, "ann")
    got = local_auth.enroll(st, uid, "ann@firm.test", PW)
    return st, uid, got["totp_secret"]


def actions(root) -> list[str]:
    audit.flush(root)
    return [r["action"] for r in audit.rows(root, {}, 0, 1000)]


def test_rfc6238_vectors():
    secret = base64.b32encode(b"12345678901234567890").decode()
    for t, want in ((59, "94287082"), (1111111109, "07081804"), (1234567890, "89005924"),
                    (2000000000, "69279037")):
        assert local_auth.totp(secret, t, digits=8) == want
    assert local_auth.totp(secret, 59) == "287082"


def test_password_hash_round_trip_and_refusals():
    stored, key = local_auth.hash_password(PW)
    assert stored.startswith("scrypt$1024$8$1$") and PW not in stored
    assert local_auth.check_password(stored, PW) == key and len(key) == 32
    assert local_auth.check_password(stored, PW + "x") is None
    assert local_auth.check_password("garbage", PW) is None
    assert local_auth.check_password(None, PW) is None
    with pytest.raises(local_auth.WeakPassword):
        local_auth.check_policy("short")
    with pytest.raises(local_auth.WeakPassword):
        local_auth.check_policy("x" * 2000)


def test_enroll_shows_the_secret_once_and_never_stores_it_plain(ann, team_root):
    st, uid, secret = ann
    link = local_auth.enroll(st, uid, "ann@firm.test", PW)["otpauth"]
    assert link.startswith("otpauth://totp/Keepfold:ann@firm.test?secret=")
    secret = link.split("secret=")[1].split("&")[0]
    row = st.creds_get(uid)
    assert row["totp_on"] == 1 and row["totp_secret"].startswith("v1$")
    raw = b"".join(p.read_bytes() for p in db_path(team_root).parent.glob("team.db*"))
    assert secret.encode() not in raw and PW.encode() not in raw


def test_sign_in_needs_password_and_a_fresh_code(ann, team_root):
    st, uid, secret = ann
    now = time.time()
    code = local_auth.totp(secret, now)
    assert local_auth.sign_in(st, "ANN@firm.test", PW, code, ip="10.0.0.1", now=now) == uid
    with pytest.raises(local_auth.SignInFailed):  # the same code again: replay
        local_auth.sign_in(st, "ann@firm.test", PW, code, now=now + 1)
    nxt = local_auth.totp(secret, now + 30)
    for email, pw, c in (("ann@firm.test", PW + "!", nxt), ("ann@firm.test", PW, "000000"),
                         ("nobody@firm.test", PW, nxt), ("ann@firm.test", PW, "12345"),
                         (None, None, None)):
        with pytest.raises(local_auth.SignInFailed) as e:
            local_auth.sign_in(st, email, pw, c, now=now + 30)
        assert str(e.value) == "sign-in failed"  # every refusal reads the same
    assert local_auth.sign_in(st, "ann@firm.test", PW, nxt, now=now + 30) == uid
    got = actions(team_root)
    assert got.count("auth.signin") == 2 and got.count("auth.fail") == 6


def test_lockout_then_unlock(ann, team_root):
    st, uid, secret = ann
    now = time.time()
    for i in range(local_auth.LOCK_AFTER):
        with pytest.raises(local_auth.SignInFailed):
            local_auth.sign_in(st, "ann@firm.test", "wrong password!", "000000", now=now + i)
    assert "auth.lockout" in actions(team_root)
    with pytest.raises(local_auth.SignInFailed):  # locked: even the right password and code
        local_auth.sign_in(st, "ann@firm.test", PW, local_auth.totp(secret, now + 60),
                           now=now + 60)
    later = now + local_auth.LOCK_MINUTES * 60 + 31
    assert local_auth.sign_in(st, "ann@firm.test", PW, local_auth.totp(secret, later),
                              now=later) == uid
    assert st.creds_get(uid)["failures"] == 0


def test_invited_becomes_active_and_disabled_is_refused(team_root):
    st = kit.store(team_root)
    inv = kit.user(st, "ivy", status="invited")
    secret = local_auth.enroll(st, inv, "ivy@firm.test", PW)["totp_secret"]
    now = time.time()
    assert local_auth.sign_in(st, "ivy@firm.test", PW, local_auth.totp(secret, now), now=now) == inv
    assert st.users_get(inv)["status"] == "active"
    st.users_set(inv, status="disabled")
    with pytest.raises(local_auth.SignInFailed):
        local_auth.sign_in(st, "ivy@firm.test", PW, local_auth.totp(secret, now + 30),
                           now=now + 30)


def test_a_sealed_secret_does_not_open_for_another_user(ann):
    st, uid, _ = ann
    other = kit.user(st, "bob")
    st.creds_set(other, pw=st.creds_get(uid)["pw"], totp_secret=st.creds_get(uid)["totp_secret"],
                 totp_on=1)  # a copied row: the user id is bound into the seal
    now = time.time()
    with pytest.raises(local_auth.SignInFailed):
        local_auth.sign_in(st, "bob@firm.test", PW, "123456", now=now)
    key = local_auth.check_password(st.creds_get(other)["pw"], PW)
    assert local_auth._open(key, other, st.creds_get(other)["totp_secret"]) is None


def test_per_ip_limiter():
    lim = local_auth.Limiter(limit=3, window=10)
    assert [lim.allow("10.0.0.1", t) for t in (0, 1, 2, 3)] == [True, True, True, False]
    assert lim.allow("10.0.0.2", 3)  # another address has its own budget
    assert lim.allow("10.0.0.1", 10.5)  # the window moved on
