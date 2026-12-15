"""R51 B2: the Salesforce connector (`conn_salesforce`), on hand-written fixtures
(`tests/fixtures/salesforce/*.json`, shapes taken from Salesforce's docs, no recorded data). No
network, no real credential store, no sleep: `FakeSF` is `egress.fetch_raw` for the login host and
the org's My Domain host. It answers the SOQL the connector sends (a small evaluator over the
fixture tables), `queryMore` paging, Composite batches, `/limits`, the Tooling query, `getDeleted`
and the ContentNote body. The connector runs under the real `conn_sync._Http` with an injected
clock. The unit tests drive it through `Unit`; the end-to-end tests run `conn_sync.sync_all` and the
member surfaces (the store search, and `federate.find` / `federate.read` for paired askers)."""

from __future__ import annotations

import copy
import json
import logging
import re
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

import conn_kit
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from gate_kit import build_world, caller_of, sign_in_both
from keepfold_business import (
    conn,
    conn_ids,
    conn_sync,
    egress,
    federate,
    local_auth,
    web_auth,
)
from keepfold_business.conn_salesforce import Salesforce
from keepfold_business.conn_store import ConnStore
from keepfold_business.conn_sync import Denied, NotFound, RateLimited, SyncError
from keepfold_business.store import Store
from keepfold_business.web_member import indexes

from keepfold import credstore, seams
from keepfold.vault import VaultError

FIX = Path(__file__).parent / "fixtures" / "salesforce"
CID = "sf"
HOST, LOGIN = "acme.my.salesforce.com", "login.salesforce.com"
CFG = {"host": HOST, "client_id": "3MVG9FixtureConsumerKey", "username": "integration@firm.example"}
T0 = "2026-12-10T12:00:00Z"
MIN = timedelta(minutes=1)


def i(prefix: str, n: int) -> str:
    return f"{prefix}{n:012d}AAA"


ALICE, BOB, PORTAL, GONE, CAROL = (i("005", n) for n in range(1, 6))
OPP1, OPP2, OPP3 = (i("006", n) for n in (1, 2, 3))
CASE1, CASE2 = (i("500", n) for n in (1, 2))
NOTE1, NOTE_PRIVATE, NOTE_ACCOUNT, NOTE_CASE = (i("002", n) for n in (1, 2, 3, 4))
CN1, CN2, CN3 = (i("069", n) for n in (1, 2, 3))
EMAIL1 = i("02s", 1)
PS_A, PS_B, PS_C, PS_D = (i("0PS", n) for n in (1, 2, 3, 4))

# every scope the fixtures mirror (the private note, the account note and the account-only
# ContentNote are not mirrored: no verified mirrored parent, or private)
SCOPES = (
    {f"opp:{x}" for x in (OPP1, OPP2, OPP3)}
    | {f"case:{x}" for x in (CASE1, CASE2)}
    | {f"note:{NOTE1}", f"note:{NOTE_CASE}", f"cnote:{CN1}", f"cnote:{CN2}", f"email:{EMAIL1}"}
)


def fx(name: str):
    return json.loads((FIX / f"{name}.json").read_text(encoding="utf-8"))


def rows(name: str) -> list[dict]:
    return copy.deepcopy(fx(name)["records"])


def der(k) -> bytes:
    return k.private_bytes(
        serialization.Encoding.DER, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )


KEY = rsa.generate_private_key(65537, 2048)
SECRET, PUB = der(KEY), KEY.public_key()


def u(user: str) -> str:
    return conn.principal(CID, "u", user)


# ---- the fake org -------------------------------------------------------------------------------

_LIT = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?(Z|[+-]\d{4}|[+-]\d\d:\d\d)")
_SOQL = re.compile(r"SELECT (.+?) FROM (\w+)(?: WHERE (.+?))?(?: ORDER BY (.+?))?(?: LIMIT (\d+))?")
_TOK = re.compile(
    r"\s*(?:('[^']*')|(\d{4}-\d\d-\d\dT[\d:.]+Z)|(>=|<=|!=|=|>|<|\(|\)|,)"
    r"|([A-Za-z_][\w.]*))"
)


def canon(s):
    """One text per instant, so strings compare as times (Salesforce answers `+0000`)."""
    if isinstance(s, str) and _LIT.fullmatch(s):
        t = datetime.fromisoformat(s).astimezone(UTC)
        return t.strftime("%Y-%m-%dT%H:%M:%S.") + f"{t.microsecond // 1000:03d}Z"
    return s


class Row:
    def __init__(self, d):
        self.d = d

    def __getitem__(self, path):
        v = self.d
        for p in path.split("."):
            v = v.get(p) if isinstance(v, dict) else None
        return canon(v)


def where(expr: str):
    """A SOQL WHERE as a Python predicate: only the forms the connector sends."""
    out, stack, pos, list_next = [], [], 0, False
    while pos < len(expr):
        m = _TOK.match(expr, pos)
        assert m and m.end() > pos, f"cannot read {expr[pos:]!r}"
        pos = m.end()
        s, lit, op, word = m.groups()
        if s:
            out.append(repr(s[1:-1]))
        elif lit:
            out.append(repr(canon(lit)))
        elif op == "(":
            stack.append(list_next)
            out.append("[" if list_next else "(")
            list_next = False
        elif op == ")":
            out.append("]" if stack.pop() else ")")
        elif op:
            out.append("==" if op == "=" else op)
        elif word.upper() in ("AND", "OR"):
            out.append(word.lower())
        elif word.upper() == "IN":
            out.append("in")
            list_next = True
        elif word.lower() in ("true", "false", "null"):
            out.append({"true": "True", "false": "False", "null": "None"}[word.lower()])
        else:
            out.append(f"R[{word!r}]")
    code = compile(" ".join(out), "<where>", "eval")
    return lambda row: bool(eval(code, {"__builtins__": {}}, {"R": Row(row)}))


