"""The SharePoint connector, on hand-written fixtures (`tests/fixtures/sharepoint/*.json`,
shapes from Microsoft's Graph and SharePoint REST docs, no recorded data). No network, no real
credential store, no sleep: `FakeMS` is `egress.fetch_raw` for the token endpoint, Graph and the
tenant's SharePoint host (permissions with ETags and 304s, delta pages and links, site groups, the
pre-authenticated download links). The unit tests drive the connector through a real
`conn_sync._Http`; the end-to-end tests run `conn_sync.sync_all` and the member surfaces."""

# ruff: noqa: F811  (pytest fixtures arrive as parameters that shadow their imports)
from __future__ import annotations

import pytest
from _sharepoint_fakes import (
    BUDGET,
    CFG,
    CID,
    D1,
    D2,
    G1,
    G2,
    G3,
    GRAPH,
    HOME,
    NOTES,
    PLAN,
    RAW,
    ROWS,
    SP,
    TITLES,
    WORD,
    U,
    fresh,
    ident,
    perm,
    prin,
    zipped,
)
from keepfold_business import conn, conn_sharepoint, egress
from keepfold_business.conn_sharepoint import SharePoint, item_key
from keepfold_business.conn_sync import NotFound, SyncError, Transient

# isort: split
from _sharepoint_fakes import _clean, clock, env  # noqa: F401  (fixtures)

# ---- config and keys -----------------------------------------------------------------------------


def test_config_defaults_the_item_cap_and_normalises():
    sites = [f"{SP.upper()}:/sites/Eng", f"{SP}:/sites/Eng", f"{SP}:/sites/Ops"]
    got = conn.check_config("sharepoint", {**RAW, "sites": sites})
    assert got["sites"] == [f"{SP}:/sites/Eng", f"{SP}:/sites/Ops"]
    assert got["max_items"] == 3000 and got["sharepoint_host"] == SP
    assert conn.check_config("sharepoint", {**RAW, "max_items": 50})["max_items"] == 50
    assert got["thumbprint"] and "cid" not in got


@pytest.mark.parametrize(
    "bad",
    [
        {"sites": []},
        {"sites": "x"},
        {"sites": None},
        {"sites": [5]},
        {"sites": [f"{SP}:/sites/"]},
        {"sites": [f"{SP}:/teams/Eng"]},
        {"sites": [f"{SP}:/sites/a/b"]},
        {"sites": ["other.sharepoint.com:/sites/Eng"]},
        {"sites": [f"https://{SP}/sites/Eng"]},
        {"sites": [f"{SP}:/sites/Eng"] * 3 + [f"{SP}:/sites/S{i}" for i in range(20)]},
        {"nope": 1},
        {"max_items": 0},
        {"tenant": "common"},
        {"sharepoint_host": None},
    ],
)
def test_config_refuses_every_bad_value(bad):
    with pytest.raises(ValueError):
        conn.check_config("sharepoint", {**RAW, **bad})


def test_sites_are_required():
    with pytest.raises(ValueError):
        conn.check_config("sharepoint", {k: v for k, v in RAW.items() if k != "sites"})


def test_the_kind_names_the_microsoft_hosts_and_has_an_egress_row():
    k = conn.find_kind("sharepoint")
    assert k is not None and k.email_verified is True
    assert k.make(CFG).hosts() == (GRAPH, "login.microsoftonline.com", SP)
    assert any("sharepoint" in row.dest and "Microsoft" in row.dest for row in egress.REGISTRY)


def test_a_key_stores_the_bang_as_a_dot_and_reverses_exactly():
    k = item_key(D1, "01DOCAAAAA")
    assert k == "item:b.Aa0-Bb1_Cc2xyz:01DOCAAAAA" and conn.KEY_RE.fullmatch(k)
    assert conn_sharepoint._parse(k) == (D1, "01DOCAAAAA")
    for bad_drive in ("b!bad/id", "x!abc", "b!", "", "b.abc", "b!a:b", "b!" + "a" * 300):
        assert item_key(bad_drive, "01A") is None
    for bad_item in ("", "a:b", "a b", "a!b", "x" * 101):
        assert item_key(D1, bad_item) is None
    for bad_key in ("item:b!x:01A", "item:b.x", "file:b.x:01A", "item:b.x:a:b", None, 5):
        assert conn_sharepoint._parse(bad_key) is None


