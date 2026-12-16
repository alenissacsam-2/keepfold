"""R47 C2: the SharePoint connector, on hand-written fixtures (`tests/fixtures/sharepoint/*.json`,
shapes from Microsoft's Graph and SharePoint REST docs, no recorded data). No network, no real
credential store, no sleep: `FakeMS` is `egress.fetch_raw` for the token endpoint, Graph and the
tenant's SharePoint host (permissions with ETags and 304s, delta pages and links, site groups, the
pre-authenticated download links). The unit tests drive the connector through a real
`conn_sync._Http`; the end-to-end tests run `conn_sync.sync_all` and the member surfaces."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import logging
import re
import zipfile
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlsplit

import conn_kit
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from gate_kit import build_world, caller_of, sign_in_both
from keepfold_business import (
    conn,
    conn_graph,
    conn_sharepoint,
    conn_sync,
    egress,
    federate,
    local_auth,
    web_auth,
)
from keepfold_business.conn_sharepoint import SharePoint, item_key
from keepfold_business.conn_store import ConnStore
from keepfold_business.conn_sync import NotFound, SyncError, Transient
from keepfold_business.web_member import indexes

from keepfold import credstore, seams
from keepfold.vault import VaultError

FIX = Path(__file__).parent / "fixtures" / "sharepoint"
CID = "sp"
TENANT, CLIENT = "11111111-2222-4333-8444-555555555555", "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
SP, GRAPH = "contoso.sharepoint.com", "graph.microsoft.com"
SITE = (
    "contoso.sharepoint.com,30000000-0000-4000-8000-000000000001,"
    "30000000-0000-4000-8000-000000000002"
)
T0 = "2026-12-08T12:00:00Z"
D1, D2 = "b!Aa0-Bb1_Cc2xyz", "b!Site_Pages-0001"
PLAN, BUDGET = item_key(D1, "01DOCAAAAA"), item_key(D1, "01XLSAAAAA")
NOTES, HOME = item_key(D1, "01TXTAAAAA"), item_key(D2, "01PAGEAAAA")
G1, G2, G3 = (f"20000000-0000-4000-8000-00000000000{n}" for n in "123")
U = {n: f"10000000-0000-4000-8000-00000000000{n}" for n in "123456789a"}
PAGE_ID = "40000000-0000-4000-8000-000000000001"
SECRET_DL = "DownloadSecret123"
WORD = "contosocorpus"
TITLES = {
    PLAN: "Plan.docx",
    BUDGET: "Budget.xlsx",
    NOTES: "notes.txt",
    HOME: "Welcome to Engineering",
}


def fx(name: str):
    return json.loads((FIX / f"{name}.json").read_text(encoding="utf-8"))


def prin(tag: str, ext: str) -> str:
    return conn.principal(CID, tag, ext)


def zipped(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for n, t in files.items():
            z.writestr(n, t)
    return buf.getvalue()


def docx(text: str) -> bytes:
    ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    return zipped(
        {
            "word/document.xml": f'<w:document xmlns:w="{ns}"><w:body><w:p><w:r><w:t>'
            f"{text}</w:t></w:r></w:p></w:body></w:document>"
        }
    )


def xlsx(text: str) -> bytes:
    ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    return zipped(
        {
            "xl/sharedStrings.xml": f'<sst xmlns="{ns}"><si><t>{text}</t></si></sst>',
            "xl/worksheets/sheet1.xml": f'<worksheet xmlns="{ns}"><sheetData><row r="1">'
            '<c r="A1" t="s"><v>0</v></c></row></sheetData></worksheet>',
        }
    )


def new_key() -> bytes:
    return rsa.generate_private_key(65537, 2048).private_bytes(
        serialization.Encoding.DER, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )


KEY = new_key()
PUB = serialization.load_der_private_key(KEY, None).public_key()
THUMB_HEX = hashlib.sha256(b"the certificate").hexdigest()
RAW = {
    "tenant": TENANT,
    "client_id": CLIENT,
    "thumbprint": THUMB_HEX,
    "sharepoint_host": SP,
    "sites": [f"{SP}:/sites/Eng"],
}
CFG = conn.check_config("sharepoint", RAW) | {"cid": CID}


def meta(
    drive: str,
    iid: str,
    name: str,
    size: int,
    by: str = U["1"],
    mod: str = "2026-12-01T10:00:00Z",
    **extra,
) -> dict:
    return {
        "id": iid,
        "name": name,
        "size": size,
        "file": {},
        "lastModifiedDateTime": mod,
        "webUrl": f"https://{SP}/sites/Eng/Shared%20Documents/{name}",
        "lastModifiedBy": {"user": {"id": by, "displayName": "Alice"}},
        "@microsoft.graph.downloadUrl": f"https://{SP}/dl/{iid}?tempauth={SECRET_DL}",
        **extra,
    }


class FakeMS:
    """`egress.fetch_raw` for the token endpoint, Graph and SharePoint. `perms`, `items`, `delta`
    and `groups` are what upstream holds (a test edits them); `status` forces a status for a path;
    `calls` records (method, host, path, query, lower-cased headers)."""

    def __init__(self):
        docx_b = docx(f"Plan for the vehicle platform alphaplan {WORD}")
        xlsx_b = xlsx(f"Budget betabudget {WORD}")
        txt_b = f"Notes gammanotes {WORD}".encode()
        self.bytes = {"01DOCAAAAA": docx_b, "01XLSAAAAA": xlsx_b, "01TXTAAAAA": txt_b}
        self.items = {
            (D1, "01DOCAAAAA"): meta(D1, "01DOCAAAAA", "Plan.docx", len(docx_b)),
            (D1, "01XLSAAAAA"): meta(D1, "01XLSAAAAA", "Budget.xlsx", len(xlsx_b)),
            (D1, "01TXTAAAAA"): meta(D1, "01TXTAAAAA", "notes.txt", len(txt_b)),
            (D1, "01PDFAAAAA"): meta(D1, "01PDFAAAAA", "scan.pdf", 9000),
            (D1, "01FOLDAAAA"): {"id": "01FOLDAAAA", "name": "Docs", "folder": {}},
            (D2, "01PAGEAAAA"): meta(
                D2, "01PAGEAAAA", "Home.aspx", 700, sharepointIds={"listItemUniqueId": PAGE_ID}
            ),
        }
        self.perms = {
            (D1, "01DOCAAAAA"): fx("perm_plan"),
            (D1, "01XLSAAAAA"): fx("perm_budget"),
            (D1, "01TXTAAAAA"): fx("perm_notes"),
            (D2, "01PAGEAAAA"): fx("perm_page"),
        }
        self.delta = {
            (D1, ""): fx("delta_1"),
            (D1, "P2"): fx("delta_2"),
            (D1, "D1"): fx("delta_3"),
            (D2, ""): fx("delta_p1"),
        }
        self.groups = {G1: fx("group_g1"), G2: fx("group_g2"), G3: fx("group_g3")}
        self.sg = {"5": fx("sitegroup_5")}
        self.users, self.domains, self.page = fx("users"), fx("domains"), fx("page_home")
        self.status: dict[str, int] = {}
        self.site_gone = False
        self.calls: list[tuple[str, str, str, dict, dict]] = []
        self.issued: list[str] = []
        self.perm_304 = 0
        self.dl_hosts_ok = True

    # -- editing upstream

    def drop(self, drive: str, iid: str) -> None:
        """An item is gone upstream: from every listing, and a read of it answers 404."""
        self.items.pop((drive, iid), None)
        for body in self.delta.values():
            body["value"] = [
                v for v in body.get("value", []) if v.get("id") != iid or "deleted" in v
            ]

    def calls_to(self, host=None, prefix=""):
        return [c for c in self.calls if (host is None or c[1] == host) and c[2].startswith(prefix)]

    def n_perm_calls(self):
        return len([c for c in self.calls if c[2].endswith("/permissions")])

    # -- the wire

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
        u = urlsplit(url)
        assert u.scheme == "https" and u.hostname in hosts, "a host the kind did not list"
        path, q = unquote(u.path), dict(parse_qsl(u.query))
        hdr = {k.lower(): v for k, v in (headers or {}).items()}
        self.calls.append((method, u.hostname, path, q, hdr))
        if st := self.status.get(path):
            return st, {}, b"upstream said " + SECRET_DL.encode()
        if method == "POST":
            return self._token(url, u, body)
        if u.hostname == SP:
            return self._sp(path, hdr)
        assert u.hostname == GRAPH, u.hostname
        assert hdr.get("authorization", "").startswith("Bearer tok-" + GRAPH + "-")
        return self._graph(path, q, hdr)

    def _token(self, url, u, body):
        form = dict(parse_qsl(body.decode()))
        jwt.decode(
            form["client_assertion"],
            PUB,
            algorithms=["PS256"],
            audience=url.split("?")[0],
            options={"verify_exp": False, "verify_nbf": False, "verify_iat": False},
        )
        host = urlsplit(form["scope"]).hostname
        tok = f"tok-{host}-{len(self.issued) + 1}"
        self.issued.append(tok)
        return (
            200,
            {},
            json.dumps({"token_type": "Bearer", "expires_in": 3599, "access_token": tok}).encode(),
        )

    def _sp(self, path, hdr):
        if m := re.fullmatch(r"/dl/(\w+)", path):
            assert "authorization" not in hdr, "the download link needs no token"
            data = self.bytes.get(m[1])
            return (200, {}, data) if data is not None else (404, {}, b"{}")
        if m := re.fullmatch(r"/sites/Eng/_api/web/sitegroups/getbyid\((\d+)\)/users", path):
            assert hdr["authorization"].startswith("Bearer tok-" + SP + "-")
            return self._ok(self.sg[m[1]]) if m[1] in self.sg else (404, {}, b"{}")
        return 404, {}, b"{}"

    @staticmethod
    def _ok(obj):
        return 200, {}, json.dumps(obj).encode()

    def _graph(self, path, q, hdr):
        if path == f"/v1.0/sites/{SP}:/sites/Eng":
            return (404, {}, b"{}") if self.site_gone else self._ok(fx("site"))
        if path == f"/v1.0/sites/{SITE}/drives":
            return self._ok(fx("drives"))
        if m := re.fullmatch(r"/v1.0/drives/([^/]+)/root/delta", path):
            tok = q.get("token", "")
            body = self.delta.get((m[1], tok))
            if body is None and tok and m[1] in (D1, D2):  # a link already walked: nothing new
                body = {
                    "value": [],
                    "@odata.deltaLink": f"https://{GRAPH}/v1.0/drives/{m[1]}/root/delta?token={tok}",
                }
            return self._ok(body) if body is not None else (404, {}, b"{}")
        if m := re.fullmatch(r"/v1.0/drives/([^/]+)/items/([^/]+)/permissions", path):
            if (m[1], m[2]) not in self.perms:
                return 404, {}, b"{}"
            raw = json.dumps(self.perms[m[1], m[2]]).encode()
            etag = 'W/"' + hashlib.sha1(raw).hexdigest()[:12] + '"'
            if hdr.get("if-none-match") == etag:
                self.perm_304 += 1
                return 304, {"etag": etag}, b""
            return 200, {"etag": etag}, raw
        if m := re.fullmatch(r"/v1.0/drives/([^/]+)/items/([^/]+)", path):
            it = self.items.get((m[1], m[2]))
            return self._ok(it) if it is not None else (404, {}, b"{}")
        if path == f"/v1.0/sites/{SITE}/pages/{PAGE_ID}/microsoft.graph.sitePage":
            return self._ok(self.page)
        if path == "/v1.0/users":
            return self._ok(self.users)
        if path == "/v1.0/domains":
            return self._ok(self.domains)
        if m := re.fullmatch(r"/v1.0/groups/([^/]+)/transitiveMembers", path):
            return self._ok(self.groups[m[1]]) if m[1] in self.groups else (404, {}, b"{}")
        return 404, {}, b"{}"


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    conn_graph._TOKENS.clear()
    conn_graph._SNAPSHOTS.clear()
    conn_sharepoint._PERMS.clear()
    conn_sharepoint._EMPTY.clear()
    conn_sync._WAKE.clear()
    monkeypatch.setattr(conn_graph, "_utcnow", clock := conn_kit.Clock(T0))
    conn_kit.use_fake_creds()
    yield clock
    credstore.use(None)


@pytest.fixture
def clock(_clean):
    return _clean


def run_http(fake: FakeMS, c: SharePoint, clock, *, secret=KEY):
    """What the framework does at the top of a turn: a real `_Http`, then the kind's auth hook."""
    r = conn_sync._Run(
        None,
        CID,
        None,
        conn.settings({}),
        clock=clock,
        mono=lambda: 0.0,
        turn_s=20.0,
        suppressed=set(),
    )
    http = conn_sync._Http(r, c.hosts(), fake, True, lambda url: True)
    r.http = http
    http.auth = c.auth(secret, http)
    return http


