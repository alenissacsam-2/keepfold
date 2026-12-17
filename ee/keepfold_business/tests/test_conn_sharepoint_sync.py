"""The SharePoint connector, on hand-written fixtures (`tests/fixtures/sharepoint/*.json`,
shapes from Microsoft's Graph and SharePoint REST docs, no recorded data). No network, no real
credential store, no sleep: `FakeMS` is `egress.fetch_raw` for the token endpoint, Graph and the
tenant's SharePoint host (permissions with ETags and 304s, delta pages and links, site groups, the
pre-authenticated download links). The unit tests drive the connector through a real
`conn_sync._Http`; the end-to-end tests run `conn_sync.sync_all` and the member surfaces."""

# ruff: noqa: F811  (pytest fixtures arrive as parameters that shadow their imports)
from __future__ import annotations

import base64
import json
import logging

import pytest
from _sharepoint_fakes import (
    BUDGET,
    D1,
    D2,
    GRAPH,
    HOME,
    KEY,
    NOTES,
    PLAN,
    SECRET_DL,
    U,
    fresh,
    round_,
)
from keepfold_business import conn
from keepfold_business.conn_sharepoint import item_key
from keepfold_business.conn_sync import NotFound, SyncError

# isort: split
from _sharepoint_fakes import _clean, clock, env  # noqa: F401  (fixtures)


def test_the_first_round_lists_every_mirrored_file_of_every_library_and_keeps_the_delta_links(env):
    fake, c, http = env
    got, cur, _ = round_(c, http)
    assert sorted((x.key, x.scope, x.deleted) for x in got) == sorted(
        (k, k, False) for k in (PLAN, BUDGET, NOTES, HOME)
    )
    assert {x.key: x.updated for x in got}[BUDGET] == "2026-12-01T10:05:00Z"
    st = json.loads(cur)
    assert st["t"] == {
        D1: f"https://{GRAPH}/v1.0/drives/{D1}/root/delta?token=D1",
        D2: f"https://{GRAPH}/v1.0/drives/{D2}/root/delta?token=PD1",
    }
    assert st["d"] == [] and st["c"] == ""


def test_the_next_round_uses_the_links_and_a_deleted_facet_deletes(env):
    fake, c, http = env
    _, cur, _ = round_(c, http)
    fake.calls.clear()
    c2, http2 = fresh(fake, http.run.clock)
    got, cur2, _ = round_(c2, http2, cur)
    assert sorted((x.key, x.deleted) for x in got) == sorted([(NOTES, True), (PLAN, False)])
    assert [x.updated for x in got if x.key == PLAN] == ["2026-12-02T09:00:00Z"]
    assert [x.scope for x in got if x.deleted] == [""]
    tokens = sorted(x[3].get("token") for x in fake.calls if x[2].endswith("/root/delta"))
    assert tokens == ["D1", "PD1"]  # no full listing the second time
    got3, _, _ = round_(*fresh(fake, http.run.clock), cur2)
    assert got3 == []


def test_a_410_on_a_stored_link_restarts_that_drive_from_a_full_listing(env):
    fake, c, http = env
    _, cur, _ = round_(c, http)
    fake.status.pop(f"/v1.0/drives/{D1}/root/delta", None)
    c2, http2 = fresh(fake, http.run.clock)
    real = fake._graph
    state = {"first": True}

    def graph(path, q, hdr):
        if path.endswith("/root/delta") and q.get("token") == "D1" and state["first"]:
            state["first"] = False
            return 410, {}, b"{}"
        return real(path, q, hdr)

    fake._graph = graph
    fake.calls.clear()
    got, cur2, _ = round_(c2, http2, cur)
    full = [x for x in fake.calls if x[2] == f"/v1.0/drives/{D1}/root/delta" and not x[3]]
    assert len(full) == 1  # the drive was listed in full once
    assert {x.key for x in got if not x.deleted} >= {PLAN, BUDGET}
    assert json.loads(cur2)["t"][D1].endswith("token=D1")


