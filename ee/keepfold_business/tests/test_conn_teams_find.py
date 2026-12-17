"""R49 C3: the Teams connector, on hand-written fixtures (`tests/fixtures/teams/*.json`, shapes from
Microsoft's Graph docs, no recorded data). No network, no real credential store, no sleep:
`FakeTeams` is `egress.fetch_raw` for the token endpoint and Graph (teams, channels, member lists
with paging, `getAllMessages` with its time filter, channel messages with `$expand=replies`). The
unit tests drive the connector through a real `conn_sync._Http`; the end-to-end tests run
`conn_sync.sync_all` and the member surfaces (paired askers, revocation under the fake clock,
deletion by changes and by reconcile)."""

# ruff: noqa: F401, F811  (fixtures are taken as parameters: gate)
# ruff: noqa: F401, F811  (fixtures are taken as parameters: gate)
from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest
from _teams_fakes import (
    CID,
    GRAPH,
    K_GEN1,
    K_GEN20,
    K_OPS,
    K_PRIV,
    K_SHARED,
    KEY,
    LOGIN,
    PRIV,
    S_GEN,
    S_PRIV,
    S_SHARED,
    SECRET,
    SHARED,
    T1,
    T_GEN1,
    T_GEN80,
    T_OPS,
    T_PRIV,
    T_SHARED,
    X1,
    U,
    _clean,
    clock,
    gate,
    msg,
    prin,
    recent,
    ref_of,
    run,
    titles,
)
from keepfold_business import conn, federate

from keepfold.vault import VaultError


def test_each_person_sees_only_what_teams_gives_them(gate):
    w, world = gate
    assert titles(w, "a") == {T_GEN1, T_GEN80, T_PRIV}
    assert titles(w, "b") == {T_GEN1, T_GEN80}  # a team member, not in the private channel
    assert titles(w, "admin") == {T_SHARED, T_OPS}  # the shared channel and the other team
    assert world.readers(S_GEN) == {prin("g", T1)} and world.readers(S_PRIV) == {prin("u", U["1"])}
    assert "*" not in world.readers(S_GEN) and K_GEN20 not in world.stored()
    assert all("/chats" not in p for _, _, p, _, _ in world.fake.calls)


def test_paired_askers_find_and_read_only_their_own(gate):
    w, world = gate
    priv = ref_of(world, K_PRIV)
    out = run(w, "a", federate.read, priv)
    assert "quartzprivate" in out["text"] and out["space"] == "conn-tm"
    ghost = conn.make_ref(CID, "i-" + "0" * 26)
    for who in ("b", "admin"):  # not a reader, and a missing id: one and the same error
        for r in (priv, ghost):
            with pytest.raises(VaultError) as e:
                run(w, who, federate.read, r)
            assert e.value.code == "unknown_id" and str(e.value) == federate._missing(r).args[0]
        for q in ("quartzprivate", "Payroll", "payroll"):
            assert "quartzprivate" not in json.dumps(run(w, who, federate.find, q))
            assert "quartzprivate" not in json.dumps(run(w, who, federate.recall, q))


def test_a_person_removed_from_a_private_channel_loses_read_within_one_acl_pass(gate):
    w, world = gate
    assert T_PRIV in titles(w, "a")
    world.fake.cmembers[T1, PRIV] = {"value": []}
    world.clock.advance(minutes=11)
    assert world.sync()["acls"] >= 1
    assert titles(w, "a") == {T_GEN1, T_GEN80}
    assert world.readers(S_PRIV) == set()


def test_a_person_removed_from_a_team_loses_the_standard_channels_when_the_closure_refreshes(gate):
    w, world = gate
    world.fake.tmembers[T1]["value"] = [
        r for r in world.fake.tmembers[T1]["value"] if r.get("userId") != U["2"]
    ]
    world.clock.advance(minutes=11)
    assert world.sync()["error"] == "none"
    assert titles(w, "b") == set() and titles(w, "a") == {T_GEN1, T_GEN80, T_PRIV}


def test_a_guest_or_cross_tenant_user_who_maps_by_an_admin_still_reads_nothing(gate):
    w, world = gate
    # an admin may map any ext, but the ACL never holds a guest, so the mapping grants nothing
    for ext, who in ((U["4"], "b"), (X1, "b")):
        w.store.conn_ids_set(CID, ext, w.ids[who], "admin", "t")
    assert prin("u", U["4"]) not in world.readers(S_PRIV) | world.readers(S_SHARED)
    assert prin("u", X1) not in world.readers(S_SHARED)
    assert titles(w, "b") == {T_GEN1, T_GEN80}


def test_a_refused_member_list_keeps_the_last_good_acl_until_stale_after_then_hides(gate):
    w, world = gate
    world.rng = 0.0  # a failed turn pauses until now: the next tick runs
    world.fake.status[f"/v1.0/teams/{T1}/channels/{PRIV}/allMembers"] = 403
    world.fake.cmembers[T1, SHARED] = {"value": []}  # another scope updates in the same passes
    for _ in range(5):  # 55 minutes after the last verification: still the last good ACL
        world.clock.advance(minutes=11)
        world.sync()
    assert T_PRIV in titles(w, "a") and T_SHARED not in titles(w, "admin")
    world.clock.advance(minutes=11)
    world.sync()
    assert T_PRIV not in titles(w, "a") and T_GEN1 in titles(w, "a")


