"""R45 Q1: a connector that team.yaml lists is the one zero-egress exception; a private host needs
none; every other connector stays refused; doctor and Status name each exception."""

from __future__ import annotations

import conn_kit
import pytest
from keepfold_business import config as cfgmod
from keepfold_business import conn, conn_sync, web_admin
from keepfold_business import egress as net
from keepfold_business import root as rootmod
from keepfold_business.store import Store
from test_conn_sync import CID, SECRET, U1, Web, World, _env  # noqa: F401 (_env is autouse)

from keepfold import credstore


@pytest.fixture
def w(team_root, monkeypatch):
    w = World(team_root, cls=Web)
    w.up.scope("repo:1", [U1])
    w.up.add("issue:1:1", "repo:1")
    w.op = conn_kit.Opener((200, {}, b"{}"))
    monkeypatch.setattr(net, "_OPENER", w.op)
    w.fetch = net.fetch_raw  # the real one: the refusal itself is under test
    return w


class Ghes(Web):
    def _hit(self, http, what):
        http(f"https://{self.host}/{what}")


def public(url):  # the OS resolver would say so for api.fake.test
    return False


def test_zero_egress_refuses_a_public_connector_host_without_the_listing(w):
    out = w.sync(private=public)
    assert "zero_egress" in out["error"] and not w.op.requests


def test_a_listed_connector_reaches_its_own_host(w):
    w.sync(zero_egress_except=(CID,), private=public)
    assert w.op.requests and w.op.requests[0].full_url.startswith("https://api.fake.test/")


def test_a_private_host_needs_no_listing(team_root, monkeypatch):
    w = World(team_root, cls=Ghes, cfg={"host": "ghes.corp.test"})
    w.up.scope("repo:1", [U1])
    op = conn_kit.Opener((200, {}, b"{}"))
    monkeypatch.setattr(net, "_OPENER", op)
    w.fetch = net.fetch_raw
    w.sync(private=lambda url: "ghes.corp.test" in url)
    assert op.requests and "ghes.corp.test" in op.requests[0].full_url


def test_another_connector_stays_refused(team_root):
    w = World(team_root)
    w.team.connectors_add("other", "fake", {}, ["*"], "t")
    credstore.put(conn.cred_name("other"), SECRET)
    w.up.scope("repo:1", [U1])
    seen = {}
    orig = conn_sync.sync_connector
    conn_sync.sync_connector = lambda root, tst, row, **kw: seen.update(
        {row["id"]: kw["zero_egress"]}
    )
    try:
        conn_sync.sync_all(team_root, zero_egress_except=(CID,))
    finally:
        conn_sync.sync_connector = orig
    assert seen == {CID: False, "other": True}


def test_the_config_takes_a_list_of_ids_only():
    assert cfgmod.from_dict(
        {"zero_egress_except_connectors": ["github"]}
    ).zero_egress_except_connectors == ("github",)
    for bad in ("github", [1], [""]):
        with pytest.raises(cfgmod.ConfigError):
            cfgmod.from_dict({"zero_egress_except_connectors": bad})


def test_listing_an_unknown_connector_is_a_config_error_at_start(w, team_cfg):
    import dataclasses

    cfg = dataclasses.replace(team_cfg, zero_egress_except_connectors=(CID, "typo"))
    with pytest.raises(cfgmod.ConfigError, match="typo"):
        conn.team_parts(w.root, cfg)
    ok = dataclasses.replace(team_cfg, zero_egress_except_connectors=(CID,))
    assert conn.team_parts(w.root, ok)[1]


def test_doctor_and_status_name_each_exception(w, team_cfg):
    import dataclasses

    cfg = dataclasses.replace(team_cfg, zero_egress_except_connectors=(CID, "typo"))
    rows = rootmod._exceptions(w.root, cfg)
    assert rows[0][:3] == (
        "WARN",
        "Zero egress exception",
        f"zero egress on, except: api.fake.test (connector {CID})",
    )
    assert rows[1][0] == "FAIL" and "typo" in rows[1][2]
    assert rootmod._exceptions(w.root, team_cfg) == []
    st = Store(w.root)
    assert web_admin.status(w.root, cfg, st)["egress_exceptions"] == [
        {"connector": CID, "host": "api.fake.test"}
    ]
    assert web_admin.status(w.root, team_cfg, st)["egress_exceptions"] == []
