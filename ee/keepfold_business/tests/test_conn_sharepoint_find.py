"""R47 C2: the SharePoint connector, on hand-written fixtures (`tests/fixtures/sharepoint/*.json`,
shapes from Microsoft's Graph and SharePoint REST docs, no recorded data). No network, no real
credential store, no sleep: `FakeMS` is `egress.fetch_raw` for the token endpoint, Graph and the
tenant's SharePoint host (permissions with ETags and 304s, delta pages and links, site groups, the
pre-authenticated download links). The unit tests drive the connector through a real
`conn_sync._Http`; the end-to-end tests run `conn_sync.sync_all` and the member surfaces."""

# ruff: noqa: F401, F811  (fixtures are taken as parameters: clock, gate)
# ruff: noqa: F401, F811  (fixtures are taken as parameters: clock, gate)
from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest
from _sharepoint_fakes import (
    BUDGET,
    CID,
    D1,
    G1,
    G2,
    GRAPH,
    KEY,
    NOTES,
    PLAN,
    SECRET_DL,
    SP,
    WORD,
    U,
    World,
    _clean,
    clock,
    docx,
    gate,
    ident,
    meta,
    perm,
    prin,
    ref_of,
    run,
    titles,
)
from gate_kit import build_world, sign_in_both
from keepfold_business import conn, federate, local_auth, web_auth

from keepfold.vault import VaultError


def test_each_person_sees_only_what_sharepoint_gives_them(gate):
    w, world = gate
    assert titles(w, "a") == {"Plan.docx", "Budget.xlsx", "Welcome to Engineering"}
    assert titles(w, "b") == {"Plan.docx", "notes.txt"}  # through Entra groups, not directly
    assert titles(w, "admin") == {"Plan.docx"}  # through the site group
    assert world.readers(NOTES) == {prin("g", G1)}
    assert "*" not in world.readers(PLAN)
    assert not any(k for k in world.stored() if "PDF" in k or "FOLD" in k)


def test_the_first_turn_reports_one_reason_word_and_no_url_or_secret_in_the_audit(
    team_root, team_cfg, https_app, monkeypatch, clock
):
    monkeypatch.setattr(web_auth, "limiter", local_auth.Limiter(limit=10_000))
    w = sign_in_both(build_world(team_root, team_cfg, https_app))
    world = World(w.root, clock, w.store)
    assert world.sync()["error"] == "groups_unknown"
    audit_log = "\n".join(p.read_text("utf-8", "replace") for p in Path(w.root).rglob("*.jsonl"))
    assert "groups_unknown" in audit_log and SECRET_DL not in audit_log and "tok-" not in audit_log


def test_paired_askers_find_and_read_only_their_own(gate):
    w, world = gate
    budget = ref_of(world, BUDGET)
    out = run(w, "a", federate.read, budget)
    assert "betabudget" in out["text"] and out["space"] == "conn-sp" and out["origin"] == "member"
    ghost = conn.make_ref(CID, "i-" + "0" * 26)
    for who in ("b", "admin"):  # not a reader, and a missing id: one and the same error
        for r in (budget, ghost):
            with pytest.raises(VaultError) as e:
                run(w, who, federate.read, r)
            assert e.value.code == "unknown_id" and str(e.value) == federate._missing(r).args[0]
        for q in ("betabudget", "Budget", "budget"):
            assert "betabudget" not in json.dumps(run(w, who, federate.find, q))
            assert "betabudget" not in json.dumps(run(w, who, federate.recall, q))


def test_a_person_removed_from_an_entra_group_loses_read_when_the_closure_refreshes(gate):
    w, world = gate
    world.fake.groups[G1]["value"] = [
        v for v in world.fake.groups[G1]["value"] if v["id"] != U["6"]
    ]
    world.clock.advance(minutes=11)
    r = world.sync()
    assert r["error"] == "none"
    assert titles(w, "b") == {"Plan.docx"}  # notes.txt (G1 only) is gone for Frank; the Plan: G2
    world.fake.groups[G2]["value"] = [
        v for v in world.fake.groups[G2]["value"] if v["id"] != U["6"]
    ]
    world.clock.advance(minutes=11)
    world.sync()
    assert titles(w, "b") == set() and titles(w, "a")


