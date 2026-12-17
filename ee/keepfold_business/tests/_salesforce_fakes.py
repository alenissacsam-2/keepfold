"""Shared fakes and fixtures for the Salesforce connector tests, not collected by pytest."""

from __future__ import annotations

import copy
import json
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
from keepfold_business import conn, conn_ids, conn_sync, egress, federate, local_auth, web_auth
from keepfold_business.conn_salesforce import Salesforce
from keepfold_business.conn_store import ConnStore
from keepfold_business.store import Store
from keepfold_business.web_member import indexes

from keepfold import credstore, seams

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


# ---- the ACL: UserRecordAccess for mapped users, narrowed by FLS --------------------------------


def principals(*users):
    return frozenset(u(x) for x in users)


def asked_users(un) -> set[str]:
    return {
        m for q in un.fake.queries("UserRecordAccess") for m in re.findall(r"UserId = '(\w+)'", q)
    }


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