def test_a_failing_closure_is_emptied_at_stale_after_and_direct_readers_stay(gate):
    w, world = gate
    world.rng = 0.0
    world.fake.status[f"/v1.0/teams/{T1}/members"] = 500
    for _ in range(5):
        world.clock.advance(minutes=11)
        world.sync()
    assert titles(w, "b") == {T_GEN1, T_GEN80}  # the old closure still stands
    world.clock.advance(minutes=11)
    world.sync()
    assert titles(w, "b") == set()  # group grants hide
    assert titles(w, "a") == {T_PRIV}  # the direct member of the private channel still reads


def test_a_dead_sync_job_hides_everything_at_stale_after(gate):
    w, world = gate
    world.clock.advance(minutes=59)
    assert titles(w, "a") and titles(w, "b")
    world.clock.advance(minutes=2)  # no turn ran: the last verification is older than stale_after
    assert titles(w, "a") == set() and titles(w, "b") == set() and titles(w, "admin") == set()


def test_a_deleted_root_deletes_the_thread_and_a_deleted_reply_re_renders_it(gate):
    w, world = gate
    world.clock.advance(minutes=5)
    now = recent(world)
    gen1 = next(m for m in world.fake.msgs if m["id"] == "1700000000001")
    gen1["deletedDateTime"] = gen1["lastModifiedDateTime"] = now
    reply = next(m for m in world.fake.msgs if m["id"] == "1700000000002")
    reply["deletedDateTime"] = reply["lastModifiedDateTime"] = now
    r = world.sync()
    assert r["error"] == "none" and r["deleted"] >= 1
    assert K_GEN1 not in world.stored() and T_GEN1 not in titles(w, "a")
    world.fake.msgs.append(
        msg(
            "1700000000140",
            PRIV,
            "now with a fresh reply zzfresh",
            by=U["1"],
            reply="1700000000010",
            mod=recent(world),
        )
    )
    world.clock.advance(minutes=5)
    world.sync()
    s = world.reader()
    body = s._q("SELECT body FROM items WHERE ext = ?", (K_PRIV,))[0][0]
    s.close()
    assert "zzfresh" in body and "quartzprivate" in body and "deletedwordxx" not in body


def test_a_thread_that_vanishes_without_an_event_leaves_at_the_reconcile(gate):
    w, world = gate
    assert K_OPS in world.stored() and K_SHARED in world.stored()
    world.fake.msgs = [
        m for m in world.fake.msgs if m["id"] not in ("1700000000060", "1700000000030")
    ]
    world.clock.advance(minutes=61)
    r = world.sync()
    assert r["error"] == "none" and r["deleted"] >= 2
    assert K_OPS not in world.stored() and K_SHARED not in world.stored()
    assert titles(w, "admin") == set() and titles(w, "a") == {T_GEN1, T_GEN80, T_PRIV}


def test_a_channel_that_is_deleted_upstream_takes_its_threads_and_scope_with_it(gate):
    w, world = gate
    world.fake.channels[T1]["value"] = [
        r for r in world.fake.channels[T1]["value"] if r["id"] != PRIV
    ]
    world.clock.advance(minutes=11)
    r = world.sync()
    assert r["error"] == "none" and K_PRIV not in world.stored()
    assert T_PRIV not in titles(w, "a") and world.readers(S_PRIV) == set()


def test_a_new_thread_shows_to_its_readers_only(gate):
    w, world = gate
    world.clock.advance(minutes=6)
    world.fake.msgs.append(
        msg(
            "1700000000150",
            PRIV,
            "fresh secret newprivword teamscorpus",
            mod=recent(world),
            subject="Fresh",
        )
    )
    world.sync()
    assert "Fresh" in titles(w, "a") and "Fresh" not in titles(w, "b")
    assert "Fresh" not in titles(w, "admin")


def test_a_failed_channel_keeps_its_acl_and_the_other_scopes_still_update(gate):
    w, world = gate
    world.fake.status[f"/v1.0/teams/{T1}/channels/{SHARED}/allMembers"] = 500
    world.fake.cmembers[T1, PRIV] = {"value": []}
    world.clock.advance(minutes=11)
    r = world.sync()
    assert r["scopes_failed"] == 1 and r["error"] == "none"
    assert prin("u", U["3"]) in world.readers(S_SHARED)  # the last good ACL stands
    assert world.readers(S_PRIV) == set()  # another scope updated in the same pass
    assert T_SHARED in titles(w, "admin") and T_PRIV not in titles(w, "a")


def test_no_secret_token_or_chat_path_reaches_any_file_or_log(gate, caplog):
    w, world = gate
    caplog.set_level(logging.DEBUG)
    world.fake.status[f"/v1.0/teams/{T1}/channels/{PRIV}/allMembers"] = 500
    world.clock.advance(minutes=11)
    r = world.sync()
    world.fake.status.clear()
    world.clock.advance(minutes=11)
    world.sync()
    blobs = b"".join(
        p.read_bytes()
        for p in Path(world.root).rglob("*")
        if p.is_file()
        and p.suffix in (".db", ".jsonl", ".yaml", ".log", "")
        and "-wal" not in p.name
        and "-shm" not in p.name
    )
    logs = caplog.text + repr(r)
    for secret in (*(t.encode() for t in world.fake.issued), KEY):
        assert secret not in blobs, secret[:12]
        assert secret.decode("latin-1") not in logs
    assert b"upstream said" not in blobs and "upstream said" not in logs
    audit_log = "\n".join(
        p.read_text("utf-8", "replace") for p in Path(world.root).rglob("*.jsonl")
    )
    assert "tok-" not in audit_log and SECRET not in audit_log
    assert all(c[1] in (GRAPH, LOGIN) for c in world.fake.calls)
