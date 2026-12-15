"""R27: audit records and the daily chain head go, signed, to the firm's SIEM or webhook; a down or
outside host never blocks the audit write and never gets a direct request. `egress.fetch` is
replaced by a recorder (no network in these tests); the zero_egress test uses the real one."""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime

import pytest
from keepfold_business import audit, egress, webhooks
from keepfold_business.config import ConfigError, TeamConfig

_HEAD = webhooks._head
SECRET = "s3cret-for-tests"
URL = "https://siem.example.test/hook"
PAGE_ID = "concept:acquisition-target-zebra"
NOTE_TEXT = "Merger with Zebra Corp closes in March"


def cfg_of(**kw) -> TeamConfig:
    hook = {"name": "siem", "url": URL, "secret_env": "KF_TEST_HOOK"}
    return TeamConfig(webhooks=(hook,), zero_egress=kw.pop("zero_egress", False), **kw)


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setattr(webhooks, "_head", lambda *a: None)  # the daily head has its own test
    monkeypatch.setenv("KF_TEST_HOOK", SECRET)
    audit.LISTENERS.clear()
    for k in webhooks.stats:
        webhooks.stats[k] = 0
    yield
    audit.LISTENERS.clear()


@pytest.fixture
def sent(monkeypatch):
    calls = []

    def fake(url, *, body=None, headers=None, **kw):
        calls.append({"url": url, "body": body, "headers": headers, "kw": kw})
        return {}

    monkeypatch.setattr(egress, "fetch", fake)
    return calls


def rec(root, action="token.create", **kw):
    audit.record(root, action, actor="u-alice", via="web", **kw)


def start(root, cfg):
    webhooks.team_parts(root, cfg)


def test_signed_event_delivered_and_verifies(team_root, sent):
    cfg = cfg_of()
    start(team_root, cfg)
    rec(team_root, meta={"n": 1})
    assert webhooks.pump(team_root, cfg) == 1
    c = sent[0]
    assert c["url"] == URL and c["kw"]["zero_egress"] is False and c["kw"]["expect_json"] is False
    assert webhooks.verify(SECRET, c["headers"], c["body"])
    ev = json.loads(c["body"])
    last = json.loads(audit._last_line(audit._segments(team_root)[-1]))
    assert ev["type"] == "token.create" and ev["seq"] == last["seq"] == ev["record"]["seq"]
    assert ev["hash"] == last["hash"] and ev["id"] == c["headers"]["X-Keepfold-Event-Id"]
    assert webhooks.counts(team_root) == {
        "pending": 0,
        "dead": 0,
        "delivered": 1,
        "blocked": 0,
        "failed": 0,
    }


def test_event_filter(team_root, sent):
    hook = {"name": "siem", "url": URL, "secret_env": "KF_TEST_HOOK", "events": ["auth."]}
    cfg = TeamConfig(webhooks=(hook,), zero_egress=False)
    start(team_root, cfg)
    rec(team_root, "token.create")
    rec(team_root, "auth.signin")
    assert webhooks.pump(team_root, cfg) == 1
    assert json.loads(sent[0]["body"])["type"] == "auth.signin"


def test_bad_or_stale_signature_rejected():
    body, now = b'{"a":1}', 1_700_000_000

    def hdr(secret=SECRET, ts=now, b=body):
        return {
            "x-keepfold-timestamp": str(ts),
            "X-Keepfold-Signature": webhooks.sign(secret, ts, b),
        }

    assert webhooks.verify(SECRET, hdr(), body, now=now + 10)
    assert not webhooks.verify(SECRET, hdr("other"), body, now=now)
    assert not webhooks.verify(SECRET, hdr(), b'{"a":2}', now=now)
    assert not webhooks.verify(SECRET, hdr(), body, now=now + 301)
    assert not webhooks.verify(SECRET, hdr(), body, tolerance_s=5, now=now + 6)
    assert not webhooks.verify(SECRET, {}, body, now=now)
    assert not webhooks.verify(
        SECRET, {"X-Keepfold-Timestamp": "x", "X-Keepfold-Signature": "v1="}, body
    )


def test_config_validation():
    ok = {"name": "a", "url": URL, "secret_env": "X_Y"}
    webhooks.validate([ok])
    for bad in (
        {**ok, "url": "http://siem.test/h"},
        {**ok, "url": "https://u:p@siem.test/h"},
        {**ok, "secret_env": "not a name"},
        {**ok, "secret": "plain"},
        {**ok, "name": "A B"},
        {**ok, "events": "all"},
    ):
        with pytest.raises(ConfigError):
            webhooks.validate([bad])
    with pytest.raises(ConfigError):
        webhooks.validate([ok, ok])


def test_zero_egress_blocks_outside_host(team_root, monkeypatch):
    cfg = cfg_of(zero_egress=True)
    monkeypatch.setattr(egress, "_private", lambda url: False)
    with pytest.raises(ConfigError):  # the server refuses to start with such a host
        start(team_root, cfg)
    audit.LISTENERS[str(team_root)] = lambda recs: webhooks._enqueue(team_root, cfg.webhooks, recs)
    monkeypatch.setattr(egress._OPENER, "open", lambda *a, **k: pytest.fail("a request was made"))
    rec(team_root)
    assert webhooks.pump(team_root, cfg, now=1000.0) == 0
    c = webhooks.counts(team_root)
    assert c["blocked"] == 1 and c["pending"] == 1 and c["delivered"] == 0
    with pytest.raises(egress.EgressError, match="zero_egress"):
        egress.fetch(URL, body=b"{}", expect_json=False, zero_egress=True)


