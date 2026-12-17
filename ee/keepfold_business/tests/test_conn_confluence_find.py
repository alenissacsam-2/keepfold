"""The Confluence Cloud connector, on a hand-written site
(`tests/fixtures/confluence/*.json`, shapes from Atlassian's v2 and v1 docs, no recorded data).
No network, no sleep: `FakeConf` is `egress.fetch_raw` for auth.atlassian.com and
api.atlassian.com, with cursor paging, the v1 restriction paging, per-path forced statuses and a
record of every call. The unit tests drive the connector through the real `conn_sync._Http`
(status typing, `auth=False`); the end-to-end tests run `conn_sync.sync_all` on a fake clock and
the member surfaces (`federate.find`, `federate.read`)."""

# ruff: noqa: F811  (pytest fixtures arrive as parameters that shadow their imports)
from __future__ import annotations

import json

import pytest
from _confluence_fakes import ALICE, BASE, CID, P, ref_of, run, titles
from keepfold_business import conn, federate

from keepfold.vault import VaultError

# isort: split
from _confluence_fakes import _clean, gate, world  # noqa: F401  (fixtures)


def test_a_restricted_page_is_found_and_read_by_its_readers_only(gate):
    w, world = gate
    assert titles(w, "a", "salary") == {"Salary"}
    assert titles(w, "b", "salary") == set() == titles(w, "admin", "salary")
    ref = ref_of(world, P[103])
    out = run(w, "a", federate.read, ref)
    assert out["space"] == "conn-cf" and "salarycanary" in out["text"]
    assert out["url"] == f"{BASE}/spaces/ENG/pages/103/Salary"
    ghost = conn.make_ref(CID, "i-" + "0" * 26)
    for who in ("b", "admin"):  # not a reader, and a missing id: one and the same error
        for r in (ref, ghost):
            with pytest.raises(VaultError) as e:
                run(w, who, federate.read, r)
            assert e.value.code == "unknown_id" and str(e.value) == federate._missing(r).args[0]
        for q in ("salarycanary", "salary bands", "payroll"):
            assert "salarycanary" not in json.dumps(run(w, who, federate.find, q))
            assert "salarycanary" not in json.dumps(run(w, who, federate.recall, q))


def test_a_page_in_a_restricted_folder_is_bobs_and_not_alices(gate):
    w, _ = gate
    assert titles(w, "b", "folderdoc") == {"Folderdoc"}
    assert titles(w, "a", "folderdoc") == set() == titles(w, "admin", "folderdoc")
    # the group page: both engineers, not the Keepfold admin; a Team-restricted page: nobody
    assert (
        titles(w, "a", "grouprestricted")
        == {"Grouprestricted"}
        == titles(w, "b", "grouprestricted")
    )
    assert titles(w, "admin", "grouprestricted") == set()
    for who in ("a", "b", "admin"):
        assert titles(w, who, "teamonly") == set() == titles(w, who, "embedded")


def test_a_restriction_added_upstream_hides_the_page_from_a_reader_in_one_pass(gate):
    w, world = gate
    assert titles(w, "b", "runbook") == {"Runbook"}
    ref = ref_of(world, P[102])
    world.fake.pages["102"].update(state="VIEW_RESTRICTED", users=[ALICE])
    world.clock.advance(minutes=11)
    world.sync()
    assert titles(w, "b", "runbook") == set() and titles(w, "a", "runbook") == {"Runbook"}
    with pytest.raises(VaultError):
        run(w, "b", federate.read, ref)


def test_a_dead_job_hides_the_pages_for_members_too(gate):
    w, world = gate
    assert titles(w, "a", "handbook")
    world.clock.advance(minutes=61)
    assert titles(w, "a", "handbook") == set() and titles(w, "b", "salary") == set()
