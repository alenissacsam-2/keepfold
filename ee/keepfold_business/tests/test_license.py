"""G11: the license key and every state, with an Ed25519 pair made in the test (no real key, no
network). Dates come from an injected clock."""

from __future__ import annotations

import base64
import importlib.util
import json
import socket
import stat
import sys
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from keepfold_business import license as lic

TEAM = "t-testteam"
START = date(2026, 12, 1)  # eval_started


def at(y, m, d, h=0) -> datetime:
    return datetime(y, m, d, h, tzinfo=UTC)


class Pair:
    def __init__(self):
        self.priv = Ed25519PrivateKey.generate()
        self.pub = self.priv.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw
        )

    def key(
        self,
        *,
        kid="k-test",
        team=TEAM,
        seats=5,
        expires="2027-12-31",
        firm="Acme Ltd",
        signer=None,
    ) -> str:
        p = {
            "v": 1,
            "kid": kid,
            "firm": firm,
            "team": team,
            "seats": seats,
            "issued": "2026-12-01",
            "expires": expires,
            "plan": "business",
        }
        return lic.sign(p, signer or self.priv)


@pytest.fixture
def keypair(monkeypatch) -> Pair:
    """A fresh pair, trusted under the kid `k-test` for the length of the test."""
    pair = Pair()
    monkeypatch.setattr(lic, "trusted_keys", lambda: {"k-test": pair.pub})
    return pair


@pytest.fixture
def root(team_root):
    lic.set_setting(team_root, "team_id", TEAM)
    lic.set_setting(team_root, "eval_started", START.isoformat())
    return team_root


def install(root, key: str) -> None:
    (root / "server" / "license.key").write_text(key + "\n", encoding="utf-8")


def tamper(key: str, **changes) -> str:
    """The key with its payload edited (and the old signature kept)."""
    head, payload, sig = key.split(".")
    p = json.loads(base64.urlsafe_b64decode(payload + "=="))
    p.update(changes)
    raw = json.dumps(p, separators=(",", ":"), sort_keys=True).encode()
    return f"{head}.{base64.urlsafe_b64encode(raw).rstrip(b'=').decode()}.{sig}"


# ---- verify ----------------------------------------------------------------------------------


def test_verify_accepts_a_valid_key_and_returns_the_payload(keypair):
    p = lic.verify(keypair.key(seats=25), {"k-test": keypair.pub})
    assert (p["firm"], p["seats"], p["team"], p["plan"]) == ("Acme Ltd", 25, TEAM, "business")


def test_verify_rejects_forged_altered_unknown_and_malformed(keypair):
    keys, good = {"k-test": keypair.pub}, keypair.key()
    other = Ed25519PrivateKey.generate()
    for bad in (
        tamper(good, seats=999),  # payload edited, old signature
        tamper(good, expires="2099-01-01"),
        keypair.key(signer=other),  # right kid, someone else's signature
        keypair.key(kid="k-other"),  # a kid this build does not trust
        good[:-4] + ("AAAA" if not good.endswith("AAAA") else "BBBB"),  # signature damaged
        "KFB2." + good.split(".", 1)[1],
        good.split(".")[0] + "." + good.split(".")[1],
        "not a key",
        "",
    ):
        with pytest.raises(lic.LicenseError):
            lic.verify(bad, keys)


def test_a_signed_but_malformed_payload_is_rejected(keypair):
    with pytest.raises(lic.LicenseError):
        lic.sign(
            {
                "v": 1,
                "kid": "k-test",
                "firm": "A",
                "team": TEAM,
                "seats": 0,
                "issued": "2026-12-01",
                "expires": "2027-12-31",
                "plan": "business",
            },
            keypair.priv,
        )


def test_the_shipped_keys_hold_only_public_32_byte_keys():
    data = json.loads(lic.KEYS_FILE.read_text(encoding="utf-8"))
    assert all(len(base64.b64decode(v)) == 32 for v in data.values())
    # no trusted key is shipped yet: a stranger's key proves nothing and the server evaluates
    with pytest.raises(lic.LicenseError):
        lic.verify(Pair().key(), lic.trusted_keys())


# ---- the states ------------------------------------------------------------------------------


def test_licensed(root, keypair):
    install(root, keypair.key(seats=25, expires="2027-12-31"))
    s = lic.state(root, at(2026, 12, 20), active=3)
    assert (s["mode"], s["firm"], s["seats"], s["used"], s["team_id"], s["why"]) == (
        "licensed",
        "Acme Ltd",
        25,
        3,
        TEAM,
        "",
    )
    assert s["days_left"] == (date(2027, 12, 31) - date(2026, 12, 20)).days
    assert lic.shared_allowed(root, at(2026, 12, 20))
    assert lic.state(root, at(2027, 12, 31))["mode"] == "licensed"  # the last day counts


