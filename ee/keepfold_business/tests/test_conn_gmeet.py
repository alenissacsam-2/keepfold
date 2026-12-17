"""R51 half A: the Google Meet connector (`conn_gmeet`), on hand-written fixtures
(`tests/fixtures/gmeet/*.json`, shapes taken from Google's docs, no recorded data, no real names,
emails or ids). No network, no real credential store, no sleep: `FakeMeet` is `egress.fetch_raw` for
the token endpoint, the Directory, the Meet API and Drive, and the connector runs under the real
`conn_sync._Http` with an injected clock. The unit tests drive the connector through `Unit`; the
end-to-end tests run `conn_sync.sync_all` and the member surfaces (the store search, and
`federate.find` for paired askers). Threat tests T36 and T37 live here, not in
test_threats_* files."""

from __future__ import annotations

import copy
import json
import logging
import re
import time
from datetime import datetime, timedelta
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
    conn_gmeet,
    conn_google,
    conn_ids,
    conn_sync,
    egress,
    federate,
    local_auth,
    web_auth,
)
from keepfold_business.conn_gmeet import Meet
from keepfold_business.conn_store import ConnStore
from keepfold_business.conn_sync import NotFound, RateLimited, Transient
from keepfold_business.store import Store
from keepfold_business.web_member import indexes

from keepfold import credstore, seams

FIX = Path(__file__).parent / "fixtures" / "gmeet"
CID = "gm"
ACCOUNT = {
    "client_email": "keepfold@proj-1.iam.gserviceaccount.com",
    "key_id": "0123456789abcdef",
    "admin": "Manager@Firm.Test",
}
ORG_A, ORG_D = "a@firm.test", "d@firm.test"
CFG = {**ACCOUNT, "organizers": [ORG_A, ORG_D]}
ADMIN = "manager@firm.test"
T0 = "2026-12-11T12:00:00Z"
HOSTS = {
    "oauth2.googleapis.com",
    "admin.googleapis.com",
    "meet.googleapis.com",
    "www.googleapis.com",
}
REC = "conferenceRecords/"
TRANSCRIPTS = {"doc-t-a1", "doc-t-shared", "doc-t-d1"}  # a2 is still STARTED
NOTES = {"doc-n-a1", "doc-n-d1"}
MIN = timedelta(minutes=1)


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


def k(*docs):
    return {f"doc:{d}" for d in docs}


