"""R51 B2: the Salesforce connector (`conn_salesforce`), on hand-written fixtures
(`tests/fixtures/salesforce/*.json`, shapes taken from Salesforce's docs, no recorded data). No
network, no real credential store, no sleep: `FakeSF` is `egress.fetch_raw` for the login host and
the org's My Domain host. It answers the SOQL the connector sends (a small evaluator over the
fixture tables), `queryMore` paging, Composite batches, `/limits`, the Tooling query, `getDeleted`
and the ContentNote body. The connector runs under the real `conn_sync._Http` with an injected
clock. The unit tests drive it through `Unit`; the end-to-end tests run `conn_sync.sync_all` and the
member surfaces (the store search, and `federate.find` / `federate.read` for paired askers)."""

# ruff: noqa: F401, F811  (fixtures are taken as parameters: gate, un, world)
# ruff: noqa: F401, F811  (fixtures are taken as parameters: gate, un, world)
from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest
from _salesforce_fakes import (
    ALICE,
    BOB,
    CASE1,
    CASE2,
    CID,
    CN1,
    EMAIL1,
    FIX,
    LOGIN,
    NOTE1,
    NOTE_CASE,
    OPP1,
    OPP2,
    SCOPES,
    SECRET,
    World,
    _clean,
    fx,
    gate,
    k,
    ref_of,
    rows,
    run,
    un,
    world,
)
from keepfold_business import conn, egress, federate
from keepfold_business.conn_store import ConnStore
from keepfold_business.conn_sync import SyncError

from keepfold.vault import VaultError


def test_the_first_sync_shows_each_person_what_salesforce_shows_them_and_nothing_wider(world):
    r = world.sync()
    assert r["error"] == "none" and r["scopes_failed"] == 0 and r["items"] == len(SCOPES)
    assert world.stored() == SCOPES
    assert world.visible("a") == set()  # not mapped when this ACL pass ran: nothing until the next
    assert world.visible("b") == k("opp", OPP1) | k("case", CASE1, CASE2) | k(
        "note", NOTE1, NOTE_CASE
    ) | k("cnote", CN1) | k("email", EMAIL1)
    world.advance(minutes=31)
    assert world.sync()["error"] == "none"
    # Alice: opp1, opp2, case2, the opp1 note, the Board ContentNote. Bob: opp1, both cases, the
    # opp1 note, the case note, the Board ContentNote and the case email.
    assert world.visible("a") == k("opp", OPP1, OPP2) | k("case", CASE2) | k("note", NOTE1) | k(
        "cnote", CN1
    )
    assert world.visible("b") == k("opp", OPP1) | k("case", CASE1, CASE2) | k(
        "note", NOTE1, NOTE_CASE
    ) | k("cnote", CN1) | k("email", EMAIL1)
    assert world.visible("nobody") == set()  # no public scope exists in this kind
    s = world.reader()
    readers = {r[0] for r in s._q("SELECT principal FROM readers")}
    s.close()
    assert "*" not in readers and all(conn.reader_ok(CID, p, False) for p in readers)
    assert {x["ext"] for x in world.team.conn_ids_list(cid=CID)} == {ALICE, BOB}


def test_alice_is_mapped_by_her_federation_id_and_the_mapping_is_the_idp_one(world):
    world.sync()
    rows = {r["ext"]: r["how"] for r in world.team.conn_ids_list(cid=CID)}
    assert rows == {ALICE: "idp", BOB: "admin"}  # no email mapping: no team domain (L4)


def test_a_sharing_change_is_seen_at_the_next_acl_pass_without_any_systemmodstamp_change(world):
    world.settle()
    assert "opp:" + OPP2 in world.visible("a") and "opp:" + OPP2 not in world.visible("b")
    world.fake.access[BOB, OPP2] = True  # a sharing rule now reaches Bob
    world.fake.access[ALICE, OPP2] = False
    world.advance(minutes=31)
    r = world.sync()
    assert r["acls"] >= 1 and r["updated"] == 0  # the record itself did not change
    assert "opp:" + OPP2 in world.visible("b") and "opp:" + OPP2 not in world.visible("a")


def test_the_acl_pass_is_every_30_minutes_by_default_and_stale_after_is_60(world):
    world.sync()
    n = len(world.fake.queries("UserRecordAccess"))
    world.advance(minutes=29)
    world.sync()
    assert len(world.fake.queries("UserRecordAccess")) == n  # not due yet
    world.advance(minutes=2)
    world.sync()
    assert len(world.fake.queries("UserRecordAccess")) > n
    world.advance(minutes=61)  # the job is dead: nothing verifies the scopes any more
    assert world.visible("a") == set() == world.visible("b")


