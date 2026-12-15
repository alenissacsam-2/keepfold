"""R49 C4: the Outlook mail connector, on hand-written fixtures (`tests/fixtures/outlook/*.json`,
shapes from Microsoft's Graph docs, no recorded data). No network, no real credential store, no
sleep: `FakeMS` is `egress.fetch_raw` for the token endpoint and Graph (users, domains, group
members, messages, and a message delta that keeps a change log, so a test edits a mailbox and the
fake answers full listings, delta links, `@removed`, a 410 and paging). The unit tests drive the
connector through a real `conn_sync._Http`; the end-to-end tests run `conn_sync.sync_all` and the
member surfaces under a fake clock."""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import re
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
    conn_outlook,
    conn_sync,
    egress,
    federate,
    local_auth,
    web_auth,
)
from keepfold_business.conn_outlook import Outlook, msg_key
from keepfold_business.conn_store import ConnStore
from keepfold_business.conn_sync import NotFound, SyncError, Transient
from keepfold_business.web_member import indexes

from keepfold import credstore, seams
from keepfold.vault import VaultError

FIX = Path(__file__).parent / "fixtures" / "outlook"
CID = "ol"
TENANT, CLIENT = "11111111-2222-4333-8444-555555555555", "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
GRAPH = "graph.microsoft.com"
T0 = "2026-12-08T12:00:00Z"
U = {n: f"10000000-0000-4000-8000-00000000000{n}" for n in "123456789ab"}
G1, G2 = "20000000-0000-4000-8000-000000000001", "20000000-0000-4000-8000-000000000009"
MA, MB, MS = U["1"], U["2"], U["b"]  # Alice's mailbox, Bob's, and the shared support mailbox
WORD = "mailcorpus"
MARK = "MailSecret123"  # what an upstream error body "says": it must reach no log or file
MSGS = {  # file -> (mailbox, folder, key)
    "alice_inbox_1": (MA, "inbox"),
    "alice_inbox_2": (MA, "inbox"),
    "alice_sent_1": (MA, "sentitems"),
    "bob_inbox_1": (MB, "inbox"),
    "support_inbox_1": (MS, "inbox"),
    "support_sent_1": (MS, "sentitems"),
}


def fx(name: str):
    return json.loads((FIX / f"{name}.json").read_text(encoding="utf-8"))


def mid(name: str) -> str:
    return fx(f"msg_{name}")["id"]


def key(name: str) -> str:
    return msg_key(MSGS[name][0], mid(name))


def prin(tag: str, ext: str) -> str:
    return conn.principal(CID, tag, ext)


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
    "rbac_confirmed": True,
    "mailboxes": [MA, MB, {"id": MS, "readers_group": G1}],
}
CFG = conn.check_config("outlook", RAW) | {"cid": CID}


class FakeMS:
    """`egress.fetch_raw` for the token endpoint and Graph. `where` is what each (mailbox, folder)
    holds; `log` is its change log (a delta link is a version, `@removed` is a logged removal).
    `status` forces a status for a path; `dead` is the (mailbox, folder) whose next delta link
    answers 410 once; `gone_boxes`
    are mailboxes whose user object answers 404; `calls` records (method, path, query, headers)."""

    PAGE = 1  # items per delta page, so every listing has next links

    def __init__(self):
        self.users, self.domains = fx("users"), fx("domains")
        self.groups = {G1: fx("group_readers")}
        self.msgs: dict[tuple[str, str], dict] = {}
        self.where: dict[tuple[str, str], list[str]] = {}
        self.log: list[tuple[int, str, str, str, bool]] = []
        self.version = 0
        self.status: dict[str, int] = {}
        self.dead: set[tuple[str, str]] = set()
        self.gone_boxes: set[str] = set()
        self.calls: list[tuple[str, str, dict, dict]] = []
        self.issued: list[str] = []
        for name, (oid, folder) in MSGS.items():
            self.put(oid, folder, fx(f"msg_{name}"))

    # -- editing upstream

    def put(self, oid, folder, msg) -> None:
        self.msgs[oid, msg["id"]] = msg
        self.where.setdefault((oid, folder), []).append(msg["id"])
        self._log(oid, folder, msg["id"], False)

    def remove(self, oid, folder, mid_) -> None:
        """Deleted, or moved out of this folder: a logged removal (the message is gone only when
        `drop` is called too)."""
        self.where[oid, folder].remove(mid_)
        self._log(oid, folder, mid_, True)

    def move(self, oid, mid_, src, dst) -> None:
        self.remove(oid, src, mid_)
        self.where.setdefault((oid, dst), []).append(mid_)
        self._log(oid, dst, mid_, False)

    def vanish(self, oid, folder, mid_) -> None:
        """Gone with no event at all: not in any listing, and a read of it answers 404."""
        self.where[oid, folder].remove(mid_)
        self.msgs.pop((oid, mid_), None)

    def _log(self, oid, folder, mid_, removed) -> None:
        self.version += 1
        self.log.append((self.version, oid, folder, mid_, removed))

    def paths(self) -> list[str]:
        return [c[1] for c in self.calls]

    def mail_calls(self):
        return [c for c in self.calls if re.search(r"/(mailFolders|messages)", c[1])]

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
        self.calls.append((method, path, q, hdr))
        if st := self.status.get(path):
            return st, {}, b"upstream said " + MARK.encode()
        if method == "POST":
            return self._token(url, body)
        assert u.hostname == GRAPH, u.hostname
        assert hdr.get("authorization", "").startswith("Bearer tok-" + GRAPH + "-")
        return self._graph(path, q, hdr)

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

    def _graph(self, path, q, hdr):
        if path == "/v1.0/users":
            return self._ok(self.users)
        if path == "/v1.0/domains":
            return self._ok(self.domains)
        if m := re.fullmatch(r"/v1.0/groups/([^/]+)/transitiveMembers", path):
            return self._ok(self.groups[m[1]]) if m[1] in self.groups else (404, {}, b"{}")
        if m := re.fullmatch(r"/v1.0/users/([^/]+)", path):
            row = next((r for r in self.users["value"] if r["id"] == m[1]), None)
            if row is None or m[1] in self.gone_boxes:
                return 404, {}, b"{}"
            return self._ok(row)
        assert "ImmutableId" in hdr.get("prefer", ""), "every mail call asks for immutable ids"
        if m := re.fullmatch(r"/v1.0/users/([^/]+)/messages/([^/]+)", path):
            assert 'outlook.body-content-type="text"' in hdr["prefer"]
            msg = self.msgs.get((m[1], m[2]))
            return (
                self._ok(msg)
                if msg is not None and m[1] not in self.gone_boxes
                else (404, {}, b"{}")
            )
        if m := re.fullmatch(r"/v1.0/users/([^/]+)/mailFolders/([^/]+)/messages/delta", path):
            return self._delta(m[1], m[2], q)
        return 404, {}, b"{}"

    def _delta(self, oid, folder, q):
        assert folder in ("inbox", "sentitems"), folder  # only these two are ever asked for
        if oid in self.gone_boxes:
            return 404, {}, b"{}"
        base = f"https://{GRAPH}/v1.0/users/{oid}/mailFolders/{folder}/messages/delta"
        mode, v, k = "f", 0, 0
        if "$deltatoken" in q:
            mode, v = "c", int(q["$deltatoken"])
            if (oid, folder) in self.dead:
                self.dead.discard((oid, folder))
                return 410, {}, b"{}"
        elif "$skiptoken" in q:
            mode, v, k = q["$skiptoken"].split(".")
            v, k = int(v), int(k)
        rows = self._rows(oid, folder, mode, v)
        out: dict = {"value": rows[k : k + self.PAGE]}
        if k + self.PAGE < len(rows):
            out["@odata.nextLink"] = f"{base}?$skiptoken={mode}.{v}.{k + self.PAGE}"
        else:
            out["@odata.deltaLink"] = f"{base}?$deltatoken={self.version}"
        return self._ok(out)

    def _rows(self, oid, folder, mode, v):
        def row(m):
            msg = self.msgs.get((oid, m), {})
            return {"id": m, "receivedDateTime": msg.get("receivedDateTime")}

        if mode == "f":
            return [row(m) for m in self.where.get((oid, folder), [])]
        last: dict[str, bool] = {}
        for ver, o, f, m, removed in self.log:
            if ver > v and o == oid and f == folder:
                last[m] = removed
        return [
            {"id": m, "@removed": {"reason": "deleted"}} if removed else row(m)
            for m, removed in last.items()
        ]


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    conn_graph._TOKENS.clear()
    conn_graph._SNAPSHOTS.clear()
    conn_sync._WAKE.clear()
    monkeypatch.setattr(conn_graph, "_utcnow", clock := conn_kit.Clock(T0))
    conn_kit.use_fake_creds()
    yield clock
    credstore.use(None)


