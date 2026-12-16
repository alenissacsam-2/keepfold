"""R47 C1: the Google Drive connector (`conn_gdrive`), on hand-written fixtures
(`tests/fixtures/gdrive/*.json`, shapes taken from Google's docs, no recorded data). No network, no
real credential store, no sleep: `FakeDrive` is `egress.fetch_raw` for the token endpoint, the Drive
API and the Directory, and the connector runs under the real `conn_sync._Http` (status typing, the
X2 hook, `auth=False`) with an injected clock. The unit tests drive the connector through `Unit`;
the end-to-end tests run `conn_sync.sync_all` and the member surfaces (the store search, and
`federate.find` / `federate.read` for paired askers)."""

from __future__ import annotations

import copy
import io
import json
import logging
import time
import zipfile
from datetime import timedelta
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
    conn_gdrive,
    conn_google,
    conn_ids,
    conn_sync,
    egress,
    federate,
    local_auth,
    web_auth,
)
from keepfold_business.conn_gdrive import Drive
from keepfold_business.conn_store import ConnStore
from keepfold_business.conn_sync import Denied, NotFound, RateLimited, Transient
from keepfold_business.store import Store
from keepfold_business.web_member import indexes

from keepfold import credstore, seams
from keepfold.vault import VaultError

FIX = Path(__file__).parent / "fixtures" / "gdrive"
CID = "gd"
DRV, OTHER = "0ASharedDrive01", "0AOtherDrive002"
ACCOUNT = {
    "client_email": "keepfold@proj-1.iam.gserviceaccount.com",
    "key_id": "0123456789abcdef",
    "admin": "Manager@Firm.Test",
}
CFG = {**ACCOUNT, "drives": [DRV]}
ADMIN = "manager@firm.test"
T0 = "2026-12-10T12:00:00Z"
READ_SCOPES = {conn_google.DRIVE_READ, *conn_google.DIRECTORY_SCOPES}
MIN = timedelta(minutes=1)
HOSTS = {"oauth2.googleapis.com", "admin.googleapis.com", "www.googleapis.com"}

# the files that become scopes (and the one whose export Drive refuses)
MIRRORED = {
    "doc-budget",
    "doc-huge",
    "doc-plan",
    "docx-memo",
    "md-readme",
    "sheet-kpi",
    "txt-notes",
}
STORED = MIRRORED - {"doc-huge"}  # doc-huge has a scope but no text: its export is refused


def u(n: str) -> str:
    return conn.principal(CID, "u", n)


def fx(name: str):
    return json.loads((FIX / f"{name}.json").read_text(encoding="utf-8"))


def raw_fx(name: str) -> bytes:
    return (FIX / f"{name}.json").read_bytes()


def der(k) -> bytes:
    return k.private_bytes(
        serialization.Encoding.DER, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )


KEY = rsa.generate_private_key(65537, 2048)
SECRET, PUB = der(KEY), KEY.public_key()


