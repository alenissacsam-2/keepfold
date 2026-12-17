"""The Jira Cloud connector, on a hand-written site (`tests/fixtures/jira/world.json`,
shapes from Atlassian's v3 OpenAPI file, no recorded data). No network, no sleep: `FakeJira` is
`egress.fetch_raw` for auth.atlassian.com and api.atlassian.com, with offset paging, JQL search with
page tokens (the account's time zone is +0530, as Jira reads JQL minutes in it), per-path forced
statuses and a record of every call. The unit tests drive the connector through the real
`conn_sync._Http` (status typing, `auth=False`); the end-to-end tests run `conn_sync.sync_all` on a
fake clock and the member surfaces (`federate.find`, `federate.read`)."""

# ruff: noqa: F811  (pytest fixtures arrive as parameters that shadow their imports)
from __future__ import annotations

import json

import pytest
from _jira_fakes import ALICE, CID, GDEV, I, ref_of, run, titles
from keepfold_business import conn, federate

from keepfold.vault import VaultError

# isort: split
from _jira_fakes import _clean, gate, world  # noqa: F401  (fixtures)


def test_an_ops_issue_is_found_and_read_by_its_readers_only(gate):
    w, world = gate
    assert titles(w, "b", "budgetcanary") == {"Budget review"}  # the ops group
    assert titles(w, "a", "budgetcanary") == set() == titles(w, "admin", "budgetcanary")
    ref = ref_of(world, I[304])
    out = run(w, "b", federate.read, ref)
    assert out["space"] == "conn-jr" and "budgetcanary" in out["text"]
    assert out["url"] == "https://acme.atlassian.net/browse/OPS-1"
    ghost = conn.make_ref(CID, "i-" + "0" * 26)
    for who in ("a", "admin"):  # not a reader, and a missing id: one and the same error
        for r in (ref, ghost):
            with pytest.raises(VaultError) as e:
                run(w, who, federate.read, r)
            assert e.value.code == "unknown_id" and str(e.value) == federate._missing(r).args[0]
        for q in ("budgetcanary", "budget review", "Customer Joe"):
            assert "budgetcanary" not in json.dumps(run(w, who, federate.find, q))
            assert "budgetcanary" not in json.dumps(run(w, who, federate.recall, q))


def test_what_jira_hides_is_found_by_nobody(gate):
    w, _ = gate
    for who in ("a", "b", "admin"):
        for word in (
            "payrollcanary",
            "mysterycanary",
            "secretcomment",
            "internalcomment",
            "anyonecanary",
            "teamcanary",
        ):
            assert titles(w, who, word) == set(), (who, word)
    for who in ("a", "b"):  # both read ENG; the public comment is part of the page
        assert titles(w, who, "pipelinecanary") == {"Pipeline broken"}
        assert titles(w, who, "publiccomment") == {"Pipeline broken"}
    assert titles(w, "admin", "pipelinecanary") == set()


def test_a_group_member_removed_upstream_is_cut_off_for_find_and_read(gate):
    w, world = gate
    assert titles(w, "a", "outagecanary") == {"Outage runbook"}
    ref = ref_of(world, I[302])
    world.fake.groups[GDEV]["members"].remove(ALICE)
    world.clock.advance(minutes=11)
    world.sync()
    assert titles(w, "a", "outagecanary") == set() and titles(w, "b", "outagecanary")
    with pytest.raises(VaultError):
        run(w, "a", federate.read, ref)


def test_a_dead_job_hides_the_issues_for_members_too(gate):
    w, world = gate
    assert titles(w, "a", "pipelinecanary")
    world.clock.advance(minutes=61)
    assert titles(w, "a", "pipelinecanary") == set() and titles(w, "b", "budgetcanary") == set()