@pytest.fixture
def clock(_clean):
    return _clean


def run_http(fake: FakeMS, c: Outlook, clock, *, secret=KEY):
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
    fake, c = FakeMS(), Outlook(CFG)
    return fake, c, run_http(fake, c, clock)


def fresh(fake, clock, cfg=CFG) -> tuple[Outlook, object]:
    """A new connector object and `_Http` on the same fake: the next turn (a kind is made anew)."""
    c = Outlook(cfg)
    return c, run_http(fake, c, clock)


# ---- config and keys -----------------------------------------------------------------------------


def test_config_normalises_and_records_the_admins_rbac_statement():
    got = conn.check_config(
        "outlook",
        {**RAW, "mailboxes": [MA.upper(), MA, {"id": MS.upper(), "readers_group": G1.upper()}]},
    )
    assert got["mailboxes"] == [MA, {"id": MS, "readers_group": G1}]
    assert got["rbac_confirmed"] is True and got["thumbprint"] and "cid" not in got
    assert conn.check_config("outlook", {**RAW, "max_age_days": 30})["max_age_days"] == 30


@pytest.mark.parametrize(
    "bad",
    [
        {"mailboxes": []},
        {"mailboxes": "x"},
        {"mailboxes": None},
        {"mailboxes": [5]},
        {"mailboxes": ["alice@contoso.com"]},
        {"mailboxes": [MA, MA[:-1] + "x"]},
        {"mailboxes": [f"{MA[:-2]}{n:02x}" for n in range(51)]},
        {"mailboxes": [{"id": MS}]},  # a shared mailbox without readers_group is refused
        {"mailboxes": [{"id": MS, "readers_group": None}]},
        {"mailboxes": [{"id": MS, "readers_group": "everyone"}]},
        {"mailboxes": [{"readers_group": G1}]},
        {"mailboxes": [{"id": MS, "readers_group": G1, "owner": MA}]},
        {"mailboxes": [MS, {"id": MS, "readers_group": G1}]},  # one mailbox, two meanings
        {"mailboxes": [{"id": MS, "readers_group": G1}, {"id": MS, "readers_group": G2}]},
        {"rbac_confirmed": False},
        {"rbac_confirmed": "yes"},
        {"rbac_confirmed": 1},
        {"nope": 1},
        {"sharepoint_host": "contoso.sharepoint.com"},
        {"tenant": "common"},
        {"thumbprint": "abc"},
        {"max_age_days": 0},
    ],
)
def test_config_refuses_every_bad_value(bad):
    with pytest.raises(ValueError):
        conn.check_config("outlook", {**RAW, **bad})


def test_the_mailboxes_and_the_rbac_statement_are_required():
    for k in ("mailboxes", "rbac_confirmed"):
        with pytest.raises(ValueError):
            conn.check_config("outlook", {x: v for x, v in RAW.items() if x != k})


def test_the_error_never_quotes_a_value():
    with pytest.raises(ValueError) as e:
        conn.check_config("outlook", {**RAW, "mailboxes": ["alice-secret-address@contoso.com"]})
    assert "alice-secret" not in str(e.value)