class FakeSF:
    """`fetch_raw` for the login host and the org. It checks each assertion against the integration
    key's public key, hands out numbered tokens and accepts only those. `force` maps a path to
    `(status, body)` (or an exception); `batch` is the queryMore page size; `access` is
    `UserRecordAccess` as {(user id, record id): bool}; a probe for a user nobody mapped (`mapped`)
    is answered 403 and recorded in `probes`."""

    def __init__(self, clock):
        self.clock = clock
        self.t = {
            n: rows(n)
            for n in (
                "users",
                "opps",
                "cases",
                "case_comments",
                "notes",
                "content_notes",
                "email_messages",
                "content_document_links",
                "field_permissions",
                "object_permissions",
                "permset_assignments",
            )
        }
        self.access = {(r["UserId"], r["RecordId"]): r["HasReadAccess"] for r in rows("access")}
        self.rules = fx("restriction_rules_none")
        self.limits = fx("limits_ok")
        self.deleted: dict[str, list[tuple[str, str]]] = {}  # sobject -> [(id, deletedDate)]
        self.html = {
            CN1: (FIX / "content_note_board.html").read_bytes(),
            CN2: b"<p>gammanoteword: the Gamma deal. sfcorpus</p>",
            CN3: b"<p>accountonlynoteword sfcorpus</p>",
        }
        self.force: dict[str, object] = {}
        self.mapped = {ALICE, BOB}
        self.batch = 2000
        self.wrong_instance = False
        self.fail_composite_for: set[str] = set()  # users whose query subrequest answers 500
        self.issued: dict[str, dict] = {}
        self.pages: dict[str, tuple] = {}
        self.calls: list[tuple] = []  # (time, host, method, path, query)
        self.probes: list[str] = []  # users asked about that no Keepfold member maps
        self.sub: list[str] = []  # the queries of every Composite request

    # -- the world, as the org would change it

    def stamp(self, sobject: str, rid: str, when: str, **fields) -> None:
        table = {"Opportunity": "opps", "Case": "cases", "Note": "notes"}[sobject]
        r = next(x for x in self.t[table] if x["Id"] == rid)
        r.update(fields, SystemModstamp=when)

    def paths(self, prefix: str = "") -> list[str]:
        return [p for _, _, _, p, _ in self.calls if p.startswith(prefix)]

    def queries(self, frm: str) -> list[str]:
        return [
            q
            for q in [*(q for _, _, _, p, q in self.calls if p.endswith("/query")), *self.sub]
            if f" FROM {frm}" in q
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
        assert u_.scheme == "https" and u_.hostname in (LOGIN, HOST) and u_.hostname in hosts, url
        q = dict(parse_qsl(u_.query, keep_blank_values=True))
        hdr = {k.lower(): v for k, v in (headers or {}).items()}
        path = u_.path
        self.calls.append((self.clock(), u_.hostname, method, path, q.get("q", u_.query)))
        if u_.hostname == LOGIN:
            assert path == "/services/oauth2/token"
            return self._token(method, body, hdr)
        tok = hdr.get("authorization", "").removeprefix("Bearer ")
        if tok not in self.issued:
            return 401, {}, (FIX / "error_invalid_session.json").read_bytes()
        for frag, f in self.force.items():
            if frag in path or frag in q.get("q", ""):
                if isinstance(f, Exception):
                    raise f
                return f[0], {}, f[1]
        status, out = self._route(method, path, q, body)
        raw = out if isinstance(out, bytes) else json.dumps(out).encode()
        if len(raw) > max_bytes:
            raise egress.EgressError("too_large")
        return status, {}, raw

    def _token(self, method, body, hdr):
        assert method == "POST" and hdr["content-type"] == "application/x-www-form-urlencoded"
        form = dict(parse_qsl(body.decode()))
        assert form["grant_type"] == "urn:ietf:params:oauth:grant-type:jwt-bearer"
        claims = jwt.decode(
            form["assertion"],
            PUB,
            algorithms=["RS256"],
            audience=f"https://{LOGIN}",
            options={"verify_exp": False},
        )
        assert claims["iss"] == CFG["client_id"] and claims["sub"] == CFG["username"]
        assert 0 < claims["exp"] - self.clock().timestamp() <= 180  # Salesforce's 3 minute bound
        out = fx("token_wrong_instance" if self.wrong_instance else "token")
        out["access_token"] += f"{len(self.issued) + 1:03d}"
        self.issued[out["access_token"]] = claims
        return 200, {}, json.dumps(out).encode()

    def _route(self, method, path, q, body):
        base = "/services/data/v62.0"
        assert path.startswith(base), path
        d = path.removeprefix(base)
        if d == "/limits":
            return 200, self.limits
        if d == "/query" or d == "/tooling/query":
            if d.startswith("/tooling"):
                return 200, self.rules
            return self._query(q["q"])
        if d.startswith("/query/"):
            return self._more(d.removeprefix("/query/"))
        if d == "/composite":
            assert method == "POST" and path.endswith("/composite")
            return 200, self._composite(json.loads(body))
        if m := re.fullmatch(r"/sobjects/(\w+)/deleted/", d):
            assert q["start"] < q["end"]
            ids = [{"id": x, "deletedDate": when} for x, when in self.deleted.get(m[1], [])]
            return 200, {
                "deletedRecords": ids,
                "earliestDateAvailable": "2026-11-01T00:00:00.000Z",
                "latestDateCovered": q["end"],
            }
        if m := re.fullmatch(r"/sobjects/ContentNote/(\w+)/Content", d):
            return (200, self.html[m[1]]) if m[1] in self.html else (404, [])
        raise AssertionError(path)

    def _composite(self, req):
        subs = req["compositeRequest"]
        assert len(subs) <= 5 and all(s["method"] == "GET" for s in subs)  # 5 queries at most
        out = []
        for s in subs:
            sp = urlsplit(s["url"])
            assert sp.path == "/services/data/v62.0/query"
            q = dict(parse_qsl(sp.query))["q"]
            self.sub.append(q)
            user = re.search(r"UserId = '(\w+)'", q)[1]
            if user in self.fail_composite_for:
                out.append(
                    {
                        "body": [{"errorCode": "UNKNOWN_EXCEPTION", "message": "x"}],
                        "httpStatusCode": 500,
                        "referenceId": s["referenceId"],
                    }
                )
                continue
            status, body = self._query(q)
            out.append({"body": body, "httpStatusCode": status, "referenceId": s["referenceId"]})
        return {"compositeResponse": out}

    def _table(self, name: str, q: str) -> list[dict]:
        if name == "UserRecordAccess":
            user = re.search(r"UserId = '(\w+)'", q)[1]
            if user not in self.mapped:
                self.probes.append(user)
                raise PermissionError
            return [
                {"UserId": a, "RecordId": r, "HasReadAccess": v}
                for (a, r), v in self.access.items()
            ]
        table = {
            "User": "users",
            "Opportunity": "opps",
            "Case": "cases",
            "CaseComment": "case_comments",
            "Note": "notes",
            "ContentNote": "content_notes",
            "EmailMessage": "email_messages",
            "ContentDocumentLink": "content_document_links",
            "FieldPermissions": "field_permissions",
            "ObjectPermissions": "object_permissions",
            "PermissionSetAssignment": "permset_assignments",
        }[name]
        return copy.deepcopy(self.t[table])

    def _query(self, q: str):
        m = _SOQL.fullmatch(q)
        assert m, q
        cols, name, cond, order, limit = m.groups()
        try:
            data = self._table(name, q)
        except PermissionError:
            return 403, [{"message": "no access", "errorCode": "INSUFFICIENT_ACCESS"}]
        if cond:
            data = [r for r in data if where(cond)(r)]
        for part in reversed((order or "").split(", ") if order else []):
            f, _, direction = part.partition(" ")
            data.sort(
                key=lambda r, f=f: (Row(r)[f] is None, Row(r)[f] or ""), reverse=direction == "DESC"
            )
        if limit:
            data = data[: int(limit)]
        picked = [
            {
                "attributes": {"type": name},
                **{
                    c: r.get(c) if "." not in c else r.get(c.split(".")[0])
                    for c in cols.split(", ")
                },
            }
            for r in data
        ]
        return 200, self._page(picked, 0)

    def _page(self, picked, off):
        part = picked[off : off + self.batch]
        out = {"totalSize": len(picked), "done": off + self.batch >= len(picked), "records": part}
        if not out["done"]:
            loc = f"01gFixture{len(self.pages):06d}-{off + self.batch}"
            self.pages[loc] = (picked, off + self.batch)
            out["nextRecordsUrl"] = f"/services/data/v62.0/query/{loc}"
        return out

    def _more(self, loc):
        if loc not in self.pages:
            return 404, []
        picked, off = self.pages[loc]
        return 200, self._page(picked, off)


# ---- harness ------------------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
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


def make(**over) -> Salesforce:
    return Salesforce(conn.check_config("salesforce", {**CFG, **over}) | {"cid": CID})


class Unit:
    """A real `_Http` over the fake, a fake clock and a `Salesforce` as `make` would build it, with
    the Y2 hints given by hand (`mapped`, `due`)."""

    def __init__(self, fake=None, mapped=(ALICE, BOB), **over):
        self.fake = fake or FakeSF(conn_kit.Clock(T0))
        self.clock = self.fake.clock
        self.over, self.mapped = {"emails": True, **over}, frozenset(mapped)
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
        run.http = self.http
        self.fresh()

    def fresh(self, **over):
        """A new turn: the connector's per-turn memos are empty (`make` runs every turn)."""
        self.c = make(**{**self.over, **over})
        self.c.mapped = self.mapped
        self.http.auth = self.c.auth(SECRET, self.http)
        self.http.limited = self.c.limited
        return self.c

    def sweep(self, cursor=None, limit=50, rounds=80):
        out = []
        for _ in range(rounds):
            got, cursor, more = self.c.changes(self.http, cursor, limit)
            out += got
            if not more:
                return out, cursor
        raise AssertionError("no end")

    def acl(self, scope):
        """The readers (Keepfold-less principals) of a scope, with `due` set as the pass would."""
        self.c.due = tuple(sorted(s for s, _ in self.c.scopes(self.http)))
        return self.c.acl(self.http, scope, None).readers


@pytest.fixture
def un():
    return Unit()


def keys(changes, deleted=False):
    return {c.key for c in changes if c.deleted is deleted}


# ---- config and registration --------------------------------------------------------------------


def test_config_is_cleaned_and_the_kind_defaults_are_the_plan_s():
    got = conn.check_config(
        "salesforce",
        {**CFG, "host": "Acme.My.Salesforce.com", "objects": ["case", "opportunity", "case"]},
    )
    assert got == {
        "host": HOST,
        "login_host": LOGIN,
        "client_id": CFG["client_id"],
        "username": CFG["username"],
        "objects": ["case", "opportunity"],
        "notes": True,
        "emails": False,
        "max_records": 5000,
        "acl_every_minutes": 30,
        "reconcile_every_minutes": 60,
    }
    k = conn.find_kind("salesforce")
    assert "conn_salesforce" in conn.KIND_MODULES and k is not None and not k.email_verified
    assert dict(k.defaults) == {"acl_every_minutes": 30, "reconcile_every_minutes": 60}
    assert conn.settings(got).stale_after == timedelta(minutes=60)  # the stale bound stays 60
    assert (
        conn.check_config(
            "salesforce",
            {
                **CFG,
                "login_host": "test.salesforce.com",
                "host": "acme--sbx.sandbox.my.salesforce.com",
                "emails": True,
                "max_records": 7,
            },
        )["emails"]
        is True
    )


@pytest.mark.parametrize(
    "over",
    [
        {"host": "acme.salesforce.com"},
        {"host": "evil.example"},
        {"host": ".my.salesforce.com"},
        {"host": "acme.my.salesforce.com.evil.example"},
        {"host": "acme.my.salesforce.com:443"},
        {"host": 5},
        {"login_host": "evil.example"},
        {"login_host": "login.salesforce.com.evil.test"},
        {"client_id": "short"},
        {"client_id": "bad id with spaces"},
        {"username": "no-at-sign"},
        {"username": "a'b@x.example"},
        {"objects": []},
        {"objects": ["account"]},
        {"objects": "case"},
        {"notes": "yes"},
        {"emails": 1},
        {"max_records": 0},
        {"max_records": 50_001},
        {"max_records": True},
        {"typo": 1},
        {"acl_every_minutes": 60},
    ],
)
def test_config_refuses_every_bad_value(over):
    with pytest.raises(ValueError):
        conn.check_config("salesforce", {**CFG, **over})


@pytest.mark.parametrize("missing", ["host", "client_id", "username"])
def test_config_needs_the_required_keys(missing):
    with pytest.raises(ValueError):
        conn.check_config("salesforce", {k: v for k, v in CFG.items() if k != missing})


def test_the_kind_names_its_two_hosts_and_nothing_else():
    assert set(make().hosts()) == {LOGIN, HOST}
    assert set(make(login_host="test.salesforce.com").hosts()) == {"test.salesforce.com", HOST}


# ---- auth ---------------------------------------------------------------------------------------


def test_the_token_comes_from_a_signed_assertion_and_only_from_the_login_host(un):
    assert [(h, m, p) for _, h, m, p, _ in un.fake.calls] == [
        (LOGIN, "POST", "/services/oauth2/token")
    ]
    assert un.http.auth["Authorization"].startswith("Bearer 00DFixtureSalesforceToken")


def test_t43_an_instance_url_on_another_host_fails_the_run_with_no_request_to_it(un):
    un.fake.wrong_instance = True
    with pytest.raises(SyncError) as e:
        un.fresh()
    assert e.value.reason == "instance_mismatch"
    assert {h for _, h, _, _, _ in un.fake.calls} == {LOGIN}  # nothing went to the org or another


def test_an_unusable_key_and_a_token_that_is_not_ascii_are_refused_by_reason_word(un):
    with pytest.raises(Denied) as e:
        un.c.auth(b"not a key", un.http)
    assert e.value.reason == "bad_credential" and "key" not in str(e.value)
    weak = der(rsa.generate_private_key(65537, 1024))
    with pytest.raises(Denied):
        un.c.auth(weak, un.http)


# ---- scopes: which records are mirrored ---------------------------------------------------------


def test_the_scopes_are_the_mirrorable_records_and_never_public(un):
    got = un.c.scopes(un.http)
    assert {s for s, _ in got} == SCOPES and not any(p for _, p in got)
    # not mirrored: the private note, a note on an account, a ContentNote linked only to an account
    assert not SCOPES & {f"note:{NOTE_PRIVATE}", f"note:{NOTE_ACCOUNT}", f"cnote:{CN3}"}


def test_objects_notes_and_emails_switches_decide_what_is_listed():
    un = Unit(objects=["opportunity"], emails=False)
    assert {s.split(":")[0] for s, _ in un.c.scopes(un.http)} == {"opp", "note", "cnote"}
    assert {s for s, _ in un.c.scopes(un.http) if s.startswith("note:")} == {f"note:{NOTE1}"}
    un = Unit(notes=False, emails=True)
    assert {s.split(":")[0] for s, _ in un.c.scopes(un.http)} == {"opp", "case", "email"}


def test_max_records_keeps_the_newest_records_of_each_object():
    un = Unit(max_records=1)
    got = {s for s, _ in un.c.scopes(un.http)}
    assert {s for s in got if s[:3] in ("opp", "cas")} == {f"opp:{OPP3}", f"case:{CASE2}"}


def test_query_more_is_followed_and_a_failing_page_gives_no_listing():
    un = Unit()
    un.fake.batch = 2
    assert {s for s, _ in un.c.scopes(un.http)} == SCOPES
    assert any("/query/01gFixture" in p for p in un.fake.paths())
    un.fake.force["/query/01gFixture"] = (500, b"{}")
    with pytest.raises(SyncError):
        un.fresh().scopes(un.http)  # nothing of a part is returned


def test_a_next_records_url_that_is_not_a_query_locator_is_refused(un):
    un.fake.batch = 2
    page = un.fake._query(
        "SELECT Id, SystemModstamp FROM Opportunity ORDER BY SystemModstamp "
        "DESC, Id DESC LIMIT 5000"
    )[1]
    for bad in (
        "https://evil.example/services/data/v62.0/query/01gAAAAAAAAAAAA-2",
        "/services/data/v62.0/sobjects/Account",
        "//evil.example/query/01gAAAAAAAAAAAA",
    ):
        page["nextRecordsUrl"] = bad
        un.fake.force["FROM Opportunity"] = (200, json.dumps(page).encode())
        with pytest.raises(SyncError):
            un.fresh().scopes(un.http)
    assert {h for _, h, _, _, _ in un.fake.calls} <= {LOGIN, HOST}


def test_keys_lists_the_scope_s_own_key_and_a_vanished_scope_is_not_found(un):
    assert un.c.keys(un.http, f"opp:{OPP1}") == [f"opp:{OPP1}"]
    with pytest.raises(NotFound):
        un.c.keys(un.http, f"opp:{i('006', 99)}")


# ---- the ACL: UserRecordAccess for mapped users, narrowed by FLS --------------------------------


def principals(*users):
    return frozenset(u(x) for x in users)


def test_a_mapped_user_with_read_access_reads_the_record_and_one_without_does_not(un):
    assert un.acl(f"opp:{OPP1}") == principals(ALICE, BOB)
    assert un.acl(f"opp:{OPP2}") == principals(ALICE)  # Bob has no HasReadAccess
    assert un.acl(f"opp:{OPP3}") == principals()  # only an unmapped user reads it
    assert un.acl(f"case:{CASE1}") == principals(BOB)


def asked_users(un) -> set[str]:
    return {
        m for q in un.fake.queries("UserRecordAccess") for m in re.findall(r"UserId = '(\w+)'", q)
    }


def test_t41_no_userrecordaccess_question_is_ever_sent_for_an_unmapped_user(un):
    for s, _ in un.c.scopes(un.http):
        un.acl(s)
    asked = asked_users(un)
    assert asked == {ALICE, BOB} and un.fake.probes == []


def test_t41_a_mapped_user_who_is_inactive_or_not_standard_is_never_asked_or_granted():
    un = Unit(mapped=(ALICE, BOB, PORTAL, GONE))
    assert un.acl(f"opp:{OPP1}") == principals(ALICE, BOB)
    asked = asked_users(un)
    assert asked == {ALICE, BOB}  # the portal and the inactive user stay out of every query


def test_t41_a_connector_that_was_never_given_the_hints_grants_nobody_and_asks_nobody():
    un = Unit()
    un.c.mapped = frozenset()
    assert un.acl(f"opp:{OPP1}") == principals()
    assert un.fake.queries("UserRecordAccess") == []


def test_t42_a_user_who_reads_the_record_but_not_its_description_sees_nothing_of_it(un):
    un.fake.t["permset_assignments"] = [
        a for a in un.fake.t["permset_assignments"] if a["PermissionSetId"] != PS_C
    ]  # Bob loses Description
    assert un.acl(f"opp:{OPP1}") == principals(ALICE)  # Bob has HasReadAccess, but no FLS
    assert un.acl(f"case:{CASE1}") == principals(BOB)  # Case fields are all readable by Bob


def test_t42_field_access_granted_only_through_a_permission_set_group_grants_nothing(un):
    for a in un.fake.t["permset_assignments"]:
        if a["PermissionSetId"] == PS_C:
            a["PermissionSetGroupId"] = "0PG000000000001AAA"
    assert un.acl(f"opp:{OPP1}") == principals(ALICE)


def test_t42_object_read_is_needed_as_well_as_the_fields(un):
    un.fake.t["object_permissions"] = [
        p
        for p in un.fake.t["object_permissions"]
        if (p["ParentId"], p["SobjectType"]) != (PS_A, "Case")
    ]
    assert un.acl(f"case:{CASE2}") == principals(BOB)  # Alice lost Case read


def test_a_case_comment_a_case_email_and_a_case_note_follow_the_case_readers(un):
    assert un.acl(f"email:{EMAIL1}") == un.acl(f"case:{CASE1}") == principals(BOB)
    assert un.acl(f"note:{NOTE_CASE}") == principals(BOB)
    body = un.c.text(un.http, f"case:{CASE1}").body
    assert "commentoneword" in body and "Status: Open" in body  # the comment is in the Case item
    assert "commenttwoword" not in body


def test_a_note_follows_its_opportunity_and_a_private_note_never_reaches_the_store(un):
    assert un.acl(f"note:{NOTE1}") == principals(ALICE, BOB)
    assert un.c.text(un.http, f"note:{NOTE_PRIVATE}") is None
    assert un.c.text(un.http, f"note:{NOTE_ACCOUNT}") is not None  # readable: but never listed


def test_t40_a_content_note_is_visible_to_the_union_of_its_mirrored_parents_readers(un):
    assert un.acl(f"cnote:{CN1}") == principals(ALICE, BOB)  # opp1 (Alice, Bob) + opp2 (Alice)
    assert un.acl(f"cnote:{CN2}") == principals()  # opp3 only: nobody mapped reads it
    assert f"cnote:{CN3}" not in {s for s, _ in un.c.scopes(un.http)}  # linked to an account only
    # the link to a user (Carol) and the library grant nobody: Carol is not even asked about
    assert CAROL not in " ".join(un.fake.queries("UserRecordAccess"))


def test_the_acl_is_unchanged_when_the_readers_are_and_a_vanished_scope_is_not_found(un):
    first = un.c.acl(un.http, f"opp:{OPP1}", None)
    with pytest.raises(conn.Unchanged):
        un.fresh().acl(un.http, f"opp:{OPP1}", first.etag)
    with pytest.raises(NotFound):
        un.c.acl(un.http, f"opp:{i('006', 99)}", None)
    with pytest.raises(NotFound):
        un.c.acl(un.http, "junk", None)


def test_one_pass_asks_in_one_composite_for_every_due_record_for_every_mapped_user():
    un = Unit()
    un.c.due = tuple(sorted(s for s, _ in un.c.scopes(un.http)))
    n = len(un.fake.paths("/services/data/v62.0/composite"))
    for s in un.c.due:
        un.c.acl(un.http, s, None)
    # 5 records x 2 users: 2 queries in 1 Composite request, however many scopes the pass walks
    assert len(un.fake.paths("/services/data/v62.0/composite")) - n == 1


def test_records_beyond_one_chunk_take_one_query_per_user_per_200_records():
    un = Unit()
    many = [i("006", 1000 + n) for n in range(450)]
    un.fake.t["opps"] += [
        {"Id": x, "Name": "n", "SystemModstamp": "2026-11-01T00:00:00.000+0000"} for x in many
    ]
    for x in many:
        un.fake.access[ALICE, x] = un.fake.access[BOB, x] = True
    un.c.due = tuple(sorted(s for s, _ in un.c.scopes(un.http)))
    n = len(un.fake.paths("/services/data/v62.0/composite"))
    for s in un.c.due:
        un.c.acl(un.http, s, None)
    # 455 records: three misses, each filling a chunk of 200 for 2 users: 6 queries, 3 requests
    assert len(un.fake.queries("UserRecordAccess")) == 6
    assert len(un.fake.paths("/services/data/v62.0/composite")) - n == 3


def test_t45_a_partial_composite_answer_writes_no_acl_for_its_records_and_is_not_retried(un):
    un.fake.fail_composite_for = {BOB}
    un.c.due = tuple(sorted(s for s, _ in un.c.scopes(un.http)))
    n = len(un.fake.queries("UserRecordAccess"))
    for s in un.c.due:
        if s.startswith(("opp:", "case:")):
            with pytest.raises(SyncError) as e:
                un.c.acl(un.http, s, None)
            assert e.value.reason == "partial_composite"
    assert len(un.fake.queries("UserRecordAccess")) - n == 2  # one failed try, then no retry


# ---- restriction rules, quota -------------------------------------------------------------------


def test_t44_a_restriction_rule_on_case_stops_every_case_kind_and_only_those():
    un = Unit()
    un.fake.rules = fx("restriction_rules_on_case")
    got = {s.split(":")[0] for s, _ in un.c.scopes(un.http)}
    assert got == {"opp", "note", "cnote"}  # no case, no case note, no case email
    assert un.c.text(un.http, f"case:{CASE1}") is None
    assert un.c.text(un.http, f"email:{EMAIL1}") is None
    assert un.c.text(un.http, f"opp:{OPP1}") is not None


def test_t44_a_restriction_rule_query_that_is_denied_stops_the_sync_with_a_reason_word(un):
    un.fake.force["/tooling/query"] = (403, b"[]")
    with pytest.raises(Denied) as e:
        un.c.scopes(un.http)
    assert e.value.reason == "rules_unreadable"
    assert [p for p in un.fake.paths("/services/data/v62.0/query")] == []  # nothing mirrored read


def test_t45_less_than_a_fifth_of_the_daily_requests_left_pauses_for_an_hour_before_any_read(un):
    un.fake.limits = fx("limits_low")  # 15% left
    with pytest.raises(RateLimited) as e:
        un.c.scopes(un.http)
    assert e.value.until == un.clock() + timedelta(hours=1)
    assert un.fake.paths("/services/data/v62.0/query") == []
    un.fake.limits = {"DailyApiRequests": {"Max": 100000, "Remaining": 20000}}  # exactly 20%
    assert un.fresh().scopes(un.http)


def test_a_request_limit_answer_pauses_for_an_hour_not_a_minute(un):
    un.fake.force["FROM Opportunity"] = (403, (FIX / "error_request_limit.json").read_bytes())
    with pytest.raises(RateLimited) as e:
        un.c.scopes(un.http)
    assert e.value.until == un.clock() + timedelta(hours=1)


# ---- changes, text, identities ------------------------------------------------------------------


def test_the_first_sweep_lists_every_mirrored_record_with_its_text_and_then_nothing(un):
    got, cursor = un.sweep()
    assert keys(got) == SCOPES - {f"cnote:{CN2}"} | {f"cnote:{CN2}"}  # every one, once
    assert not keys(got, deleted=True) and len({c.key for c in got}) == len(got)
    again, _ = Unit(un.fake).sweep(cursor)
    assert again == []


def test_a_change_to_one_record_is_the_only_change_the_next_sweep_returns(un):
    _, cursor = un.sweep()
    un.clock.advance(minutes=6)
    un.fake.stamp("Opportunity", OPP2, "2026-12-10T12:03:00.000+0000", NextStep="Sign")
    got, _ = Unit(un.fake).sweep(cursor)
    assert keys(got) == {f"opp:{OPP2}"}
    assert "Sign" in Unit(un.fake).c.text(Unit(un.fake).http, f"opp:{OPP2}").body


def test_a_comment_added_to_a_case_refreshes_the_case_item(un):
    _, cursor = un.sweep()
    un.fake.t["case_comments"].append(
        {
            "Id": i("00a", 9),
            "ParentId": CASE2,
            "CommentBody": "latecommentword",
            "IsPublished": True,
            "CreatedDate": "2026-12-10T12:05:00.000+0000",
            "SystemModstamp": "2026-12-10T12:05:00.000+0000",
        }
    )
    un.clock.advance(minutes=6)
    other = Unit(un.fake)
    got, _ = other.sweep(cursor)
    assert keys(got) == {f"case:{CASE2}"}
    assert "latecommentword" in other.c.text(other.http, f"case:{CASE2}").body


def test_a_record_deleted_in_the_org_is_a_deletion_change_at_once(un):
    _, cursor = un.sweep()
    un.clock.advance(minutes=6)
    un.fake.deleted = {
        "Opportunity": [(OPP3, "2026-12-10T12:04:00.000Z")],
        "Note": [(NOTE1, "2026-12-10T12:04:00.000Z")],
    }
    got, _ = Unit(un.fake).sweep(cursor)
    assert keys(got, deleted=True) == {f"opp:{OPP3}", f"note:{NOTE1}"}


def test_a_long_deleted_list_is_read_in_slices_of_one_window_and_nothing_is_lost_or_doubled(un):
    _, cursor = un.sweep()
    un.clock.advance(minutes=6)
    ids = [i("006", 2000 + n) for n in range(130)]
    un.fake.deleted = {"Opportunity": [(x, "2026-12-10T12:04:00.000Z") for x in ids]}
    other, seen = Unit(un.fake), []
    for _ in range(10):
        got, cursor, more = other.c.changes(other.http, cursor, 50)
        assert len(got) <= 50
        seen += [c.key for c in got]
        if not more:
            break
    assert sorted(seen) == sorted(f"opp:{x}" for x in ids)


def test_text_of_each_kind_is_built_from_the_fixed_fields_and_marked_by_origin(un):
    opp = un.c.text(un.http, f"opp:{OPP1}")
    assert opp.title == "Alpha renewal" and opp.origin == "member" and opp.kind == "opp"
    assert "Stage: Negotiation" in opp.body and "alphaoppword" in opp.body
    assert opp.url == f"https://{HOST}/{OPP1}" and "Amount" not in opp.body
    assert un.c.text(un.http, f"case:{CASE1}").origin == "external"
    mail = un.c.text(un.http, f"email:{EMAIL1}")
    assert mail.origin == "external" and mail.author == "A. Customer"
    cn = un.c.text(un.http, f"cnote:{CN1}")
    assert "boardnoteword" in cn.body and "Second line" in cn.body
    assert "alert" not in cn.body and "<p>" not in cn.body  # tags and scripts are gone


def test_text_of_a_missing_record_a_bad_key_and_a_stopped_kind_is_none(un):
    assert un.c.text(un.http, f"opp:{i('006', 99)}") is None
    assert un.c.text(un.http, "opp:short") is None and un.c.text(un.http, "junk") is None
    assert Unit(emails=False).c.text(Unit(emails=False).http, f"email:{EMAIL1}") is None


def test_identities_are_the_active_standard_users_by_login_email_and_federation_id(un):
    got = un.c.identities(un.http)
    assert {x[0] for x in got} == {ALICE, BOB, CAROL}  # not the portal user, not the inactive one
    assert (ALICE, "idp", "a@firm.test") in got and (BOB, "login", "bob.sf@firm.example") in got
    assert not [x for x in got if x[0] == BOB and x[1] == "idp"]  # Bob has no federation id


def test_a_soql_cursor_in_the_store_that_is_not_a_literal_is_never_sent(un):
    bad = json.dumps({"p": 0, "s": {"opp": {"t": "x' OR Name != '", "i": "y' OR Id != 'z"}}})
    got, _, _ = un.c.changes(un.http, bad, 50)
    assert keys(got) == {f"opp:{OPP1}", f"opp:{OPP2}", f"opp:{OPP3}"}  # restarted from the oldest
    sent = " ".join(un.fake.queries("Opportunity"))
    assert "x'" not in sent and "OR Name" not in sent


# ---- end to end through the sync job ------------------------------------------------------------


class World:
    """`conn_sync.sync_all` with the fake org as `fetch`, a fake clock and a fake credential. The
    team has Alice and Bob: Alice's federation id maps her; Bob is mapped by an admin."""

    def __init__(self, root, cfg=None, store=None):
        self.root, self.clock = root, conn_kit.Clock(T0)
        self.fake = FakeSF(self.clock)
        self.team = store or Store(root)
        mk = {x["email"]: x["id"] for x in self.team.users_list()}
        self.uid = {
            n: mk.get(f"{n}@firm.test") or self.team.users_add(f"{n}@firm.test", n, "member")
            for n in ("a", "b")
        }
        self.team.connectors_add(
            CID,
            "salesforce",
            conn.check_config("salesforce", {**CFG, "emails": True, **(cfg or {})}),
            ["*"],
            "t",
        )
        self.team.conn_ids_set(CID, BOB, self.uid["b"], "admin", "t")
        credstore.put(conn.cred_name(CID), SECRET)

    def sync(self):
        return conn_sync.sync_all(
            self.root, clock=self.clock, rng=lambda: 1.0, fetch=self.fake
        ).get(CID)

    def settle(self):
        """The first turn maps Alice (the identities pass runs after the ACL pass), so she reads
        nothing yet; the next ACL pass, 31 minutes on, covers her."""
        self.sync()
        self.advance(minutes=31)
        return self.sync()

    def advance(self, **kw):
        self.clock.advance(**kw)

    def reader(self):
        return ConnStore.reader(self.root, CID, "salesforce", self.clock)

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
                for h in s.search(mine, "sfcorpus", stale_after=timedelta(hours=1), limit=200)
            }
        finally:
            s.close()