class FakeMeet:
    """`fetch_raw` for oauth2, admin, meet and www.googleapis.com. It checks each assertion against
    the service account's public key, hands out numbered tokens, and answers each call as the
    token's subject: Meet and Drive calls need exactly their one read-only scope. `force` maps a
    path, or `(subject, path)`, to `(status, body)` or an exception to raise; `page` splits lists.
    `permissions.list` answers only the Doc's owner (403 for anyone else), as Drive does."""

    def __init__(self, clock):
        self.clock = clock
        self.records = {r["name"]: copy.deepcopy(r) for r in fx("records")["conferenceRecords"]}
        names = list(self.records)
        self.seen = {
            ORG_A: [n for n in names if n != REC + "rec-d1"],
            ORG_D: [REC + "rec-a4", REC + "rec-d1"],
        }
        self.transcripts, self.notes = fx("transcripts"), fx("smart_notes")
        self.spaces, self.files = fx("spaces"), copy.deepcopy(fx("files"))
        self.perms, self.content = copy.deepcopy(fx("permissions")), fx("content")
        self.users, self.groups = fx("users"), fx("groups")
        self.domains, self.members = fx("domains"), fx("members")
        self.logs: dict[str, list[dict]] = {ORG_A: [], ORG_D: []}
        self.force: dict[object, object] = {}
        self.page = 0
        self.notes_api = True  # False: smartNotes answers 404, as a preview API does
        self.issued: dict[str, dict] = {}
        self.calls: list[tuple] = []  # (time, method, host, path, query, subject)

    # -- the world, as an upstream user would change it

    def _now(self) -> str:
        return self.clock().strftime("%Y-%m-%dT%H:%M:%S.000Z")

    def finish_a2(self) -> None:
        self.transcripts[REC + "rec-a2"] = {
            "transcripts": [
                {
                    "name": REC + "rec-a2/transcripts/t1",
                    "state": "FILE_GENERATED",
                    "docsDestination": {
                        "document": "doc-t-a2",
                        "exportUri": "https://docs.google.com/document/d/doc-t-a2",
                    },
                }
            ]
        }
        self.content["doc-t-a2"] = "Transcript corpus of the design review with transworda2 inside."

    def owner_of(self, doc: str) -> str:
        return self.files[doc]["owners"][0]["emailAddress"].lower()

    def log(self, doc: str, removed: bool = False) -> None:
        f = self.files[doc]
        self.logs[self.owner_of(doc)].append(
            {
                "fileId": doc,
                "removed": removed,
                "file": {"id": doc, "trashed": f["trashed"], "modifiedTime": f["modifiedTime"]},
            }
        )

    def edit(self, doc: str, text: str) -> None:
        self.content[doc] = text
        self.files[doc]["modifiedTime"] = self._now()
        self.log(doc)

    def trash(self, doc: str) -> None:
        self.files[doc]["trashed"] = True
        self.log(doc)

    def delete(self, doc: str) -> None:
        self.log(doc, removed=True)
        del self.files[doc]

    def paths(self, host: str = "", prefix: str = "") -> list[str]:
        return [
            p for _, _, h, p, _, _ in self.calls if (not host or h == host) and p.startswith(prefix)
        ]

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
        u_ = urlsplit(url)
        assert u_.scheme == "https" and u_.hostname in HOSTS and u_.hostname in hosts, url
        q, hdr = dict(parse_qsl(u_.query)), {k_.lower(): v for k_, v in (headers or {}).items()}
        path = unquote(u_.path)
        if path == "/token":
            self.calls.append((self.clock(), method, u_.hostname, path, q, ""))
            return self._token(method, body)
        claims = self.issued.get(hdr.get("authorization", "").removeprefix("Bearer "))
        self.calls.append(
            (self.clock(), method, u_.hostname, path, q, claims["sub"] if claims else "")
        )
        if claims is None:
            return 401, {}, b"{}"
        sub, scopes = claims["sub"], set(claims["scope"].split())
        f = self.force.get((sub, path), self.force.get(path))
        if f is not None:
            if isinstance(f, Exception):
                raise f
            return f[0], {}, f[1]
        assert method == "GET", url
        if u_.hostname == "admin.googleapis.com":
            assert sub == ADMIN
            status, h, out = self._directory(path)
        elif u_.hostname == "meet.googleapis.com":
            assert scopes == {conn_google.MEET_READ}, scopes
            status, h, out = self._meet(path, q, sub)
        else:
            assert u_.hostname == "www.googleapis.com" and scopes == {conn_google.DRIVE_READ}
            status, h, out = self._drive(path, q, sub)
        if len(out) > max_bytes:
            raise egress.EgressError("too_large")
        return status, h, out

    def _token(self, method, body):
        assert method == "POST"
        signed = dict(parse_qsl(body.decode()))["assertion"]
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

    def _paged(self, rows, key, q):
        size = self.page or len(rows) or 1
        assert int(q.get("pageSize", 100)) <= 100
        off = int(q.get("pageToken", 0))
        out = {key: rows[off : off + size]}
        if off + size < len(rows):
            out["nextPageToken"] = str(off + size)
        return self._j(out)

    def _directory(self, path):
        d = path.removeprefix("/admin/directory/v1/")
        if d == "users":
            return self._j(self.users)
        if d == "groups":
            return self._j(self.groups)
        if d.startswith("customer/") and d.endswith("/domains"):
            return self._j(self.domains)
        gid = d.split("/")[1]
        return self._j({"members": self.members[gid]}) if gid in self.members else (404, {}, b"{}")

    def _meet(self, path, q, sub):
        d = path.removeprefix("/v2/")
        if d == "conferenceRecords":
            m = re.fullmatch(r'end_time>="(.+)"', q["filter"])
            assert m, q["filter"]
            since = datetime.fromisoformat(m[1])
            rows = [
                self.records[n]
                for n in self.seen.get(sub, [])
                if n in self.records and datetime.fromisoformat(self.records[n]["endTime"]) >= since
            ]
            rows.sort(key=lambda r: r["endTime"], reverse=True)  # newest first, as Meet does
            return self._paged(rows, "conferenceRecords", q)
        if d.startswith("spaces/"):
            return self._j(self.spaces[d]) if d in self.spaces else (404, {}, b"{}")
        name, _, what = d.rpartition("/")
        if name not in self.records:
            return 404, {}, b"{}"
        if what == "smartNotes" and not self.notes_api:
            return 404, {}, b"{}"
        src = self.transcripts if what == "transcripts" else self.notes
        return self._paged(src.get(name, {what: []})[what], what, q)

    def _drive(self, path, q, sub):
        d = path.removeprefix("/drive/v3/")
        if d == "changes/startPageToken":
            return self._j({"startPageToken": str(len(self.logs[sub]))})
        if d == "changes":
            assert q["includeRemoved"] == "true" and q["supportsAllDrives"] == "true"
            tok = q["pageToken"]
            log = self.logs[sub]
            if not tok.isdigit() or int(tok) > len(log):
                return 400, {}, raw_fx("error_bad_token")
            i, n = int(tok), int(q["pageSize"])
            rows = log[i : i + n]
            if i + n < len(log):
                return self._j({"changes": rows, "nextPageToken": str(i + n)})
            return self._j({"changes": rows, "newStartPageToken": str(len(log))})
        fid, _, rest = d.removeprefix("files/").partition("/")
        f = self.files.get(fid)
        if f is None:
            return 404, {}, b"{}"
        if rest == "permissions":
            assert q["supportsAllDrives"] == "true"
            assert q["includePermissionsForView"] == "published"
            owner = f.get("owners", [{}])[0].get("emailAddress", "").lower()
            if owner != sub:  # only the owner reads a whole list
                return 403, {}, raw_fx("error_permission")
            return self._paged(self.perms.get(fid, []), "permissions", q)
        if rest == "export":
            assert q["mimeType"] == "text/plain"
            return 200, {}, self.content[fid].encode()
        assert rest == "" and "fields" in q
        return self._j(f)


# ---- harness -------------------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _clean():
    conn_google._TOKENS.clear()
    conn_google._SNAPS.clear()
    conn_gmeet._FINAL.clear()
    conn_gmeet._DEAD.clear()
    conn_sync._WAKE.clear()
    creds = conn_kit.use_fake_creds()
    yield creds
    credstore.use(None)


def make(**over) -> Meet:
    return Meet(conn.check_config("gmeet", {**CFG, **over}) | {"cid": CID})