def test_the_kind_names_the_two_microsoft_hosts_and_has_an_egress_row():
    k = conn.find_kind("outlook")
    assert k is not None and k.email_verified is True
    assert k.make(CFG).hosts() == (GRAPH, "login.microsoftonline.com")
    assert any("outlook" in row.dest and "Microsoft" in row.dest for row in egress.REGISTRY)


def test_a_key_and_a_scope_round_trip_and_bad_ids_are_not_mirrored():
    k = key("alice_inbox_1")
    assert k == f"msg:{MA}:AAMkAlice-Inbox-1=" and conn.KEY_RE.fullmatch(k)
    assert conn_outlook._parse(k) == (MA, "AAMkAlice-Inbox-1=")
    for bad in ("", "a:b", "a b", "a/b", "a+b", "x" * 201, None, 5):
        assert msg_key(MA, bad) is None
    for bad_key in ("msg:nonsense", f"msg:{MA}", f"mail:{MA}:x", f"msg:{MA}:a:b", None, 5):
        assert conn_outlook._parse(bad_key) is None


# ---- the mailboxes: only the listed ones, only two folders ---------------------------------------


def test_scopes_are_the_listed_mailboxes_and_never_public(env):
    fake, c, http = env
    assert c.scopes(http) == [(f"mbox:{o}", False) for o in sorted((MA, MB, MS))]
    assert not fake.mail_calls()  # listing the mailboxes reads no mail


def test_a_mailbox_deleted_upstream_is_not_listed_and_a_failed_lookup_lists_nothing(env):
    fake, c, http = env
    fake.gone_boxes.add(MB)
    assert [s for s, _ in c.scopes(http)] == [f"mbox:{MA}", f"mbox:{MS}"]
    fake.gone_boxes.clear()
    fake.status[f"/v1.0/users/{MB}"] = 503
    with pytest.raises(Transient):  # a listing that cannot be made whole raises, never a part
        Outlook(CFG).scopes(http)


def test_only_the_listed_mailboxes_and_the_two_folders_are_ever_requested(env):
    fake, c, http = env
    cfg = conn.check_config(
        "outlook", {**RAW, "mailboxes": [MA, {"id": MS, "readers_group": G1}]}
    ) | {"cid": CID}
    c, http = fresh(fake, http.run.clock, cfg)
    c.scopes(http)
    c.acl(http, f"mbox:{MA}", None)
    round_(c, http)
    c.keys(http, f"mbox:{MS}")
    c.members(http)
    seen = {m[1] for p in fake.paths() if (m := re.match(r"/v1\.0/users/([^/]+)", p))}
    assert seen <= {MA, MS} and MB not in seen
    folders = {m[1] for p in fake.paths() if (m := re.search(r"/mailFolders/([^/]+)", p))}
    assert folders == {"inbox", "sentitems"}
    with pytest.raises(NotFound):  # a mailbox that is not in the config is never read
        c.keys(http, f"mbox:{MB}")
    assert c.text(http, key("bob_inbox_1")) is None
    assert not [p for p in fake.paths() if MB in p]


def test_every_mail_call_asks_for_immutable_ids_and_text_bodies(env):
    fake, c, http = env
    round_(c, http)
    c.text(http, key("alice_inbox_1"))
    c.keys(http, f"mbox:{MA}")
    calls = fake.mail_calls()
    assert len(calls) > 8
    for _, path, _q, hdr in calls:
        assert 'IdType="ImmutableId"' in hdr["prefer"], path
        assert 'outlook.body-content-type="text"' in hdr["prefer"], path
    delta = [c_ for c_ in calls if c_[1].endswith("/delta")]
    assert all("odata.maxpagesize=50" in c_[3]["prefer"] for c_ in delta)
    assert all(
        c_[2].get("$select")
        for c_ in delta
        if "$deltatoken" not in c_[2] and "$skiptoken" not in c_[2]
    )


# ---- who may read: the mailbox ACL ---------------------------------------------------------------


def test_a_user_mailbox_is_read_by_its_owner_alone(env):
    fake, c, http = env
    a = c.acl(http, f"mbox:{MA}", None)
    assert a.readers == {prin("u", MA)} and a.public is False and a.scope == f"mbox:{MA}"
    b = c.acl(http, f"mbox:{MB}", None)
    assert b.readers == {prin("u", MB)} and prin("u", MB) not in a.readers
    assert "*" not in a.readers and conn.reader_ok(CID, prin("u", MA), False)


def test_a_shared_mailbox_is_read_by_its_declared_group_alone(env):
    fake, c, http = env
    a = c.acl(http, f"mbox:{MS}", None)
    assert a.readers == {prin("g", G1)}  # not the mailbox's own id, not any user
    assert a.public is False and a.etag


@pytest.mark.parametrize(
    "patch",
    [
        {"userType": "Guest"},
        {"accountEnabled": False},
        {"accountEnabled": None},
        {"accountEnabled": "true"},
        {"userType": None},
        {"userType": "member"},
    ],
)
def test_a_user_mailbox_whose_owner_is_not_an_enabled_member_is_read_by_nobody(env, patch):
    fake, c, http = env
    row = next(r for r in fake.users["value"] if r["id"] == MA)
    row.update(patch)
    assert c.acl(http, f"mbox:{MA}", None).readers == frozenset()


def test_a_mailbox_that_is_gone_or_not_in_the_config_has_no_acl(env):
    fake, c, http = env
    for bad in ("mbox:nonsense", f"mbox:{U['3']}", "msg:x", None, 5, ""):
        with pytest.raises(NotFound):
            c.acl(http, bad, None)
    fake.gone_boxes.add(MA)
    with pytest.raises(NotFound):
        Outlook(CFG).acl(http, f"mbox:{MA}", None)


def test_an_acl_that_cannot_be_read_raises_and_returns_no_readers(env):
    fake, c, http = env
    for st, err in ((500, Transient), (403, SyncError)):
        fake.status[f"/v1.0/users/{MA}"] = st
        with pytest.raises(err):
            Outlook(CFG).acl(http, f"mbox:{MA}", None)
    fake.status.clear()
    real = fake._graph
    other = next(r for r in fake.users["value"] if r["id"] == U["9"])
    for body in (other, {"id": "not a guid"}, [], {}):  # not this mailbox's owner, or no shape
        fake._graph = lambda path, q, hdr, body=body: (
            fake._ok(body) if path == f"/v1.0/users/{MA}" else real(path, q, hdr)
        )
        with pytest.raises(SyncError) as e:
            Outlook(CFG).acl(http, f"mbox:{MA}", None)
        assert e.value.reason == "bad_answer"