@pytest.fixture
def world(team_root):
    return World(team_root)


def k(kind, *ids):
    return {f"{kind}:{x}" for x in ids}


def test_the_first_sync_shows_each_person_what_salesforce_shows_them_and_nothing_wider(world):
    r = world.sync()
    assert r["error"] == "none" and r["scopes_failed"] == 0 and r["items"] == len(SCOPES)
    assert world.stored() == SCOPES
    assert world.visible("a") == set()  # not mapped when this ACL pass ran: nothing until the next
    assert world.visible("b") == k("opp", OPP1) | k("case", CASE1, CASE2) | k(
        "note", NOTE1, NOTE_CASE
    ) | k("cnote", CN1) | k("email", EMAIL1)
    world.advance(minutes=31)
    assert world.sync()["error"] == "none"
    # Alice: opp1, opp2, case2, the opp1 note, the Board ContentNote. Bob: opp1, both cases, the
    # opp1 note, the case note, the Board ContentNote and the case email.
    assert world.visible("a") == k("opp", OPP1, OPP2) | k("case", CASE2) | k("note", NOTE1) | k(
        "cnote", CN1
    )
    assert world.visible("b") == k("opp", OPP1) | k("case", CASE1, CASE2) | k(
        "note", NOTE1, NOTE_CASE
    ) | k("cnote", CN1) | k("email", EMAIL1)
    assert world.visible("nobody") == set()  # no public scope exists in this kind
    s = world.reader()
    readers = {r[0] for r in s._q("SELECT principal FROM readers")}
    s.close()
    assert "*" not in readers and all(conn.reader_ok(CID, p, False) for p in readers)
    assert {x["ext"] for x in world.team.conn_ids_list(cid=CID)} == {ALICE, BOB}