class Unit:
    """A real `_Http` over the fake, a fake clock and a `Meet` as `make` would build it."""

    def __init__(self, monkeypatch, **over):
        self.clock = conn_kit.Clock(T0)
        self.fake = FakeMeet(self.clock)
        monkeypatch.setattr(conn_google, "_utcnow", self.clock)
        self.run = conn_sync._Run(
            None,
            CID,
            None,
            conn.settings({}),
            clock=self.clock,
            mono=time.monotonic,
            turn_s=20.0,
            suppressed=set(),
        )
        self.http = conn_sync._Http(self.run, make().hosts(), self.fake, True, lambda url: True)
        self.run.http = self.http
        self.over = over
        self.fresh()

    def fresh(self, **over) -> Meet:
        """A new turn: the connector's per-turn memos are empty (`make` runs every turn)."""
        self.over = over or self.over
        self.c = make(**self.over)
        self.http.auth = self.c.auth(SECRET, self.http)
        self.http.limited = self.c.limited
        return self.c

    def sweep(self, cursor=None, limit=50, rounds=60):
        out = []
        for _ in range(rounds):
            got, cursor, more = self.c.changes(self.http, cursor, limit)
            out += got
            if not more:
                return out, cursor
        raise AssertionError("no end")

    def docs(self, **over) -> set[str]:
        return {s.removeprefix("doc:") for s, _ in self.fresh(**over).scopes(self.http)}


@pytest.fixture
def un(monkeypatch):
    return Unit(monkeypatch)


def keys(changes, deleted=False):
    return {c.key for c in changes if c.deleted is deleted}


# ---- config and registration --------------------------------------------------------------------


def test_config_is_cleaned_and_defaults():
    got = conn.check_config("gmeet", {**CFG, "organizers": ["D@Firm.Test", ORG_A, ORG_D]})
    assert got == {
        "client_email": ACCOUNT["client_email"],
        "key_id": ACCOUNT["key_id"],
        "admin": ADMIN,
        "customer": "my_customer",
        "organizers": [ORG_A, ORG_D],
        "notes": False,
    }
    assert conn.check_config("gmeet", {**CFG, "notes": True})["notes"] is True
    kind = conn.find_kind("gmeet")
    assert kind is not None and "conn_gmeet" in conn.KIND_MODULES
    assert kind.email_verified and not kind.defaults  # the Directory vouches for an email


@pytest.mark.parametrize(
    "over",
    [
        {"organizers": []},
        {"organizers": "a@firm.test"},
        {"organizers": [5]},
        {"organizers": ["not an email"]},
        {"organizers": [f"u{i}@firm.test" for i in range(501)]},
        {"notes": 1},
        {"notes": "yes"},
        {"client_email": "x@gmail.com"},
        {"admin": ""},
        {"key_id": "bad"},
        {"typo": 1},
        {"host": "x"},
        {"drives": ["x"]},
    ],
)
def test_config_refuses_every_bad_value(over):
    with pytest.raises(ValueError):
        conn.check_config("gmeet", {**CFG, **over})


@pytest.mark.parametrize("missing", ["organizers", "client_email", "key_id", "admin"])
def test_config_needs_the_required_keys(missing):
    with pytest.raises(ValueError):
        conn.check_config("gmeet", {k_: v for k_, v in CFG.items() if k_ != missing})


def test_the_kind_names_its_four_hosts_and_the_meet_scope_is_read_only_and_allowed():
    assert set(make().hosts()) == HOSTS and all(h.endswith(".googleapis.com") for h in HOSTS)
    assert conn_google.MEET_READ in conn_google.ALLOWED_SCOPES
    assert conn_google.MEET_READ.endswith("meetings.space.readonly")


def test_a_google_sign_in_maps_to_a_gmeet_principal_like_a_drive_one(team_root):
    st = Store(team_root)
    uid = st.users_add("a@firm.test", "Alice", "member")
    st.connectors_add(CID, "gmeet", conn.check_config("gmeet", CFG), ["*"], "t")
    st.identities_bind(conn_ids.GOOGLE, "1001", uid, "a@firm.test")
    assert u("1001") in conn_ids.caller_principals(st, CID, uid)


# ---- scopes: which Docs are mirrored ------------------------------------------------------------


def test_scopes_are_the_transcript_docs_the_organizers_own_and_never_public(un):
    got = un.c.scopes(un.http)
    assert {s for s, _ in got} == k(*TRANSCRIPTS) and not any(p for _, p in got)
    assert all(conn.KEY_RE.fullmatch(s) for s, _ in got)


def test_notes_are_mirrored_only_when_asked_and_a_missing_notes_api_is_no_notes(un):
    assert not any(p.endswith("/smartNotes") for p in un.fake.paths("meet.googleapis.com"))
    assert un.docs(notes=True) == TRANSCRIPTS | NOTES
    un.fake.notes_api = False
    conn_gmeet._FINAL.clear()
    assert un.docs(notes=True) == TRANSCRIPTS  # the 404 is "no notes", not an error
    assert any(p.endswith("/smartNotes") for p in un.fake.paths("meet.googleapis.com"))


def test_a_doc_not_owned_by_the_organizer_in_a_shared_drive_not_a_doc_or_trashed_is_skipped(un):
    docs = un.docs()
    assert "doc-t-a3" not in docs  # in a shared drive: no owner
    assert "doc-pdf" not in docs and "doc-trash" not in docs
    only_a = un.docs(organizers=[ORG_A])
    assert only_a == {"doc-t-a1"}  # doc-t-shared is the host's, and the host is not listed
    assert "doc-t-shared" in un.docs(organizers=[ORG_D])


def test_a_record_a_second_organizer_only_attended_is_mirrored_once_under_the_owner(un):
    got = [s for s, _ in un.fresh().scopes(un.http)]
    assert got.count("doc:doc-t-shared") == 1
    assert un.c._docs(un.http)["doc-t-shared"]["email"] == ORG_D  # T36