def test_a_person_removed_from_a_site_group_loses_read_at_the_next_acl_pass(gate):
    w, world = gate
    assert "Plan.docx" in titles(w, "admin")
    world.fake.sg["5"] = {
        "value": [r for r in world.fake.sg["5"]["value"] if "hank" not in r["LoginName"]]
    }
    world.clock.advance(minutes=11)
    r = world.sync()
    assert r["acls"] >= 1 and world.fake.perm_304 >= 1  # the list was a 304; the group was re-read
    assert titles(w, "admin") == set() and titles(w, "a")


def test_an_unchanged_turn_is_all_304s_and_writes_no_acl(gate):
    w, world = gate
    n304 = world.fake.perm_304
    world.clock.advance(minutes=11)
    r = world.sync()
    assert r["acls"] == 0 and world.fake.perm_304 - n304 == 4 and r["error"] == "none"
    assert titles(w, "a") == {"Plan.docx", "Budget.xlsx", "Welcome to Engineering"}


def test_a_failed_site_group_keeps_the_last_good_acl_and_the_others_still_update(gate):
    w, world = gate
    world.fake.status["/sites/Eng/_api/web/sitegroups/getbyid(5)/users"] = 500
    world.fake.perms[D1, "01XLSAAAAA"] = {"value": [perm(**ident(user={"id": U["6"]}))]}
    world.clock.advance(minutes=11)
    r = world.sync()
    assert r["scopes_failed"] == 1 and r["error"] == "none"
    assert prin("u", U["8"]) in world.readers(PLAN)  # the last good ACL stands, not a half one
    assert world.readers(BUDGET) == {prin("u", U["6"])}  # another scope updated in the same pass
    assert titles(w, "a") == {"Plan.docx", "Welcome to Engineering"} and "Budget.xlsx" in titles(
        w, "b"
    )


def test_a_refused_scope_is_kept_until_stale_after_and_then_hides(gate):
    w, world = gate
    world.fake.status[f"/v1.0/drives/{D1}/items/01XLSAAAAA/permissions"] = 403
    for _ in range(5):  # 55 minutes after the last verification: still the last good ACL
        world.clock.advance(minutes=11)
        world.sync()
    assert "Budget.xlsx" in titles(w, "a")
    world.clock.advance(minutes=11)
    world.sync()
    assert "Budget.xlsx" not in titles(w, "a") and "Plan.docx" in titles(w, "a")


def test_a_deleted_facet_deletes_the_item_and_an_edit_updates_it(gate):
    w, world = gate
    world.fake.items[D1, "01TXTAAAAA"] = {"id": "01TXTAAAAA", "deleted": {}}  # now gone upstream
    world.fake.bytes["01DOCAAAAA"] = docx(f"Plan v2 changedplan {WORD}")
    world.fake.items[D1, "01DOCAAAAA"]["size"] = len(world.fake.bytes["01DOCAAAAA"])
    world.fake.items[D1, "01DOCAAAAA"]["lastModifiedDateTime"] = "2026-12-02T09:00:00Z"
    world.fake.drop(D1, "01TXTAAAAA")
    world.fake.delta[D1, "D1"]["value"] = [
        {"id": "01TXTAAAAA", "deleted": {}},
        {
            "id": "01DOCAAAAA",
            "name": "Plan.docx",
            "size": 9,
            "file": {},
            "lastModifiedDateTime": "2026-12-02T09:00:00Z",
        },
    ]
    world.clock.advance(minutes=6)
    r = world.sync()
    assert r["error"] == "none" and r["deleted"] >= 1 and r["updated"] == 1
    assert NOTES not in world.stored() and titles(w, "b") == {"Plan.docx"}
    s = world.reader()
    assert "changedplan" in s._q("SELECT body FROM items WHERE ext = ?", (PLAN,))[0][0]
    s.close()


