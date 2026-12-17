"""R51 B1: the HubSpot connector, on a hand-written portal (`tests/fixtures/hubspot/world.json`,
shapes from HubSpot's CRM, owners, settings and properties references; no recorded data). No
network, no sleep: `FakeHubSpot` is `egress.fetch_raw` for api.hubapi.com, with `after` paging,
CRM search (time and pipeline filters, ascending, a row cap), per-path forced statuses and a
record of every call.
The unit tests drive the connector through the real `conn_sync._Http` (status typing); the
end-to-end tests run `conn_sync.sync_all` on a fake clock, and the member surfaces (`federate.find`,
`federate.read`) as paired askers."""

from __future__ import annotations

import copy
import itertools
import json
import logging
import re
import time
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qsl, unquote, urlsplit

import conn_kit
import pytest
from gate_kit import build_world, caller_of, sign_in_both
from keepfold_business import (
    conn,
    conn_hubspot,
    conn_store,
    conn_sync,
    egress,
    federate,
    local_auth,
    web_auth,
)
from keepfold_business.conn_hubspot import HubSpot
from keepfold_business.conn_store import ConnStore
from keepfold_business.conn_sync import Denied, NotFound, Stop, SyncError
from keepfold_business.store import Store
from keepfold_business.web_member import indexes

from keepfold import credstore, seams
from keepfold.vault import VaultError

FIX = Path(__file__).parent / "fixtures" / "hubspot"
CID = "hs"
TOKEN = "pat-na1-0123456789abcdef0123456789ab"
LEAK = "leaky-upstream-text-123"
T0 = "2026-12-08T12:00:00Z"
CFG = {
    "objects": ["deals", "tickets", "notes"],
    "pipelines": {"deals": ["default"], "tickets": ["0"]},
    "view_rules_confirmed": True,
}
ALICE, BOB, CAROL, DAVE, ERIN = "501", "502", "503", "504", "505"  # dave is a Super Admin
E, W = "9001", "9002"  # Sales East (alice, bob; carol is secondary), Sales West (carol, dave)
WORDS = (
    "renewalcanary",
    "betacanary",
    "unassignedcanary",
    "archivedcanary",
    "nouserowncanary",
    "hiddencanary",
    "bobdealcanary",
    "loginticketcanary",
    "billingcanary",
    "notecanary",
    "contactnotecanary",
    "unlistednotecanary",
    "ticketnotecanary",
    "callcanary",
)
DEALS = [f"deal:{n}" for n in (1001, 1002, 1003, 1004, 1005, 1007)]
MIRRORED = {*DEALS, "ticket:2001", "ticket:2002", "note:3001", "note:3004"}


def u(uid: str) -> str:
    return conn.principal(CID, "u", uid)


def g(tid: str) -> str:
    return conn.principal(CID, "g", tid)


def fx(name: str):
    return json.loads((FIX / f"{name}.json").read_text(encoding="utf-8"))