def test_only_records_inside_the_horizon_are_listed(un):
    un.c.scopes(un.http)
    asked = [q["filter"] for _, _, h, p, q, _ in un.fake.calls if p == "/v2/conferenceRecords"]
    assert asked and all(f.startswith('end_time>="2025-12-11T12:00:00') for f in asked)
    assert un.docs(max_age_days=3) == {"doc-t-a1"}  # only records that ended since 8 Dec 12:00


def test_an_organizer_the_directory_does_not_know_or_has_suspended_is_skipped(un):
    assert un.docs(organizers=[ORG_A, "ghost@firm.test", "c@firm.test"]) == {"doc-t-a1"}
    assert not [s for _, _, _, _, _, s in un.fake.calls if s in ("ghost@firm.test", "c@firm.test")]


def test_an_organizer_whose_meet_access_is_refused_is_skipped_and_the_others_go_on(un):
    un.fake.force[(ORG_A, "/v2/conferenceRecords")] = (403, raw_fx("error_permission"))
    assert un.docs() == {"doc-t-shared", "doc-t-d1"}


def test_lists_follow_pages_and_a_page_that_fails_gives_no_listing(un):
    un.fake.page = 1
    assert un.docs() == TRANSCRIPTS
    un.fake.force[(ORG_A, "/v2/conferenceRecords/rec-a1/transcripts")] = (500, b"{}")
    conn_gmeet._FINAL.clear()
    with pytest.raises(Transient):
        un.fresh().scopes(un.http)  # nothing of a part of the listing is returned


@pytest.mark.parametrize(
    "body",
    [
        b"not json",
        b"[]",
        b'{"conferenceRecords": 5}',
        b'{"conferenceRecords": [1]}',
        b'{"conferenceRecords": [], "nextPageToken": "a b"}',
    ],
)
def test_a_malformed_records_answer_is_an_error_never_a_part(un, body):
    un.fake.force[(ORG_A, "/v2/conferenceRecords")] = (200, body)
    with pytest.raises(conn_sync.SyncError):
        un.c.scopes(un.http)


def test_keys_of_a_scope_is_its_own_key_while_the_doc_is_listed(un):
    assert un.c.keys(un.http, "doc:doc-t-a1") == ["doc:doc-t-a1"]
    un.fake.trash("doc-t-a1")
    assert un.fresh().keys(un.http, "doc:doc-t-a1") == ["doc:doc-t-a1"]  # the ACL pass drops it
    assert un.fresh().keys(un.http, "doc:other") == []
    for bad in ("", "x", "doc:", "doc:a b", "file:1", "doc:../x"):
        with pytest.raises(NotFound):
            un.c.keys(un.http, bad)


# ---- records: what is final and what is pending -------------------------------------------------


def test_a_finished_record_is_asked_once_and_remembered_across_turns(un):
    un.c.scopes(un.http)
    first = len([p for p in un.fake.paths("meet.googleapis.com") if p.endswith("/transcripts")])
    un.fresh().scopes(un.http)  # the next turn: records are listed again, not resolved again
    again = len([p for p in un.fake.paths("meet.googleapis.com") if p.endswith("/transcripts")])
    done = {n for v in conn_gmeet._FINAL.values() for n in v}
    assert REC + "rec-a1" in done and REC + "rec-a2" not in done  # STARTED is not finished
    # only the one unfinished record (a2) is asked again
    assert again - first == 1


def test_a_record_with_no_artifact_is_pending_for_two_hours_only(un):
    un.fake.transcripts[REC + "rec-a4"] = {"transcripts": []}
    un.fake.records[REC + "rec-a4"]["endTime"] = "2026-12-11T11:30:00.000Z"  # ended 30 min ago
    un.c.scopes(un.http)
    assert REC + "rec-a4" not in {n for v in conn_gmeet._FINAL.values() for n in v}
    un.clock.advance(hours=2)
    un.fresh().scopes(un.http)
    assert REC + "rec-a4" in {n for v in conn_gmeet._FINAL.values() for n in v}


def test_a_record_that_stays_started_is_given_up_after_seven_days(un):
    un.c.scopes(un.http)
    assert REC + "rec-a2" not in {n for v in conn_gmeet._FINAL.values() for n in v}
    un.clock.advance(days=8)
    un.fresh().scopes(un.http)
    assert REC + "rec-a2" in {n for v in conn_gmeet._FINAL.values() for n in v}


# ---- the ACL: the Doc's own Drive permissions ---------------------------------------------------


@pytest.mark.parametrize(
    ("doc", "want"),
    [
        ("doc-t-a1", {u("1001"), u("1002"), conn.principal(CID, "g", "g-eng")}),
        ("doc-t-shared", {u("1004"), u("1001")}),
        ("doc-t-d1", {u("1004")}),
    ],
)  # `anyone` grants nobody, discoverable or not
def test_a_doc_is_read_by_its_named_permissions_and_nobody_else(un, doc, want):
    a = un.c.acl(un.http, f"doc:{doc}", None)
    assert a.readers == frozenset(want) and a.public is False and "*" not in a.readers


def test_a_domain_permission_is_a_domain_principal_and_an_outside_user_grants_nothing(un):
    a = un.fresh(notes=True).acl(un.http, "doc:doc-n-a1", None)
    assert a.readers == {u("1001"), conn.principal(CID, "d", "firm.test")}
    got = un.c.acl(un.http, "doc:doc-t-a1", None).readers
    assert not any("gmail" in p or "outsider" in p for p in got)


def test_every_permission_is_read_as_the_docs_owner_never_the_admin(un):
    un.c.acl(un.http, "doc:doc-t-shared", None)
    who = {s for _, _, h, p, _, s in un.fake.calls if p.endswith("/permissions")}
    assert who == {ORG_D}  # the Doc is the host's: not a's, though a read its record


