"""Shared fakes and fixtures for the Teams connector tests, not collected by pytest."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit

import conn_kit
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from gate_kit import build_world, caller_of, sign_in_both
from keepfold_business import (
    conn,
    conn_graph,
    conn_sync,
    conn_teams,
    federate,
    local_auth,
    web_auth,
)
from keepfold_business.conn_store import ConnStore
from keepfold_business.conn_teams import Teams, thread_key
from keepfold_business.web_member import indexes

from keepfold import credstore, seams

FIX = Path(__file__).parent / "fixtures" / "teams"


CID = "tm"


TENANT, CLIENT = "11111111-2222-4333-8444-555555555555", "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"


GRAPH, LOGIN = "graph.microsoft.com", "login.microsoftonline.com"


T0 = "2026-12-08T12:00:00Z"


T1, T2 = "30000000-0000-4000-8000-000000000001", "30000000-0000-4000-8000-000000000002"


GEN, PRIV, SHARED = (
    f"19:{n}@thread.tacv2" for n in ("aaaa1111general", "bbbb2222private", "cccc3333shared")
)


ODD, OPS = "19:dddd4444odd@thread.tacv2", "19:eeee5555ops@thread.tacv2"


U = {n: f"10000000-0000-4000-8000-00000000000{n}" for n in "123456"}


X1 = "10000000-0000-4000-8000-0000000000f1"  # a member of another tenant, not in /users


SECRET = "UpstreamSecret987"


WORD = "teamscorpus"


K_GEN1, K_GEN20 = thread_key(T1, GEN, "1700000000001"), thread_key(T1, GEN, "1700000000020")


K_GEN80, K_PRIV = thread_key(T1, GEN, "1700000000080"), thread_key(T1, PRIV, "1700000000010")


K_SHARED, K_OPS = thread_key(T1, SHARED, "1700000000030"), thread_key(T2, OPS, "1700000000060")


S_GEN, S_PRIV, S_SHARED, S_OPS = (
    conn_teams.scope_of(t, c) for t, c in ((T1, GEN), (T1, PRIV), (T1, SHARED), (T2, OPS))
)


def fx(name: str):
    return json.loads((FIX / f"{name}.json").read_text(encoding="utf-8"))


def prin(tag: str, ext: str) -> str:
    return conn.principal(CID, tag, ext)


def new_key() -> bytes:
    return rsa.generate_private_key(65537, 2048).private_bytes(
        serialization.Encoding.DER, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )


KEY = new_key()


PUB = serialization.load_der_private_key(KEY, None).public_key()


RAW = {
    "tenant": TENANT,
    "client_id": CLIENT,
    "thumbprint": hashlib.sha256(b"the certificate").hexdigest(),
    "teams": [T2, T1],
}


CFG = conn.check_config("teams", RAW) | {"cid": CID}


def stamp(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def msg(
    mid: str,
    chan: str,
    text: str,
    *,
    team: str = T1,
    reply: str | None = None,
    by: str = U["1"],
    mod: str = "2026-12-07T10:00:00.000Z",
    deleted: bool = False,
    subject=None,
) -> dict:
    return {
        "id": mid,
        "replyToId": reply,
        "messageType": "message",
        "createdDateTime": mod,
        "lastModifiedDateTime": mod,
        "deletedDateTime": mod if deleted else None,
        "subject": subject,
        "from": {"user": {"id": by, "displayName": "Alice"}},
        "body": {"contentType": "text", "content": text},
        "webUrl": f"https://teams.microsoft.com/l/message/{chan}/{mid}",
        "channelIdentity": {"teamId": team, "channelId": chan},
    }


class FakeTeams:
    """`egress.fetch_raw` for the token endpoint and Graph. `msgs` (a flat list, replies carry
    `replyToId`), the member lists, `channels` and `users` are what upstream holds (a test edits
    them); `status` forces a status for a path; `page` is the page size of every list (0 = one
    page); `calls` records (method, host, path, query, lower-cased headers)."""

    def __init__(self):
        self.users, self.domains, self.teams = fx("users"), fx("domains"), fx("teams")
        self.channels = {T1: fx("channels_t1"), T2: fx("channels_t2")}
        self.tmembers = {T1: fx("members_t1"), T2: fx("members_t2")}
        self.cmembers = {(T1, PRIV): fx("allmembers_priv"), (T1, SHARED): fx("allmembers_shared")}
        self.msgs: list[dict] = fx("messages")
        self.status: dict[str, int] = {}
        self.page = 3
        self.shared_in_all = False
        self.expire_tokens = False
        self.calls: list[tuple[str, str, str, dict, dict]] = []
        self.issued: list[str] = []

    def calls_to(self, suffix: str):
        return [c for c in self.calls if c[2].endswith(suffix)]

    def kind_of(self, team: str, chan: str) -> str | None:
        return next(
            (
                c["membershipType"]
                for c in self.channels.get(team, {"value": []})["value"]
                if c["id"] == chan
            ),
            None,
        )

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
            return st, {}, b"upstream said " + SECRET.encode()
        if method == "POST":
            return self._token(url, body)
        assert u.hostname == GRAPH, u.hostname
        assert hdr.get("authorization", "").startswith("Bearer tok-" + GRAPH + "-")
        return self._graph(path, q)

    def _token(self, url, body):
        form = dict(parse_qsl(body.decode()))
        jwt.decode(
            form["client_assertion"],
            PUB,
            algorithms=["PS256"],
            audience=url.split("?")[0],
            options={"verify_exp": False, "verify_nbf": False, "verify_iat": False},
        )
        tok = f"tok-{urlsplit(form['scope']).hostname}-{len(self.issued) + 1}"
        self.issued.append(tok)
        return (
            200,
            {},
            json.dumps({"token_type": "Bearer", "expires_in": 3599, "access_token": tok}).encode(),
        )

    @staticmethod
    def _ok(obj):
        return 200, {}, json.dumps(obj).encode()

    def _list(self, rows, path, q):
        start = int(q.get("$skiptoken", 0))
        size = self.page or len(rows) or 1
        out = {"value": rows[start : start + size]}
        if start + size < len(rows):
            nq = {k: v for k, v in q.items() if k != "$skiptoken"} | {"$skiptoken": start + size}
            out["@odata.nextLink"] = f"https://{GRAPH}{path}?" + urlencode(nq, quote_via=quote)
        return self._ok(out)

    def _of(self, team, chan=None):
        return [
            m
            for m in self.msgs
            if m["channelIdentity"]["teamId"] == team
            and (chan is None or m["channelIdentity"]["channelId"] == chan)
        ]

    def _graph(self, path, q):
        if path == "/v1.0/users":
            return self._ok(self.users)
        if path == "/v1.0/domains":
            return self._ok(self.domains)
        if path == "/v1.0/teams":
            return self._list(self.teams["value"], path, q)
        m = re.fullmatch(r"/v1.0/teams/([^/]+)/(channels|members|channels/getAllMessages)", path)
        if m:
            team, what = m[1], m[2]
            if team not in self.channels:
                return 404, {}, b"{}"
            if what == "channels":
                return self._list(self.channels[team]["value"], path, q)
            if what == "members":
                return self._list(self.tmembers[team]["value"], path, q)
            return self._all_messages(team, path, q)
        m = re.fullmatch(r"/v1.0/teams/([^/]+)/channels/(19:[^/]+)/(allMembers|messages)", path)
        if m:
            team, chan = m[1], m[2]
            if self.kind_of(team, chan) is None:
                return 404, {}, b"{}"
            if m[3] == "allMembers":
                rows = self.cmembers.get((team, chan), {"value": []})["value"]
                return self._list(rows, path, q)
            roots = sorted(
                (r for r in self._of(team, chan) if r["replyToId"] is None),
                key=lambda r: r["createdDateTime"],
                reverse=True,
            )
            if q.get("$expand") == "replies":
                roots = [{**r, "replies": self._replies(team, chan, r["id"])} for r in roots]
            return self._list(roots, path, q)
        m = re.fullmatch(r"/v1.0/teams/([^/]+)/channels/(19:[^/]+)/messages/(\d+)(/replies)?", path)
        if m:
            team, chan, mid = m[1], m[2], m[3]
            if m[4]:
                return self._list(self._replies(team, chan, mid), path, q)
            root = next((r for r in self._of(team, chan) if r["id"] == mid), None)
            return self._ok(root) if root else (404, {}, b"{}")
        return 404, {}, b"{}"

    def _replies(self, team, chan, root):
        return sorted(
            (r for r in self._of(team, chan) if r["replyToId"] == root),
            key=lambda r: r["createdDateTime"],
        )

    def _all_messages(self, team, path, q):
        if self.expire_tokens and "$skiptoken" in q:
            return 404, {}, b"{}"
        bounds = dict(re.findall(r"lastModifiedDateTime (gt|lt) (\S+)", q["$filter"]))
        lo, hi = (datetime.fromisoformat(bounds[k]) for k in ("gt", "lt"))
        rows = sorted(
            (
                m
                for m in self._of(team)
                if lo < datetime.fromisoformat(m["lastModifiedDateTime"]) < hi
                and (
                    self.shared_in_all
                    or self.kind_of(team, m["channelIdentity"]["channelId"]) != "shared"
                )
            ),
            key=lambda m: (m["lastModifiedDateTime"], m["id"]),
        )
        return self._list(rows, path, q)


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    conn_graph._TOKENS.clear()
    conn_graph._SNAPSHOTS.clear()
    conn_sync._WAKE.clear()
    clock = conn_kit.Clock(T0)
    monkeypatch.setattr(conn_graph, "_utcnow", clock)
    monkeypatch.setattr(conn_teams, "_utcnow", clock)
    conn_kit.use_fake_creds()
    yield clock
    credstore.use(None)


@pytest.fixture
def clock(_clean):
    return _clean


def run_http(fake: FakeTeams, c: Teams, clock, *, secret=KEY):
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
    fake, c = FakeTeams(), Teams(CFG)
    return fake, c, run_http(fake, c, clock)


def fresh(fake, clock) -> tuple[Teams, object]:
    """A new connector object and `_Http` on the same fake: the next turn (a kind is made anew)."""
    c = Teams(CFG)
    return c, run_http(fake, c, clock)


def drain(fake, clock, cursor=None, *, advance=None, rounds=1):
    """Every change of `rounds` full rounds (a new turn per call, as the framework does)."""
    out, calls = [], 0
    for _ in range(rounds):
        while True:
            c, http = fresh(fake, clock)
            got, cursor, more = c.changes(http, cursor, 50)
            out += got
            calls += 1
            assert calls < 60
            if not more:
                break
        if advance:
            clock.advance(**advance)
    return out, cursor


def keyed(changes) -> dict[str, bool]:
    return {c.key: c.deleted for c in changes}


# ---- end to end through the sync job -------------------------------------------------------------


class World:
    """`conn_sync.sync_all` with the fake Teams as `fetch`, a fake clock and credential."""

    def __init__(self, root, clock, store, rng=1.0):
        self.root, self.clock, self.fake, self.team, self.rng = root, clock, FakeTeams(), store, rng
        self.team.connectors_add(CID, "teams", conn.check_config("teams", RAW), ["*"], "t")
        credstore.put(conn.cred_name(CID), KEY)

    def sync(self):
        return conn_sync.sync_all(
            self.root, clock=self.clock, rng=lambda: self.rng, fetch=self.fake
        ).get(CID)

    def reader(self):
        return ConnStore.reader(self.root, CID, "teams", self.clock)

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
    # a is Alice (team 1 and the private channel), b is Bob (team 1 only), admin is Carol (team 2
    # and the shared channel); Dave and the guest map to nobody
    for ext, who in ((U["1"], "a"), (U["2"], "b"), (U["3"], "admin")):
        w.store.conn_ids_set(CID, ext, w.ids[who], "admin", "t")
    first = world.sync()
    assert first["error"] == "none" and first["items"] == 6 - 1  # the deleted root is no item
    return w, world


def recent(world) -> str:
    """A time inside the open window of the next sweep (`lt` is exclusive, `gt` is the overlap)."""
    return stamp(world.clock() - timedelta(minutes=1))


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


T_GEN1 = "Launch plan for the gammateam rollout teamscorpus, Bob please review"


T_GEN80, T_PRIV = "A guest wrote this guestword teamscorpus", "Payroll"


T_SHARED = "Vendor sync in the shared channel sharedword teamscorpus"


T_OPS = "Ops runbook for the second team opsword teamscorpus"
