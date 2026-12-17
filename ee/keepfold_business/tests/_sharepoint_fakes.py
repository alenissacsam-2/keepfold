"""Shared fakes and fixtures for the SharePoint connector tests, not collected by pytest."""

from __future__ import annotations

import hashlib
import io
import json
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
    federate,
    local_auth,
    web_auth,
)
from keepfold_business.conn_sharepoint import SharePoint, item_key
from keepfold_business.conn_store import ConnStore
from keepfold_business.web_member import indexes

from keepfold import credstore, seams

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