def test_outbox_survives_restart_and_retries(team_root, monkeypatch):
    cfg = cfg_of()
    start(team_root, cfg)
    rec(team_root)

    def down(*a, **k):
        raise egress.EgressError("URLError")

    monkeypatch.setattr(egress, "fetch", down)
    assert webhooks.pump(team_root, cfg, now=1000.0) == 0
    assert webhooks.counts(team_root)["pending"] == 1
    # restart: no process state left but the files
    audit.LISTENERS.clear()
    for k in webhooks.stats:
        webhooks.stats[k] = 0
    start(team_root, cfg)
    got = []
    monkeypatch.setattr(egress, "fetch", lambda url, **k: got.append(k["body"]) or {})
    assert webhooks.pump(team_root, cfg, now=1001.0) == 0  # backing off, not due yet
    assert webhooks.pump(team_root, cfg, now=1000.0 + webhooks.BACKOFF_CAP) == 1
    assert len(got) == 1 and webhooks.counts(team_root)["pending"] == 0
    # after MAX_TRIES it is dead-lettered and counted
    monkeypatch.setattr(egress, "fetch", down)
    rec(team_root, "token.revoke")
    t = 10_000.0
    for _ in range(webhooks.MAX_TRIES):
        webhooks.pump(team_root, cfg, now=t)
        t += webhooks.BACKOFF_CAP + 1
    c = webhooks.counts(team_root)
    assert c["pending"] == 0 and c["dead"] == 1
    dead = next((team_root / "server" / "webhooks" / "dead").glob("*.json"))
    assert json.loads(dead.read_text("utf-8"))["reason"] == "URLError"


def test_down_endpoint_never_blocks_audit_write(team_root, monkeypatch):
    cfg = cfg_of()
    start(team_root, cfg)
    monkeypatch.setattr(egress, "fetch", lambda *a, **k: pytest.fail("record must not send"))
    t0 = time.monotonic()
    for i in range(20):
        rec(team_root, meta={"n": i})
    assert time.monotonic() - t0 < 5
    assert webhooks.counts(team_root)["pending"] == 20
    assert audit.verify(team_root)["ok"]
    # a broken listener cannot fail the write either
    audit.LISTENERS[str(team_root)] = lambda recs: 1 / 0
    rec(team_root)
    assert audit.verify(team_root)["ok"]


def test_daily_head_hash_event(team_root, sent, monkeypatch):
    monkeypatch.setattr(webhooks, "_head", _HEAD)
    day = [datetime(2026, 12, 7, 9, 0, tzinfo=UTC)]
    monkeypatch.setattr(audit, "_now", lambda: day[0])
    hook = {
        "name": "siem",
        "url": URL,
        "secret_env": "KF_TEST_HOOK",
        "events": [webhooks.HEAD_EVENT],
    }
    cfg = TeamConfig(webhooks=(hook,), zero_egress=False)
    start(team_root, cfg)
    rec(team_root)
    rec(team_root, "token.revoke")
    assert webhooks.pump(team_root, cfg) == 1  # only the head: the filter drops token.*
    ev = json.loads(sent[0]["body"])
    head = json.loads((team_root / "server" / "audit" / "head.json").read_text("utf-8"))
    assert ev["type"] == "chain.head" and (ev["seq"], ev["hash"]) == (head["seq"], head["hash"])
    assert ev["id"] == "chain.head:2026-12-07"
    assert webhooks.pump(team_root, cfg) == 0  # once a day
    day[0] = datetime(2026, 12, 8, 0, 5, tzinfo=UTC)
    rec(team_root)
    assert webhooks.pump(team_root, cfg) == 1
    assert json.loads(sent[1]["body"])["id"] == "chain.head:2026-12-08"
    assert webhooks.verify(SECRET, sent[1]["headers"], sent[1]["body"])


def test_no_page_text_in_payload(team_root, sent):
    cfg = cfg_of()
    start(team_root, cfg)
    rec(
        team_root,
        "mcp.write",
        space="hr",
        ids=[PAGE_ID],
        meta={"title": NOTE_TEXT, "n": 3, "kind": "concept"},
    )
    assert webhooks.pump(team_root, cfg) == 1
    raw = sent[0]["body"].decode()
    assert PAGE_ID not in raw and "Zebra" not in raw and NOTE_TEXT not in raw
    ev = json.loads(raw)
    assert ev["record"]["ids"] == [audit.hid(team_root, "hr", PAGE_ID)]
    assert ev["record"]["meta"]["title"].startswith("<redacted:")
    assert SECRET not in raw


def test_down_endpoint_with_long_queue_does_not_starve_a_healthy_one(team_root, monkeypatch):
    hooks = tuple(
        {
            "name": n,
            "url": f"https://{n}.example.test/h",
            "secret_env": "KF_TEST_HOOK",
            "events": ev,
        }
        for n, ev in (("a-down", ["token."]), ("b-up", ["auth."]))
    )
    cfg = TeamConfig(webhooks=hooks, zero_egress=False)
    start(team_root, cfg)
    for _ in range(webhooks.PASS_MAX + 5):
        rec(team_root, "token.create")
    for _ in range(3):
        rec(team_root, "auth.signin")
    got = []

    def fake(url, **k):
        if "a-down" in url:
            raise egress.EgressError("URLError")
        got.append(url)
        return {}

    monkeypatch.setattr(egress, "fetch", fake)
    assert webhooks.pump(team_root, cfg, now=1000.0) == 3
    assert got == ["https://b-up.example.test/h"] * 3


def test_missing_secret_env_warns_once_per_endpoint(team_root, monkeypatch, caplog):
    monkeypatch.delenv("KF_TEST_HOOK")
    with caplog.at_level("WARNING", logger="keepfold_business.server"):
        start(team_root, cfg_of())
    warned = [r.getMessage() for r in caplog.records if "KF_TEST_HOOK" in r.getMessage()]
    assert len(warned) == 1 and SECRET not in warned[0]