def test_seat_cap_refuses_one_more_and_cuts_nobody_off(root, keypair):
    install(root, keypair.key(seats=3))
    now = at(2026, 12, 20)
    assert lic.can_activate(root, 2, now) and not lic.can_activate(root, 3, now)
    over = lic.state(root, now, active=4)  # more users than seats (say the key was renewed smaller)
    assert over["mode"] == "licensed" and lic.shared_allowed(root, now)


def test_grace_lasts_14_days_after_the_key_lapses(root, keypair):
    install(root, keypair.key(expires="2026-12-10"))
    s = lic.state(root, at(2026, 12, 11))
    assert s["mode"] == "grace" and s["days_left"] == 13 and "expired on 2026-12-10" in s["why"]
    assert lic.shared_allowed(root, at(2026, 12, 11))
    assert lic.state(root, at(2026, 12, 24))["mode"] == "grace"
    last = lic.state(root, at(2026, 12, 24))
    assert last["days_left"] == 0
    gone = lic.state(root, at(2026, 12, 25))
    assert gone["mode"] == "expired" and "grace" in gone["why"]


def test_evaluation_is_30_days_and_5_users_then_flips_at_day_31(root):
    s = lic.state(root, at(2026, 12, 1))
    assert (s["mode"], s["seats"], s["days_left"]) == ("evaluation", 5, 30)
    assert "no license key" in s["why"]
    assert lic.can_activate(root, 4, at(2026, 12, 1)) and not lic.can_activate(
        root, 5, at(2026, 12, 1)
    )
    last = lic.state(root, at(2026, 12, 31))  # day 30
    assert (last["mode"], last["days_left"]) == ("evaluation", 0)
    day31 = lic.state(root, at(2027, 1, 1))
    assert day31["mode"] == "expired" and "evaluation ended" in day31["why"]


def test_expired_turns_shared_spaces_off_and_nothing_else_here(root, capsys, monkeypatch):
    now = at(2027, 3, 1)
    assert lic.state(root, now)["mode"] == "expired"
    assert not lic.shared_allowed(root, now) and not lic.can_activate(root, 0, now)
    # license.py decides only the shared sets and activation: status and remove still run
    monkeypatch.setenv("KEEPFOLD_TEAM_ROOT", str(root))
    assert lic.cli_status() == 0 and "expired" in capsys.readouterr().out
    assert lic.cli_remove() == 0


def test_a_paid_key_that_lapsed_past_grace_is_expired_even_inside_evaluation(root, keypair):
    install(root, keypair.key(expires="2026-12-02"))
    assert lic.state(root, at(2026, 12, 20))["mode"] == "expired"


def test_an_invalid_key_falls_back_to_the_evaluation_and_says_why(root, keypair):
    install(root, tamper(keypair.key(), seats=500))
    s = lic.state(root, at(2026, 12, 5))
    assert s["mode"] == "evaluation" and s["seats"] == 5 and "not valid" in s["why"]
    assert "altered or forged" in s["why"]


def test_a_wrong_kid_is_invalid(root, keypair):
    install(root, keypair.key(kid="k-rogue"))
    s = lic.state(root, at(2026, 12, 5))
    assert s["mode"] == "evaluation" and "does not know" in s["why"]


def test_a_key_for_another_team_is_invalid(root, keypair):
    install(root, keypair.key(team="t-someoneelse", seats=500))
    s = lic.state(root, at(2026, 12, 5))
    assert (s["mode"], s["seats"], s["firm"]) == ("evaluation", 5, "")
    assert "another team" in s["why"]


# ---- the clock -------------------------------------------------------------------------------


def test_a_clock_more_than_a_day_behind_counts_as_expired_with_the_reason(root, keypair):
    install(root, keypair.key())
    assert lic.state(root, at(2026, 12, 20))["mode"] == "licensed"  # the server saw the 20th
    ok = lic.state(root, at(2026, 12, 19, 12))  # 12 hours back: inside the slack
    assert ok["mode"] == "licensed"
    back = lic.state(root, at(2026, 12, 18))
    assert back["mode"] == "expired" and "clock" in back["why"] and "2026-12-20" in back["why"]
    assert not lic.shared_allowed(root, at(2026, 12, 18))
    assert lic.state(root, at(2026, 12, 21))["mode"] == "licensed"  # set right again


def test_a_clock_moved_back_does_not_extend_the_evaluation(root):
    assert lic.state(root, at(2027, 1, 5))["mode"] == "expired"
    assert lic.state(root, at(2026, 12, 10))["mode"] == "expired"  # back inside the 30 days
    assert not lic.shared_allowed(root, at(2026, 12, 10))


# ---- the job, the audit record, the CLI ------------------------------------------------------