def test_a_person_losing_access_upstream_loses_the_record_at_the_next_acl_pass(world):
    world.sync()
    world.fake.access[BOB, OPP1] = False
    world.advance(minutes=31)
    world.sync()
    assert "opp:" + OPP1 not in world.visible("b") and "note:" + NOTE1 not in world.visible("b")
    assert "cnote:" + CN1 not in world.visible("b") and "opp:" + OPP1 in world.visible("a")


def test_a_user_turned_inactive_leaves_every_acl_at_the_next_pass(world):
    world.sync()
    next(r for r in world.fake.t["users"] if r["Id"] == BOB)["IsActive"] = False
    world.advance(minutes=31)
    world.sync()
    assert world.visible("b") == set() and world.visible("a")


def test_t44_a_restriction_rule_on_case_removes_every_case_item_in_the_next_scopes_pass(world):
    world.sync()
    assert k("case", CASE1) <= world.stored()
    world.fake.rules = fx("restriction_rules_on_case")
    world.advance(minutes=31)
    r = world.sync()
    assert r["scopes_gone"] >= 4
    assert not {s for s in world.stored() if s.startswith(("case:", "email:"))}
    assert f"note:{NOTE_CASE}" not in world.stored() and f"opp:{OPP1}" in world.stored()


def test_t44_a_denied_restriction_rule_query_stops_the_sync_and_stores_nothing(team_root):
    w = World(team_root)
    w.fake.force["/tooling/query"] = (403, b"[]")
    r = w.sync()
    assert r["error"] == "rules_unreadable" and w.stored() == set()


def test_t43_a_token_for_another_org_fails_the_run_and_no_request_reaches_it(team_root):
    w = World(team_root)
    w.fake.wrong_instance = True
    r = w.sync()
    assert r["error"] == "instance_mismatch" and w.stored() == set()
    assert {h for _, h, _, _, _ in w.fake.calls} == {LOGIN}


def test_t45_low_daily_requests_pause_the_connector_with_no_partial_write(team_root):
    w = World(team_root)
    w.fake.limits = fx("limits_low")
    r = w.sync()
    assert r["error"] == "rate_limited" and w.stored() == set() and r["acls"] == 0
    assert not w.fake.queries("Opportunity")
    assert w.sync() is None  # held until the pause is over
    w.advance(minutes=59)
    assert w.sync() is None
    w.fake.limits = fx("limits_ok")
    w.advance(minutes=2)
    assert w.sync()["error"] == "none" and w.stored() == SCOPES


def test_a_request_limit_answer_mid_run_pauses_for_an_hour_and_keeps_what_was_written(world):
    world.sync()
    world.fake.force["composite"] = (403, (FIX / "error_request_limit.json").read_bytes())
    world.advance(minutes=31)
    r = world.sync()
    assert r["error"] == "rate_limited" and r["scopes_failed"] == 0
    world.fake.force.clear()
    world.advance(minutes=30)
    assert world.sync() is None
    world.advance(minutes=31)
    assert world.sync()["error"] == "none"
    assert world.visible("a")


def test_t45_a_partial_composite_error_writes_no_acl_and_the_old_acl_stands_until_stale(world):
    world.settle()
    world.fake.fail_composite_for = {BOB}
    world.fake.access[ALICE, OPP1] = False  # a change that the failed batch must not apply
    world.advance(minutes=31)
    r = world.sync()
    assert r["scopes_failed"] >= 1 and r["acls"] == 0
    assert "opp:" + OPP1 in world.visible("a")  # the last good ACL stands
    world.advance(minutes=31)
    world.sync()
    world.advance(minutes=31)
    world.sync()
    assert world.visible("a") == set()  # past stale_after: hidden, never open


def test_a_deleted_record_goes_with_the_next_changes_pass_and_the_reconcile_heals_a_loss(world):
    world.sync()
    world.fake.deleted = {"Case": [(CASE2, "2026-12-10T12:04:00.000Z")]}
    world.fake.t["cases"] = [c for c in world.fake.t["cases"] if c["Id"] != CASE2]
    world.advance(minutes=6)
    world.sync()
    assert f"case:{CASE2}" not in world.stored()
    s = ConnStore.writer(world.root, CID, "salesforce", world.clock)
    s.delete_item(f"opp:{OPP2}")  # an item lost (a page cut by a budget, say)
    s.close()
    world.advance(minutes=61)
    world.sync()
    assert f"opp:{OPP2}" in world.stored()


def test_an_invalid_session_is_a_denied_not_a_crash_and_is_retried_with_a_new_token(world):
    world.sync()
    world.fake.issued.clear()  # the org dropped our session
    world.advance(minutes=31)
    r = world.sync()
    assert r["error"] in ("none", "denied")  # a fresh token is bought at the start of the turn
    assert len(world.fake.issued) >= 1