def test_an_unchanged_acl_is_unchanged_and_a_changed_one_has_a_new_etag(un):
    a = un.c.acl(un.http, "doc:doc-t-a1", None)
    with pytest.raises(conn.Unchanged):
        un.fresh().acl(un.http, "doc:doc-t-a1", a.etag)
    un.fake.perms["doc-t-a1"].append(
        {"id": "px", "type": "user", "emailAddress": "d@firm.test", "role": "reader"}
    )
    b = un.fresh().acl(un.http, "doc:doc-t-a1", a.etag)
    assert b.etag != a.etag and u("1004") in b.readers


def test_t37_a_permission_list_that_cannot_be_read_whole_raises_never_a_part(un):
    un.fake.page = 2
    un.fake.perms["doc-t-a1"] = [
        {"id": f"p{i}", "type": "user", "emailAddress": "b@firm.test", "role": "reader"}
        for i in range(3)
    ]
    un.fake.force[("a@firm.test", "/drive/v3/files/doc-t-a1/permissions")] = (
        500,
        raw_fx("permissions_page2_error"),
    )
    with pytest.raises(Transient):
        un.c.acl(un.http, "doc:doc-t-a1", None)
    un.fake.force.clear()
    assert un.fresh().acl(un.http, "doc:doc-t-a1", None).readers == {u("1002")}


def test_a_doc_trashed_moved_or_given_to_another_owner_is_gone_for_the_framework(un):
    un.fake.trash("doc-t-a1")
    with pytest.raises(NotFound):
        un.c.acl(un.http, "doc:doc-t-a1", None)
    assert "doc-t-a1" not in {s.removeprefix("doc:") for s, _ in un.fresh().scopes(un.http)}
    un.fake.files["doc-t-d1"]["owners"] = [{"emailAddress": "b@firm.test"}]  # ownership moved
    with pytest.raises(NotFound):
        un.fresh().acl(un.http, "doc:doc-t-d1", None)
    del un.fake.files["doc-t-shared"]
    with pytest.raises(NotFound):
        un.fresh().acl(un.http, "doc:doc-t-shared", None)


@pytest.mark.parametrize("scope", ["", "x", "repo:1", "doc:", "doc:a b", "doc:../x", "doc:nope"])
def test_acl_of_a_bad_or_unlisted_scope_is_gone(un, scope):
    with pytest.raises(NotFound):
        un.c.acl(un.http, scope, None)


def test_members_and_identities_come_from_the_directory(un):
    assert sorted(un.c.members(un.http)) == [
        ("g-eng", "1002"),
        ("g-eng", "1004"),
        ("g-plat", "1004"),
    ]
    assert un.c.identities(un.http) == [
        ("1001", "email", "a@firm.test"),
        ("1002", "email", "b@firm.test"),
        ("1004", "email", "d@firm.test"),
    ]


# ---- tokens, rate limits -------------------------------------------------------------------------


def test_every_token_is_asked_per_organizer_with_its_one_read_scope_and_nothing_is_written(un):
    un.fresh(notes=True)
    un.c.scopes(un.http)
    un.c.acl(un.http, "doc:doc-t-a1", None)
    un.c.text(un.http, "doc:doc-t-a1")
    un.c.members(un.http)
    un.sweep()
    assert un.fake.issued
    seen = set()
    for claims in un.fake.issued.values():
        sc = set(claims["scope"].split())
        assert sc <= conn_google.ALLOWED_SCOPES
        seen.add((claims["sub"], tuple(sorted(s.rpartition("/")[2] for s in sc))))
        assert not any(s.endswith(("drive", "drive.file", "gmail.settings.basic")) for s in sc)
    assert (ORG_A, ("meetings.space.readonly",)) in seen and (ORG_A, ("drive.readonly",)) in seen
    assert (ORG_D, ("meetings.space.readonly",)) in seen and (ADMIN,) not in {s for s, _ in seen}
    assert all(m == "GET" for _, m, _, p, _, _ in un.fake.calls if p != "/token")


def test_a_403_rate_limit_body_is_a_pause_and_a_real_403_is_a_refusal(un):
    un.fake.force["/v2/conferenceRecords"] = (403, raw_fx("error_rate_limit"))
    with pytest.raises(RateLimited):
        un.c.scopes(un.http)
    un.fake.force["/v2/conferenceRecords"] = (429, b"{}")
    with pytest.raises(RateLimited):
        un.fresh().scopes(un.http)


# ---- changes -------------------------------------------------------------------------------------


def test_the_first_sweep_lists_every_doc_once_and_the_next_one_nothing(un):
    first, cur = un.sweep()
    assert keys(first) == k(*TRANSCRIPTS) and not keys(first, True)
    assert all(c.scope == c.key for c in first)
    un.fresh()
    assert un.sweep(cur)[0] == []


def test_a_started_transcript_is_picked_up_later_without_a_gap(un):
    first, cur = un.sweep()
    assert "doc:doc-t-a2" not in keys(first)
    st = json.loads(cur)["o"]["1001"]
    assert REC + "rec-a2" in st["p"] and st["e"].startswith("2026-12-10T10:00:00")
    un.fake.finish_a2()
    un.fresh()
    got, cur = un.sweep(cur)
    assert keys(got) == k("doc-t-a2") and json.loads(cur)["o"]["1001"]["p"] == {}
    un.fresh()
    assert un.sweep(cur)[0] == []  # handed out once
    assert "transworda2" in un.c.text(un.http, "doc:doc-t-a2").body