def docx(text: str, doctype: bool = False) -> bytes:
    head = '<!DOCTYPE d [<!ENTITY x "y">]>' if doctype else ""
    body = (
        f'{head}<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/'
        f'main"><w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>'
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", body)
    return buf.getvalue()


class FakeDrive:
    """`fetch_raw` for oauth2, admin and www.googleapis.com. It checks each assertion against the
    service account's public key, hands out numbered tokens and accepts only those. `force` maps a
    path to `(status, body)` (or an exception to raise); `page` splits lists; `changes` is the log
    `changes.list` replays (the page token is an index into it)."""

    def __init__(self, clock):
        self.clock = clock
        self.files = {f["id"]: f for f in copy.deepcopy(fx("files"))}
        self.perms = copy.deepcopy(fx("permissions"))
        self.content = {k: v.encode() for k, v in fx("content").items()}
        self.content["docx-memo"] = docx("Memo corpus with the memoword inside.")
        self.users, self.groups = fx("users"), fx("groups")
        self.domains, self.members = fx("domains"), fx("members")
        self.log: list[dict] = []
        # Drive refuses to export one big Doc (403 exportSizeLimitExceeded)
        self.force: dict[str, object] = {
            "/drive/v3/files/doc-huge/export": (403, raw_fx("error_export_too_large"))
        }
        self.page = 0
        self.list_fail_at: int | None = None  # the nth `files.list` call answers 500
        self.n_lists = 0
        self.issued: dict[str, dict] = {}
        self.calls: list[tuple] = []  # (time, method, path, query)

    # -- the world, as an upstream user would change it

    def _now(self) -> str:
        return self.clock().strftime("%Y-%m-%dT%H:%M:%S.000Z")

    def _log(self, fid: str, removed: bool = False) -> None:
        row = {"changeType": "file", "fileId": fid, "removed": removed}
        if not removed:
            row["file"] = copy.deepcopy(self.files[fid])
        self.log.append(row)

    def add(self, fid: str, text: str | None = None, perms=(), **fields) -> None:
        self.files[fid] = {
            "id": fid,
            "name": fid,
            "mimeType": "text/plain",
            "size": "10",
            "parents": [DRV],
            "driveId": DRV,
            "trashed": False,
            "createdTime": self._now(),
            "modifiedTime": self._now(),
            **fields,
        }
        self.perms[fid] = list(perms)
        if text is not None:
            self.content[fid] = text.encode()
        self._log(fid)

    def edit(self, fid: str, text: str | None = None, **fields) -> None:
        self.files[fid].update(modifiedTime=self._now(), **fields)
        if text is not None:
            self.content[fid] = text.encode()
        self._log(fid)

    def trash(self, fid: str) -> None:
        self.files[fid]["trashed"] = True
        self._log(fid)

    def remove(self, fid: str, log: bool = True) -> None:
        del self.files[fid]
        if log:
            self.log.append({"changeType": "file", "fileId": fid, "removed": True})

    def paths(self, prefix: str = "") -> list[str]:
        return [p for _, _, p, _ in self.calls if p.startswith(prefix)]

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
        assert u.scheme == "https" and u.hostname in HOSTS and u.hostname in hosts, url
        q, hdr = dict(parse_qsl(u.query)), {k.lower(): v for k, v in (headers or {}).items()}
        path = unquote(u.path)
        self.calls.append((self.clock(), method, path, q))
        if path == "/token":
            return self._token(method, body)
        tok = hdr.get("authorization", "").removeprefix("Bearer ")
        if tok not in self.issued:
            return 401, {}, b"{}"
        media = "?alt=media" if q.get("alt") == "media" else ""  # a force can name the download
        if (f := self.force.get(path + media)) is not None:
            if isinstance(f, Exception):
                raise f
            return f[0], {}, f[1]
        status, h, out = self._route(path, q, u.hostname)
        if len(out) > max_bytes:
            raise egress.EgressError("too_large")
        return status, h, out

    def _token(self, method, body):
        assert method == "POST"
        form = dict(parse_qsl(body.decode()))
        signed = form["assertion"]
        claims = jwt.decode(
            signed,
            PUB,
            algorithms=["RS256"],
            audience=conn_google.TOKEN_URL,
            options={"verify_exp": False, "verify_iat": False},
        )
        out = dict(fx("token"))
        out["access_token"] += f"{len(self.issued) + 1:03d}"
        self.issued[out["access_token"]] = claims
        return 200, {}, json.dumps(out).encode()

    @staticmethod
    def _j(d, status=200):
        return status, {}, json.dumps(d).encode()

    def _paged(self, rows, key, q, extra=None):
        size = self.page or len(rows) or 1
        off = int(q.get("pageToken", 0))
        out = {key: rows[off : off + size], **(extra or {})}
        if off + size < len(rows):
            out["nextPageToken"] = str(off + size)
        return self._j(out)

    def _route(self, path, q, host):
        if host == "admin.googleapis.com":
            return self._directory(path, q)
        assert host == "www.googleapis.com" and path.startswith("/drive/v3/"), path
        d = path.removeprefix("/drive/v3/")
        if d == "files":
            return self._files_list(q)
        if d == "changes/startPageToken":
            assert q["driveId"] in (DRV, OTHER) and q["supportsAllDrives"] == "true"
            return self._j({"startPageToken": str(len(self.log))})
        if d == "changes":
            return self._changes(q)
        fid, _, rest = d.removeprefix("files/").partition("/")
        f = self.files.get(fid)
        if f is None:
            return 404, {}, b"{}"
        if rest == "permissions":
            assert q["supportsAllDrives"] == "true"
            assert q["includePermissionsForView"] == "published"
            assert "fields" in q
            return self._paged(self.perms.get(fid, []), "permissions", q)
        if rest == "export":
            assert q["mimeType"] == conn_gdrive.EXPORT[f["mimeType"]]
            return 200, {}, self.content[fid]
        assert rest == ""
        if q.get("alt") == "media":
            assert q["supportsAllDrives"] == "true"
            return 200, {}, self.content[fid]
        assert "fields" in q
        return self._j(f)

    def _files_list(self, q):
        self.n_lists += 1
        assert q["corpora"] == "drive" and q["q"] == "trashed = false" and "fields" in q
        assert q["supportsAllDrives"] == q["includeItemsFromAllDrives"] == "true"
        if self.n_lists == self.list_fail_at:
            return 500, {}, b"{}"
        rows = [f for f in self.files.values() if f["driveId"] == q["driveId"] and not f["trashed"]]
        return self._paged(sorted(rows, key=lambda f: f["id"]), "files", q)

    def _changes(self, q):
        assert q["includeRemoved"] == "true" and q["supportsAllDrives"] == "true"
        tok = q["pageToken"]
        if not tok.isdigit() or int(tok) > len(self.log):
            return 400, {}, raw_fx("error_bad_token")
        i, n = int(tok), int(q["pageSize"])
        rows = self.log[i : i + n]
        if i + n < len(self.log):
            return self._j({"changes": rows, "nextPageToken": str(i + n)})
        return self._j({"changes": rows, "newStartPageToken": str(len(self.log))})

    def _directory(self, path, q):
        d = path.removeprefix("/admin/directory/v1/")
        if d == "users":
            return self._j(self.users)
        if d == "groups":
            return self._j(self.groups)
        if d.startswith("customer/") and d.endswith("/domains"):
            return self._j(self.domains)
        assert d.startswith("groups/") and d.endswith("/members"), path
        gid = d.split("/")[1]
        if gid not in self.members:
            return 404, {}, b"{}"
        return self._j({"members": self.members[gid]})


# ---- harness -------------------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    conn_google._TOKENS.clear()
    conn_google._SNAPS.clear()
    conn_sync._WAKE.clear()
    real = time.sleep

    def sleep(*a):  # a connector or the job never sleeps (the vault index may, elsewhere)
        import sys

        if sys._getframe(1).f_globals["__name__"].startswith("keepfold_business.conn"):
            raise AssertionError("sleep")
        real(*a)

    monkeypatch.setattr(time, "sleep", sleep)
    creds = conn_kit.use_fake_creds()
    yield creds
    credstore.use(None)


def make(**over) -> Drive:
    return Drive(conn.check_config("gdrive", {**CFG, **over}) | {"cid": CID})


class Unit:
    """A real `_Http` over the fake, a fake clock and a `Drive` as `make` would build it."""

    def __init__(self, monkeypatch, fake=None, **over):
        self.clock = conn_kit.Clock(T0)
        self.fake = fake or FakeDrive(self.clock)
        monkeypatch.setattr(conn_google, "_utcnow", self.clock)
        run = conn_sync._Run(
            None,
            CID,
            None,
            conn.settings({}),
            clock=self.clock,
            mono=lambda: 0.0,
            turn_s=20.0,
            suppressed=set(),
        )
        self.http = conn_sync._Http(run, make().hosts(), self.fake, True, lambda url: True)
        self.c = make(**over)
        self.http.auth = self.c.auth(SECRET, self.http)
        self.http.limited = self.c.limited
        run.http = self.http

    def sweep(self, cursor=None, limit=50, rounds=60):
        """Run `changes` until it says no more: (all changes, last cursor)."""
        out = []
        for _ in range(rounds):
            got, cursor, more = self.c.changes(self.http, cursor, limit)
            out += got
            if not more:
                return out, cursor
        raise AssertionError("no end")

    def fresh(self, **over) -> Drive:
        """A new turn: the connector's per-turn memos are empty (`make` runs every turn)."""
        self.c = make(**over)
        self.c.auth(SECRET, self.http)
        return self.c


@pytest.fixture
def un(monkeypatch):
    return Unit(monkeypatch)


def keys(changes, deleted=False):
    return {c.key for c in changes if c.deleted is deleted}


# ---- config and registration --------------------------------------------------------------------


def test_config_is_cleaned_and_defaults():
    got = conn.check_config("gdrive", {**CFG, "drives": [DRV, OTHER, DRV]})
    assert got == {
        "client_email": ACCOUNT["client_email"],
        "key_id": ACCOUNT["key_id"],
        "admin": ADMIN,
        "customer": "my_customer",
        "drives": sorted({DRV, OTHER}),
        "max_files": 5000,
    }
    assert conn.check_config("gdrive", {**CFG, "max_files": 7})["max_files"] == 7
    k = conn.find_kind("gdrive")
    assert k is not None and k.email_verified and not k.defaults


@pytest.mark.parametrize(
    "over",
    [
        {"drives": []},
        {"drives": "x"},
        {"drives": [5]},
        {"drives": ["short"]},
        {"drives": ["has space in it"]},
        {"drives": [f"0Adrive{i:05d}" for i in range(51)]},
        {"max_files": 0},
        {"max_files": 5001},
        {"max_files": True},
        {"max_files": "9"},
        {"client_email": "x@gmail.com"},
        {"admin": ""},
        {"key_id": "bad"},
        {"typo": 1},
        {"host": "x"},
    ],
)
def test_config_refuses_every_bad_value(over):
    with pytest.raises(ValueError):
        conn.check_config("gdrive", {**CFG, **over})


@pytest.mark.parametrize("missing", ["drives", "client_email", "key_id", "admin"])
def test_config_needs_the_required_keys(missing):
    with pytest.raises(ValueError):
        conn.check_config("gdrive", {k: v for k, v in CFG.items() if k != missing})


def test_the_kind_names_its_three_hosts_and_nothing_else():
    assert set(make().hosts()) == HOSTS and all(h.endswith(".googleapis.com") for h in HOSTS)


# ---- scopes: which files are mirrored -----------------------------------------------------------


def test_scopes_are_the_mirrorable_files_of_the_listed_drives_and_never_public(un):
    got = un.c.scopes(un.http)
    assert {s for s, _ in got} == {f"file:{f}" for f in MIRRORED} and not any(p for _, p in got)
    # not mirrored: a folder, a pdf, a file over 4 MB, a trashed file, another drive's file, a file
    # under a limited-access folder, and a file whose folder chain cannot be read
    assert all(not s.startswith("file:fold") for s, _ in got)
    assert {f for f in un.fake.files} - MIRRORED == {
        "fold-open",
        "fold-limited",
        "pdf-spec",
        "txt-secret",
        "doc-orphan",
        "big-bin",
        "doc-trashed",
        "doc-elsewhere",
    }


def test_a_chain_gap_is_filled_by_files_get_and_a_missing_folder_hides_the_file(un):
    un.c.scopes(un.http)
    asked = [p for p in un.fake.paths("/drive/v3/files/")]
    assert "/drive/v3/files/fold-missing" in asked  # the orphan's parent: asked, answered 404
    assert "doc-orphan" not in {r["id"] for r in un.c._list}


def test_the_listing_follows_pages_and_a_page_that_fails_gives_no_listing(un):
    un.fake.page = 3
    assert len(un.c.scopes(un.http)) == len(MIRRORED)
    assert un.fake.n_lists >= 4
    for at in (1, 2, 3):
        c = un.fresh()
        un.fake.n_lists, un.fake.list_fail_at = 0, at
        with pytest.raises(Transient):
            c.scopes(un.http)  # nothing of a part of the listing is returned


def test_max_files_keeps_the_oldest_so_a_new_file_never_displaces_one(monkeypatch):
    un = Unit(monkeypatch, max_files=3)
    first = {s for s, _ in un.c.scopes(un.http)}
    assert first == {"file:doc-plan", "file:doc-budget", "file:sheet-kpi"}  # oldest three
    un.fake.add("zzz-new", text="x corpus", perms=[])
    assert {s for s, _ in un.fresh(max_files=3).scopes(un.http)} == first


def test_a_file_moved_under_a_limited_folder_or_a_folder_made_limited_leaves_the_listing(un):
    un.fake.files["doc-plan"]["parents"] = ["fold-limited"]
    assert "file:doc-plan" not in {s for s, _ in un.c.scopes(un.http)}
    un.fake.files["doc-plan"]["parents"] = ["fold-open"]
    un.fake.files["fold-open"]["inheritedPermissionsDisabled"] = True
    got = {s for s, _ in un.fresh().scopes(un.http)}
    assert got == {
        f"file:{f}" for f in ("doc-budget", "doc-huge", "docx-memo", "sheet-kpi", "txt-notes")
    }  # doc-plan and md-readme sat under it


def test_a_file_that_is_itself_limited_and_a_looping_chain_are_not_mirrored(un):
    un.fake.files["txt-notes"]["inheritedPermissionsDisabled"] = True
    un.fake.files["fold-a"] = {
        "id": "fold-a",
        "name": "a",
        "mimeType": conn_gdrive.FOLDER,
        "parents": ["fold-b"],
        "driveId": DRV,
        "trashed": False,
    }
    un.fake.files["fold-b"] = {**un.fake.files["fold-a"], "id": "fold-b", "parents": ["fold-a"]}
    un.fake.add("in-loop", text="x", parents=["fold-a"])
    got = {s for s, _ in un.c.scopes(un.http)}
    assert "file:txt-notes" not in got and "file:in-loop" not in got and len(got) == 6


def test_keys_of_a_scope_is_its_own_key_while_the_file_is_listed(un):
    assert un.c.keys(un.http, "file:doc-plan") == ["file:doc-plan"]
    un.fake.remove("doc-plan", log=False)
    assert un.fresh().keys(un.http, "file:doc-plan") == []
    with pytest.raises(NotFound):
        un.c.keys(un.http, "repo:1")


# ---- the ACL: every permission row of the plan's table ------------------------------------------


def perm(typ, **kw):
    return {"id": "px", "type": typ, "role": "reader", **kw}


ROWS = [
    (perm("user", emailAddress="a@firm.test"), {u("1001")}),
    (perm("user", emailAddress="A@FIRM.Test"), {u("1001")}),
    (perm("user", emailAddress="a@firm.test", role="organizer"), {u("1001")}),
    (perm("user", emailAddress="outsider@gmail.com"), set()),  # not in the Directory
    (perm("user", emailAddress="c@firm.test"), set()),  # suspended
    (perm("user", emailAddress="a@firm.test", deleted=True), set()),
    (perm("user", emailAddress="a@firm.test", view="metadata"), set()),
    (perm("user", emailAddress="a@firm.test", view="published"), set()),
    (perm("user", emailAddress="a@firm.test", role="none"), set()),
    ({"id": "px", "type": "user", "emailAddress": "a@firm.test"}, set()),  # no role
    (perm("user"), set()),
    (perm("group", emailAddress="eng@firm.test"), {conn.principal(CID, "g", "g-eng")}),
    (perm("group", emailAddress="nobody@firm.test"), set()),
    (
        perm("domain", domain="firm.test", allowFileDiscovery=True),
        {conn.principal(CID, "d", "firm.test")},
    ),
    (perm("domain", domain="firm.test", allowFileDiscovery=False), set()),  # link only
    (perm("domain", domain="firm.test"), set()),
    (perm("domain", domain="firm.test", allowFileDiscovery=True, view="published"), set()),
    (perm("domain", domain="pending.example", allowFileDiscovery=True), set()),  # unverified
    (perm("domain", domain="acme.audience.googledomains.com", allowFileDiscovery=True), set()),
    (perm("anyone", allowFileDiscovery=True), set()),
    (perm("anyone", allowFileDiscovery=False), set()),
    (perm("anyone", view="published", allowFileDiscovery=True), set()),
    (perm("serviceaccount", emailAddress="a@firm.test"), set()),
]


@pytest.mark.parametrize(("p", "want"), ROWS)
def test_each_permission_row_grants_what_the_plan_says(un, p, want):
    un.fake.perms["doc-plan"] = [p]
    a = un.c.acl(un.http, "file:doc-plan", None)
    assert a.readers == frozenset(want) and a.public is False and "*" not in a.readers


def test_a_real_file_unites_its_permissions_and_inheritance_is_not_special(un):
    assert un.c.acl(un.http, "file:doc-plan", None).readers == {
        u("1001"),
        conn.principal(CID, "g", "g-eng"),
    }
    assert un.c.acl(un.http, "file:txt-notes", None).readers == {u("1002")}  # nothing else grants
    assert un.c.acl(un.http, "file:sheet-kpi", None).readers == {
        conn.principal(CID, "d", "firm.test")
    }
    assert un.c.acl(un.http, "file:doc-budget", None).readers == {u("1001")}  # case folded


def test_an_unchanged_acl_is_unchanged_and_a_changed_one_has_a_new_etag(un):
    a = un.c.acl(un.http, "file:doc-plan", None)
    with pytest.raises(conn.Unchanged):
        un.c.acl(un.http, "file:doc-plan", a.etag)
    un.fake.perms["doc-plan"].append(perm("user", emailAddress="b@firm.test"))
    b = un.c.acl(un.http, "file:doc-plan", a.etag)
    assert b.etag != a.etag and u("1002") in b.readers


def test_a_permission_list_that_cannot_be_read_whole_raises_never_a_part(un):
    un.fake.perms["doc-plan"] = [perm("user", emailAddress="a@firm.test")] * 3
    un.fake.page = 2
    un.fake.force["/drive/v3/files/doc-plan/permissions"] = (500, b"{}")
    with pytest.raises(Transient):
        un.c.acl(un.http, "file:doc-plan", None)
    un.fake.force.clear()
    assert un.c.acl(un.http, "file:doc-plan", None).readers == {u("1001")}


@pytest.mark.parametrize("scope", ["", "x", "repo:1", "file:", "file:a b", "file:../x"])
def test_acl_of_a_bad_scope_is_gone(un, scope):
    with pytest.raises(NotFound):
        un.c.acl(un.http, scope, None)


def test_acl_of_a_file_gone_upstream_is_gone_for_the_framework(un):
    un.fake.remove("doc-plan", log=False)
    with pytest.raises(NotFound):
        un.c.acl(un.http, "file:doc-plan", None)


def test_members_and_identities_come_from_the_directory(un):
    assert sorted(un.c.members(un.http)) == [
        ("g-eng", "1002"),
        ("g-eng", "1004"),
        ("g-plat", "1004"),
    ]
    got = un.c.identities(un.http)
    assert got == [
        ("1001", "email", "a@firm.test"),
        ("1002", "email", "b@firm.test"),
        ("1004", "email", "d@firm.test"),
    ]  # not c (suspended), not e (unverified)


# ---- rate limits and refusals -------------------------------------------------------------------


def test_a_403_rate_limit_body_is_a_pause_and_a_real_403_is_a_refusal(un):
    un.fake.force["/drive/v3/files/doc-plan/permissions"] = (403, raw_fx("error_rate_limit"))
    with pytest.raises(RateLimited):
        un.c.acl(un.http, "file:doc-plan", None)
    un.fake.force["/drive/v3/files/doc-plan/permissions"] = (403, raw_fx("error_permission"))
    with pytest.raises(Denied):
        un.c.acl(un.http, "file:doc-plan", None)


# ---- tokens --------------------------------------------------------------------------------------


def test_every_token_is_read_only_for_the_delegated_manager(un):
    un.c.scopes(un.http)
    un.c.acl(un.http, "file:doc-plan", None)
    un.c.text(un.http, "file:doc-plan")
    un.c.members(un.http)
    assert un.fake.issued
    for claims in un.fake.issued.values():
        assert claims["sub"] == ADMIN and set(claims["scope"].split()) <= READ_SCOPES
        assert not any(
            s.endswith(("drive", "drive.file", "gmail.settings.basic"))
            for s in claims["scope"].split()
        )
    assert {m for _, m, _, _ in un.fake.calls} == {"GET", "POST"}
    assert all(m == "GET" for _, m, p, _ in un.fake.calls if p != "/token")


# ---- changes: the first listing, the tail, deletions --------------------------------------------


def test_the_first_sweep_lists_every_file_then_the_tail_sees_only_what_changed(un):
    first, cur = un.sweep()
    assert keys(first) == {f"file:{f}" for f in MIRRORED} and not keys(first, True)
    again, cur = un.sweep(cur)
    assert again == []
    un.fake.edit("doc-plan", text="Release plan corpus: newplanword.")
    got, cur = un.sweep(cur)
    assert [c.key for c in got] == ["file:doc-plan"] and not got[0].deleted
    assert got[0].updated.startswith("2026-12-10T12:00:00")
    assert un.c.text(un.http, "file:doc-plan").body.endswith("newplanword.")


def test_a_small_page_pages_by_file_id_and_a_delete_in_between_loses_no_file(un):
    got, cur = un.c.changes(un.http, None, 3)[:2]
    assert got == []  # the start token first
    out = []
    got, cur, more = un.c.changes(un.http, cur, 3)
    out += got
    assert more and len(got) == 3
    un.fake.remove("doc-budget", log=False)  # an earlier id disappears: a keyset still moves on
    un.fake.add("aaa-early", text="x")  # and an even earlier one appears (the tail replays it)
    un.c = un.fresh()
    while more:
        got, cur, more = un.c.changes(un.http, cur, 3)
        out += got
    assert keys(out) >= {f"file:{f}" for f in MIRRORED - {"doc-budget"}}
    tail, cur = un.sweep(cur)  # the new early id is not after the keyset: the tail replays it
    assert "file:aaa-early" in keys(tail)


def test_a_change_between_the_start_token_and_the_listing_is_replayed(un):
    _, cur, _ = un.c.changes(un.http, None, 50)  # the start token is taken here
    un.fake.edit("txt-notes", text="edited notesword")
    got, cur = un.sweep(cur)
    assert "file:txt-notes" in keys(got)  # once from the listing, and again from the tail


def test_removed_trashed_moved_out_unsupported_and_newly_limited_files_are_deletions(un):
    _, cur = un.sweep()
    un.fake.remove("doc-budget")
    un.fake.trash("doc-plan")
    un.fake.edit("txt-notes", driveId=OTHER)  # moved to another shared drive
    un.fake.edit("sheet-kpi", mimeType="application/pdf")  # no longer a supported type
    un.fake.edit("md-readme", parents=["fold-limited"])  # moved under limited access
    un.fake.edit("docx-memo", inheritedPermissionsDisabled=True)  # limited itself
    un.fake.edit("fold-open", name="renamed")  # a folder change is a (harmless) deletion of nothing
    got, cur = un.sweep(cur)
    assert keys(got, True) == {
        f"file:{f}"
        for f in (
            "doc-budget",
            "doc-plan",
            "txt-notes",
            "sheet-kpi",
            "md-readme",
            "docx-memo",
            "fold-open",
        )
    } and not keys(got)


def test_a_new_file_in_a_new_folder_is_resolved_and_one_in_a_limited_folder_is_not(un):
    _, cur = un.sweep()
    un.fake.add("new-folder", mimeType=conn_gdrive.FOLDER, parents=["fold-open"])
    un.fake.add("in-new", text="x", parents=["new-folder"])
    un.fake.add("in-limited", text="x", parents=["fold-limited"])
    got, cur = un.sweep(cur)
    assert "file:in-new" in keys(got) and "file:in-limited" in keys(got, True)
    assert "/drive/v3/files/new-folder" in un.fake.paths()  # asked: the listing did not know it


def test_a_refused_page_token_starts_the_drive_over_from_a_new_listing(un):
    first, cur = un.sweep()
    assert first
    cur = json.dumps({"p": 0, "d": {DRV: {"t": "999999"}}})  # beyond the log: a 400
    got, cur = un.sweep(cur)
    assert keys(got) == {f"file:{f}" for f in MIRRORED}  # everything again, then the tail
    assert json.loads(cur)["d"][DRV].keys() == {"t"}


@pytest.mark.parametrize(
    "cursor",
    [
        "",
        "x",
        "[]",
        "{}",
        '{"p": "a", "d": []}',
        '{"p": 7, "d": {"x": {"t": "1"}}}',
        '{"d": {"0ASharedDrive01": {"i": "\\u0000"}}}',
    ],
)
def test_a_damaged_cursor_only_restarts(un, cursor):
    got, _ = un.sweep(cursor)
    assert keys(got) == {f"file:{f}" for f in MIRRORED}


def test_two_drives_take_turns_and_each_has_its_own_token(monkeypatch):
    un = Unit(monkeypatch, drives=[DRV, OTHER])
    first, cur = un.sweep()
    assert keys(first) == {f"file:{f}" for f in MIRRORED} | {"file:doc-elsewhere"}
    assert set(json.loads(cur)["d"]) == {DRV, OTHER}


# ---- one item's text ----------------------------------------------------------------------------


def test_text_by_type(un):
    t = un.c.text(un.http, "file:doc-plan")
    assert (t.key, t.scope, t.kind, t.title) == ("file:doc-plan",) * 2 + ("file", "Release plan")
    assert t.body == "Release plan corpus: ship the planword on Monday."  # the BOM is gone
    assert t.url == "https://docs.google.com/document/d/doc-plan/edit" and t.updated.startswith(
        "2026-12-01T10:00:00"
    )
    assert "kpiword" in un.c.text(un.http, "file:sheet-kpi").body  # csv
    assert "notesword" in un.c.text(un.http, "file:txt-notes").body  # alt=media
    assert "readmeword" in un.c.text(un.http, "file:md-readme").body
    assert "memoword" in un.c.text(un.http, "file:docx-memo").body  # through conn_text
    exports = [q["mimeType"] for _, _, p, q in un.fake.calls if p.endswith("/export")]
    assert exports == ["text/plain", "text/csv"]


def test_a_docx_with_a_doctype_or_corrupt_bytes_is_skipped(un):
    un.fake.content["docx-memo"] = docx("x memoword", doctype=True)
    assert un.c.text(un.http, "file:docx-memo") is None
    un.fake.content["docx-memo"] = b"not a zip"
    assert un.c.text(un.http, "file:docx-memo") is None


@pytest.mark.parametrize(
    "key",
    [
        "",
        "x",
        "file:",
        "file:pdf-spec",
        "file:big-bin",
        "file:txt-secret",
        "file:doc-orphan",
        "file:doc-trashed",
        "file:doc-elsewhere",
        "file:fold-open",
        "file:doc-plan:extra",
        "file:../x",
    ],
)
def test_text_of_an_unsupported_oversize_limited_or_missing_file_is_none(un, key):
    assert un.c.text(un.http, key) is None


def test_text_of_a_file_gone_upstream_is_gone_for_the_framework(un):
    with pytest.raises(NotFound):
        un.c.text(un.http, "file:nope")


def test_an_export_drive_refuses_skips_that_file_only_when_its_metadata_still_reads(un):
    assert un.c.text(un.http, "file:doc-huge") is None
    # the same 403 on the metadata too is our credential refused: it must raise, not skip
    un.fake.force["/drive/v3/files/doc-huge"] = (403, raw_fx("error_permission"))
    with pytest.raises(Denied):
        un.fresh().text(un.http, "file:doc-huge")


def test_an_answer_over_the_cap_and_a_redirect_skip_the_file(un):
    un.fake.content["txt-notes"] = b"x" * (conn_sync.ANSWER_MAX + 1)
    assert un.c.text(un.http, "file:txt-notes") is None
    un.fake.force["/drive/v3/files/md-readme?alt=media"] = egress.EgressError("redirect")
    assert un.fresh().text(un.http, "file:md-readme") is None
    un.fake.force["/drive/v3/files/md-readme?alt=media"] = egress.EgressError("timeout")
    with pytest.raises(Transient):  # any other network failure is an error, never a skip
        un.fresh().text(un.http, "file:md-readme")


def test_origin_is_member_only_for_a_last_editor_in_a_verified_domain(un):
    assert un.c.text(un.http, "file:doc-plan").origin == "member"
    assert un.c.text(un.http, "file:doc-budget").origin == "external"
    un.fake.files["txt-notes"].pop("lastModifyingUser")
    assert un.c.text(un.http, "file:txt-notes").origin == "external"  # unknown: the stricter


# ---- end to end through the sync job -------------------------------------------------------------


class World:
    """`conn_sync.sync_all` with the fake Drive as `fetch`, a fake clock and a fake credential. The
    team has users a and b (the Directory's a@ and b@): identities map them by verified email."""

    def __init__(self, root, monkeypatch, cfg=None, store=None, fake_setup=None):
        self.root, self.clock = root, conn_kit.Clock(T0)
        monkeypatch.setattr(conn_google, "_utcnow", self.clock)
        self.fake = FakeDrive(self.clock)
        if fake_setup:
            fake_setup(self.fake)
        self.team = store or Store(root)
        if store is None:
            self.uid = {
                "a": self.team.users_add("a@firm.test", "Alice", "member"),
                "b": self.team.users_add("b@firm.test", "Bob", "member"),
            }
        else:
            self.uid = {
                "a": next(x["id"] for x in store.users_list() if x["email"] == "a@firm.test"),
                "b": next(x["id"] for x in store.users_list() if x["email"] == "b@firm.test"),
            }
        self.team.connectors_add(
            CID, "gdrive", conn.check_config("gdrive", {**CFG, **(cfg or {})}), ["*"], "t"
        )
        credstore.put(conn.cred_name(CID), SECRET)

    def sync(self):
        return conn_sync.sync_all(
            self.root, clock=self.clock, rng=lambda: 1.0, fetch=self.fake
        ).get(CID)

    def advance(self, **kw):
        self.clock.advance(**kw)

    def reader(self):
        return ConnStore.reader(self.root, CID, "gdrive", self.clock)

    def stored(self) -> set[str]:
        s = self.reader()
        try:
            return {r[0] for r in s._q("SELECT ext FROM items")}
        finally:
            s.close()

    def visible(self, who):
        s = self.reader()
        try:
            mine = (
                conn_ids.caller_principals(self.team, CID, self.uid[who])
                if who in self.uid
                else {"*"}
            )
            return {
                s.key_of(h["iid"])
                for h in s.search(mine, "corpus", stale_after=timedelta(hours=1), limit=200)
            }
        finally:
            s.close()


@pytest.fixture
def world(team_root, monkeypatch):
    return World(team_root, monkeypatch)


def k(*names):
    return {f"file:{n}" for n in names}


def test_the_first_sync_shows_each_person_what_drive_shows_them_and_nothing_wider(world):
    r = world.sync()
    assert r["error"] == "none" and r["scopes_failed"] == 0 and r["items"] == len(STORED)
    assert world.stored() == k(*STORED)  # no pdf, no oversize, no limited, no refused export
    # a: direct grants and the domain; b: the group (the closure), the domain, a direct grant
    assert world.visible("a") == k("doc-plan", "doc-budget", "sheet-kpi", "md-readme", "docx-memo")
    assert world.visible("b") == k("doc-plan", "sheet-kpi", "txt-notes", "md-readme")
    assert world.visible("nobody") == set()
    s = world.reader()
    readers = {r[0] for r in s._q("SELECT principal FROM readers")}
    s.close()
    assert "*" not in readers and all(conn.reader_ok(CID, p, False) for p in readers)


def test_a_group_grant_works_only_after_members_ran(team_root, monkeypatch):
    def no_members(f):
        f.force["/admin/directory/v1/groups/g-eng/members"] = (500, b"{}")

    w = World(team_root, monkeypatch, fake_setup=no_members)
    w.sync()
    assert "file:doc-plan" not in w.visible("b") and "file:txt-notes" in w.visible("b")
    w.fake.force.clear()
    w.advance(minutes=11)
    w.sync()
    assert "file:doc-plan" in w.visible("b")


def test_a_group_grant_hides_when_the_closure_goes_stale(world):
    world.sync()
    assert "file:doc-plan" in world.visible("b")
    world.fake.force["/admin/directory/v1/groups/g-eng/members"] = (500, b"{}")
    for _ in range(5):  # the last good closure stands until stale_after, 60 minutes
        world.advance(minutes=11)
        world.sync()
    assert "file:doc-plan" in world.visible("b")
    world.advance(minutes=11)
    world.sync()
    assert "file:doc-plan" not in world.visible("b")  # the group grant is gone ...
    assert "file:txt-notes" in world.visible("b")  # ... a direct grant is not
    assert "file:doc-plan" in world.visible("a")  # and a's direct grant on doc-plan stands


def test_a_person_removed_from_a_file_loses_it_at_the_next_acl_pass(world):
    world.sync()
    assert "file:txt-notes" in world.visible("b")
    world.fake.perms["txt-notes"] = [p for p in world.fake.perms["txt-notes"] if p["id"] != "p7"]
    world.advance(minutes=11)  # one ACL pass; the file itself did not change
    world.sync()
    assert "file:txt-notes" not in world.visible("b")


def test_a_person_removed_from_the_group_loses_the_file_within_one_pass(world):
    world.sync()
    world.fake.members["g-eng"] = [{"id": "1004", "type": "USER"}]
    world.fake.members["g-plat"] = [{"id": "1004", "type": "USER"}]
    world.advance(minutes=11)
    world.sync()
    assert "file:doc-plan" not in world.visible("b")


def test_a_removed_or_trashed_change_deletes_the_item_at_once(world):
    world.sync()
    world.fake.trash("doc-plan")
    world.fake.remove("doc-budget")
    world.advance(minutes=6)  # one changes pass, no ACL pass yet
    r = world.sync()
    assert r["deleted"] == 2 and world.stored() == k(*STORED) - k("doc-plan", "doc-budget")


def test_a_file_that_vanished_without_a_change_goes_with_its_scope_and_at_the_reconcile(world):
    world.sync()
    world.fake.remove("doc-budget", log=False)
    world.fake.perms.pop("doc-budget")
    world.advance(hours=25)
    r = world.sync()
    assert r["scopes_gone"] >= 1 and "file:doc-budget" not in world.stored()
    assert world.stored() == k(*STORED) - k("doc-budget")


def test_reconcile_deletes_the_item_of_a_scope_whose_file_is_no_longer_listed(world):
    """The reconcile pass itself, with the scope still live (the scopes pass is not what acts)."""
    world.sync()
    store = ConnStore.writer(world.root, CID, "gdrive", world.clock)
    try:
        run = conn_sync._Run(
            world.root,
            CID,
            store,
            conn.settings({}),
            clock=world.clock,
            mono=time.monotonic,
            turn_s=20.0,
            suppressed=set(),
        )
        run.http = conn_sync._Http(run, make().hosts(), world.fake, True, lambda url: True)
        c = make()
        run.http.auth = c.auth(SECRET, run.http)
        world.fake.remove("doc-budget", log=False)
        world.clock.advance(minutes=1)
        conn_sync._reconcile_pass(run, c, 1, ["file:doc-budget", "file:doc-plan"])
        assert store.keys_in("file:doc-budget") == set() and store.keys_in("file:doc-plan")
    finally:
        store.close()


def test_a_reconcile_heals_a_file_the_changes_pass_never_stored(world):
    world.sync()
    s = ConnStore.writer(world.root, CID, "gdrive", world.clock)
    s.delete_item("file:md-readme")  # an item lost (a page cut by a budget, say)
    s.close()
    assert "file:md-readme" not in world.stored()
    world.advance(hours=25)
    world.sync()
    assert "file:md-readme" in world.stored()


def test_a_403_rate_limit_pauses_the_connector_and_does_not_fail_the_scope(world):
    world.sync()
    world.fake.force["/drive/v3/files/doc-plan/permissions"] = (403, raw_fx("error_rate_limit"))
    world.advance(minutes=11)
    r = world.sync()
    assert r["error"] == "rate_limited" and r["scopes_failed"] == 0
    assert world.sync() is None  # held until the pause is over
    world.fake.force.clear()
    world.advance(seconds=61)
    r = world.sync()
    assert r["error"] == "none" and r["scopes_failed"] == 0


def test_a_real_403_fails_that_file_only_and_its_last_acl_stands(world):
    world.sync()
    world.fake.force["/drive/v3/files/txt-notes/permissions"] = (403, raw_fx("error_permission"))
    world.fake.perms["md-readme"] = [perm("user", emailAddress="a@firm.test")]  # b loses this
    world.advance(minutes=11)
    r = world.sync()
    assert r["scopes_failed"] == 1 and r["error"] == "none"
    assert "file:txt-notes" in world.visible("b")  # the last good ACL stands
    assert "file:md-readme" not in world.visible("b")  # the others still updated
    for _ in range(5):
        world.advance(minutes=11)
        world.sync()
    assert "file:txt-notes" not in world.visible("b")  # past stale_after: hidden, never open


def test_a_file_moved_under_limited_access_leaves_at_once_and_its_scope_at_the_next_pass(world):
    world.sync()
    world.fake.edit("doc-plan", parents=["fold-limited"])
    world.advance(minutes=6)
    world.sync()
    assert "file:doc-plan" not in world.stored()  # the change was a deletion
    world.fake.files["doc-plan"]["parents"] = ["fold-open"]
    world.fake.files["fold-open"]["inheritedPermissionsDisabled"] = True
    world.advance(minutes=11)
    world.sync()
    assert world.stored() == k("doc-budget", "docx-memo", "sheet-kpi", "txt-notes")  # md-readme too


def test_an_unknown_type_and_oversize_and_refused_export_are_skipped_without_a_stuck_cursor(world):
    r = world.sync()
    assert r["error"] == "none" and r["skipped"] == 0
    assert not world.stored() & k("pdf-spec", "big-bin", "doc-huge", "txt-secret", "doc-orphan")
    s = world.reader()
    assert s.get_cursor("changes")  # the pass finished: the cursor moved past the refused export
    s.close()
    world.fake.edit("doc-plan", text="Release plan corpus: laterword.")
    world.advance(minutes=6)
    assert world.sync()["error"] == "none"


def test_a_stale_scope_is_invisible_for_everyone(world):
    world.sync()
    assert world.visible("a")
    world.advance(minutes=61)  # the job is dead: nothing verifies the scopes any more
    assert world.visible("a") == set() == world.visible("b")


def test_no_secret_token_or_upstream_text_reaches_a_file_a_log_or_the_audit_chain(world, caplog):
    caplog.set_level(logging.DEBUG)
    r = world.sync()
    leak = f"upstream said {sorted(world.fake.issued)[0]} and {SECRET[:12]!r}".encode()
    world.fake.force["/drive/v3/files/doc-plan/permissions"] = (403, leak)
    world.fake.force["/drive/v3/files/doc-budget/permissions"] = (500, leak)
    world.fake.force["/drive/v3/files/doc-huge/export"] = (403, leak)
    world.fake.edit("doc-huge", text="x")
    world.advance(minutes=11)
    r2 = world.sync()
    s = world.reader()
    errs = {x["ext"]: x["err"] for x in s.scopes()}
    s.close()
    assert errs["file:doc-plan"] == "denied" and errs["file:doc-budget"] == "server"
    world.fake.force.clear()
    world.advance(minutes=11)
    world.sync()
    blobs = b"".join(
        p.read_bytes()
        for p in Path(world.root).rglob("*")
        if p.is_file()
        and p.suffix in (".db", ".jsonl", ".yaml", ".log", "")
        and "-wal" not in p.name
        and "-shm" not in p.name
    )
    logs = caplog.text + repr(r) + repr(r2)
    for tok in world.fake.issued:
        assert tok not in logs and tok.encode() not in blobs
    assert SECRET not in blobs and b"upstream said" not in blobs and "upstream said" not in logs
    assert "googleapis.com" not in logs and "PRIVATE KEY" not in logs
    assert "Bearer" not in logs and "assertion" not in logs


# ---- the member surfaces: find and read, as paired askers ---------------------------------------


@pytest.fixture
def gate(team_root, team_cfg, https_app, monkeypatch):
    monkeypatch.setattr(web_auth, "limiter", local_auth.Limiter(limit=10_000))
    w = sign_in_both(build_world(team_root, team_cfg, https_app))
    world = World(w.root, monkeypatch, store=w.store)
    monkeypatch.setattr(federate, "_now", world.clock)  # the stale bound runs on the fake clock
    assert world.sync()["error"] == "none"
    return w, world


def run(w, who, fn, *a, **kw):
    p = caller_of(w, who)
    with seams.acting_as(p):
        return fn(p.view, indexes(w.root), *a, **kw)


def ref_of(world, key) -> str:
    s = world.reader()
    try:
        return conn.make_ref(CID, dict(s._q("SELECT ext, iid FROM items"))[key])
    finally:
        s.close()


def test_a_file_is_found_and_read_by_those_drive_lets_read_it_and_nobody_else(gate):
    w, world = gate
    titles = {
        who: {h["title"] for h in run(w, who, federate.find, "budgetword")}
        for who in ("a", "b", "admin")
    }
    assert titles["a"] == {"Budget"} and titles["b"] == set() == titles["admin"]
    ref = ref_of(world, "file:doc-budget")
    out = run(w, "a", federate.read, ref)
    assert out["space"] == "conn-gd" and "budgetword" in out["text"] and out["origin"] == "external"
    assert out["url"] == "https://docs.google.com/document/d/doc-budget/edit"
    ghost = conn.make_ref(CID, "i-" + "0" * 26)
    for who in ("b", "admin"):  # not a reader, and a missing id: one and the same error
        for r in (ref, ghost):
            with pytest.raises(VaultError) as e:
                run(w, who, federate.read, r)
            assert e.value.code == "unknown_id" and str(e.value) == federate._missing(r).args[0]
        for q in ("budgetword", "budget cuts", "next year"):
            assert "budgetword" not in json.dumps(run(w, who, federate.find, q))
            assert "budgetword" not in json.dumps(run(w, who, federate.recall, q))


def test_link_sharing_and_the_domain_row_decide_what_the_second_asker_sees(gate):
    w, world = gate
    # txt-notes: b by name; the link-only domain row, `anyone` and the audience grant nobody
    assert {h["title"] for h in run(w, "b", federate.find, "notesword")} == {"notes.txt"}
    for who in ("a", "admin"):
        assert run(w, who, federate.find, "notesword") == []
    # sheet-kpi: a discoverable domain grant reaches mapped people only: not the unmapped admin
    assert {h["title"] for h in run(w, "a", federate.find, "kpiword")} == {"KPI sheet"}
    assert {h["title"] for h in run(w, "b", federate.find, "kpiword")} == {"KPI sheet"}
    assert run(w, "admin", federate.find, "kpiword") == []
    # doc-plan: a by name, b through the nested group; an external text is marked as such
    for who in ("a", "b"):
        assert {h["title"] for h in run(w, who, federate.find, "planword")} == {"Release plan"}
    assert run(w, "admin", federate.find, "planword") == []


def test_a_stale_scope_hides_for_members_too(gate):
    w, world = gate
    assert run(w, "a", federate.find, "budgetword")
    world.fake.force["/drive/v3/files/doc-budget/permissions"] = (500, b"{}")
    for _ in range(6):
        world.advance(minutes=11)
        world.sync()
    assert run(w, "a", federate.find, "budgetword") == []  # past stale_after: hidden, not open
    assert run(w, "a", federate.find, "planword")