def test_no_secret_token_or_upstream_text_reaches_a_file_a_log_or_the_audit_chain(world, caplog):
    caplog.set_level(logging.DEBUG)
    r = world.sync()
    leak = f"upstream said {sorted(world.fake.issued)[0]} and {SECRET[:12]!r}".encode()
    world.fake.force["FROM Opportunity"] = (500, leak)
    world.advance(minutes=6)
    r2 = world.sync()
    world.fake.force["composite"] = (403, leak)
    world.advance(minutes=31)
    r3 = world.sync()
    world.fake.force.clear()
    world.advance(minutes=31)
    world.sync()
    blobs = b"".join(
        p.read_bytes()
        for p in Path(world.root).rglob("*")
        if p.is_file()
        and p.suffix in (".db", ".jsonl", ".yaml", ".log", "")
        and "-wal" not in p.name
        and "-shm" not in p.name
    )
    logs = caplog.text + repr(r) + repr(r2) + repr(r3)
    for tok in world.fake.issued:
        assert tok not in logs and tok.encode() not in blobs
    assert SECRET not in blobs and b"upstream said" not in blobs and "upstream said" not in logs
    assert "salesforce.com" not in logs and "PRIVATE KEY" not in logs
    assert "Bearer" not in logs and "assertion" not in logs


def test_a_record_is_found_and_read_by_those_salesforce_lets_read_it_and_nobody_else(gate):
    w, world = gate
    assert {h["title"] for h in run(w, "a", federate.find, "betaoppword")} == {"Beta expansion"}
    assert (
        run(w, "b", federate.find, "betaoppword")
        == []
        == run(w, "admin", federate.find, "betaoppword")
    )
    ref = ref_of(world, f"opp:{OPP2}")
    out = run(w, "a", federate.read, ref)
    assert out["space"] == "conn-sf" and "betaoppword" in out["text"] and out["origin"] == "member"
    ghost = conn.make_ref(CID, "i-" + "0" * 26)
    for who in ("b", "admin"):  # not a reader, and a missing id: one and the same error
        for r in (ref, ghost):
            with pytest.raises(VaultError) as e:
                run(w, who, federate.read, r)
            assert e.value.code == "unknown_id" and str(e.value) == federate._missing(r).args[0]
        for q in ("betaoppword", "beta expansion", "second site"):
            assert "betaoppword" not in json.dumps(run(w, who, federate.find, q))
            assert "betaoppword" not in json.dumps(run(w, who, federate.recall, q))


def test_a_record_only_an_unmapped_salesforce_user_reads_is_found_by_nobody(gate):
    w, world = gate
    for who in ("a", "b", "admin"):
        assert run(w, who, federate.find, "gammaoppword") == []
        assert "Gamma" not in json.dumps(run(w, who, federate.find, "gamma secret"))


def test_case_text_comments_and_emails_reach_only_the_case_readers(gate):
    w, world = gate
    assert run(w, "a", federate.find, "caseoneword") == []  # Alice cannot open case 1
    for word in ("commentoneword", "emailoneword", "casenoteword"):
        assert run(w, "a", federate.find, word) == []
        assert run(w, "admin", federate.find, word) == []
    assert {h["title"] for h in run(w, "b", federate.find, "commentoneword")} == {"Login fails"}
    assert {h["title"] for h in run(w, "b", federate.find, "emailoneword")} == {"Re: login fails"}
    mail = run(w, "b", federate.read, ref_of(world, f"email:{EMAIL1}"))
    assert mail["origin"] == "external"


def test_a_private_note_and_an_account_note_are_found_by_nobody(gate):
    w, world = gate
    for who in ("a", "b", "admin"):
        assert run(w, who, federate.find, "privatenoteword") == []
        assert run(w, who, federate.find, "accountnoteword") == []


def test_a_stale_scope_hides_for_members_too(gate):
    w, world = gate
    assert run(w, "a", federate.find, "alphaoppword")
    world.fake.force["composite"] = (500, b"{}")
    for _ in range(6):
        world.advance(minutes=31)
        world.sync()
    assert run(w, "a", federate.find, "alphaoppword") == []  # past stale_after: hidden, not open


def test_the_egress_row_and_the_hosts_are_registered():
    row = next(r for r in egress.REGISTRY if "`salesforce` connector" in r.dest)
    assert "login.salesforce.com" in row.dest and "never a member's name" in row.what


def test_a_record_answer_carrying_another_id_is_a_bad_answer_not_an_item(un):
    page = {"done": True, "records": [{"Id": OPP2, "Name": "x"}]}
    un.fake.force[f"WHERE Id = '{OPP1}'"] = (200, json.dumps(page).encode())
    with pytest.raises(SyncError) as e:
        un.c.text(un.http, f"opp:{OPP1}")
    assert e.value.reason == "bad_answer"