# ---- the libraries and the listing ---------------------------------------------------------------


def test_scopes_are_the_mirrored_files_of_the_listed_libraries_and_never_public(env):
    fake, c, http = env
    got = c.scopes(http)
    assert got == [(k, False) for k in sorted([PLAN, BUDGET, NOTES, HOME])]
    paths = [p for _, h, p, _, _ in fake.calls if h == GRAPH]
    assert not any("Personal" in p or "bad/id" in p for p in paths)  # not a library / a bad id
    assert [p for p in paths if p.endswith("/root/delta")].count(
        f"/v1.0/drives/{D1}/root/delta"
    ) == 2  # start and next page of one complete listing


def test_a_site_that_is_gone_has_no_scopes_and_an_empty_listing_is_recorded(env):
    fake, c, http = env
    fake.site_gone = True
    assert c.scopes(http) == [] and CID in conn_sharepoint._EMPTY
    fake.site_gone = False
    assert len(SharePoint(CFG).scopes(http)) == 4


def test_a_listing_that_does_not_finish_raises_and_returns_no_part(env):
    fake, c, http = env
    real = fake._graph
    fake._graph = lambda path, q, hdr: (
        (404, {}, b"{}") if q.get("token") == "P2" else real(path, q, hdr)
    )  # a next link answers 404
    with pytest.raises(SyncError) as e:  # not "the library is gone": its files stay
        c.scopes(http)
    assert e.value.reason == "listing_lost"
    fake._graph = real
    fake.delta[D1, "P2"] = {"value": []}  # the last page has no delta link: not a whole listing
    with pytest.raises(SyncError) as e:
        c.scopes(http)
    assert e.value.reason == "bad_answer"


def test_scopes_prune_the_group_memory_of_scopes_that_left(env):
    fake, c, http = env
    c.acl(http, PLAN, None)
    assert (CID, PLAN) in conn_sharepoint._PERMS
    fake.drop(D1, "01DOCAAAAA")
    SharePoint(CFG).scopes(http)
    assert (CID, PLAN) not in conn_sharepoint._PERMS


@pytest.mark.parametrize("name", list(ROWS))
def test_each_row_of_the_mapping_table(env, name):
    fake, c, http = env
    row, want = ROWS[name]
    fake.perms[D1, "01DOCAAAAA"] = {"value": [row]}
    acl = c.acl(http, PLAN, None)
    assert acl.readers == frozenset(want) and acl.public is False and acl.scope == PLAN


def test_a_permission_row_that_is_not_an_object_fails_the_whole_read(env):
    fake, c, http = env
    fake.perms[D1, "01DOCAAAAA"] = {"value": ["nope"]}
    with pytest.raises(SyncError) as e:
        c.acl(http, PLAN, None)
    assert e.value.reason == "bad_answer" and (CID, PLAN) not in conn_sharepoint._PERMS


def test_the_full_fixture_list_gives_exactly_the_narrow_reader_set(env):
    fake, c, http = env
    acl = c.acl(http, PLAN, None)
    assert acl.readers == {
        prin("u", U["1"]),
        prin("u", U["2"]),
        prin("u", U["8"]),
        prin("g", G1),
        prin("g", G2),
        prin("g", G3),
    }
    assert "*" not in acl.readers and acl.public is False
    assert all(conn.reader_ok(CID, p, False) for p in acl.readers)


def test_the_acl_digest_is_the_same_for_the_same_readers_and_acl_is_unchanged_then(env):
    fake, c, http = env
    a = c.acl(http, PLAN, None)
    c2, http2 = fresh(fake, http.run.clock)
    with pytest.raises(conn.Unchanged):  # the digest is the etag: nothing to write
        c2.acl(http2, PLAN, a.etag)


def test_a_bad_scope_is_gone_and_a_deleted_item_is_gone(env):
    fake, c, http = env
    with pytest.raises(NotFound):
        c.acl(http, "item:nonsense", None)
    with pytest.raises(NotFound):
        c.acl(http, item_key(D1, "01NOSUCH"), None)