def test_alice_is_mapped_by_her_federation_id_and_the_mapping_is_the_idp_one(world):
    world.sync()
    rows = {r["ext"]: r["how"] for r in world.team.conn_ids_list(cid=CID)}
    assert rows == {ALICE: "idp", BOB: "admin"}  # no email mapping: no team domain (L4)


def test_a_sharing_change_is_seen_at_the_next_acl_pass_without_any_systemmodstamp_change(world):
    world.settle()
    assert "opp:" + OPP2 in world.visible("a") and "opp:" + OPP2 not in world.visible("b")
    world.fake.access[BOB, OPP2] = True  # a sharing rule now reaches Bob
    world.fake.access[ALICE, OPP2] = False
    world.advance(minutes=31)
    r = world.sync()
    assert r["acls"] >= 1 and r["updated"] == 0  # the record itself did not change
    assert "opp:" + OPP2 in world.visible("b") and "opp:" + OPP2 not in world.visible("a")


def test_the_acl_pass_is_every_30_minutes_by_default_and_stale_after_is_60(world):
    world.sync()
    n = len(world.fake.queries("UserRecordAccess"))
    world.advance(minutes=29)
    world.sync()
    assert len(world.fake.queries("UserRecordAccess")) == n  # not due yet
    world.advance(minutes=2)
    world.sync()
    assert len(world.fake.queries("UserRecordAccess")) > n
    world.advance(minutes=61)  # the job is dead: nothing verifies the scopes any more
    assert world.visible("a") == set() == world.visible("b")