@pytest.fixture
def env(clock):
    fake, c = FakeMS(), SharePoint(CFG)
    return fake, c, run_http(fake, c, clock)


def fresh(fake, clock) -> tuple[SharePoint, object]:
    """A new connector object and `_Http` on the same fake: the next turn (a kind is made anew)."""
    c = SharePoint(CFG)
    return c, run_http(fake, c, clock)


def readers_of(c: SharePoint, http, scope: str, etag=None) -> frozenset[str]:
    return c.acl(http, scope, etag).readers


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


# ---- who may read: every row of the plan's table -------------------------------------------------


def perm(roles=("read",), **kw) -> dict:
    return {"id": "p", **({"roles": list(roles)} if roles is not None else {}), **kw}


def ident(**kw) -> dict:
    return {"grantedToV2": kw}


ROWS = {
    "user": (perm(**ident(user={"id": U["1"]})), {prin("u", U["1"])}),
    "user id upper case": (perm(**ident(user={"id": U["1"].upper()})), {prin("u", U["1"])}),
    "group": (perm(**ident(group={"id": G1})), {prin("g", G1)}),
    "site group": (
        perm(**ident(siteGroup={"id": "5"})),
        {prin("u", U["8"]), prin("g", G2), prin("g", G3)},
    ),
    "link to named people": (
        perm(
            link={"scope": "users"},
            grantedToIdentitiesV2=[{"user": {"id": U["2"]}}, {"group": {"id": G3}}],
        ),
        {prin("u", U["2"]), prin("g", G3)},
    ),
    "organization link": (
        perm(link={"scope": "organization"}, grantedToIdentitiesV2=[{"user": {"id": U["3"]}}]),
        set(),
    ),
    "anonymous link": (perm(link={"scope": "anonymous"}), set()),
    "a link with no scope": (
        perm(link={}, grantedToIdentitiesV2=[{"user": {"id": U["3"]}}]),
        set(),
    ),
    "everyone except external users (a group)": (
        perm(**ident(group={"id": f"spo-grid-all-users/{TENANT}"})),
        set(),
    ),
    "everyone (a claim)": (perm(**ident(siteUser={"loginName": "c:0(.s|true"})), set()),
    "a guest": (perm(**ident(user={"id": U["4"]})), set()),
    "a disabled user": (perm(**ident(user={"id": U["5"]})), set()),
    "limited access is no right to read": (
        perm(("sp.limited access",), **ident(user={"id": U["1"]})),
        set(),
    ),
    "no roles": (perm(None, **ident(user={"id": U["1"]})), set()),
    "empty roles": (perm((), **ident(user={"id": U["1"]})), set()),
    "an sp read role": (perm(("SP.Read",), **ident(user={"id": U["1"]})), {prin("u", U["1"])}),
    "an application": (perm(**ident(application={"id": U["1"]})), set()),
    "an id that is no guid": (perm(**ident(user={"id": "alice"})), set()),
}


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