class FakeHubSpot:
    """`fetch_raw` for api.hubapi.com over `world.json`. `status[part]` forces a status for any path
    holding `part`. `page_cap` is the most rows a list or search page serves, `search_cap` the most
    rows a search query reaches (HubSpot answers 400 beyond it)."""

    def __init__(self):
        w = copy.deepcopy(fx("world"))
        self.users, self.teams, self.owners = w["users"], w["teams"], w["owners"]
        self.props, self.recs = w["properties"], w["records"]
        self.page_cap, self.search_cap = 3, 10_000
        self.status: dict[str, int] = {}
        self.calls: list[tuple] = []  # method, path, query, headers, body
        self.searches: list[dict] = []

    def paths(self, part: str = "") -> list[str]:
        return [p for _, p, *_ in self.calls if part in p]

    def __call__(
        self,
        url,
        *,
        hosts,
        method="GET",
        headers=None,
        body=None,
        max_bytes=0,
        zero_egress=True,
        private=None,
    ):
        u_ = urlsplit(url)
        assert u_.scheme == "https" and u_.hostname in hosts == ("api.hubapi.com",), url
        assert method in ("GET", "POST")
        q, path = dict(parse_qsl(u_.query)), unquote(u_.path)
        hdr = {k.lower(): v for k, v in (headers or {}).items()}
        self.calls.append((method, path, q, hdr, body))
        for part, st in self.status.items():
            if part in path:
                name = {429: "error_429_ten_secondly", 401: "error_401"}.get(st)
                raw = (
                    (FIX / f"{name}.json").read_bytes()
                    if name
                    else (f'{{"message": "upstream said {LEAK} {TOKEN}"}}'.encode())
                )
                return st, ({"retry-after": "120"} if st == 429 else {}), raw
        if hdr.get("authorization") != f"Bearer {TOKEN}":
            return 401, {}, (FIX / "error_401.json").read_bytes()
        return self.route(method, path, q, json.loads(body) if body else None)

    @staticmethod
    def ok(d):
        return 200, {}, json.dumps(d).encode()

    def page(self, rows, q):
        start, n = int(q.get("after", 0)), min(int(q.get("limit", 100)), self.page_cap)
        out = {"results": rows[start : start + n]}
        if start + n < len(rows):
            out["paging"] = {"next": {"after": str(start + n)}}
        return self.ok(out)

    def record(self, obj, rid):
        return next((r for r in self.recs[obj] if r["id"] == rid), None)

    @staticmethod
    def render(rec, want, assoc=""):
        out = {
            "id": rec["id"],
            "properties": {k: v for k, v in rec["properties"].items() if k in want},
        }
        have = rec.get("assoc", {})
        if assoc:
            out["associations"] = {
                t: {"results": [{"id": i, "type": "x"} for i in have[t]]}
                for t in assoc.split(",")
                if have.get(t)
            }
        return out

    def search(self, obj, b):
        self.searches.append(b)
        rows = list(self.recs[obj])
        for f in b["filterGroups"][0]["filters"]:
            if f["operator"] == "GTE":
                rows = [
                    r
                    for r in rows
                    if conn_hubspot._ms(r["properties"][f["propertyName"]]) >= int(f["value"])
                ]
            else:
                rows = [r for r in rows if r["properties"].get(f["propertyName"]) in f["values"]]
        rows.sort(
            key=lambda r: (conn_hubspot._ms(r["properties"]["hs_lastmodifieddate"]), int(r["id"]))
        )
        start, n = int(b["after"]), min(b["limit"], self.page_cap)
        if start + b["limit"] > self.search_cap:
            return 400, {}, b'{"message": "the search cap"}'
        out = {
            "total": len(rows),
            "results": [self.render(r, b["properties"]) for r in rows[start : start + n]],
        }
        if start + n < len(rows):
            out["paging"] = {"next": {"after": str(start + n)}}
        return self.ok(out)

    def route(self, method, p, q, body):
        if p == "/crm/v3/owners":
            assert q.get("archived") == "false"
            return self.page([o for o in self.owners if not o["archived"]], q)
        if p == "/settings/v3/users":
            return self.page(self.users, q)
        if p == "/settings/v3/users/teams":
            return self.ok({"results": self.teams})
        if m := re.fullmatch(r"/crm/v3/properties/(\w+)", p):
            return self.ok({"results": self.props[m[1]]})
        if m := re.fullmatch(r"/crm/v3/objects/(\w+)/search", p):
            assert method == "POST"
            return self.search(m[1], body)
        assert method == "GET", p
        if m := re.fullmatch(r"/crm/v3/objects/(\w+)/(\d+)", p):
            rec = self.record(m[1], m[2])
            if rec is None:
                return 404, {}, b'{"status": "error", "category": "OBJECT_NOT_FOUND"}'
            return self.ok(self.render(rec, q["properties"].split(","), q.get("associations", "")))
        if m := re.fullmatch(r"/crm/v3/objects/(\w+)", p):
            rows = [
                self.render(r, q["properties"].split(","), q.get("associations", ""))
                for r in self.recs[m[1]]
            ]
            return self.page(rows, q)
        raise AssertionError(f"the fake has no {p}")


def http_for(fake: FakeHubSpot, clock=None) -> conn_sync._Http:
    run = SimpleNamespace(
        clock=clock or conn_kit.Clock(T0),
        check=lambda: None,
        requests=0,
        s=SimpleNamespace(max_requests=600),
    )
    return conn_sync._Http(run, ("api.hubapi.com",), fake, True, None)


def cfg(**over):
    return {"cid": CID, **CFG, **over}


def started(fake, clock=None, **over):
    """A connector and its Http as `conn_sync` makes them: `http.auth` set from `auth`."""
    c, h = HubSpot(cfg(**over)), http_for(fake, clock)
    h.auth = c.auth(TOKEN.encode(), h)
    return c, h


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    conn_sync._WAKE.clear()
    clock = itertools.count(0, 10)  # every read of the search rate clock is 10 s later
    monkeypatch.setattr(conn_hubspot, "_mono", lambda: float(next(clock)))
    real = time.sleep

    def sleep(*a):  # a connector or the job never sleeps
        import sys

        if sys._getframe(1).f_globals["__name__"].startswith("keepfold_business.conn"):
            raise AssertionError("sleep")
        real(*a)

    monkeypatch.setattr(time, "sleep", sleep)
    creds = conn_kit.use_fake_creds()
    yield creds
    credstore.use(None)


@pytest.fixture
def fake():
    return FakeHubSpot()


@pytest.fixture
def hs(fake):
    c, h = started(fake)
    return c, fake, h


def round_(c, http, cursor=None, limit=50, calls=60):
    """Run `changes` until it says no more: (all changes, last cursor)."""
    out = []
    for _ in range(calls):
        got, cursor, more = c.changes(http, cursor, limit)
        out += got
        if not more:
            return out, cursor
    raise AssertionError("no end")


# ---- config --------------------------------------------------------------------------------------