def test_a_pending_record_hands_out_each_doc_once_while_its_other_artifact_is_open(un):
    un.fake.notes_api = True
    un.fresh(notes=True)
    un.fake.notes[REC + "rec-a1"] = {
        "smartNotes": [{"name": REC + "rec-a1/smartNotes/n1", "state": "ENDED"}]
    }
    first, cur = un.sweep()
    assert "doc:doc-t-a1" in keys(first) and "doc:doc-n-a1" not in keys(first)
    un.fresh()
    assert un.sweep(cur)[0] == []  # the transcript is not handed out a second time
    un.fake.notes[REC + "rec-a1"] = fx("smart_notes")[REC + "rec-a1"]
    un.fresh()
    got, cur = un.sweep(cur)
    assert keys(got) == k("doc-n-a1")
    assert REC + "rec-a1" not in json.loads(cur)["o"]["1001"]["p"]  # finished: no longer pending


def test_a_small_page_loses_and_repeats_nothing(un):
    un.fresh(notes=True)
    out, cur = [], None
    for _ in range(40):
        got, cur, more = un.c.changes(un.http, cur, 1)
        out += [c.key for c in got]
        if not more:
            break
    assert sorted(out) == sorted(k(*TRANSCRIPTS, *NOTES))


@pytest.mark.parametrize(
    "cursor",
    [
        "",
        "x",
        "[]",
        "{}",
        '{"p": "a", "o": []}',
        '{"p": 7, "o": {"x y": {}}}',
        '{"o": {"1001": {"e": 5, "n": 7, "p": {"x": 1}}}}',
        '{"o": {"1001": {"e": "no", "n": "", "p": {}}}}',
    ],
)
def test_a_damaged_cursor_only_restarts(un, cursor):
    assert keys(un.sweep(cursor)[0]) == k(*TRANSCRIPTS)


def test_an_edited_doc_is_handed_out_again_and_a_trashed_or_deleted_one_is_deleted(un):
    _, cur = un.sweep()
    un.fake.edit("doc-t-a1", "Transcript corpus edited with newwordx.")
    un.fresh()
    got, cur = un.sweep(cur)
    assert keys(got) == k("doc-t-a1") and "newwordx" in un.c.text(un.http, "doc:doc-t-a1").body
    un.fake.trash("doc-t-d1")
    un.fake.delete("doc-t-shared")
    un.fresh()
    got, cur = un.sweep(cur)
    assert keys(got, True) == k("doc-t-d1", "doc-t-shared") and not keys(got)


def test_a_drive_change_of_a_doc_that_is_not_a_meeting_doc_is_ignored(un):
    _, cur = un.sweep()
    un.fake.files["other-doc"] = {**un.fake.files["doc-t-a1"], "id": "other-doc"}
    un.fake.log("other-doc")
    un.fresh()
    assert un.sweep(cur)[0] == []


def test_a_refused_drive_token_starts_over_and_a_new_token_is_taken_before_the_listing(un):
    _, cur = un.sweep()
    d = json.loads(cur)
    d["o"]["1001"]["d"] = "999999"  # beyond the log: a 400
    un.fresh()
    got, cur = un.sweep(json.dumps(d))
    assert got == [] and json.loads(cur)["o"]["1001"]["d"] == "0"
    # the first call of a new organizer takes the start token before it lists records
    asked = [
        p
        for _, _, h, p, _, s in un.fake.calls
        if s == ORG_A
        and p.startswith(("/drive/v3/changes/startPageToken", "/v2/conferenceRecords"))
    ]
    assert asked[0].endswith("startPageToken")


def test_a_change_between_the_start_token_and_the_listing_is_replayed(un):
    un.fake.log("doc-t-a1")  # a stale entry: the log starts at 1
    got, cur, more = un.c.changes(un.http, None, 50)
    un.fake.edit("doc-t-a1", "edited after the token corpus")
    un.fresh()
    out, cur = un.sweep(cur)
    assert "doc:doc-t-a1" in keys(got + out)


def test_an_organizer_whose_access_is_refused_in_changes_is_skipped(un):
    un.fake.force[(ORG_A, "/drive/v3/changes/startPageToken")] = (403, raw_fx("error_permission"))
    got, cur = un.sweep()
    assert keys(got) == {"doc:doc-t-shared", "doc:doc-t-d1"}


# ---- one item's text -----------------------------------------------------------------------------


def test_text_is_the_docs_export_under_a_header_with_the_meeting_code_and_times(un):
    t = un.c.text(un.http, "doc:doc-t-a1")
    assert (t.key, t.scope, t.kind) == ("doc:doc-t-a1",) * 2 + ("transcript",)
    assert t.title == "Weekly sync - 2026/12/09 - Transcript" and t.origin == "external"
    assert t.url == "https://docs.google.com/document/d/doc-t-a1/edit"
    assert t.body.startswith("Meeting code: abc-defg-hij\nStarted: 2026-12-09T09:00:00")
    assert "Ended: 2026-12-09T10:00:00" in t.body and "transworda1 inside" in t.body
    assert "﻿" not in t.body and t.updated.startswith("2026-12-09T10:05:00")
    assert un.fresh(notes=True).text(un.http, "doc:doc-n-a1").kind == "notes"
    exp = [(p, s) for _, _, _, p, _, s in un.fake.calls if p.endswith("/export")]
    assert exp == [
        ("/drive/v3/files/doc-t-a1/export", ORG_A),
        ("/drive/v3/files/doc-n-a1/export", ORG_A),
    ]