def test_a_person_losing_access_upstream_loses_the_record_at_the_next_acl_pass(world):
    world.sync()
    world.fake.access[BOB, OPP1] = False
    world.advance(minutes=31)
    world.sync()
    assert "opp:" + OPP1 not in world.visible("b") and "note:" + NOTE1 not in world.visible("b")
    assert "cnote:" + CN1 not in world.visible("b") and "opp:" + OPP1 in world.visible("a")


def test_a_user_turned_inactive_leaves_every_acl_at_the_next_pass(world):
    world.sync()
    next(r for r in world.fake.t["users"] if r["Id"] == BOB)["IsActive"] = False
    world.advance(minutes=31)
    world.sync()
    assert world.visible("b") == set() and world.visible("a")


def test_t44_a_restriction_rule_on_case_removes_every_case_item_in_the_next_scopes_pass(world):
    world.sync()
    assert k("case", CASE1) <= world.stored()
    world.fake.rules = fx("restriction_rules_on_case")
    world.advance(minutes=31)
    r = world.sync()
    assert r["scopes_gone"] >= 4
    assert not {s for s in world.stored() if s.startswith(("case:", "email:"))}
    assert f"note:{NOTE_CASE}" not in world.stored() and f"opp:{OPP1}" in world.stored()


def test_t44_a_denied_restriction_rule_query_stops_the_sync_and_stores_nothing(team_root):
    w = World(team_root)
    w.fake.force["/tooling/query"] = (403, b"[]")
    r = w.sync()
    assert r["error"] == "rules_unreadable" and w.stored() == set()