def test_config_defaults_and_cleaning():
    got = conn.check_config(
        "hubspot",
        {
            "objects": ["notes", "deals"],
            "pipelines": {"deals": ["p2", "default", "p2"]},
            "view_rules_confirmed": True,
            "all_viewers": [505, "501"],
            "deny_users": ["504"],
            "in_prime": True,
        },
    )
    assert got == {
        "objects": ["deals", "notes"],
        "pipelines": {"deals": ["default", "p2"]},
        "view_rules_confirmed": True,
        "team_view": False,
        "all_viewers": ["501", "505"],
        "deny_users": ["504"],
        "reconcile_every_minutes": 60,
        "in_prime": True,
    }
    got = conn.check_config("hubspot", CFG)
    assert got["objects"] == ["deals", "tickets", "notes"] and got["deny_users"] == []


def test_enabling_without_view_rules_confirmed_is_refused_with_a_clear_error():
    for rest in (
        {k: v for k, v in CFG.items() if k != "view_rules_confirmed"},
        {**CFG, "view_rules_confirmed": False},
        {**CFG, "view_rules_confirmed": "yes"},
    ):
        with pytest.raises(ValueError, match="view_rules_confirmed must be true"):
            conn.check_config("hubspot", rest)


@pytest.mark.parametrize(
    "bad",
    [
        {},
        {**CFG, "typo": 1},
        {**CFG, "objects": []},
        {**CFG, "objects": ["contacts"]},
        {**CFG, "objects": ["deals", "deals"]},
        {**CFG, "objects": ["notes"]},
        {**CFG, "pipelines": {"deals": ["default"]}},  # tickets listed in objects but no pipeline
        {**CFG, "pipelines": {"deals": ["default"], "tickets": []}},
        {**CFG, "pipelines": {"deals": ["default"], "tickets": ["0"], "notes": ["x"]}},
        {**CFG, "pipelines": {"deals": ["a b"], "tickets": ["0"]}},
        {**CFG, "pipelines": {"deals": [1], "tickets": ["0"]}},
        {**CFG, "team_view": "yes"},
        {**CFG, "all_viewers": "501"},
        {**CFG, "all_viewers": ["a"]},
        {**CFG, "deny_users": [True]},
        {**CFG, "deny_users": [str(n) for n in range(201)]},
        {**CFG, "reconcile_every_minutes": 30},
        {**CFG, "acl_every_minutes": 60},
    ],
)
def test_config_refuses_typos_gaps_and_out_of_range(bad):
    with pytest.raises(ValueError):
        conn.check_config("hubspot", bad)


def test_the_kind_is_registered_hourly_unverified_and_names_one_host(hs):
    c, *_ = hs
    k = conn.find_kind("hubspot")
    assert k is not None and "conn_hubspot" in conn.KIND_MODULES
    assert k.defaults == {"reconcile_every_minutes": 60} and k.email_verified is False
    assert c.hosts() == ("api.hubapi.com",)
    assert any("hubspot" in row.dest and "api.hubapi.com" in row.dest for row in egress.REGISTRY)


# ---- scopes --------------------------------------------------------------------------------------


def test_scopes_are_the_mirrored_records_and_never_public(hs):
    c, fake, h = hs
    got = c.scopes(h)
    assert {s for s, _ in got} == MIRRORED and all(public is False for _, public in got)
    # the deal and note in an unlisted pipeline, and the note on a contact only, are not scopes
    assert not {"deal:1006", "note:3002", "note:3003"} & {s for s, _ in got}
    assert len(fake.paths("/crm/v3/objects/deals")) == 3  # 7 rows, three to a page


def test_deals_in_unlisted_pipelines_never_reach_search_text_or_keys(hs):
    c, fake, h = hs
    got, _ = round_(c, h)
    assert "deal:1006" not in {ch.key for ch in got}
    assert all(
        f["values"] == ["default"]
        for b in fake.searches
        for f in b["filterGroups"][0]["filters"]
        if f["operator"] == "IN" and f["propertyName"] == "pipeline"
    )
    assert c.text(h, "deal:1006") is None and c.keys(h, "deal:1006") == []
    assert c.text(h, "note:3003") is None and c.keys(h, "note:3003") == []


# ---- who may read --------------------------------------------------------------------------------


def test_the_owner_and_super_admins_read_and_nobody_else(hs):
    c, _, h = hs
    r = {k: c.acl(h, k, None).readers for k in sorted(MIRRORED)}
    assert r["deal:1001"] == {u(ALICE), u(DAVE)}  # alice owns it; carol is not a teammate here
    assert r["deal:1002"] == {u(CAROL), u(DAVE)}
    assert r["deal:1007"] == {u(BOB), u(DAVE)}  # bob's teammate alice does not read it
    assert r["ticket:2001"] == {u(BOB), u(DAVE)} and r["ticket:2002"] == {u(ALICE), u(DAVE)}
    assert all(a.public is False for a in (c.acl(h, k, None) for k in MIRRORED))
    assert all("*" not in x for x in r.values())


def test_unassigned_archived_owner_and_ownerless_user_grant_only_super_admins(hs):
    c, _, h = hs
    for key in ("deal:1003", "deal:1004", "deal:1005"):  # none, archived owner, owner w/o userId
        assert c.acl(h, key, None).readers == {u(DAVE)}, key