def test_the_acl_digest_is_the_etag_and_unchanged_is_raised_for_it(env):
    fake, c, http = env
    a = c.acl(http, f"mbox:{MA}", None)
    c2, http2 = fresh(fake, http.run.clock)
    with pytest.raises(conn.Unchanged):
        c2.acl(http2, f"mbox:{MA}", a.etag)
    assert c2.acl(http2, f"mbox:{MA}", "other").readers == a.readers
    assert c.acl(http, f"mbox:{MB}", None).etag != a.etag


def test_an_owner_who_leaves_loses_the_mailbox_at_the_next_acl_read(env):
    fake, c, http = env
    first = c.acl(http, f"mbox:{MA}", None)
    next(r for r in fake.users["value"] if r["id"] == MA)["accountEnabled"] = False
    c2, http2 = fresh(fake, http.run.clock)
    second = c2.acl(http2, f"mbox:{MA}", first.etag)
    assert first.readers and second.readers == frozenset()


# ---- the group closure (X1) ----------------------------------------------------------------------


def test_members_is_the_flat_closure_of_the_readers_group_and_only_users(env):
    fake, c, http = env
    assert c.members(http) == sorted([(G1, U["6"]), (G1, U["7"])])  # the nested group is no user
    assert [p for p in fake.paths() if "/groups/" in p] == [f"/v1.0/groups/{G1}/transitiveMembers"]


def test_a_tenant_with_only_user_mailboxes_has_an_empty_closure_and_asks_for_no_group():
    fake = FakeMS()
    cfg = conn.check_config("outlook", {**RAW, "mailboxes": [MA, MB]}) | {"cid": CID}
    c = Outlook(cfg)
    assert c.members(run_http(fake, c, conn_kit.Clock(T0))) == []
    assert not [p for p in fake.paths() if "/groups/" in p]


def test_a_group_that_is_gone_has_no_members_and_a_broken_one_fails_the_whole_closure(env):
    fake, c, http = env
    del fake.groups[G1]
    assert Outlook(CFG).members(http) == []
    fake.groups[G1] = fx("group_readers")
    fake.status[f"/v1.0/groups/{G1}/transitiveMembers"] = 500
    with pytest.raises(Transient):
        Outlook(CFG).members(http)


# ---- changes: delta, @removed, 410 ---------------------------------------------------------------


def round_(c: Outlook, http, cursor=None, limit=50, calls=60):
    out, n = [], 0
    while n < calls:
        got, cursor, more = c.changes(http, cursor, limit)
        out += got
        n += 1
        if not more:
            return out, cursor, n
    raise AssertionError("no end")


def all_keys() -> set[str]:
    return {key(n) for n in MSGS}


def test_the_first_round_lists_every_message_of_both_folders_across_pages(env):
    fake, c, http = env
    got, cur, _ = round_(c, http)
    assert sorted((x.key, x.scope, x.deleted) for x in got) == sorted(
        (key(n), f"mbox:{MSGS[n][0]}", False) for n in MSGS
    )
    assert {x.key: x.updated for x in got}[key("alice_sent_1")] == "2026-12-01T10:00:00Z"
    st = json.loads(cur)
    assert sorted(st["t"]) == sorted(
        f"{o}/{f}" for o in (MA, MB, MS) for f in ("inbox", "sentitems")
    )
    assert (
        st["d"] == []
        and st["c"] == ""
        and all(v.startswith(f"https://{GRAPH}/v1.0/users/") for v in st["t"].values())
    )
    skip = [c_ for c_ in fake.calls if "$skiptoken" in c_[2]]
    assert skip  # Alice's inbox is two items on a page of two: the other folders paged too


def test_the_next_round_uses_the_links_and_removed_deletes(env):
    fake, c, http = env
    _, cur, _ = round_(c, http)
    fake.remove(MA, "inbox", mid("alice_inbox_2"))
    fake.put(
        MB,
        "inbox",
        {
            **fx("msg_bob_inbox_1"),
            "id": "AAMkBob-Inbox-2",
            "receivedDateTime": "2026-12-04T00:00:00Z",
        },
    )
    fake.calls.clear()
    c2, http2 = fresh(fake, http.run.clock)
    got, cur2, _ = round_(c2, http2, cur)
    assert sorted((x.key, x.deleted, x.scope) for x in got) == sorted(
        [(key("alice_inbox_2"), True, ""), (msg_key(MB, "AAMkBob-Inbox-2"), False, f"mbox:{MB}")]
    )
    assert [x.updated for x in got if not x.deleted] == ["2026-12-04T00:00:00Z"]
    assert all("$deltatoken" in q for _, p, q, _ in fake.calls if p.endswith("/delta"))
    got3, _, _ = round_(*fresh(fake, http.run.clock), cur2)
    assert got3 == []


def test_a_move_between_the_folders_keeps_the_message_and_changes_its_folder(env):
    fake, c, http = env
    _, cur, _ = round_(c, http)
    fake.move(MA, mid("alice_inbox_2"), "inbox", "sentitems")
    got, _, _ = round_(*fresh(fake, http.run.clock), cur)
    assert sorted((x.key, x.deleted) for x in got) == sorted(
        [(key("alice_inbox_2"), True), (key("alice_inbox_2"), False)]
    )  # removed, then listed again


def test_a_410_on_a_stored_link_restarts_that_folder_from_a_full_listing(env):
    fake, c, http = env
    _, cur, _ = round_(c, http)
    fake.dead.add((MA, "inbox"))
    fake.calls.clear()
    got, cur2, _ = round_(*fresh(fake, http.run.clock), cur)
    full = [
        c_
        for c_ in fake.calls
        if c_[1].endswith("/delta") and "$deltatoken" not in c_[2] and "$skiptoken" not in c_[2]
    ]
    assert [c_[1] for c_ in full] == [f"/v1.0/users/{MA}/mailFolders/inbox/messages/delta"]
    assert {x.key for x in got if not x.deleted} == {key("alice_inbox_1"), key("alice_inbox_2")}
    assert f"{MA}/inbox" in json.loads(cur2)["t"]  # a new link; the other folders kept theirs


