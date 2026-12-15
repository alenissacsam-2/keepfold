"""B2: tokens and the kill switch (design §6.2, G2): stored only as hashes, refused when revoked,
expired, disabled or killed, a change from another process seen on the next call, and the kill
switch from the CLI in another process refused in under 10 s (target 1 s)."""

from __future__ import annotations

import time

import anyio
import kit
import pytest
from gate_kit import tree_text
from keepfold_business import audit, store, tokens
from keepfold_business.policy import Denied
from keepfold_business.tokens import Verifier, verify

from keepfold import vault

KILL_CLI = (
    "import sys; from keepfold_business.tokens import cli_kill; "
    "sys.exit(cli_kill(['on', '--root', sys.argv[1]]))"
)


@pytest.fixture
def team(team_root):
    st = kit.store(team_root)
    uid = kit.user(st)
    tid, raw = kit.token(st, uid)
    return st, uid, tid, raw


def code_of(fn) -> str:
    with pytest.raises(Denied) as e:
        fn()
    return e.value.code


def test_issue_shows_once_and_stores_only_a_hash(team):
    st, uid, tid, raw = team
    assert tokens.TOKEN_RE.match(raw) and raw.startswith("kft_") and len(raw) == 47
    assert tid.startswith("t-")
    p = verify(st, raw)
    assert (p.user_id, p.via, p.token_id, p.label) == (uid, "mcp", tid, "laptop")
    disk = b"".join(f.read_bytes() for f in st.path.parent.rglob("*") if f.is_file())
    assert raw.encode() not in disk and raw[4:].encode() not in disk
    assert all("hash" not in t for t in st.tokens_list())
    with pytest.raises(vault.VaultError):  # secret_rules: never pasted into a note
        vault.scan_secrets(f"my team token is {raw} keep it")


def test_issue_refuses(team):
    st, uid, _, _ = team
    for label in ("", "has space", "x" * 41, "-dash"):
        with pytest.raises(ValueError):
            tokens.issue(st, uid, label)
    with pytest.raises(ValueError):
        tokens.issue(st, uid, "ok", 0)
    assert code_of(lambda: tokens.issue(st, "u-" + "0" * 26, "ok")) == "auth"
    st.users_set(uid, status="disabled")
    assert code_of(lambda: tokens.issue(st, uid, "ok")) == "disabled"


def test_verify_refuses_every_bad_case(team, monkeypatch):
    st, uid, tid, raw = team
    for bad in (
        None,
        "",
        "kft_",
        raw[:-1],
        raw + "A",
        "Bearer " + raw,
        raw.upper(),
        "kft_" + "A" * 43,
    ):
        assert code_of(lambda b=bad: verify(st, b)) == "auth"
    st.users_set(uid, status="disabled")
    assert code_of(lambda: verify(st, raw)) == "disabled"
    st.users_set(uid, status="active")
    tokens.kill(st, True, by=uid)
    assert code_of(lambda: verify(st, raw)) == "killed"
    tokens.kill(st, False, by=uid)
    assert verify(st, raw).token_id == tid
    monkeypatch.setattr(store, "now", lambda: "2099-01-01T00:00:00Z")  # past its 90 days
    assert code_of(lambda: verify(st, raw)) == "auth"
    monkeypatch.undo()
    assert tokens.revoke(st, token_id=tid, by=uid) == [tid]
    assert code_of(lambda: verify(st, raw)) == "auth"
    assert tokens.revoke(st, token_id=tid, by=uid) == []  # already revoked


def test_revoke_by_user_and_all_and_the_listeners(team_root):
    st = kit.store(team_root)
    a, b = kit.user(st, "ann"), kit.user(st, "bob")
    ta1, ta2, tb = (kit.token(st, a)[0], kit.token(st, a, "desk")[0], kit.token(st, b)[0])
    seen = []
    tokens.on_revoke(seen.append)
    try:
        assert sorted(tokens.revoke(st, user_id=a, by="cli")) == sorted([ta1, ta2])
        tokens.kill(st, True, by="cli")  # the live tokens' servers close too
        assert tokens.revoke(st, all=True, by="cli") == [tb]
    finally:
        tokens._on_revoke.remove(seen.append)
    assert [sorted(x) for x in seen] == [sorted([ta1, ta2]), [tb], [tb]]
    with pytest.raises(ValueError):
        tokens.revoke(st, by="cli")