def test_a_teammate_reads_only_with_team_view_and_a_secondary_member_never(fake):
    c, h = started(fake)
    assert g(E) not in c.acl(h, "deal:1001", None).readers and c.members(h) == []
    c, h = started(fake, team_view=True)
    assert c.acl(h, "deal:1001", None).readers == {u(ALICE), g(E), u(DAVE)}
    # carol is a secondary member of East and owns a West deal: her deal grants West, not East
    assert c.acl(h, "deal:1002", None).readers == {u(CAROL), g(W), u(DAVE)}
    pairs = set(c.members(h))
    assert pairs == {(E, ALICE), (E, BOB), (W, CAROL), (W, DAVE)}
    assert (E, CAROL) not in pairs  # secondary membership: nobody
    assert c.acl(h, "deal:1003", None).readers == {u(DAVE)}  # no owner: no team either


def test_all_viewers_read_every_record_and_deny_users_read_nothing(fake):
    c, h = started(fake, all_viewers=[ERIN])
    for key in ("deal:1003", "ticket:2001", "note:3001"):
        assert u(ERIN) in c.acl(h, key, None).readers and u(DAVE) in c.acl(h, key, None).readers
    c, h = started(fake, all_viewers=[ERIN], deny_users=[ALICE, DAVE, ERIN])
    assert c.acl(h, "deal:1001", None).readers == frozenset()  # her own deal too
    assert c.acl(h, "deal:1003", None).readers == frozenset()  # no Super Admin, no all-viewer
    assert c.acl(h, "note:3001", None).readers == {u(CAROL)}


def test_a_denied_user_loses_the_team_grant_too(fake):
    c, h = started(fake, team_view=True, deny_users=[BOB])
    assert set(c.members(h)) == {(E, ALICE), (W, CAROL), (W, DAVE)}
    assert g(E) in c.acl(h, "deal:1001", None).readers  # the group stays; bob is not in it


def test_a_declared_user_the_portal_lacks_is_a_config_error_that_grants_nobody(fake):
    for over in ({"deny_users": ["999"]}, {"all_viewers": ["999"]}):
        for call in ("acl", "members", "identities"):
            c, h = started(fake, team_view=True, **over)
            with pytest.raises(SyncError) as e:
                (c.acl(h, "deal:1001", None) if call == "acl" else getattr(c, call)(h))
            assert e.value.reason == "config_user"


def test_a_listed_pipeline_that_does_not_exist_is_a_config_error(fake):
    c, h = started(fake, pipelines={"deals": ["default", "nope"], "tickets": ["0"]})
    with pytest.raises(SyncError) as e:
        c.scopes(h)
    assert e.value.reason == "unknown_pipeline" and not isinstance(e.value, NotFound)


def test_an_owners_team_the_teams_answer_lacks_is_an_error_not_a_grant(fake):
    fake.teams = [t for t in fake.teams if t["id"] != E]
    c, h = started(fake, team_view=True)
    with pytest.raises(SyncError) as e:
        c.acl(h, "deal:1001", None)
    assert e.value.reason == "unknown_team" and not isinstance(e.value, NotFound)
    assert c.acl(h, "deal:1002", None).readers == {u(CAROL), g(W), u(DAVE)}  # West is known


def test_a_note_reads_as_the_union_of_its_mirrored_parents(hs):
    c, _, h = hs
    assert c.acl(h, "note:3001", None).readers == {u(ALICE), u(CAROL), u(DAVE)}  # two deals
    assert c.acl(h, "note:3004", None).readers == {u(BOB), u(DAVE)}  # a ticket
    for key in ("note:3002", "note:3003"):  # a contact only; a deal in an unlisted pipeline
        with pytest.raises(NotFound):
            c.acl(h, key, None)


def test_a_parent_in_an_unlisted_pipeline_adds_nobody_to_a_note(fake):
    fake.recs["notes"][2]["assoc"] = {"deals": ["1006", "1007"]}  # 3003: board deal + Bob's deal
    c, h = started(fake)
    assert c.acl(h, "note:3003", None).readers == {u(BOB), u(DAVE)}


def test_an_unchanged_acl_is_unchanged_and_a_reassignment_has_a_new_digest(hs):
    c, fake, h = hs
    a = c.acl(h, "deal:1001", None)
    with pytest.raises(conn.Unchanged):
        c.acl(h, "deal:1001", a.etag)
    fake.record("deals", "1001")["properties"]["hubspot_owner_id"] = "102"
    c, h = started(fake)  # the next turn
    b = c.acl(h, "deal:1001", a.etag)
    assert b.readers == {u(BOB), u(DAVE)} and b.etag != a.etag


def test_a_listing_or_owner_list_that_does_not_finish_writes_no_acl(hs):
    c, fake, h = hs
    fake.status["/crm/v3/owners"] = 500
    with pytest.raises(conn_sync.Transient):
        c.acl(h, "deal:1001", None)
    fake.status.clear()
    c, h = started(fake)
    fake.status["/crm/v3/objects/tickets"] = 500
    with pytest.raises(conn_sync.Transient):
        c.acl(h, "deal:1001", None)  # the whole listing or nothing
    fake.status.clear()
    fake.page = lambda rows, q: fake.ok({"results": 5})  # not a list
    c, h = started(fake)
    with pytest.raises(SyncError) as e:
        c.acl(h, "deal:1001", None)
    assert e.value.reason == "bad_answer"