def test_a_library_that_is_gone_is_skipped_and_the_others_go_on(env):
    fake, c, http = env
    del fake.delta[D1, ""]  # the first delta call of drive 1 answers 404: the library is gone
    got, cur, _ = round_(c, http)
    assert [x.key for x in got] == [HOME]
    assert list(json.loads(cur)["t"]) == [D2]


def test_a_page_bigger_than_the_limit_is_handed_out_in_pieces_with_nothing_lost(env):
    fake, c, http = env
    got, _, n = round_(c, http, limit=1)
    assert sorted(x.key for x in got) == sorted([PLAN, BUDGET, NOTES, HOME]) and n > 4
    # each call hands out at most `limit` changes
    c2, http2 = fresh(fake, http.run.clock)
    one, _, _ = c2.changes(http2, None, 1)
    assert len(one) <= 1


def test_a_cursor_that_is_junk_starts_a_round_and_a_link_off_the_graph_host_is_refused(env):
    fake, c, http = env
    got, _, _ = round_(c, http, cursor="not json")
    assert len(got) == 4
    bad = json.dumps({"t": {D1: "https://evil.test/x?token=1"}})
    with pytest.raises(SyncError):
        round_(*fresh(fake, http.run.clock), bad)
    assert not [x for x in fake.calls if x[1] == "evil.test"]


# ---- the reconcile listing -----------------------------------------------------------------------


def test_keys_of_a_scope_is_its_item_while_it_is_there_and_still_mirrored(env):
    fake, c, http = env
    assert c.keys(http, PLAN) == [PLAN]
    fake.items[D1, "01DOCAAAAA"]["name"] = "Plan.pdf"  # renamed to a type we do not read
    assert c.keys(http, PLAN) == []
    fake.items[D1, "01DOCAAAAA"]["name"] = "Plan.docx"
    fake.items[D1, "01DOCAAAAA"].pop("file")
    fake.items[D1, "01DOCAAAAA"]["folder"] = {}
    assert c.keys(http, PLAN) == []
    fake.drop(D1, "01DOCAAAAA")
    with pytest.raises(NotFound):
        c.keys(http, PLAN)
    with pytest.raises(NotFound):
        c.keys(http, "item:b.unknown:01A")
    with pytest.raises(NotFound):
        c.keys(http, "garbage")


# ---- identities ----------------------------------------------------------------------------------


def test_identities_are_enabled_members_of_a_verified_domain_and_never_a_guest(env):
    fake, c, http = env
    got = c.identities(http)
    assert (U["1"], "email", "alice@contoso.com") in got
    assert (U["2"], "email", "bob@contoso.com") in got  # no mail: the UPN
    assert all(e not in (U["4"], U["5"]) for e, _, _ in got)  # guest, disabled
    assert all(how == "email" and conn.EXT_RE.fullmatch(e) for e, how, _ in got)


# ---- no secret, no URL token in a log, an error or a result --------------------------------------


def test_no_key_token_or_download_link_reaches_a_log_or_an_error(env, caplog):
    fake, c, http = env
    caplog.set_level(logging.DEBUG)
    seen = [
        repr(c.scopes(http)),
        repr(c.acl(http, PLAN, None)),
        repr(c.text(http, PLAN)),
        repr(c.text(http, HOME)),
    ]
    fake.status["/dl/01DOCAAAAA"] = 502
    for call in (lambda: c.text(http, PLAN), lambda: c.acl(http, item_key(D1, "01NOSUCH"), None)):
        try:
            call()
        except Exception as e:  # noqa: BLE001
            seen.append(f"{type(e).__name__} {e} {getattr(e, 'reason', '')}")
    fake.status.clear()
    fake.items[D1, "01DOCAAAAA"]["@microsoft.graph.downloadUrl"] = "https://files.evil.test/x?t=1"
    c.text(http, PLAN)
    text = caplog.text + " ".join(seen)
    assert SECRET_DL not in text and "tempauth" not in text and "evil.test" not in text
    assert not any(t in text for t in fake.issued)
    assert base64.b64encode(KEY[:30]).decode() not in text
    assert "upstream said" not in text