def test_a_mailbox_that_is_gone_is_skipped_and_the_others_go_on(env):
    fake, c, http = env
    fake.gone_boxes.add(MB)
    got, cur, _ = round_(c, http)
    assert {x.key for x in got} == all_keys() - {key("bob_inbox_1")}
    assert not [k for k in json.loads(cur)["t"] if k.startswith(MB)]


def test_a_refused_mailbox_raises_so_it_is_never_silently_skipped(env):
    fake, c, http = env
    fake.status[f"/v1.0/users/{MB}/mailFolders/inbox/messages/delta"] = 403
    with pytest.raises(SyncError):
        round_(c, http)


def test_a_page_bigger_than_the_limit_is_handed_out_in_pieces_with_nothing_lost(env):
    fake, c, http = env
    got, _, n = round_(c, http, limit=1)
    assert sorted(x.key for x in got) == sorted(all_keys()) and n > 6
    c2, http2 = fresh(fake, http.run.clock)
    assert len(c2.changes(http2, None, 1)[0]) <= 1  # each call hands out at most `limit`


def test_a_junk_cursor_starts_a_round_and_foreign_or_off_host_links_are_never_followed(env):
    fake, c, http = env
    got, _, _ = round_(c, http, cursor="not json")
    assert len(got) == len(MSGS)
    base = f"https://{GRAPH}/v1.0/users/"
    for link in (
        f"{base}{MB}/mailFolders/inbox/messages/delta?$deltatoken=0",  # another mailbox
        f"{base}{MA}/mailFolders/drafts/messages/delta?$deltatoken=0",  # another folder
        "https://evil.test/x?token=1",
    ):  # another host
        fake.calls.clear()
        c2, http2 = fresh(fake, http.run.clock)
        got2, _, _ = round_(c2, http2, json.dumps({"t": {f"{MA}/inbox": link}}))
        assert key("alice_inbox_1") in {x.key for x in got2}  # that folder is listed in full
        assert not [c_ for c_ in fake.calls if c_[2].get("$deltatoken") == "0"]
        assert not [c_ for c_ in fake.calls if "drafts" in c_[1]]
    with pytest.raises(SyncError) as e:  # a page link off the Graph host is refused
        round_(
            *fresh(fake, http.run.clock),
            json.dumps({"u": "https://evil.test/x", "c": f"{MA}/inbox"}),
        )
    assert e.value.reason == "bad_host"


def test_a_message_id_of_a_shape_we_do_not_mirror_is_skipped(env):
    fake, c, http = env
    fake.put(MA, "inbox", {**fx("msg_alice_inbox_1"), "id": "AAMk/with/slashes+"})
    fake.put(MA, "inbox", {**fx("msg_alice_inbox_1"), "id": 7})
    got, _, _ = round_(c, http)
    assert {x.key for x in got} == all_keys()


def test_max_age_days_asks_the_delta_for_recent_mail_only(env):
    fake, c, http = env
    cfg = conn.check_config("outlook", {**RAW, "max_age_days": 30}) | {"cid": CID}
    c2, http2 = fresh(fake, http.run.clock, cfg)
    round_(c2, http2)
    starts = [
        q
        for _, p, q, _ in fake.calls
        if p.endswith("/delta") and "$skiptoken" not in q and "$deltatoken" not in q
    ]
    since = "receivedDateTime ge 2026-11-08T12:00:00Z"
    assert starts and all(q["$filter"] == since for q in starts)
    fake.calls.clear()
    round_(c, http)
    assert all("$filter" not in q for _, _, q, _ in fake.calls)


# ---- one message ---------------------------------------------------------------------------------


def test_a_message_is_its_subject_text_sender_and_link_and_always_external(env):
    fake, c, http = env
    it = c.text(http, key("alice_inbox_1"))
    assert (it.key, it.scope, it.kind, it.origin) == (
        key("alice_inbox_1"),
        f"mbox:{MA}",
        "mail",
        "external",
    )
    assert it.title == "Quarterly forecast alphamail" and "alicealpha" in it.body
    assert it.author == "Carol Contoso" and it.updated == "2026-12-01T09:30:00Z"
    assert it.url.startswith("https://outlook.office365.com/")
    sent = c.text(http, key("alice_sent_1"))  # even mail the owner wrote is external text
    assert sent.origin == "external" and sent.author == "Alice Contoso"


def test_an_html_body_is_reduced_to_text_and_an_address_stands_in_for_a_missing_name(env):
    fake, c, http = env
    it = c.text(http, key("support_inbox_1"))
    assert "Printer is down." in it.body and "supportgamma" in it.body
    assert "<" not in it.body and "alert" not in it.body and "p{}" not in it.body
    assert it.author == "customer@example.org"


def test_what_is_not_mirrored_has_no_text(env):
    fake, c, http = env
    assert "bobbeta" in c.text(http, key("bob_inbox_1")).body  # a listed mailbox has text
    assert c.text(http, "msg:nonsense") is None and c.text(http, "junk") is None
    fake.msgs[MA, mid("alice_inbox_1")]["isDraft"] = True
    assert c.text(http, key("alice_inbox_1")) is None  # a draft
    fake.msgs[MA, mid("alice_inbox_1")].pop("isDraft")
    assert c.text(http, key("alice_inbox_1")) is None  # a shape we do not know


def test_a_message_gone_upstream_is_not_found_for_the_framework(env):
    fake, c, http = env
    fake.vanish(MA, "inbox", mid("alice_inbox_1"))
    with pytest.raises(NotFound):
        c.text(http, key("alice_inbox_1"))


# ---- the reconcile listing -----------------------------------------------------------------------