def test_a_gone_or_odd_scope_is_not_found(hs):
    c, fake, h = hs
    fake.recs["deals"].pop(0)
    c, h = started(fake)
    for scope in ("deal:1001", "garbage", "deal:1006", "contact:5", "meeting:1"):
        with pytest.raises(NotFound):
            c.acl(h, scope, None)


# ---- changes and text ----------------------------------------------------------------------------


def test_the_first_round_emits_the_mirrorable_records_and_nothing_else(hs):
    c, fake, h = hs
    got, cursor = round_(c, h)
    assert {ch.key for ch in got if ch.key.startswith(("deal", "ticket"))} == MIRRORED - {
        "note:3001",
        "note:3004",
    }
    assert {ch.key for ch in got if ch.key.startswith("note")} == {
        f"note:{n}" for n in range(3001, 3005)
    }  # all notes are searched: text() then refuses the unmirrored ones
    assert all(ch.scope == ch.key and not ch.deleted for ch in got)
    state = json.loads(cursor)
    assert state["i"] == 0 and state["s"] is None
    assert state["w"]["deals"] == conn_hubspot._ms("2026-12-08T10:06:00.000Z")


def test_the_next_round_starts_five_minutes_before_the_watermark(hs):
    c, fake, h = hs
    _, cursor = round_(c, h)
    fake.searches.clear()
    fake.recs["deals"][0]["properties"]["hs_lastmodifieddate"] = "2026-12-08T11:00:00.000Z"
    got, cursor2 = round_(c, h, cursor)
    bound = conn_hubspot._ms("2026-12-08T10:06:00.000Z") - 5 * 60 * 1000
    first = fake.searches[0]["filterGroups"][0]["filters"][0]
    assert first["operator"] == "GTE" and first["value"] == str(bound)
    assert "deal:1001" in {ch.key for ch in got}
    assert json.loads(cursor2)["w"]["deals"] == conn_hubspot._ms("2026-12-08T11:00:00.000Z")


def test_a_search_cap_restarts_at_the_newest_time_without_losing_or_doubling(fake, monkeypatch):
    monkeypatch.setattr(conn_hubspot, "SEARCH_CAP", 6)
    fake.search_cap = 6
    fake.page_cap = 2
    for n in range(1010, 1016):  # more default-pipeline deals than the cap reaches
        fake.recs["deals"].append(
            {
                "id": str(n),
                "properties": {
                    "dealname": f"d{n}",
                    "pipeline": "default",
                    "hubspot_owner_id": "101",
                    "hs_lastmodifieddate": f"2026-12-08T10:{n - 960}:00.000Z",
                },
            }
        )
    fake.recs["deals"][-1]["properties"]["hs_lastmodifieddate"] = fake.recs["deals"][-2][
        "properties"
    ]["hs_lastmodifieddate"]  # a tie at the boundary
    c, h = started(fake, objects=["deals"], pipelines={"deals": ["default"]})
    got, _ = round_(c, h, limit=2)
    keys = [ch.key for ch in got]
    want = {
        f"deal:{r['id']}" for r in fake.recs["deals"] if r["properties"]["pipeline"] == "default"
    }
    assert len(keys) == len(set(keys)) and set(keys) == want and len(want) == 12
    assert len(fake.searches) > 6  # it did restart


def test_more_rows_than_the_cap_in_one_millisecond_is_an_error(fake, monkeypatch):
    monkeypatch.setattr(conn_hubspot, "SEARCH_CAP", 2)
    fake.search_cap = 2
    for r in fake.recs["deals"]:
        r["properties"]["hs_lastmodifieddate"] = "2026-12-08T10:00:00.000Z"
    c, h = started(fake, objects=["deals"], pipelines={"deals": ["default"]})
    with pytest.raises(SyncError) as e:
        round_(c, h, limit=1)
    assert e.value.reason == "search_cap"


def test_at_most_four_searches_a_second_then_the_turn_ends(fake, monkeypatch):
    monkeypatch.setattr(conn_hubspot, "_mono", lambda: 5.0)  # one instant
    c, h = started(fake, objects=["deals"], pipelines={"deals": ["default"]})
    fake.page_cap = 1
    got, cursor, more = [], None, True
    for _ in range(4):
        part, cursor, more = c.changes(h, cursor, 50)
        got += part
    assert more and len(got) == 4
    with pytest.raises(Stop) as e:
        c.changes(h, cursor, 50)
    assert e.value.reason == "search_rate" and len(fake.searches) == 4
    monkeypatch.setattr(conn_hubspot, "_mono", lambda: 7.0)  # a second later: it goes on
    c2, h2 = started(fake, objects=["deals"], pipelines={"deals": ["default"]})
    assert c2.changes(h2, cursor, 50)[0]