def test_a_permission_list_in_several_pages_is_read_whole(env):
    fake, c, http = env
    first = {
        "value": [perm(**ident(user={"id": U["1"]}))],
        "@odata.nextLink": f"https://{GRAPH}/v1.0/drives/{D1}/items/01DOCAAAAA/permissions"
        "?$skiptoken=2",
    }
    fake.perms[D1, "01DOCAAAAA"] = first
    # the second page is the same path with a token the fake ignores: it answers the first list
    # again, so give it a list without a next link by serving two different bodies in turn
    bodies = [first, {"value": [perm(**ident(user={"id": U["2"]}))]}]
    real = fake._graph

    def graph(path, q, hdr):
        if path.endswith("/permissions"):
            return fake._ok(bodies.pop(0))
        return real(path, q, hdr)

    fake._graph = graph
    assert c.acl(http, PLAN, None).readers == {prin("u", U["1"]), prin("u", U["2"])}
    assert conn_sharepoint._PERMS[CID, PLAN][0] is None  # no one etag for two pages


def test_a_next_link_off_the_graph_host_is_refused_and_never_requested(env):
    fake, c, http = env
    fake.perms[D1, "01DOCAAAAA"] = {"value": [], "@odata.nextLink": "https://evil.test/x?t=1"}
    with pytest.raises(SyncError):
        c.acl(http, PLAN, None)
    assert not [x for x in fake.calls if x[1] == "evil.test"]


# ---- SharePoint site groups ----------------------------------------------------------------------


def test_a_site_group_expands_with_the_sharepoint_token_and_never_the_graph_token(env):
    fake, c, http = env
    got = c.acl(http, PLAN, None).readers
    assert prin("u", U["8"]) in got and prin("g", G2) in got and prin("g", G3) in got
    assert prin("u", U["4"]) not in got  # a guest in the group
    assert not any(G1[:-1] + "4" in p for p in got)  # the owners claim (`_o`) grants nobody
    rest = fake.calls_to(SP, "/sites/Eng/_api")
    assert len(rest) == 1 and rest[0][4]["accept"] == "application/json;odata=nometadata"
    assert rest[0][4]["authorization"] == "Bearer " + next(t for t in fake.issued if SP in t)
    graph_tok = next(t for t in fake.issued if GRAPH in t)
    assert all(graph_tok not in v for x in fake.calls if x[1] != GRAPH for v in x[4].values())


def test_a_site_group_is_read_once_per_turn_however_many_items_name_it(env):
    fake, c, http = env
    for k in (PLAN, BUDGET):
        fake.perms[D1, conn_sharepoint._parse(k)[1]] = {
            "value": [perm(**ident(siteGroup={"id": "5"}))]
        }
    c.acl(http, PLAN, None)
    c.acl(http, BUDGET, None)
    assert len(fake.calls_to(SP, "/sites/Eng/_api")) == 1


def test_a_site_group_that_fails_raises_writes_nothing_and_keeps_the_last_good_state(env):
    fake, c, http = env
    good = c.acl(http, PLAN, None)
    before = conn_sharepoint._PERMS[CID, PLAN]
    fake.status["/sites/Eng/_api/web/sitegroups/getbyid(5)/users"] = 500
    c2, http2 = fresh(fake, http.run.clock)
    with pytest.raises(Transient):
        c2.acl(http2, PLAN, good.etag)
    assert conn_sharepoint._PERMS[CID, PLAN] == before  # no partial state either


def test_a_site_group_that_is_gone_grants_nothing_and_does_not_delete_the_item(env):
    fake, c, http = env
    del fake.sg["5"]  # a 404 from the REST call
    got = c.acl(http, PLAN, None).readers
    assert got == {prin("u", U["1"]), prin("u", U["2"]), prin("g", G1)}


def test_a_site_group_in_two_pages_is_read_whole(env):
    fake, c, http = env
    fake.sg["5"] = {
        "value": [{"LoginName": "i:0#.f|membership|hank@contoso.com"}],
        "odata.nextLink": f"https://{SP}/sites/Eng/_api/web/sitegroups/"
        "getbyid(5)/users?$skiptoken=2",
    }
    seen = []
    real = fake._sp

    def sp(path, hdr):
        seen.append(path)
        if len(seen) == 2:
            return fake._ok({"value": [{"LoginName": f"c:0t.c|tenant|{G2}"}]})
        return real(path, hdr)

    fake._sp = sp
    got = c.acl(http, PLAN, None).readers
    assert {prin("u", U["8"]), prin("g", G2)} <= got and prin("g", G3) not in got