@pytest.mark.parametrize(
    "key",
    [
        "",
        "x",
        "doc:",
        "doc:a b",
        "doc:doc-t-a1:extra",
        "file:x",
        "doc:doc-t-a3",
        "doc:doc-pdf",
        "doc:doc-trash",
        "doc:nope",
    ],
)
def test_text_of_a_doc_that_is_not_mirrored_is_none(un, key):
    assert un.c.text(un.http, key) is None


def test_text_of_a_doc_gone_upstream_is_none_here_and_gone_for_the_framework_on_export(un):
    un.c._docs(un.http)
    del un.fake.files["doc-t-a1"]
    assert un.c.text(un.http, "doc:doc-t-a1") is None  # the metadata read is a 404: not ours
    un.fake.files["doc-t-d1"]["trashed"] = True
    assert un.fresh().text(un.http, "doc:doc-t-d1") is None


def test_an_export_too_big_a_redirect_or_refused_for_that_doc_skips_it(un):
    un.fake.content["doc-t-a1"] = "x" * (conn_sync.ANSWER_MAX + 1)
    assert un.c.text(un.http, "doc:doc-t-a1") is None
    un.fake.force["/drive/v3/files/doc-t-d1/export"] = egress.EgressError("redirect")
    assert un.fresh().text(un.http, "doc:doc-t-d1") is None
    un.fake.force["/drive/v3/files/doc-t-d1/export"] = (403, raw_fx("error_permission"))
    assert un.fresh().text(un.http, "doc:doc-t-d1") is None  # its metadata still reads
    un.fake.force["/drive/v3/files/doc-t-d1/export"] = egress.EgressError("timeout")
    with pytest.raises(Transient):  # any other network failure is an error, never a skip
        un.fresh().text(un.http, "doc:doc-t-d1")


def test_hostile_record_and_file_fields_are_not_trusted(un):
    un.fake.files["doc-t-a1"].update(
        name=7,
        webViewLink="javascript:x",
        owners=[{"emailAddress": "a@firm.test"}, {"emailAddress": "b@firm.test"}],
    )
    assert "doc-t-a1" not in un.docs()  # two owners: not the organizer's alone
    un.fake.files["doc-t-a1"].update(owners=[{"emailAddress": ORG_A}], trashed="no")
    conn_gmeet._FINAL.clear()
    assert "doc-t-a1" not in un.docs()  # a trashed flag that is not False is not "not trashed"
    un.fake.files["doc-t-a1"].update(trashed=False)
    conn_gmeet._FINAL.clear()
    t = un.fresh().text(un.http, "doc:doc-t-a1")
    assert t.title == "doc-t-a1" and t.url == ""


# ---- threat T36 ----------------------------------------------------------------------------------


def test_t36_a_second_organizer_who_only_attended_never_gets_the_host_docs_acl(un):
    only_a = un.fresh(organizers=[ORG_A])
    assert "doc:doc-t-shared" not in [s for s, _ in only_a.scopes(un.http)]
    with pytest.raises(NotFound):
        only_a.acl(un.http, "doc:doc-t-shared", None)
    assert not [
        1
        for _, _, _, p, _, s in un.fake.calls
        if s == ORG_A and p == "/drive/v3/files/doc-t-shared/permissions"
    ]
    un.fresh(organizers=[ORG_A])
    got, _ = un.sweep()
    assert "doc:doc-t-shared" not in keys(got)


# ---- end to end through the sync job -------------------------------------------------------------


class World:
    """`conn_sync.sync_all` with the fake Google as `fetch`, a fake clock and a fake credential. The
    team has users a and b (the Directory's a@ and b@): identities map them by verified email."""

    def __init__(self, root, monkeypatch, cfg=None, store=None):
        self.root, self.clock = root, conn_kit.Clock(T0)
        monkeypatch.setattr(conn_google, "_utcnow", self.clock)
        self.fake = FakeMeet(self.clock)
        self.team = store or Store(root)
        if store is None:
            self.uid = {
                "a": self.team.users_add("a@firm.test", "Alice", "member"),
                "b": self.team.users_add("b@firm.test", "Bob", "member"),
            }
        else:
            by = {x["email"]: x["id"] for x in store.users_list()}
            self.uid = {"a": by["a@firm.test"], "b": by["b@firm.test"]}
        self.team.connectors_add(
            CID, "gmeet", conn.check_config("gmeet", {**CFG, **(cfg or {})}), ["*"], "t"
        )
        credstore.put(conn.cred_name(CID), SECRET)

    def sync(self):
        return conn_sync.sync_all(
            self.root, clock=self.clock, rng=lambda: 1.0, fetch=self.fake
        ).get(CID)

    def advance(self, **kw):
        self.clock.advance(**kw)

    def reader(self):
        return ConnStore.reader(self.root, CID, "gmeet", self.clock)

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


def test_invitees_with_a_drive_permission_see_the_transcript_and_a_mapped_user_without_one_does_not(
    world,
):
    r = world.sync()
    assert r["error"] == "none" and r["scopes_failed"] == 0 and r["items"] == len(TRANSCRIPTS)
    assert world.stored() == k(*TRANSCRIPTS)
    assert world.visible("a") == k("doc-t-a1", "doc-t-shared")  # owner of one, reader of the other
    assert world.visible("b") == k("doc-t-a1")  # a named reader, and in the group; not the host's
    assert world.visible("nobody") == set()
    s = world.reader()
    readers = {r[0] for r in s._q("SELECT principal FROM readers")}
    s.close()
    assert "*" not in readers and all(conn.reader_ok(CID, p, False) for p in readers)


def test_an_anyone_with_link_doc_is_read_by_its_named_permissions_only(world):
    world.sync()
    # doc-t-d1 has `anyone` (discoverable) and only its owner d, who is not on the team
    assert "doc:doc-t-d1" in world.stored() and not any(
        "doc:doc-t-d1" in world.visible(w) for w in ("a", "b", "nobody")
    )