def test_an_odd_cursor_restarts_the_walk(hs):
    c, fake, h = hs
    for raw in ("not json", "[]", '{"i": 9, "s": -1, "w": {"x": 1}}', '{"s": 5, "a": 99999999}'):
        got, nxt, _ = c.changes(h, raw, 50)
        assert got and json.loads(nxt)["i"] in (0, 1)


def test_text_of_a_deal_and_a_ticket(hs):
    c, fake, h = hs
    d = c.text(h, "deal:1001")
    assert d and d.title == "Acme renewal" and d.kind == "deal" and d.origin == "member"
    assert "renewalcanary" in d.body and "Stage: contractsent" in d.body
    assert d.scope == d.key == "deal:1001" and d.url == ""
    t = c.text(h, "ticket:2001")
    assert t and t.title == "Login broken" and t.origin == "external"
    assert "loginticketcanary" in t.body and "Stage: 1" in t.body


def test_text_of_a_note_is_plain_and_needs_a_mirrored_parent(fake):
    c, h = started(fake)  # no listing read this turn: parents are asked for one by one
    n = c.text(h, "note:3001")
    assert n and "notecanary" in n.body and "next steps" in n.body and "&amp;" not in n.body
    assert "<" not in n.body and "script" not in n.body and n.title.startswith("Call recap")
    assert fake.paths("/crm/v3/objects/deals/1001")  # one mirrored parent is enough
    for key in ("note:3002", "note:3003", "deal:1006", "deal:9999", "bad", "call:4001"):
        assert c.text(h, key) is None, key


def test_a_property_the_portal_marks_sensitive_is_never_read(fake):
    fake.props["deals"][2]["dataSensitivity"] = "sensitive"  # closedate
    fake.props["deals"][3]["dataSensitivity"] = "non_sensitive"
    fake.recs["deals"][0]["properties"]["closedate"] = "2027-01-15"
    c, h = started(fake)
    got, _ = round_(c, h)
    asked = {p for b in fake.searches for p in b["properties"]}
    assert "closedate" not in asked and "description" in asked
    assert "Close date" not in c.text(h, "deal:1001").body
    assert not any("closedate" in q.get("properties", "") for _, _, q, *_ in fake.calls)


def test_calls_are_mirrored_only_when_listed_in_objects(fake):
    c, h = started(fake)
    assert "call:4001" not in {s for s, _ in c.scopes(h)} and c.text(h, "call:4001") is None
    c, h = started(fake, objects=["deals", "tickets", "notes", "calls"])
    assert "call:4001" in {s for s, _ in c.scopes(h)}
    assert c.acl(h, "call:4001", None).readers == c.acl(h, "deal:1001", None).readers
    t = c.text(h, "call:4001")
    assert t and t.title == "Kickoff call" and "callcanary" in t.body and t.kind == "call"


def test_keys_are_the_scope_itself_while_it_is_mirrored(hs):
    c, fake, h = hs
    assert c.keys(h, "deal:1001") == ["deal:1001"] and c.keys(h, "note:3002") == []
    with pytest.raises(NotFound):
        c.keys(h, "bad")


def test_identities_are_the_users_with_their_emails(hs):
    c, _, h = hs
    assert sorted(c.identities(h)) == [
        (ALICE, "email", "alice@acme.example"),
        (BOB, "email", "bob@acme.example"),
        (CAROL, "email", "carol@acme.example"),
        (DAVE, "email", "dave@acme.example"),
        (ERIN, "email", "erin@acme.example"),
    ]


# ---- auth and errors -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "secret",
    [b"", b"short", b"pat-na1-" + b"x" * 300, "paté-".encode(), b"pat na1 0123456789abcdef0123"],
)
def test_a_credential_that_is_not_a_token_is_refused_before_any_request(fake, secret):
    c, h = HubSpot(cfg()), http_for(fake)
    with pytest.raises(Denied) as e:
        c.auth(secret, h)
    assert e.value.reason == "bad_credential" and not fake.calls


def test_the_token_goes_in_the_bearer_header_of_every_request_and_nowhere_else(hs):
    c, fake, h = hs
    c.scopes(h)
    c.acl(h, "note:3001", None)
    round_(c, h)
    assert fake.calls and all(call[3]["authorization"] == f"Bearer {TOKEN}" for call in fake.calls)
    assert not any(TOKEN in json.dumps([m, p, q]) for m, p, q, *_ in fake.calls)
    assert all(p.startswith("/") and ".." not in p for _, p, *_ in fake.calls)


def test_a_401_is_denied_and_a_429_is_a_rate_limit_for_the_framework(hs):
    c, fake, h = hs
    fake.status["/crm/v3/owners"] = 401
    with pytest.raises(Denied):
        c.acl(h, "deal:1001", None)
    fake.status.clear()
    fake.status["/crm/v3/objects/deals/search"] = 429
    with pytest.raises(conn_sync.RateLimited):
        c.changes(h, None, 50)


# ---- end to end through the sync job -------------------------------------------------------------