def test_a_410_resyncs_without_an_error_and_a_file_lost_meanwhile_leaves_at_the_listing(gate):
    w, world = gate
    real = world.fake._graph
    hits = []

    def graph(path, q, hdr):
        if path.endswith("/root/delta") and q.get("token") == "D1":
            hits.append(path)
            return 410, {}, b"{}"
        return real(path, q, hdr)

    world.fake._graph = graph
    world.fake.drop(D1, "01XLSAAAAA")  # deleted while the link was dead: no event ever comes
    world.clock.advance(minutes=11)
    r = world.sync()
    assert r["error"] == "none" and hits  # the stored link was refused, and the turn went on
    assert BUDGET not in world.stored() and titles(w, "a") == {
        "Plan.docx",
        "Welcome to Engineering",
    }
    assert NOTES in world.stored()  # the full listing kept what is still there


def test_a_file_that_vanishes_without_an_event_leaves_at_the_daily_reconcile(gate):
    w, world = gate
    world.fake.status[f"/v1.0/drives/{D1}/items/01XLSAAAAA"] = 404  # still in the delta listing
    assert BUDGET in world.stored()
    world.clock.advance(hours=25)
    r = world.sync()
    assert r["deleted"] >= 1 and BUDGET not in world.stored()
    assert titles(w, "a") == {"Plan.docx", "Welcome to Engineering"}


def test_a_file_renamed_to_a_type_we_do_not_read_leaves_at_the_listing(gate):
    w, world = gate
    world.fake.items[D1, "01TXTAAAAA"]["name"] = "notes.pdf"
    world.fake.delta[D1, "P2"]["value"][1]["name"] = "notes.pdf"
    world.clock.advance(minutes=11)
    world.sync()
    assert NOTES not in world.stored() and titles(w, "b") == {"Plan.docx"}


def test_a_new_file_shows_to_its_readers_only(gate):
    w, world = gate
    world.fake.items[D1, "01NEWAAAAA"] = meta(D1, "01NEWAAAAA", "new.txt", 30)
    world.fake.bytes["01NEWAAAAA"] = f"fresh newword {WORD}".encode()
    world.fake.perms[D1, "01NEWAAAAA"] = {"value": [perm(**ident(user={"id": U["1"]}))]}
    world.fake.delta[D1, "D1"]["value"] = [
        {
            "id": "01NEWAAAAA",
            "name": "new.txt",
            "size": 30,
            "file": {},
            "lastModifiedDateTime": "2026-12-03T00:00:00Z",
        }
    ]
    world.fake.delta[D1, ""]["value"].append(world.fake.delta[D1, "D1"]["value"][0])
    world.clock.advance(minutes=11)
    world.sync()
    assert "new.txt" in titles(w, "a") and "new.txt" not in titles(w, "b")


def test_the_graph_token_goes_only_to_graph_and_no_secret_or_link_reaches_any_file_or_log(
    gate, caplog
):
    w, world = gate
    caplog.set_level(logging.DEBUG)
    world.fake.status["/sites/Eng/_api/web/sitegroups/getbyid(5)/users"] = 500
    world.clock.advance(minutes=11)
    r = world.sync()
    world.fake.status.clear()
    world.clock.advance(minutes=11)
    world.sync()
    graph_tok = [t for t in world.fake.issued if GRAPH in t]
    for _, host, _, _, hdr in world.fake.calls:
        if host != GRAPH:
            assert not any(t in " ".join(hdr.values()) for t in graph_tok)
    blobs = b"".join(
        p.read_bytes()
        for p in Path(world.root).rglob("*")
        if p.is_file()
        and p.suffix in (".db", ".jsonl", ".yaml", ".log", "")
        and "-wal" not in p.name
        and "-shm" not in p.name
    )
    logs = caplog.text + repr(r)
    for secret in (SECRET_DL.encode(), b"tempauth", *(t.encode() for t in world.fake.issued), KEY):
        assert secret not in blobs, secret[:12]
        assert secret.decode("latin-1") not in logs
    assert b"upstream said" not in blobs and "upstream said" not in logs
    assert any(c[1] == SP and c[2].startswith("/dl/") for c in world.fake.calls)