def test_daily_check_records_a_state_change_once(root, keypair, monkeypatch):
    lic.set_setting(root, "eval_started", "2020-01-01")  # long ago: expired today
    calls = []
    monkeypatch.setattr(lic, "_audit", lambda r, action, **meta: calls.append((action, meta)))
    lic.daily_check(root)
    lic.daily_check(root)  # same state: no second record
    assert [(a, m["mode"]) for a, m in calls] == [("license.state", "expired")]
    install(root, keypair.key())
    lic.daily_check(root)
    assert [m["mode"] for _, m in calls] == ["expired", "licensed"]
    assert calls[-1][1]["previous"] == "expired" and "firm" not in calls[-1][1]


def test_team_parts_offers_a_daily_job(root, team_cfg):
    routes, jobs = lic.team_parts(root, team_cfg)
    assert routes == [] and [(j.name, j.every, j.on_start) for j in jobs] == [
        ("license", 86400, True)
    ]


def test_cli_install_status_remove(root, keypair, monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("KEEPFOLD_TEAM_ROOT", str(root))
    key = keypair.key(seats=9)
    assert lic.cli_install(key) == 0
    assert (root / "server" / "license.key").read_text().strip() == key
    out = capsys.readouterr().out
    assert "licensed" in out and "Acme Ltd" in out and TEAM in out and "of 9" in out
    assert lic.cli_remove() == 0 and not (root / "server" / "license.key").exists()
    assert "evaluation" in capsys.readouterr().out
    f = tmp_path / "k.txt"
    f.write_text(key + "\n", encoding="utf-8")
    assert lic.cli_install(str(f)) == 0 and lic.cli_status() == 0


def test_cli_install_refuses_a_bad_key_and_changes_nothing(root, keypair, monkeypatch, capsys):
    monkeypatch.setenv("KEEPFOLD_TEAM_ROOT", str(root))
    for bad in (tamper(keypair.key(), seats=99), keypair.key(team="t-other"), "junk"):
        assert lic.cli_install(bad) == 1
        assert not (root / "server" / "license.key").exists()
    err = capsys.readouterr().err
    assert "Not installed" in err and "another team" in err and "junk" not in err


def test_the_keepfold_business_license_commands_reach_license_py(root, keypair, monkeypatch):
    from keepfold_business.cli import app
    from typer.testing import CliRunner

    monkeypatch.setenv("KEEPFOLD_TEAM_ROOT", str(root))
    r = CliRunner()
    out = r.invoke(app, ["license", "install", keypair.key()])
    assert out.exit_code == 0 and "licensed" in out.output
    assert "Acme Ltd" in r.invoke(app, ["license", "status"]).output
    assert r.invoke(app, ["license", "remove"]).exit_code == 0


def test_cli_outside_a_team_root_says_so(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("KEEPFOLD_TEAM_ROOT", str(tmp_path))
    assert lic.cli_status() == 2 and "Not a team root" in capsys.readouterr().err


def test_nothing_in_the_license_flow_opens_a_connection(root, keypair, monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("the license check made a network call")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setenv("KEEPFOLD_TEAM_ROOT", str(root))
    lic.cli_install(keypair.key())
    lic.daily_check(root)
    assert lic.shared_allowed(root) and lic.can_activate(root, 1)


# ---- ee/tools/issue_key.py -------------------------------------------------------------------


@pytest.fixture
def tool():
    path = Path(__file__).resolve().parents[2] / "tools" / "issue_key.py"
    spec = importlib.util.spec_from_file_location("issue_key", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["issue_key"] = mod
    spec.loader.exec_module(mod)
    yield mod
    sys.modules.pop("issue_key", None)


def test_issue_key_tool_round_trip(tool, tmp_path, capsys, monkeypatch):
    out = tmp_path / "owner" / "signing.pem"
    out.parent.mkdir()
    assert tool.main(["keygen", "--out", str(out), "--kid", "k-tool"]) == 0
    printed = capsys.readouterr().out
    assert "k-tool" in printed
    pub_b64 = printed.split('"k-tool": "')[1].split('"')[0]
    if sys.platform != "win32":
        assert stat.S_IMODE(out.stat().st_mode) == 0o600
    assert (
        tool.main(
            [
                "issue",
                "--key",
                str(out),
                "--kid",
                "k-tool",
                "--firm",
                "Beta GmbH",
                "--team",
                TEAM,
                "--seats",
                "12",
                "--expires",
                "2027-06-30",
            ]
        )
        == 0
    )
    key = capsys.readouterr().out.strip()
    p = lic.verify(key, {"k-tool": base64.b64decode(pub_b64)})
    assert (p["firm"], p["seats"], p["team"], p["expires"]) == ("Beta GmbH", 12, TEAM, "2027-06-30")
    with pytest.raises(FileExistsError):  # never overwrites an existing key
        tool.keygen(out, "k-tool")


def test_issue_key_tool_refuses_a_path_inside_the_repo(tool):
    with pytest.raises(SystemExit, match="inside the repo"):
        tool.keygen(tool.REPO / "ee" / "signing.pem", "k1")
    assert not (tool.REPO / "ee" / "signing.pem").exists()