def test_a_started_transcript_is_picked_up_on_a_later_run(world):
    world.sync()
    assert "doc:doc-t-a2" not in world.stored()
    world.fake.finish_a2()
    world.advance(minutes=11)
    r = world.sync()
    assert r["error"] == "none" and "doc:doc-t-a2" in world.stored()
    assert "doc:doc-t-a2" in world.visible("a") and "doc:doc-t-a2" not in world.visible("b")


def test_a_doc_trashed_upstream_disappears_after_the_changes_walk(world):
    world.sync()
    world.fake.trash("doc-t-a1")
    world.advance(minutes=6)  # one changes pass, no ACL pass yet
    r = world.sync()
    assert r["deleted"] == 1 and "doc:doc-t-a1" not in world.stored()
    assert "doc:doc-t-a1" not in world.visible("a")


def test_an_edited_doc_is_fetched_again(world):
    world.sync()
    world.fake.edit("doc-t-a1", "Transcript corpus with freshwordx inside.")
    world.advance(minutes=6)
    assert world.sync()["updated"] == 1
    s = world.reader()
    iid = s._q("SELECT iid FROM items WHERE ext=?", ("doc:doc-t-a1",))[0][0]
    assert "freshwordx" in s.read({u("1001")}, iid, stale_after=timedelta(hours=1))["text"]
    s.close()


def test_a_person_removed_from_a_doc_loses_it_at_the_next_acl_pass(world):
    world.sync()
    assert "doc:doc-t-a1" in world.visible("b")
    world.fake.perms["doc-t-a1"] = [p for p in world.fake.perms["doc-t-a1"] if p["id"] != "p2"]
    world.fake.members["g-eng"] = [{"id": "1004", "type": "USER"}]  # and out of the group
    world.advance(minutes=11)
    world.sync()
    assert "doc:doc-t-a1" not in world.visible("b") and "doc:doc-t-a1" in world.visible("a")


def test_t37_a_failure_on_page_two_of_the_permission_list_writes_no_acl(world):
    world.sync()
    world.fake.perms["doc-t-a1"] = [p for p in world.fake.perms["doc-t-a1"] if p["id"] != "p2"]
    world.fake.page = 2
    world.fake.force[(ORG_A, "/drive/v3/files/doc-t-a1/permissions")] = (500, b"{}")
    world.advance(minutes=11)
    r = world.sync()
    assert r["scopes_failed"] == 1 and "doc:doc-t-a1" in world.visible("b")  # the last ACL stands
    for _ in range(5):
        world.advance(minutes=11)
        world.sync()
    assert "doc:doc-t-a1" not in world.visible("b")  # past stale_after: hidden, never open


def test_a_403_rate_limit_pauses_the_connector_and_does_not_fail_the_scope(world):
    world.sync()
    world.fake.force["/drive/v3/files/doc-t-a1/permissions"] = (403, raw_fx("error_rate_limit"))
    world.advance(minutes=11)
    r = world.sync()
    assert r["error"] == "rate_limited" and r["scopes_failed"] == 0
    assert world.sync() is None
    world.fake.force.clear()
    world.advance(seconds=61)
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
    world.fake.force["/drive/v3/files/doc-t-a1/permissions"] = (403, leak)
    world.fake.force["/drive/v3/files/doc-t-d1/permissions"] = (500, leak)
    world.advance(minutes=11)
    r2 = world.sync()
    s = world.reader()
    errs = {x["ext"]: x["err"] for x in s.scopes()}
    s.close()
    assert errs["doc:doc-t-a1"] == "denied" and errs["doc:doc-t-d1"] == "server"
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


# ---- the member surfaces: find and read, as paired askers -------------------------------------


@pytest.fixture
def gate(team_root, team_cfg, https_app, monkeypatch):
    monkeypatch.setattr(web_auth, "limiter", local_auth.Limiter(limit=10_000))
    w = sign_in_both(build_world(team_root, team_cfg, https_app))
    world = World(w.root, monkeypatch, store=w.store)
    monkeypatch.setattr(federate, "_now", world.clock)
    assert world.sync()["error"] == "none"
    return w, world


def run(w, who, fn, *a, **kw):
    p = caller_of(w, who)
    with seams.acting_as(p):
        return fn(p.view, indexes(w.root), *a, **kw)


def test_a_transcript_is_found_by_those_drive_lets_read_it_and_nobody_else_paired_askers(gate):
    w, world = gate
    titles = {
        who: {h["title"] for h in run(w, who, federate.find, "transwordshared")}
        for who in ("a", "b", "admin")
    }
    assert titles["a"] == {"Joint call - 2026/12/07 - Transcript"}
    assert titles["b"] == set() == titles["admin"]
    assert {h["title"] for h in run(w, "b", federate.find, "transworda1")} == {
        "Weekly sync - 2026/12/09 - Transcript"
    }
    for who in ("a", "b", "admin"):  # the host's own anyone-with-link Doc grants no mapped asker
        assert run(w, who, federate.find, "transwordd1") == []


def test_a_stale_scope_hides_for_members_too(gate):
    w, world = gate
    assert run(w, "a", federate.find, "transworda1")
    world.fake.force["/drive/v3/files/doc-t-a1/permissions"] = (500, b"{}")
    for _ in range(6):
        world.advance(minutes=11)
        world.sync()
    assert run(w, "a", federate.find, "transworda1") == []  # past stale_after: hidden, not open
    assert run(w, "a", federate.find, "transwordshared")