def test_t43_a_token_for_another_org_fails_the_run_and_no_request_reaches_it(team_root):
    w = World(team_root)
    w.fake.wrong_instance = True
    r = w.sync()
    assert r["error"] == "instance_mismatch" and w.stored() == set()
    assert {h for _, h, _, _, _ in w.fake.calls} == {LOGIN}


def test_t45_low_daily_requests_pause_the_connector_with_no_partial_write(team_root):
    w = World(team_root)
    w.fake.limits = fx("limits_low")
    r = w.sync()
    assert r["error"] == "rate_limited" and w.stored() == set() and r["acls"] == 0
    assert not w.fake.queries("Opportunity")
    assert w.sync() is None  # held until the pause is over
    w.advance(minutes=59)
    assert w.sync() is None
    w.fake.limits = fx("limits_ok")
    w.advance(minutes=2)
    assert w.sync()["error"] == "none" and w.stored() == SCOPES


def test_a_request_limit_answer_mid_run_pauses_for_an_hour_and_keeps_what_was_written(world):
    world.sync()
    world.fake.force["composite"] = (403, (FIX / "error_request_limit.json").read_bytes())
    world.advance(minutes=31)
    r = world.sync()
    assert r["error"] == "rate_limited" and r["scopes_failed"] == 0
    world.fake.force.clear()
    world.advance(minutes=30)
    assert world.sync() is None
    world.advance(minutes=31)
    assert world.sync()["error"] == "none"
    assert world.visible("a")