def test_one_audit_record_per_action_and_no_token_text(team):
    st, uid, tid, raw = team
    tokens.revoke(st, token_id=tid, by=uid)
    tokens.kill(st, True, by=uid)
    tokens.kill(st, False, by=uid)
    audit.flush(st.root)
    rows = audit.rows(st.root, {}, 0, 100)[::-1]  # oldest first
    assert [r["action"] for r in rows] == ["token.create", "token.revoke", "kill.on", "kill.off"]
    assert all(r["actor"] == uid for r in rows)
    text = "".join(f.read_text("utf-8") for f in (st.root / "server" / "audit").rglob("*.jsonl"))
    assert raw not in text and raw[4:] not in text


def test_verifier_caches_and_drops_on_a_change_here(team, monkeypatch):
    st, uid, tid, raw = team
    v = Verifier(st, ttl=60)
    calls = []
    real = st.tokens_check
    monkeypatch.setattr(st, "tokens_check", lambda h: calls.append(1) or real(h))
    assert v.principal(raw).token_id == tid
    assert v.principal(raw).token_id == tid
    assert len(calls) == 1  # the second call was a cache hit
    tokens.revoke(st, token_id=tid, by=uid)  # this process: refused on the very next call
    assert code_of(lambda: v.principal(raw)) == "auth"
    tid2, raw2 = kit.token(st, uid)
    assert v.principal(raw2).token_id == tid2
    st.users_set(uid, status="disabled")
    assert code_of(lambda: v.principal(raw2)) == "disabled"


def test_verify_token_is_the_sdk_shape(team):
    st, uid, tid, raw = team
    v = Verifier(st)
    at = anyio.run(v.verify_token, raw)
    assert (at.client_id, at.subject, at.scopes) == (tid, uid, [])
    assert anyio.run(v.verify_token, "kft_nope") is None


def test_a_revoke_from_another_process_is_seen_on_the_next_call(team):
    st, uid, tid, raw = team
    assert verify(st, raw).token_id == tid
    kit.other_process(
        "import sys; from pathlib import Path; from keepfold_business import tokens"
        "\nfrom keepfold_business.store import Store\n"
        "tokens.revoke(Store(Path(sys.argv[1])), token_id=sys.argv[2], by='cli')",
        str(st.root),
        tid,
    )
    assert code_of(lambda: verify(st, raw)) == "auth"


def test_g2_kill_switch_from_the_cli_in_another_process(team):
    """G2: the server's Verifier (warm cache) refuses within 10 s of the CLI's kill; the target is
    1 s, which the cache's TTL bounds."""
    st, uid, tid, raw = team
    v = Verifier(st)
    assert v.principal(raw).token_id == tid  # cached now
    kit.other_process(KILL_CLI, str(st.root))
    t0 = time.monotonic()
    while True:
        try:
            v.principal(raw)
        except Denied as e:
            assert e.code == "killed"
            break
        assert time.monotonic() - t0 < 10, "G2: the kill switch took 10 s"
        time.sleep(0.02)
    assert time.monotonic() - t0 <= Verifier.TTL + 0.5
    assert code_of(lambda: verify(st, raw)) == "killed"  # uncached: the very next call