def test_a_site_group_next_link_off_the_sharepoint_host_is_refused(env):
    fake, c, http = env
    fake.sg["5"] = {"value": [], "odata.nextLink": "https://evil.test/x"}
    with pytest.raises(SyncError):
        c.acl(http, PLAN, None)
    assert not [x for x in fake.calls if x[1] == "evil.test"]


# ---- 304 keeps the ACL fresh; a site group changes under a 304 -----------------------------------


def test_a_304_confirms_the_acl_without_a_rewrite(env):
    fake, c, http = env
    first = c.acl(http, BUDGET, None)
    assert conn_sharepoint._PERMS[CID, BUDGET][0]  # the HTTP etag is kept in memory
    c2, http2 = fresh(fake, http.run.clock)
    with pytest.raises(conn.Unchanged):
        c2.acl(http2, BUDGET, first.etag)
    assert fake.perm_304 == 1
    assert fake.calls_to(GRAPH, f"/v1.0/drives/{D1}/items/01XLSAAAAA/permissions")[-1][4][
        "if-none-match"
    ].startswith('W/"')


def test_a_person_removed_from_a_site_group_loses_read_even_when_the_list_is_a_304(env):
    fake, c, http = env
    first = c.acl(http, PLAN, None)
    fake.sg["5"] = {"value": [r for r in fake.sg["5"]["value"] if "hank" not in r["LoginName"]]}
    c2, http2 = fresh(fake, http.run.clock)
    second = c2.acl(http2, PLAN, first.etag)
    assert fake.perm_304 == 1  # the permission list itself did not change
    assert prin("u", U["8"]) in first.readers and prin("u", U["8"]) not in second.readers
    assert second.readers == first.readers - {prin("u", U["8"])}


def test_a_changed_permission_list_is_a_new_acl(env):
    fake, c, http = env
    first = c.acl(http, BUDGET, None)
    fake.perms[D1, "01XLSAAAAA"] = {"value": [perm(**ident(user={"id": U["2"]}))]}
    c2, http2 = fresh(fake, http.run.clock)
    second = c2.acl(http2, BUDGET, first.etag)
    assert second.readers == {prin("u", U["2"])} and second.etag != first.etag


# ---- the group closure (X1) ----------------------------------------------------------------------


def test_members_waits_for_the_first_acl_read_so_a_partial_closure_never_replaces_one(env):
    fake, c, http = env
    with pytest.raises(SyncError) as e:
        c.members(http)
    assert e.value.reason == "groups_unknown"
    assert not fake.calls_to(GRAPH, "/v1.0/groups")


def test_members_is_the_flat_closure_of_the_groups_the_acls_name(env):
    fake, c, http = env
    c.acl(http, PLAN, None)
    c.acl(http, BUDGET, None)
    got = SharePoint(CFG).members(http)
    assert got == sorted({(G1, U["6"]), (G1, U["7"]), (G2, U["9"]), (G2, U["6"]), (G3, U["a"])})
    assert {g for g, _ in got} <= {G1, G2, G3}


def test_members_of_a_tenant_with_no_file_at_all_is_empty_once_the_listing_said_so(env):
    fake, c, http = env
    fake.site_gone = True
    c.scopes(http)
    assert SharePoint(CFG).members(http) == []


def test_a_group_that_is_gone_has_no_members_and_a_broken_one_fails_the_whole_closure(env):
    fake, c, http = env
    c.acl(http, PLAN, None)
    del fake.groups[G1]
    assert (G1, U["6"]) not in SharePoint(CFG).members(http)
    fake.status[f"/v1.0/groups/{G2}/transitiveMembers"] = 500
    with pytest.raises(Transient):
        SharePoint(CFG).members(http)


# ---- one item's text -----------------------------------------------------------------------------