def test_t45_a_partial_composite_error_writes_no_acl_and_the_old_acl_stands_until_stale(world):
    world.settle()
    world.fake.fail_composite_for = {BOB}
    world.fake.access[ALICE, OPP1] = False  # a change that the failed batch must not apply
    world.advance(minutes=31)
    r = world.sync()
    assert r["scopes_failed"] >= 1 and r["acls"] == 0
    assert "opp:" + OPP1 in world.visible("a")  # the last good ACL stands
    world.advance(minutes=31)
    world.sync()
    world.advance(minutes=31)
    world.sync()
    assert world.visible("a") == set()  # past stale_after: hidden, never open


def test_a_deleted_record_goes_with_the_next_changes_pass_and_the_reconcile_heals_a_loss(world):
    world.sync()
    world.fake.deleted = {"Case": [(CASE2, "2026-12-10T12:04:00.000Z")]}
    world.fake.t["cases"] = [c for c in world.fake.t["cases"] if c["Id"] != CASE2]
    world.advance(minutes=6)
    world.sync()
    assert f"case:{CASE2}" not in world.stored()
    s = ConnStore.writer(world.root, CID, "salesforce", world.clock)
    s.delete_item(f"opp:{OPP2}")  # an item lost (a page cut by a budget, say)
    s.close()
    world.advance(minutes=61)
    world.sync()
    assert f"opp:{OPP2}" in world.stored()