def test_keys_of_a_mailbox_is_a_fresh_full_listing_of_both_folders(env):
    fake, c, http = env
    got = c.keys(http, f"mbox:{MA}")
    assert got == sorted(key(n) for n in ("alice_inbox_1", "alice_inbox_2", "alice_sent_1"))
    fake.vanish(MA, "inbox", mid("alice_inbox_2"))
    fake.remove(MA, "sentitems", mid("alice_sent_1"))
    assert c.keys(http, f"mbox:{MA}") == [key("alice_inbox_1")]  # never from a cached page


def test_a_listing_that_does_not_finish_raises_and_returns_no_part(env):
    fake, c, http = env
    real = fake._graph

    def graph(path, q, hdr):
        if q.get("$skiptoken"):
            return 404, {}, b"{}"
        return real(path, q, hdr)

    fake._graph = graph
    with pytest.raises(SyncError) as e:  # not "the mailbox is gone": its mail stays
        c.keys(http, f"mbox:{MA}")
    assert e.value.reason == "listing_lost"
    fake._graph = lambda path, q, hdr: (
        fake._ok({"value": []}) if path.endswith("/delta") else real(path, q, hdr)
    )
    with pytest.raises(SyncError) as e:  # no delta link at the end: not a whole listing
        Outlook(CFG).keys(http, f"mbox:{MA}")
    assert e.value.reason == "bad_answer"


def test_a_next_link_off_the_graph_host_is_refused_and_never_requested(env):
    fake, c, http = env
    fake._graph = lambda path, q, hdr: fake._ok(
        {"value": [], "@odata.nextLink": "https://evil.test/x?t=1"}
    )
    with pytest.raises(SyncError) as e:
        c.keys(http, f"mbox:{MA}")
    assert e.value.reason == "bad_next_link"
    assert not [p for p in fake.paths() if "evil" in p]


def test_keys_of_a_mailbox_that_is_gone_or_not_configured_is_not_found(env):
    fake, c, http = env
    fake.gone_boxes.add(MA)
    with pytest.raises(NotFound):
        c.keys(http, f"mbox:{MA}")
    for bad in ("garbage", f"mbox:{U['3']}", None):
        with pytest.raises(NotFound):
            c.keys(http, bad)


# ---- identities ----------------------------------------------------------------------------------


def test_identities_are_enabled_members_of_a_verified_domain_and_never_a_guest(env):
    fake, c, http = env
    got = c.identities(http)
    assert (MA, "email", "alice@contoso.com") in got and (MB, "email", "bob@contoso.com") in got
    assert all(e not in (U["4"], U["5"], MS) for e, _, _ in got)  # guest, disabled, the shared box
    assert all(how == "email" and conn.EXT_RE.fullmatch(e) for e, how, _ in got)


# ---- no secret, no URL token in a log, an error or a result --------------------------------------


def test_no_key_token_or_upstream_text_reaches_a_log_or_an_error(env, caplog):
    fake, c, http = env
    caplog.set_level(logging.DEBUG)
    seen = [
        repr(c.scopes(http)),
        repr(c.acl(http, f"mbox:{MA}", None)),
        repr(c.text(http, key("alice_inbox_1"))),
        repr(c.members(http)),
    ]
    for path in (
        f"/v1.0/users/{MA}",
        f"/v1.0/users/{MA}/messages/{mid('alice_inbox_1')}",
        f"/v1.0/users/{MA}/mailFolders/inbox/messages/delta",
        f"/v1.0/groups/{G1}/transitiveMembers",
    ):
        for st in (403, 500, 400):
            fake.status[path] = st
            for call in (
                lambda: Outlook(CFG).acl(http, f"mbox:{MA}", None),
                lambda: Outlook(CFG).text(http, key("alice_inbox_1")),
                lambda: Outlook(CFG).keys(http, f"mbox:{MA}"),
                lambda: Outlook(CFG).members(http),
                lambda: round_(Outlook(CFG), http),
            ):
                try:
                    call()
                except Exception as e:  # noqa: BLE001
                    seen.append(f"{type(e).__name__} {e} {getattr(e, 'reason', '')}")
            fake.status.clear()
    text = caplog.text + " ".join(seen)
    assert MARK not in text and "upstream said" not in text
    assert not any(t in text for t in fake.issued)
    assert base64.b64encode(KEY[:30]).decode() not in text
    assert "deltatoken" not in text and "skiptoken" not in text


# ---- end to end through the sync job -------------------------------------------------------------