def test_a_docx_a_workbook_and_a_text_file_are_read_through_the_download_link(env):
    fake, c, http = env
    for key, want in ((PLAN, "alphaplan"), (BUDGET, "betabudget"), (NOTES, "gammanotes")):
        it = c.text(http, key)
        assert want in it.body and WORD in it.body
        assert (it.key, it.scope, it.kind, it.origin) == (key, key, "file", "member")
        assert it.title == TITLES[key] and it.author == "Alice"
        assert it.url == f"https://{SP}/sites/Eng/Shared%20Documents/{it.title}"
        assert it.updated == "2026-12-01T10:00:00Z"
    dl = fake.calls_to(SP, "/dl/")
    assert len(dl) == 3 and all("authorization" not in x[4] for x in dl)


def test_a_site_page_is_its_text_web_parts_with_the_tags_stripped(env):
    fake, c, http = env
    it = c.text(http, HOME)
    assert it.kind == "page" and it.title == "Welcome to Engineering"
    assert "Our handbook" in it.body and "Deploys happen on Tuesdays." in it.body
    assert "Sidebar contosocorpus note" in it.body
    assert "alert" not in it.body and "<" not in it.body and "Not text" not in it.body
    assert not fake.calls_to(SP, "/dl/")  # a page is not downloaded


def test_the_graph_token_never_reaches_the_download_host(env):
    fake, c, http = env
    c.text(http, PLAN)
    c.text(http, HOME)
    graph_tok = next(t for t in fake.issued if GRAPH in t)
    for _, host, path, _, hdr in fake.calls:
        if host == SP:
            assert graph_tok not in " ".join(hdr.values()), path


def test_a_download_link_on_another_host_is_skipped_and_never_fetched(env):
    fake, c, http = env
    fake.items[D1, "01DOCAAAAA"]["@microsoft.graph.downloadUrl"] = "https://files.evil.test/x?t=1"
    assert c.text(http, PLAN) is None
    assert not [x for x in fake.calls if x[1] == "files.evil.test"]
    fake.items[D1, "01DOCAAAAA"]["@microsoft.graph.downloadUrl"] = None
    assert c.text(http, PLAN) is None


def test_the_author_of_the_last_change_decides_the_origin(env):
    fake, c, http = env
    for who, want in (
        (U["4"], "external"),
        (U["5"], "external"),
        ("nope", "external"),
        (U["2"], "member"),
    ):
        fake.items[D1, "01TXTAAAAA"]["lastModifiedBy"] = {"user": {"id": who}}
        assert c.text(http, NOTES).origin == want
    fake.items[D1, "01TXTAAAAA"]["lastModifiedBy"] = {"application": {"id": "x"}}
    assert c.text(http, NOTES).origin == "external"


def test_what_is_not_mirrored_has_no_text(env):
    fake, c, http = env
    assert c.text(http, item_key(D1, "01PDFAAAAA")) is None  # a type we do not read
    assert c.text(http, item_key(D1, "01FOLDAAAA")) is None  # a folder
    assert c.text(http, "item:b.unknown:01A") is None  # a drive that is not a configured library
    assert c.text(http, "nonsense") is None
    fake.items[D1, "01TXTAAAAA"]["size"] = 4_000_001
    assert c.text(http, NOTES) is None  # over the answer cap
    fake.items[D1, "01TXTAAAAA"]["size"] = "big"
    assert c.text(http, NOTES) is None
    fake.items[D2, "01PAGEAAAA"].pop("sharepointIds")
    assert c.text(http, HOME) is None  # an .aspx file with no page id


def test_an_office_file_that_is_refused_is_skipped_not_an_error(env):
    fake, c, http = env
    fake.bytes["01DOCAAAAA"] = b"this is no zip"
    assert c.text(http, PLAN) is None
    fake.bytes["01DOCAAAAA"] = zipped({"word/document.xml": "<!DOCTYPE x [<!ENTITY a 'b'>]><x/>"})
    assert c.text(http, PLAN) is None


def test_an_aspx_file_that_is_no_site_page_has_no_text(env):
    fake, c, http = env
    real = fake._graph

    def graph(path, q, hdr):
        if path.endswith("/microsoft.graph.sitePage"):
            return 404, {}, b"{}"
        return real(path, q, hdr)

    fake._graph = graph
    assert c.text(http, HOME) is None


def test_an_item_gone_upstream_is_not_found_for_the_framework(env):
    fake, c, http = env
    fake.drop(D1, "01DOCAAAAA")
    with pytest.raises(NotFound):
        c.text(http, PLAN)