def test_an_invalid_session_is_a_denied_not_a_crash_and_is_retried_with_a_new_token(world):
    world.sync()
    world.fake.issued.clear()  # the org dropped our session
    world.advance(minutes=31)
    r = world.sync()
    assert r["error"] in ("none", "denied")  # a fresh token is bought at the start of the turn
    assert len(world.fake.issued) >= 1


def test_no_secret_token_or_upstream_text_reaches_a_file_a_log_or_the_audit_chain(world, caplog):
    caplog.set_level(logging.DEBUG)
    r = world.sync()
    leak = f"upstream said {sorted(world.fake.issued)[0]} and {SECRET[:12]!r}".encode()
    world.fake.force["FROM Opportunity"] = (500, leak)
    world.advance(minutes=6)
    r2 = world.sync()
    world.fake.force["composite"] = (403, leak)
    world.advance(minutes=31)
    r3 = world.sync()
    world.fake.force.clear()
    world.advance(minutes=31)
    world.sync()
    blobs = b"".join(
        p.read_bytes()
        for p in Path(world.root).rglob("*")
        if p.is_file()
        and p.suffix in (".db", ".jsonl", ".yaml", ".log", "")
        and "-wal" not in p.name
        and "-shm" not in p.name
    )
    logs = caplog.text + repr(r) + repr(r2) + repr(r3)
    for tok in world.fake.issued:
        assert tok not in logs and tok.encode() not in blobs
    assert SECRET not in blobs and b"upstream said" not in blobs and "upstream said" not in logs
    assert "salesforce.com" not in logs and "PRIVATE KEY" not in logs
    assert "Bearer" not in logs and "assertion" not in logs


# ---- the member surfaces: find and read, as paired askers ---------------------------------------


@pytest.fixture
def gate(team_root, team_cfg, https_app, monkeypatch):
    monkeypatch.setattr(web_auth, "limiter", local_auth.Limiter(limit=10_000))
    w = sign_in_both(build_world(team_root, team_cfg, https_app))
    world = World(w.root, store=w.store)
    monkeypatch.setattr(federate, "_now", world.clock)  # the stale bound runs on the fake clock
    assert world.settle()["error"] == "none"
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


def test_a_record_is_found_and_read_by_those_salesforce_lets_read_it_and_nobody_else(gate):
    w, world = gate
    assert {h["title"] for h in run(w, "a", federate.find, "betaoppword")} == {"Beta expansion"}
    assert (
        run(w, "b", federate.find, "betaoppword")
        == []
        == run(w, "admin", federate.find, "betaoppword")
    )
    ref = ref_of(world, f"opp:{OPP2}")
    out = run(w, "a", federate.read, ref)
    assert out["space"] == "conn-sf" and "betaoppword" in out["text"] and out["origin"] == "member"
    ghost = conn.make_ref(CID, "i-" + "0" * 26)
    for who in ("b", "admin"):  # not a reader, and a missing id: one and the same error
        for r in (ref, ghost):
            with pytest.raises(VaultError) as e:
                run(w, who, federate.read, r)
            assert e.value.code == "unknown_id" and str(e.value) == federate._missing(r).args[0]
        for q in ("betaoppword", "beta expansion", "second site"):
            assert "betaoppword" not in json.dumps(run(w, who, federate.find, q))
            assert "betaoppword" not in json.dumps(run(w, who, federate.recall, q))


def test_a_record_only_an_unmapped_salesforce_user_reads_is_found_by_nobody(gate):
    w, world = gate
    for who in ("a", "b", "admin"):
        assert run(w, who, federate.find, "gammaoppword") == []
        assert "Gamma" not in json.dumps(run(w, who, federate.find, "gamma secret"))


def test_case_text_comments_and_emails_reach_only_the_case_readers(gate):
    w, world = gate
    assert run(w, "a", federate.find, "caseoneword") == []  # Alice cannot open case 1
    for word in ("commentoneword", "emailoneword", "casenoteword"):
        assert run(w, "a", federate.find, word) == []
        assert run(w, "admin", federate.find, word) == []
    assert {h["title"] for h in run(w, "b", federate.find, "commentoneword")} == {"Login fails"}
    assert {h["title"] for h in run(w, "b", federate.find, "emailoneword")} == {"Re: login fails"}
    mail = run(w, "b", federate.read, ref_of(world, f"email:{EMAIL1}"))
    assert mail["origin"] == "external"


def test_a_private_note_and_an_account_note_are_found_by_nobody(gate):
    w, world = gate
    for who in ("a", "b", "admin"):
        assert run(w, who, federate.find, "privatenoteword") == []
        assert run(w, who, federate.find, "accountnoteword") == []


def test_a_stale_scope_hides_for_members_too(gate):
    w, world = gate
    assert run(w, "a", federate.find, "alphaoppword")
    world.fake.force["composite"] = (500, b"{}")
    for _ in range(6):
        world.advance(minutes=31)
        world.sync()
    assert run(w, "a", federate.find, "alphaoppword") == []  # past stale_after: hidden, not open


def test_the_egress_row_and_the_hosts_are_registered():
    row = next(r for r in egress.REGISTRY if "`salesforce` connector" in r.dest)
    assert "login.salesforce.com" in row.dest and "never a member's name" in row.what


def test_a_record_answer_carrying_another_id_is_a_bad_answer_not_an_item(un):
    page = {"done": True, "records": [{"Id": OPP2, "Name": "x"}]}
    un.fake.force[f"WHERE Id = '{OPP1}'"] = (200, json.dumps(page).encode())
    with pytest.raises(SyncError) as e:
        un.c.text(un.http, f"opp:{OPP1}")
    assert e.value.reason == "bad_answer"