# ---- changes: delta, deletions, 410 --------------------------------------------------------------


def round_(c: SharePoint, http, cursor=None, limit=50, calls=40):
    out, n = [], 0
    while n < calls:
        got, cursor, more = c.changes(http, cursor, limit)
        out += got
        n += 1
        if not more:
            return out, cursor, n
    raise AssertionError("no end")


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


# ---- end to end through the sync job -------------------------------------------------------------


class World:
    """`conn_sync.sync_all` with the fake Microsoft as `fetch`, a fake clock and credential."""

    def __init__(self, root, clock, store):
        self.root, self.clock, self.fake, self.team = root, clock, FakeMS(), store
        self.team.connectors_add(
            CID, "sharepoint", conn.check_config("sharepoint", RAW), ["*"], "t"
        )
        credstore.put(conn.cred_name(CID), KEY)

    def sync(self):
        return conn_sync.sync_all(
            self.root, clock=self.clock, rng=lambda: 1.0, fetch=self.fake
        ).get(CID)

    def settle(self):
        """The first turn learns the groups its ACL pass reads; `members` waits one back-off."""
        first = self.sync()
        assert first["error"] == "groups_unknown" and first["items"] == 4
        self.clock.advance(seconds=31)
        second = self.sync()
        assert second["error"] == "none"
        return second

    def reader(self):
        return ConnStore.reader(self.root, CID, "sharepoint", self.clock)

    def readers(self, key) -> set[str]:
        s = self.reader()
        try:
            return {
                r[0]
                for r in s._q(
                    "SELECT principal FROM readers r JOIN scopes s ON "
                    "s.acl = r.acl WHERE s.ext = ?",
                    (key,),
                )
            }
        finally:
            s.close()

    def stored(self) -> set[str]:
        s = self.reader()
        try:
            return {r[0] for r in s._q("SELECT ext FROM items")}
        finally:
            s.close()


@pytest.fixture
def gate(team_root, team_cfg, https_app, monkeypatch, clock):
    monkeypatch.setattr(web_auth, "limiter", local_auth.Limiter(limit=10_000))
    w = sign_in_both(build_world(team_root, team_cfg, https_app))
    world = World(w.root, clock, w.store)
    monkeypatch.setattr(federate, "_now", world.clock)  # the stale bound runs on the fake clock
    # a is Alice, b is Frank (in two Entra groups), admin is Hank (in the site group), nobody maps
    # to Jules, Iris or the guest
    for ext, who in ((U["1"], "a"), (U["6"], "b"), (U["8"], "admin")):
        w.store.conn_ids_set(CID, ext, w.ids[who], "admin", "t")
    world.settle()
    return w, world


def run(w, who, fn, *a, **kw):
    p = caller_of(w, who)
    with seams.acting_as(p):
        return fn(p.view, indexes(w.root), *a, **kw)


def titles(w, who) -> set[str]:
    return {h["title"] for h in run(w, who, federate.find, WORD)}


def ref_of(world, key) -> str:
    s = world.reader()
    try:
        return conn.make_ref(CID, dict(s._q("SELECT ext, iid FROM items"))[key])
    finally:
        s.close()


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