class World:
    """`conn_sync.sync_all` with the fake HubSpot as `fetch`, a fake clock and a fake credential."""

    def __init__(self, root, cfg_=None, store=None, fake=None):
        self.root, self.clock = root, conn_kit.Clock(T0)
        self.fake = fake or FakeHubSpot()
        self.team = store or Store(root)
        self.team.connectors_add(
            CID, "hubspot", conn.check_config("hubspot", {**CFG, **(cfg_ or {})}), ["*"], "t"
        )
        credstore.put(conn.cred_name(CID), TOKEN.encode())

    def sync(self):
        return conn_sync.sync_all(
            self.root, clock=self.clock, rng=lambda: 1.0, fetch=self.fake
        ).get(CID)

    def reader(self):
        return ConnStore.reader(self.root, CID, "hubspot", self.clock)

    def visible(self, uid):
        s = self.reader()
        try:
            return {
                s.key_of(h["iid"])
                for w in WORDS
                for h in s.search({u(uid)}, w, stale_after=timedelta(hours=1), limit=200)
            }
        finally:
            s.close()

    def keys(self):
        s = self.reader()
        try:
            return {r[0] for r in s._q("SELECT ext FROM items")}
        finally:
            s.close()


@pytest.fixture
def world(team_root):
    return World(team_root)


def test_every_asker_sees_what_their_seat_proves_and_the_rest_never_arrives(world):
    r = world.sync()
    assert r["error"] == "none" and r["scopes_failed"] == 0
    assert world.keys() == MIRRORED  # nothing of the unlisted pipeline, contact or board notes
    assert world.visible(ALICE) == {"deal:1001", "ticket:2002", "note:3001"}
    assert world.visible(BOB) == {"deal:1007", "ticket:2001", "note:3004"}
    assert world.visible(CAROL) == {"deal:1002", "note:3001"}
    assert world.visible(DAVE) == MIRRORED  # a Super Admin: every mirrored record
    assert world.visible(ERIN) == set()


def test_a_teammate_sees_the_deal_only_with_team_view(team_root):
    w = World(team_root)
    w.sync()
    assert "deal:1001" not in w.visible(BOB)
    w.team.connectors_set(CID, config=conn.check_config("hubspot", {**CFG, "team_view": True}))
    w.clock.advance(minutes=11)
    assert w.sync()["error"] == "none"
    assert "deal:1001" in w.visible(BOB) and "deal:1001" in w.visible(ALICE)
    assert "deal:1001" not in w.visible(CAROL)  # a secondary member of East, owner of a West deal
    assert "deal:1002" in w.visible(CAROL) and "deal:1002" not in w.visible(BOB)
    w.team.connectors_set(CID, config=conn.check_config("hubspot", {**CFG, "team_view": False}))
    w.clock.advance(minutes=11)
    w.sync()
    assert "deal:1001" not in w.visible(BOB)  # the closure is emptied with the declaration


def test_an_owner_reassignment_moves_visibility_at_the_next_acl_pass(world):
    world.sync()
    world.fake.record("deals", "1001")["properties"]["hubspot_owner_id"] = "102"
    world.clock.advance(minutes=11)
    world.sync()
    assert "deal:1001" not in world.visible(ALICE) and "deal:1001" in world.visible(BOB)
    assert "note:3001" in world.visible(BOB) and "note:3001" in world.visible(CAROL)
    assert "note:3001" not in world.visible(ALICE)  # the note follows its parents


def test_an_edit_and_a_pipeline_move_are_followed(world):
    world.sync()
    world.clock.advance(minutes=6)
    d = world.fake.record("deals", "1007")["properties"]
    d["description"] = "bobdealcanary edited"
    d["hs_lastmodifieddate"] = "2026-12-08T12:03:00.000Z"
    world.fake.record("deals", "1002")["properties"]["pipeline"] = "secret"  # out of the listing
    world.sync()
    s = world.reader()
    body = s._q("SELECT body FROM items WHERE ext = 'deal:1007'")[0][0]
    s.close()
    assert "edited" in body
    world.clock.advance(minutes=11)  # the next scopes pass lists again
    world.sync()
    assert "deal:1002" not in world.keys() and "note:3001" in world.keys()  # a parent is left  # noqa: SIM118  # World.keys() is a set method, not a mapping
    assert world.visible(CAROL) == set()


def test_a_deleted_record_goes_at_the_next_scopes_pass(world):
    world.sync()
    world.fake.recs["deals"] = [r for r in world.fake.recs["deals"] if r["id"] != "1007"]
    world.clock.advance(minutes=11)
    world.sync()
    assert "deal:1007" not in world.keys() and "deal:1001" in world.keys()  # noqa: SIM118  # World.keys() is a set method, not a mapping


def test_a_failing_owner_list_keeps_the_last_acl_until_the_stale_bound(world):
    world.sync()
    world.fake.status["/crm/v3/owners"] = 500
    world.fake.record("deals", "1001")["properties"]["hubspot_owner_id"] = "102"
    world.clock.advance(minutes=11)
    assert world.sync()["scopes_failed"] > 0
    assert "deal:1001" in world.visible(ALICE)  # no ACL was written: the last good one stands
    for _ in range(5):
        world.clock.advance(minutes=11)
        world.sync()
    assert world.visible(ALICE) == set()  # the stale bound hides it
    assert world.visible(DAVE) == {"deal:1003"}  # no owner to read: its ACL never failed