class World:
    """`conn_sync.sync_all` with the fake Microsoft as `fetch`, a fake clock and credential."""

    def __init__(self, root, clock, store, raw=RAW):
        self.root, self.clock, self.fake, self.team = root, clock, FakeMS(), store
        self.team.connectors_add(CID, "outlook", conn.check_config("outlook", raw), ["*"], "t")
        credstore.put(conn.cred_name(CID), KEY)

    def sync(self):
        return conn_sync.sync_all(
            self.root, clock=self.clock, rng=lambda: 1.0, fetch=self.fake
        ).get(CID)

    def reader(self):
        return ConnStore.reader(self.root, CID, "outlook", self.clock)

    def readers(self, scope) -> set[str]:
        s = self.reader()
        try:
            return {
                r[0]
                for r in s._q(
                    "SELECT principal FROM readers r JOIN scopes s ON "
                    "s.acl = r.acl WHERE s.ext = ?",
                    (scope,),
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

    def reconfigure(self, **change):
        raw = {**RAW, **change}
        assert self.team.connectors_set(CID, config=conn.check_config("outlook", raw))


@pytest.fixture
def gate(team_root, team_cfg, https_app, monkeypatch, clock):
    monkeypatch.setattr(web_auth, "limiter", local_auth.Limiter(limit=10_000))
    w = sign_in_both(build_world(team_root, team_cfg, https_app))
    world = World(w.root, clock, w.store)
    monkeypatch.setattr(federate, "_now", world.clock)  # the stale bound runs on the fake clock
    # a is Alice (owns MA), b is Bob (owns MB), admin is Frank (in the shared box's readers group);
    # nobody maps to Gina (also in the group) or to anyone else
    for ext, who in ((MA, "a"), (MB, "b"), (U["6"], "admin")):
        w.store.conn_ids_set(CID, ext, w.ids[who], "admin", "t")
    first = world.sync()
    assert first["error"] == "none" and first["items"] == len(MSGS)
    return w, world


def run(w, who, fn, *a, **kw):
    p = caller_of(w, who)
    with seams.acting_as(p):
        return fn(p.view, indexes(w.root), *a, **kw)


def titles(w, who) -> set[str]:
    return {h["title"] for h in run(w, who, federate.find, WORD)}


def titles_of(*names) -> set[str]:
    return {fx(f"msg_{n}")["subject"] for n in names}


ALICE = ("alice_inbox_1", "alice_inbox_2", "alice_sent_1")
SUPPORT = ("support_inbox_1", "support_sent_1")


def ref_of(world, k) -> str:
    s = world.reader()
    try:
        return conn.make_ref(CID, dict(s._q("SELECT ext, iid FROM items"))[k])
    finally:
        s.close()


def test_each_person_sees_only_the_mailbox_they_own_or_are_declared_readers_of(gate):
    w, world = gate
    assert titles(w, "a") == titles_of(*ALICE)
    assert titles(w, "b") == titles_of("bob_inbox_1")
    assert titles(w, "admin") == titles_of(*SUPPORT)  # through the group, not directly
    assert world.readers(f"mbox:{MA}") == {prin("u", MA)}
    assert world.readers(f"mbox:{MS}") == {prin("g", G1)}
    assert all("*" not in world.readers(f"mbox:{o}") for o in (MA, MB, MS))


def test_paired_askers_find_and_read_only_their_own(gate):
    w, world = gate
    mine = ref_of(world, key("alice_inbox_1"))
    out = run(w, "a", federate.read, mine)
    assert "alicealpha" in out["text"] and out["space"] == "conn-ol" and out["origin"] == "external"
    ghost = conn.make_ref(CID, "i-" + "0" * 26)
    for who in ("b", "admin"):  # not a reader, and a missing id: one and the same error
        for r in (mine, ghost):
            with pytest.raises(VaultError) as e:
                run(w, who, federate.read, r)
            assert e.value.code == "unknown_id" and str(e.value) == federate._missing(r).args[0]
        for q in ("alicealpha", "Quarterly forecast", "forecast"):
            assert "alicealpha" not in json.dumps(run(w, who, federate.find, q))
            assert "alicealpha" not in json.dumps(run(w, who, federate.recall, q))
    shared = ref_of(world, key("support_inbox_1"))
    assert "supportgamma" in run(w, "admin", federate.read, shared)["text"]
    for who in ("a", "b"):
        with pytest.raises(VaultError):
            run(w, who, federate.read, shared)


def test_revoke_a_person_removed_from_the_readers_group_loses_the_mailbox_at_the_next_pass(gate):
    w, world = gate
    assert titles(w, "admin") == titles_of(*SUPPORT)
    world.fake.groups[G1]["value"] = [
        v for v in world.fake.groups[G1]["value"] if v["id"] != U["6"]
    ]
    assert titles(w, "admin") == titles_of(*SUPPORT)  # nothing has refreshed yet
    world.clock.advance(minutes=11)
    r = world.sync()
    assert r["error"] == "none"
    assert titles(w, "admin") == set()  # revoked at the next ACL pass
    assert titles(w, "a") == titles_of(*ALICE) and titles(w, "b")  # nobody else lost anything
    world.fake.groups[G1]["value"].append({"@odata.type": "#microsoft.graph.user", "id": U["6"]})
    world.clock.advance(minutes=11)
    world.sync()
    assert titles(w, "admin") == titles_of(*SUPPORT)  # and a person added gains it


def test_revoke_survives_a_failing_group_call_until_stale_after_and_then_hides(gate):
    w, world = gate
    world.fake.status[f"/v1.0/groups/{G1}/transitiveMembers"] = 500
    for _ in range(5):  # 55 minutes since the last good closure: the old closure still stands
        world.clock.advance(minutes=11)
        world.sync()
    assert titles(w, "admin") == titles_of(*SUPPORT)
    world.clock.advance(minutes=11)
    world.sync()  # 66 minutes: the closure is emptied, every group grant hides
    assert titles(w, "admin") == set() and titles(w, "a") == titles_of(*ALICE)


def test_an_owner_who_is_disabled_upstream_loses_their_own_mailbox(gate):
    w, world = gate
    next(r for r in world.fake.users["value"] if r["id"] == MA)["accountEnabled"] = False
    world.clock.advance(minutes=11)
    world.sync()
    assert titles(w, "a") == set() and world.readers(f"mbox:{MA}") == set()
    assert titles(w, "b") == titles_of("bob_inbox_1")


def test_a_mailbox_removed_from_the_config_deletes_its_items_at_the_next_scope_pass(gate):
    w, world = gate
    world.reconfigure(mailboxes=[MA, {"id": MS, "readers_group": G1}])
    world.clock.advance(minutes=11)
    r = world.sync()
    assert r["error"] == "none" and r["scopes_gone"] == 1
    assert key("bob_inbox_1") not in world.stored() and titles(w, "b") == set()
    assert world.stored() == {key(n) for n in ALICE + SUPPORT}
    world.fake.calls.clear()
    world.clock.advance(minutes=11)
    world.sync()
    assert not [p for p in world.fake.paths() if MB in p]  # and it is never read again


def test_a_mailbox_deleted_upstream_loses_its_items_and_nothing_else(gate):
    w, world = gate
    world.fake.gone_boxes.add(MB)
    world.clock.advance(minutes=11)
    world.sync()
    assert key("bob_inbox_1") not in world.stored() and titles(w, "b") == set()
    assert titles(w, "a") == titles_of(*ALICE)


def test_a_removed_event_deletes_the_message_and_a_new_message_shows_to_its_owner_only(gate):
    w, world = gate
    world.fake.remove(MA, "inbox", mid("alice_inbox_2"))
    world.fake.put(
        MA,
        "inbox",
        {
            **fx("msg_alice_inbox_1"),
            "id": "AAMkAlice-Inbox-3",
            "subject": "Fresh newword",
            "receivedDateTime": "2026-12-07T01:00:00Z",
            "body": {"contentType": "text", "content": f"newword {WORD}"},
        },
    )
    world.clock.advance(minutes=6)
    r = world.sync()
    assert r["error"] == "none" and r["deleted"] >= 1 and r["added"] == 1
    assert key("alice_inbox_2") not in world.stored()
    assert "Fresh newword" in titles(w, "a") and "Fresh newword" not in titles(w, "b")
    assert "Lunch" not in titles(w, "a")


def test_a_move_between_the_folders_stays_and_the_reverse_move_is_healed_by_reconcile(gate):
    w, world = gate
    world.fake.move(MA, mid("alice_inbox_2"), "inbox", "sentitems")  # inbox is read first
    world.clock.advance(minutes=6)
    world.sync()
    assert key("alice_inbox_2") in world.stored()
    world.fake.move(MA, mid("alice_inbox_2"), "sentitems", "inbox")  # the removal is read last
    world.clock.advance(minutes=6)
    world.sync()
    assert key("alice_inbox_2") not in world.stored()  # the known limit: hidden, never wrong
    world.clock.advance(hours=25)
    world.sync()  # the daily reconcile lists it again and fetches it
    assert key("alice_inbox_2") in world.stored()


def test_a_message_that_vanishes_without_an_event_leaves_at_the_daily_reconcile(gate):
    w, world = gate
    world.fake.vanish(MA, "inbox", mid("alice_inbox_2"))
    assert key("alice_inbox_2") in world.stored()
    world.clock.advance(hours=25)
    r = world.sync()
    assert r["error"] == "none" and r["deleted"] >= 1
    assert key("alice_inbox_2") not in world.stored()
    assert titles(w, "a") == titles_of("alice_inbox_1", "alice_sent_1")


def test_a_410_resyncs_without_an_error_and_a_message_lost_meanwhile_leaves_at_the_reconcile(gate):
    w, world = gate
    world.fake.vanish(MA, "inbox", mid("alice_inbox_2"))  # no event will ever come
    world.fake.dead.update((o, f) for o in (MA, MB, MS) for f in ("inbox", "sentitems"))  # all dead
    world.clock.advance(minutes=11)
    r = world.sync()
    assert r["error"] == "none"
    world.clock.advance(hours=25)
    world.sync()
    assert key("alice_inbox_2") not in world.stored() and key("alice_inbox_1") in world.stored()


def test_a_turn_that_cannot_list_the_mailboxes_hides_everything_at_stale_after(gate):
    w, world = gate
    world.fake.status[f"/v1.0/users/{MB}"] = 503
    for _ in range(5):  # the last good ACLs stand
        world.clock.advance(minutes=11)
        world.sync()
    assert titles(w, "a") == titles_of(*ALICE)
    world.clock.advance(minutes=11)
    world.sync()
    assert titles(w, "a") == set() and titles(w, "b") == set() and titles(w, "admin") == set()


def test_a_hostile_subject_is_cleaned_by_the_store_and_the_body_stays_text(gate):
    w, world = gate
    world.fake.put(
        MA,
        "inbox",
        {
            **fx("msg_alice_inbox_1"),
            "id": "AAMkAlice-Evil",
            "subject": "Re:\u202e evil\x07 hostile",
            "body": {"contentType": "text", "content": f"<script>x</script> [i](a.test) {WORD}"},
        },
    )
    world.clock.advance(minutes=6)
    world.sync()
    s = world.reader()
    try:
        title, body = s._q(
            "SELECT title, body FROM items WHERE ext = ?", (msg_key(MA, "AAMkAlice-Evil"),)
        )[0]
    finally:
        s.close()
    assert "\u202e" not in title and "\x07" not in title and "hostile" in title
    assert "<script>" in body  # text, stored as text; every surface escapes it (the framework)


def test_max_age_days_drops_old_mail_without_fetching_a_single_body(
    team_root, team_cfg, https_app, monkeypatch, clock
):
    monkeypatch.setattr(web_auth, "limiter", local_auth.Limiter(limit=10_000))
    w = sign_in_both(build_world(team_root, team_cfg, https_app))
    world = World(w.root, clock, w.store, {**RAW, "max_age_days": 3})  # the mail is from 1 to 3 Dec
    r = world.sync()
    assert r["error"] == "none" and world.stored() == set()
    assert not [p for p in world.fake.paths() if "/messages/" in p and "/delta" not in p]


def test_the_token_goes_only_to_graph_and_no_secret_reaches_any_file_or_log(gate, caplog):
    w, world = gate
    caplog.set_level(logging.DEBUG)
    world.fake.status[f"/v1.0/users/{MA}/mailFolders/inbox/messages/delta"] = 403
    world.fake.status[f"/v1.0/groups/{G1}/transitiveMembers"] = 403
    world.fake.remove(MA, "inbox", mid("alice_inbox_2"))
    world.clock.advance(minutes=11)
    r = world.sync()
    world.fake.status.clear()
    world.clock.advance(minutes=11)
    world.sync()
    blobs = b"".join(
        p.read_bytes()
        for p in Path(world.root).rglob("*")
        if p.is_file()
        and p.suffix in (".db", ".jsonl", ".yaml", ".log", "")
        and "-wal" not in p.name
        and "-shm" not in p.name
    )
    logs = caplog.text + repr(r)
    for secret in (MARK.encode(), *(t.encode() for t in world.fake.issued), KEY):
        assert secret not in blobs, secret[:12]
        assert secret.decode("latin-1") not in logs
    assert b"upstream said" not in blobs and "upstream said" not in logs
    audit_log = "\n".join(
        p.read_text("utf-8", "replace") for p in Path(world.root).rglob("*.jsonl")
    )
    assert "deltatoken" not in audit_log and "skiptoken" not in audit_log
    assert not [c_ for c_ in world.fake.calls if c_[0] == "POST" and "authorization" in c_[3]]
