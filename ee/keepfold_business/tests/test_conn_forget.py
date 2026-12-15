"""R45 C7: an admin forgets a connector item by its `@conn/<cid>/<iid>` ref (D13) and no later sync
brings it back, even one running at the time; `remove_user` drops the person's connector
identities; a root backup holds no `connectors/`; doctor's connector rows; the `conn` and `conn-…`
space ids stay reserved, and the sync job stays off while a space holds one."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime, timedelta

import conn_kit
import kit
import pytest
from keepfold_business import audit, cascade, conn, conn_sync, policy, rootbackup, spaces
from keepfold_business import root as rootmod
from keepfold_business import store as storemod
from keepfold_business.conn_store import ConnStore
from test_cli_ops import ENC
from test_conn_sync import (  # noqa: F401 (_env is an autouse fixture)
    CID,
    U1,
    U2,
    Log,
    World,
    _env,
)

CANARY = "zebracanary"
GONE_IID = "i-" + "0" * 26


class Racy(Log):
    """Runs `hook` (once) when the sync asks upstream for `issue:1:1`'s text: a forget lands after
    the turn read its suppressions and before it stores the page."""

    hook = None

    def text(self, http, key):
        if key == "issue:1:1" and (h := Racy.hook):
            Racy.hook = None
            h()
        return super().text(http, key)


class Team(World):
    def __init__(self, root, **kw):
        super().__init__(root, cls=Racy, **kw)
        rootmod.set_setting(root, "team_id", "t-test")
        self.admin = kit.user(self.team, "root", "admin")
        self.mia = kit.user(self.team, "mia")
        self.up.scope("repo:1", [U1, U2])
        self.up.scope("repo:pub", public=True)
        self.up.add("issue:1:1", "repo:1", body=f"merger {CANARY}")
        self.up.add("issue:9:1", "repo:pub")

    def view(self, uid=None):
        return policy.view_for(self.root, kit.principal(uid or self.admin))

    def iid(self, key):
        s = self.store()
        try:
            r = s._q("SELECT iid FROM items WHERE ext = ?", (key,))
            return r[0][0] if r else None
        finally:
            s.close()

    def files_with(self, text, under=None):
        base = under or self.root / "connectors"
        return [
            p.relative_to(base).as_posix()
            for p in sorted(base.rglob("*"))
            if p.is_file() and text.encode() in p.read_bytes()
        ]


@pytest.fixture
def t(team_root):
    Racy.hook = None
    return Team(team_root)


def ref(iid):
    return f"@conn/{CID}/{iid}"


def test_forget_takes_out_every_copy_and_a_resync_never_brings_it_back(t):
    t.sync()
    iid = t.iid("issue:1:1")
    assert iid and t.files_with(CANARY)
    got = cascade.forget(t.root, t.view(), "all", ref(iid), reason="asked")
    assert got["removed"] == {"connector items": 1} and got["vaults"] == [f"conn-{CID}"]
    assert "upstream" in got["left"][0] and not got["skipped"]
    assert t.stored() == {"issue:9:1"} and t.files_with(CANARY) == []  # compacted: no old page
    t.up.add("issue:1:1", "repo:1", body=f"edited {CANARY}", updated="2026-12-02T00:00:00Z")
    for hours in (2, 25):  # the changes pass, then the daily reconcile that lists every key
        t.advance(hours=hours)
        assert t.sync()["error"] == "none"
        assert t.stored() == {"issue:9:1"}
    audit.flush(t.root)
    (row,) = audit.rows(t.root, {"action": "connector.forget"}, 0, 5)
    assert row["meta"] == {"connector": CID, "reason": "asked"}
    said = json.dumps(row)
    assert "issue:1:1" not in said and CANARY not in said and iid not in said


def test_a_forget_during_a_sync_turn_does_not_survive_it(t):
    t.sync()
    iid = t.iid("issue:1:1")
    t.up.add("issue:1:1", "repo:1", body=f"edited {CANARY}", updated="2026-12-02T00:00:00Z")
    out = {}
    Racy.hook = lambda: out.update(cascade.forget(t.root, t.view(), "all", ref(iid)))
    t.advance(hours=2)
    t.sync()
    assert Racy.hook is None and out["removed"] == {"connector items": 1}
    assert t.stored() == {"issue:9:1"}  # the turn stored the edit, then dropped it at its end
    assert t.files_with(CANARY) == []
    t.advance(hours=2)
    t.sync()
    assert t.stored() == {"issue:9:1"}


def test_a_forget_that_fails_after_its_suppression_is_finished_by_the_reconcile(t, monkeypatch):
    t.sync()
    iid = t.iid("issue:1:1")

    def busy(self, iid):
        raise sqlite3.OperationalError("database is locked")

    with monkeypatch.context() as m:
        m.setattr(ConnStore, "forget", busy)
        with pytest.raises(sqlite3.OperationalError):
            cascade.forget(t.root, t.view(), "all", ref(iid))
    assert "issue:1:1" in t.stored()  # the suppression landed, the copy did not go
    t.advance(hours=2)
    t.sync()
    assert "issue:1:1" in t.stored()  # the changes pass never deletes it
    t.advance(hours=25)
    assert t.sync()["deleted"] == 1 and t.stored() == {"issue:9:1"}  # the daily reconcile does


def test_only_an_admin_forgets_or_finds_a_connector_item(t):
    t.sync()
    r = ref(t.iid("issue:1:1"))
    with pytest.raises(policy.Denied):
        cascade.forget(t.root, t.view(t.mia), "all", r)
    with pytest.raises(policy.Denied):
        cascade.find_everywhere(t.root, t.view(t.mia), r)
    assert "issue:1:1" in t.stored()


def test_an_unknown_item_or_connector_is_unknown_id_and_makes_nothing(t):
    for r in (ref(GONE_IID), f"@conn/nope/{GONE_IID}"):
        assert cascade.forget(t.root, t.view(), "all", r)["error"] == "unknown_id"
        assert cascade.find_everywhere(t.root, t.view(), r) == []
    assert not (t.root / "connectors").exists()  # a forget never makes a store
    t.sync()
    assert cascade.forget(t.root, t.view(), "all", ref(GONE_IID))["error"] == "unknown_id"
    assert t.team.conn_suppress_list(CID) == set() and len(t.stored()) == 2


def test_find_everywhere_names_the_item_until_it_is_forgotten(t):
    t.sync()
    iid = t.iid("issue:1:1")
    want = [{"vault": f"conn-{CID}", "kind": "connector", "what": f"connector item {iid}"}]
    assert cascade.find_everywhere(t.root, t.view(), ref(iid)) == want
    cascade.forget(t.root, t.view(), "all", ref(iid))
    assert cascade.find_everywhere(t.root, t.view(), ref(iid)) == []


def test_remove_user_drops_their_connector_identities(t):
    gone = kit.user(t.team, "gus")
    t.team.conn_ids_set(CID, "u:1", gone, "admin", t.admin)
    t.team.conn_ids_set(CID, "u:2", gone, "email", t.admin)
    t.team.conn_ids_set(CID, "u:3", t.mia, "admin", t.admin)
    spaces.ensure_personal(t.root, gone)
    t.team.users_set(gone, status="disabled")
    out = cascade.remove_user(t.root, t.team, gone, t.admin, export=False)
    assert out["ok"] and out["mappings"] == 2
    assert [m["ext"] for m in t.team.conn_ids_list(CID)] == ["u:3"]
    audit.flush(t.root)
    assert audit.rows(t.root, {"action": "forget.user"}, 0, 1)[0]["meta"]["mappings"] == 2


def test_a_root_backup_holds_no_connector_store(t, tmp_path):
    t.sync()
    assert (t.root / "connectors" / CID).is_dir()
    bk = tmp_path / "bk"
    rootbackup.backup_root(t.root, bk, **ENC)
    assert not (bk / "connectors").exists() and t.files_with(CANARY, bk) == []
    assert (bk / "server").is_dir()  # the rest was copied


# ---- doctor and the reserved space ids -----------------------------------------------------------


def rows(root):
    return rootmod._connectors(root)


def test_doctor_rows_follow_each_connector(team_root):
    assert rows(team_root) == [] and not storemod.db_path(team_root).exists()  # makes no team.db
    t = Team(team_root)
    assert rows(team_root) == [("PASS", f"Connector {CID}", "not synced yet", "")]
    t.clock = conn_kit.Clock(datetime.now(UTC).isoformat())  # doctor reads the real clock
    t.sync()
    assert rows(team_root) == [
        (
            "PASS",
            f"Connector {CID}",
            "2 items; scopes: 2 fresh, 0 stale (hidden), 0 waiting for their access list",
            "",
        )
    ]


def test_doctor_warns_on_a_stale_scope_and_a_sync_error(team_root):
    t = Team(team_root)
    t.clock = conn_kit.Clock((datetime.now(UTC) - timedelta(days=2)).isoformat())
    t.sync()
    (row,) = rows(team_root)
    assert row[0] == "WARN" and "2 stale (hidden)" in row[2] and "last sync error" not in row[2]
    t.up.fail_at = set(range(1, 10_000))
    t.rng = 0.0
    t.advance(hours=2)
    t.sync()
    (row,) = rows(team_root)
    assert row[0] == "WARN" and "last sync error: " in row[2]


def test_doctor_reports_an_unreadable_connector_and_goes_on(team_root, monkeypatch):
    t = Team(team_root)
    t.sync()

    def bad(cfg):
        raise ValueError("stale_after_minutes")

    monkeypatch.setattr(conn, "settings", bad)
    (row,) = rows(team_root)
    assert row[:3] == ("WARN", f"Connector {CID}", "cannot be read (ValueError)")


def reserve(monkeypatch, st, sid):
    """A space made before the rule (spaces_add refuses the id now)."""
    with monkeypatch.context() as m:
        m.setattr(storemod, "reserved_space", lambda s: False)
        st.spaces_add(sid, "Old")


@pytest.mark.parametrize("sid", ["conn", "conn-gh"])
def test_a_space_never_takes_a_connector_id(team_root, sid):
    st = kit.store(team_root)
    with pytest.raises(ValueError, match="conn"):
        st.spaces_add(sid, "X")
    st.spaces_add("connie", "Fine")  # only `conn` and `conn-…`


def test_a_reserved_space_id_fails_doctor_and_keeps_the_sync_off(t, monkeypatch):
    reserve(monkeypatch, t.team, "conn-gh")
    (bad, con) = rows(t.root)
    assert bad[:2] == ("FAIL", "Reserved space ids") and "conn-gh" in bad[2]
    assert con == ("PASS", f"Connector {CID}", "not synced yet", "")
    assert t.sync() is None and not (t.root / "connectors").exists()
    assert conn_sync.sync_all(t.root, clock=t.clock, fetch=t.fetch) == {}