def test_a_429_pauses_the_job_from_retry_after(world):
    world.sync()
    world.clock.advance(minutes=6)
    world.fake.status["/search"] = 429
    r = world.sync()
    assert r["error"] == "rate_limited"
    s = world.reader()
    assert s.get_cursor("sync:next_at") == conn_store.stamp(world.clock() + timedelta(seconds=120))
    s.close()
    n = len(world.fake.calls)
    world.clock.advance(seconds=119)
    assert world.sync() is None and len(world.fake.calls) == n
    world.fake.status.clear()
    world.clock.advance(seconds=2)
    assert world.sync()["error"] == "none"


def test_no_secret_and_no_upstream_text_reaches_a_file_a_log_or_the_audit_chain(world, caplog):
    caplog.set_level(logging.DEBUG)
    world.fake.status["/crm/v3/properties/tickets"] = 500
    r = world.sync()
    world.fake.status.clear()
    world.fake.status["/crm/v3/owners"] = 401
    world.clock.advance(minutes=11)
    r2 = world.sync()
    world.fake.status.clear()
    world.clock.advance(minutes=11)
    logs = caplog.text + repr(r) + repr(r2) + repr(world.sync())
    blobs = b"".join(
        p.read_bytes()
        for p in Path(world.root).rglob("*")
        if p.is_file()
        and p.suffix in (".db", ".jsonl", ".yaml", ".log", "")
        and "-wal" not in p.name
        and "-shm" not in p.name
    )
    for secret in (TOKEN, LEAK):
        assert secret.encode() not in blobs and secret not in logs


def test_a_bad_credential_syncs_nothing_and_says_one_word(world):
    credstore.put(conn.cred_name(CID), b"not a token")
    r = world.sync()
    assert r["error"] == "bad_credential" and not world.keys()


# ---- the member surfaces: find and read, as paired askers ----------------------------------------


@pytest.fixture
def gate(team_root, team_cfg, https_app, monkeypatch):
    monkeypatch.setattr(web_auth, "limiter", local_auth.Limiter(limit=10_000))
    w = sign_in_both(build_world(team_root, team_cfg, https_app))
    world = World(w.root, store=w.store)
    monkeypatch.setattr(federate, "_now", world.clock)
    for uid, who in ((ALICE, "a"), (BOB, "b")):  # `admin` is mapped to nobody, Dave to nobody
        w.store.conn_ids_set(CID, uid, w.ids[who], "admin", "t")
    assert world.sync()["error"] == "none"
    return w, world


def run(w, who, fn, *a, **kw):
    p = caller_of(w, who)
    with seams.acting_as(p):
        return fn(p.view, indexes(w.root), *a, **kw)


def titles(w, who, q):
    return {h["title"] for h in run(w, who, federate.find, q)}


def ref_of(world, key) -> str:
    s = world.reader()
    try:
        return conn.make_ref(CID, dict(s._q("SELECT ext, iid FROM items"))[key])
    finally:
        s.close()


def test_a_deal_is_found_and_read_by_its_owner_only(gate):
    w, world = gate
    assert titles(w, "a", "renewalcanary") == {"Acme renewal"}
    assert titles(w, "b", "renewalcanary") == set() == titles(w, "admin", "renewalcanary")
    ref = ref_of(world, "deal:1001")
    out = run(w, "a", federate.read, ref)
    assert out["space"] == "conn-hs" and "renewalcanary" in out["text"]
    ghost = conn.make_ref(CID, "i-" + "0" * 26)
    for who in ("b", "admin"):  # not a reader, and a missing id: one and the same error
        for r in (ref, ghost):
            with pytest.raises(VaultError) as e:
                run(w, who, federate.read, r)
            assert e.value.code == "unknown_id" and str(e.value) == federate._missing(r).args[0]
        for q in ("renewalcanary", "acme renewal"):
            assert "renewalcanary" not in json.dumps(run(w, who, federate.find, q))
            assert "renewalcanary" not in json.dumps(run(w, who, federate.recall, q))


def test_what_hubspot_does_not_prove_is_found_by_nobody(gate):
    w, _ = gate
    for who in ("a", "b", "admin"):
        for word in (
            "hiddencanary",
            "contactnotecanary",
            "unlistednotecanary",
            "unassignedcanary",
            "archivedcanary",
            "nouserowncanary",
        ):
            assert titles(w, who, word) == set(), (who, word)
    assert titles(w, "b", "ticketnotecanary") and not titles(w, "a", "ticketnotecanary")
    assert titles(w, "a", "notecanary") and not titles(w, "b", "notecanary")  # note 3001: deal 1001


def test_a_dead_job_hides_every_record_for_members_too(gate):
    w, world = gate
    assert titles(w, "a", "renewalcanary")
    world.clock.advance(minutes=61)
    assert titles(w, "a", "renewalcanary") == set() and titles(w, "b", "loginticketcanary") == set()