def test_cli_link_sets_up_web_sign_in_and_resets_a_lost_phone(team_root, capsys):
    from keepfold_business import local_auth, web_auth
    from keepfold_business.users import cli_users

    kit.store(team_root).gen()
    r = ["--root", str(team_root)]
    assert cli_users([*r, "add", "cara@firm.test", "--role", "admin"]) == 0
    assert "users link cara@firm.test" in capsys.readouterr().out
    st = kit.store(team_root)
    uid = st.users_by_email("cara@firm.test")["id"]
    assert tokens.cli_token([*r, "issue", "cara@firm.test"]) == 0
    raw = next(w for w in capsys.readouterr().out.split() if w.startswith("kft_"))

    def link() -> str:
        assert cli_users([*r, "link", "cara@firm.test"]) == 0
        out = capsys.readouterr().out
        assert "/auth/invite#" in out and "72 hours" in out
        return out.split("/auth/invite#")[1].split()[0]

    first = link()
    pw = "a long enough password"
    secret = web_auth.use_invite(st, first, pw)["totp_secret"]
    code = local_auth.totp(secret, time.time())
    assert local_auth.sign_in(st, "cara@firm.test", pw, code) == uid
    with pytest.raises(Denied):  # used once
        web_auth.use_invite(st, first, pw)
    second = link()  # the only admin lost their phone: the operator resets them
    assert st.creds_get(uid) is None
    with pytest.raises(local_auth.SignInFailed):
        local_auth.sign_in(st, "cara@firm.test", pw, code)
    assert verify(st, raw).user_id == uid  # their AI app token keeps working
    assert web_auth.use_invite(st, second, pw)["totp_secret"]
    trail = tree_text(team_root / "server")
    assert "auth.invite" in trail, "control: the scan reads the audit trail"
    assert first not in trail and second not in trail
    assert cli_users([*r, "disable", "cara@firm.test"]) == 0
    capsys.readouterr()
    assert cli_users([*r, "link", "cara@firm.test"]) == 1


def test_cli(team_root, capsys, monkeypatch):
    from keepfold_business.users import cli_users

    kit.store(team_root).gen()  # team.db exists, as after `init`
    r = ["--root", str(team_root)]
    assert cli_users([*r, "add", "Ann@Firm.test", "--role", "admin"]) == 0
    assert cli_users([*r, "add", "bob@firm.test"]) == 0
    assert cli_users([*r, "add", "bob@firm.test"]) == 1
    assert cli_users([*r, "role", "bob@firm.test", "viewer"]) == 0
    assert tokens.cli_token([*r, "issue", "ann@firm.test", "--label", "laptop"]) == 0
    out = capsys.readouterr().out
    raw = next(w for w in out.split() if w.startswith("kft_"))
    st = kit.store(team_root)
    assert verify(st, raw).label == "laptop"
    monkeypatch.setenv("KEEPFOLD_TEAM_ROOT", str(team_root))  # the default root
    assert tokens.cli_token(["list"]) == 0
    assert "kft_" not in capsys.readouterr().out
    assert tokens.cli_kill(["status"]) == 0 and "off" in capsys.readouterr().out
    assert tokens.cli_kill(["on"]) == 0 and "ON" in capsys.readouterr().out
    assert code_of(lambda: verify(st, raw)) == "killed"
    assert tokens.cli_kill(["off"]) == 0
    assert tokens.cli_token(["revoke", "--user", "ann@firm.test"]) == 0
    assert code_of(lambda: verify(st, raw)) == "auth"
    assert cli_users(["disable", "bob@firm.test"]) == 0
    assert tokens.cli_token(["issue", "bob@firm.test"]) == 1
    assert cli_users(["list"]) == 0 and "disabled" in capsys.readouterr().out
    assert tokens.cli_token(["issue", "nobody@firm.test"]) == 1
    from keepfold_business.cli import app  # `keepfold business token|kill|users` reach these
    from typer.testing import CliRunner

    out = CliRunner().invoke(app, ["kill", "status", "--root", str(team_root)])
    assert out.exit_code == 0 and "off" in out.output
    assert CliRunner().invoke(app, ["users", "list", "--root", str(team_root)]).exit_code == 0
    assert CliRunner().invoke(app, ["token", "list", "--root", str(team_root)]).exit_code == 0
    monkeypatch.setenv("KEEPFOLD_TEAM_ROOT", str(team_root / "nowhere"))
    assert tokens.cli_kill(["status"]) == 2
