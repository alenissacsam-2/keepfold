"""R49 C5: the Gmail connector (`conn_gmail`), on hand-written fixtures
(`tests/fixtures/gmail/*.json`, shapes taken from Google's docs, no recorded data). No network, no
real credential store, no sleep: `FakeGmail` is `egress.fetch_raw` for the token endpoint, the Gmail
API and the Directory, and the connector runs under the real `conn_sync._Http` (status typing, the
X2 hook, `auth=False`) with an injected clock. The unit tests drive the connector through `Unit`;
the end-to-end tests run `conn_sync.sync_all` and the member surfaces (the store search, and
`federate.find` and `federate.read` for paired askers)."""

from __future__ import annotations

import base64
import copy
import json
import logging
import time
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
    conn_google,
    conn_ids,
    conn_sync,
    egress,
    federate,
    local_auth,
    web_auth,
)
from keepfold_business.conn_gmail import Gmail
from keepfold_business.conn_store import ConnStore
from keepfold_business.conn_sync import Denied, NotFound, RateLimited, SyncError, Transient
from keepfold_business.store import Store
from keepfold_business.web_member import indexes

from keepfold import credstore, seams
from keepfold.vault import VaultError

FIX = Path(__file__).parent / "fixtures" / "gmail"
CID = "gm"
ACCOUNT = {
    "client_email": "keepfold@proj-1.iam.gserviceaccount.com",
    "key_id": "0123456789abcdef",
    "admin": "Manager@Firm.Test",
}
CFG = {**ACCOUNT, "mailboxes": ["a@firm.test", "B@Firm.Test"]}
T0 = "2026-12-10T12:00:00Z"
MIN = timedelta(minutes=1)
HOSTS = {"oauth2.googleapis.com", "admin.googleapis.com", "gmail.googleapis.com"}
READ, SETTINGS = conn_google.GMAIL_READ, conn_google.GMAIL_SETTINGS
BOX_A, BOX_B = "a@firm.test", "b@firm.test"
ID_A, ID_B = "1001", "1002"
F = "17aa00000000beef"  # the fixture thread: multipart, with an attachment
DELEGATES_PATH = "/gmail/v1/users/me/settings/delegates"
THREADS_PATH = "/gmail/v1/users/me/threads"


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


def b64(s: str, pad: bool = True) -> str:
    out = base64.urlsafe_b64encode(s.encode()).decode()
    return out if pad else out.rstrip("=")


def tkey(box_id: str, tid: str) -> str:
    return f"thread:{box_id}:{tid}"


class FakeGmail:
    """`fetch_raw` for oauth2, admin and gmail. It checks each assertion against the service
    account's public key, hands out numbered tokens (remembering whose, and with which scopes) and
    accepts only those. Every Gmail call is checked against the scope of its token: the settings
    scope may only ever read the delegate list, and nothing but GET is ever sent. `force` maps a
    path to `(status, body)` (or an exception to raise); `page` splits lists; each mailbox keeps a
    history log that `history.list` replays."""

    def __init__(self, clock):
        self.clock = clock
        self.users, self.groups, self.domains = fx("users"), fx("groups"), fx("domains")
        self.delegates = {BOX_A: fx("delegates_a"), BOX_B: fx("delegates_b")}
        self.threads: dict[str, dict[str, list[dict]]] = {BOX_A: {}, BOX_B: {}}
        self.log: dict[str, list[tuple[int, dict]]] = {BOX_A: [], BOX_B: []}
        self.hid = {BOX_A: 1000, BOX_B: 2000}
        self.oldest = {BOX_A: 0, BOX_B: 0}  # a history id below this is answered 404
        self.need_settings = False  # delegates.list refuses gmail.readonly
        self.fail_delegates: set[str] = set()  # mailboxes whose delegate list answers 500
        self.delegated = {READ, SETTINGS, *conn_google.DIRECTORY_SCOPES}
        self.force: dict[str, object] = {}
        self.page = 0
        self.issued: dict[str, tuple[str, frozenset]] = {}
        self.calls: list[tuple] = []  # (time, method, path, query, subject, scopes)
        self.violations: list[str] = []
        self.tick = 0
        self._seed()

    # -- the world, as an upstream user would change it

    def _seed(self):
        self.add(
            BOX_A,
            "t-html",
            html="<style>.x{}</style><p>Report corpus <b>htmlonlyword</b>"
            "</p><script>evil()</script>",
            subject="Html report",
        )
        for tid, lab in (
            ("t-spam", "SPAM"),
            ("t-trash", "TRASH"),
            ("t-draft", "DRAFT"),
            ("t-chat", "CHAT"),
        ):
            self.add(BOX_A, tid, text=f"{tid} corpus {lab.lower()}word", labels=(lab,))
        self.add(BOX_A, "t-mixed", text="Mixed corpus mixedword")
        self.reply(BOX_A, "t-mixed", "draft reply", labels=("DRAFT",))
        self.threads[BOX_A][F] = copy.deepcopy(fx("thread_multipart")["messages"])
        self.add(BOX_B, "t-b1", text="Bob corpus bobword", subject="Bob first")
        self.add(BOX_B, "t-b2", text="Bob second corpus b2word", subject="Bob second")
        for box in self.log:  # the seeding is history nobody asks for
            self.log[box].clear()
        self.hid = {BOX_A: 1000, BOX_B: 2000}

    def _msg(self, tid, n, text, html, labels, subject, sender):
        self.tick += 1
        data, mime = (html, "text/html") if html is not None else (text, "text/plain")
        return {
            "id": f"{tid}-{n}",
            "threadId": tid,
            "labelIds": list(labels),
            "internalDate": str(1_790_000_000_000 + self.tick * 1000),
            "payload": {
                "partId": "",
                "mimeType": mime,
                "filename": "",
                "headers": [
                    {"name": "From", "value": f"Someone <{sender}>"},
                    {"name": "Subject", "value": subject},
                ],
                "body": {"size": len(data), "data": b64(data, pad=False)},
            },
        }

    def _rec(self, box, **rec) -> int:
        self.hid[box] += 1
        self.log[box].append((self.hid[box], {"id": str(self.hid[box]), **rec}))
        return self.hid[box]

    @staticmethod
    def _ref(m) -> dict:
        return {"id": m["id"], "threadId": m["threadId"], "labelIds": m["labelIds"]}

    def add(
        self, box, tid, text=None, html=None, labels=("INBOX",), subject=None, sender=None, log=True
    ):
        m = self._msg(tid, 1, text, html, labels, subject or tid, sender or "pat@firm.test")
        self.threads[box][tid] = [m]
        if log:
            self._rec(
                box,
                messages=[{"id": m["id"], "threadId": tid}],
                messagesAdded=[{"message": self._ref(m)}],
            )

    def bulk(self, box, tids):
        """One history record that adds many threads (a bulk import)."""
        ms = []
        for t in tids:
            m = self._msg(t, 1, f"{t} corpus", None, ("INBOX",), t, "pat@firm.test")
            self.threads[box][t] = [m]
            ms.append(m)
        self._rec(
            box,
            messages=[{"id": m["id"], "threadId": m["threadId"]} for m in ms],
            messagesAdded=[{"message": self._ref(m)} for m in ms],
        )

    def reply(self, box, tid, text, labels=("INBOX",)):
        n = len(self.threads[box][tid]) + 1
        m = self._msg(tid, n, text, None, labels, "Re", "pat@firm.test")
        self.threads[box][tid].append(m)
        self._rec(
            box,
            messages=[{"id": m["id"], "threadId": tid}],
            messagesAdded=[{"message": self._ref(m)}],
        )

    def label(self, box, tid, add=(), remove=()):
        for m in self.threads[box][tid]:
            m["labelIds"] = [x for x in m["labelIds"] if x not in remove] + [
                x for x in add if x not in m["labelIds"]
            ]
        ref = [{"message": self._ref(m), "labelIds": list(add)} for m in self.threads[box][tid]]
        self._rec(
            box,
            messages=[{"id": m["id"], "threadId": tid} for m in self.threads[box][tid]],
            **({"labelsAdded": ref} if add else {"labelsRemoved": ref}),
        )

    def trash(self, box, tid):
        self.label(box, tid, add=("TRASH",), remove=("INBOX",))

    def delete(self, box, tid, log=True):
        ms = self.threads[box].pop(tid)
        if log:
            self._rec(
                box,
                messages=[{"id": m["id"], "threadId": tid} for m in ms],
                messagesDeleted=[{"message": self._ref(m)} for m in ms],
            )

    def paths(self, prefix: str = "") -> list[str]:
        return [c[2] for c in self.calls if c[2].startswith(prefix)]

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
        q = dict(parse_qsl(u_.query))
        hdr = {k.lower(): v for k, v in (headers or {}).items()}
        path = unquote(u_.path)
        if path == "/token":
            self.calls.append((self.clock(), method, path, q, "", frozenset()))
            return self._token(method, body)
        tok = hdr.get("authorization", "").removeprefix("Bearer ")
        who = self.issued.get(tok)
        self.calls.append(
            (self.clock(), method, path, q, who[0] if who else "", who[1] if who else frozenset())
        )
        if who is None:
            return 401, {}, b"{}"
        sub, scopes = who
        if u_.hostname == "gmail.googleapis.com":
            if method != "GET":
                self.violations.append(f"{method} {path}")
            if SETTINGS in scopes and path != DELEGATES_PATH:
                self.violations.append(f"settings scope used on {path}")
        if (f := self.force.get(path)) is not None:
            if isinstance(f, Exception):
                raise f
            return f[0], {}, f[1]
        if u_.hostname == "admin.googleapis.com":
            return self._directory(path)
        assert path.startswith("/gmail/v1/users/me/"), path
        status, h, out = self._route(
            path.removeprefix("/gmail/v1/users/me/"), parse_qsl(u_.query), sub, scopes
        )
        if len(out) > max_bytes:
            raise egress.EgressError("too_large")
        return status, h, out

    def _token(self, method, body):
        assert method == "POST"
        form = dict(parse_qsl(body.decode()))
        claims = jwt.decode(
            form["assertion"],
            PUB,
            algorithms=["RS256"],
            audience=conn_google.TOKEN_URL,
            options={"verify_exp": False, "verify_iat": False},
        )
        scopes = frozenset(claims["scope"].split())
        if not scopes <= self.delegated:  # the admin never authorized it for delegation
            return 400, {}, b'{"error": "unauthorized_client"}'
        out = dict(fx("token"))
        out["access_token"] += f"{len(self.issued) + 1:03d}"
        self.issued[out["access_token"]] = (claims["sub"], scopes)
        return 200, {}, json.dumps(out).encode()

    @staticmethod
    def _j(d, status=200):
        return status, {}, json.dumps(d).encode()

    def _paged(self, rows, key, q, extra=None, cap=500):
        size = min(int(q.get("maxResults", cap)), self.page or cap, cap) or 1
        off = int(q.get("pageToken", 0))
        out = {**(extra or {})}
        if rows[off : off + size]:
            out[key] = rows[off : off + size]
        if off + size < len(rows):
            out["nextPageToken"] = str(off + size)
        return self._j(out)

    def _route(self, d, pairs, sub, scopes):
        q = dict(pairs)
        assert sub in self.threads, sub
        if d != "settings/delegates":
            assert READ in scopes, d
        if d == "profile":
            return self._j({"emailAddress": sub, "historyId": str(self.hid[sub])})
        if d == "settings/delegates":
            if sub in self.fail_delegates:
                return 500, {}, b"{}"
            if not (SETTINGS in scopes if self.need_settings else scopes & {READ, SETTINGS}):
                return 403, {}, raw_fx("error_scope")
            return 200, {}, json.dumps(self.delegates[sub]).encode()
        if d == "threads":
            assert q["includeSpamTrash"] == "false" and q["q"] == "-in:drafts -in:chats"
            rows = [
                (t, ms)
                for t, ms in self.threads[sub].items()
                if not {x for m in ms for x in m["labelIds"]} & {"SPAM", "TRASH", "DRAFT", "CHAT"}
            ]
            rows.sort(key=lambda r: (-max(int(m["internalDate"]) for m in r[1]), r[0]))
            return self._paged([{"id": t} for t, _ in rows], "threads", q)
        if d.startswith("threads/"):
            assert q == {"format": "full"}
            ms = self.threads[sub].get(d.removeprefix("threads/"))
            if ms is None:
                return 404, {}, raw_fx("error_history_404")
            return self._j({"id": d.removeprefix("threads/"), "historyId": "1", "messages": ms})
        assert d == "history", d
        types = [v for k, v in pairs if k == "historyTypes"]
        assert sorted(types) == sorted(
            ["messageAdded", "messageDeleted", "labelAdded", "labelRemoved"]
        )
        start = int(q["startHistoryId"])
        if start < self.oldest[sub]:
            return 404, {}, raw_fx("error_history_404")
        rows = [r for h, r in self.log[sub] if h > start]
        return self._paged(rows, "history", q, {"historyId": str(self.hid[sub])})

    def _directory(self, path):
        d = path.removeprefix("/admin/directory/v1/")
        if d == "users":
            return self._j(self.users)
        if d == "groups":
            return self._j(self.groups)
        assert d.startswith("customer/") and d.endswith("/domains"), path
        return self._j(self.domains)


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


def make(**over) -> Gmail:
    return Gmail(conn.check_config("gmail", {**CFG, **over}) | {"cid": CID})


class Unit:
    """A real `_Http` over the fake, a fake clock and a `Gmail` as `make` would build it."""

    def __init__(self, monkeypatch, fake=None, **over):
        self.clock = conn_kit.Clock(T0)
        self.fake = fake or FakeGmail(self.clock)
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

    def sweep(self, cursor=None, limit=50, rounds=80):
        """Run `changes` until it says no more: (all changes, last cursor)."""
        out = []
        for _ in range(rounds):
            got, cursor, more = self.c.changes(self.http, cursor, limit)
            out += got
            if not more:
                return out, cursor
        raise AssertionError("no end")

    def fresh(self, **over) -> Gmail:
        """A new turn: the connector's per-turn memos are empty (`make` runs every turn)."""
        self.c = make(**over)
        self.c.auth(SECRET, self.http)
        return self.c


@pytest.fixture
def un(monkeypatch):
    return Unit(monkeypatch)


def keys(changes, deleted=False):
    return {c.key for c in changes if c.deleted is deleted}


A_THREADS = {tkey(ID_A, "t-html"), tkey(ID_A, F)}  # what box A mirrors; B: the two below
B_THREADS = {tkey(ID_B, "t-b1"), tkey(ID_B, "t-b2")}


# ---- config and registration --------------------------------------------------------------------


def test_config_is_cleaned_and_defaults():
    got = conn.check_config(
        "gmail", {**CFG, "mailboxes": ["B@Firm.Test", "a@firm.test", "b@firm.test"]}
    )
    assert got == {
        "client_email": ACCOUNT["client_email"],
        "key_id": ACCOUNT["key_id"],
        "admin": "manager@firm.test",
        "customer": "my_customer",
        "mailboxes": [BOX_A, BOX_B],
        "max_threads": 2000,
    }
    assert conn.check_config("gmail", {**CFG, "max_threads": 7})["max_threads"] == 7
    k = conn.find_kind("gmail")
    assert k is not None and k.email_verified and not k.defaults


@pytest.mark.parametrize(
    "over",
    [
        {"mailboxes": []},
        {"mailboxes": "a@firm.test"},
        {"mailboxes": [5]},
        {"mailboxes": ["nobody"]},
        {"mailboxes": [f"u{i}@firm.test" for i in range(51)]},
        {"mailboxes": ["a@firm.test", None]},
        {"max_threads": 0},
        {"max_threads": 20_001},
        {"max_threads": True},
        {"max_threads": "9"},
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
        conn.check_config("gmail", {**CFG, **over})


@pytest.mark.parametrize("missing", ["mailboxes", "client_email", "key_id", "admin"])
def test_config_needs_the_required_keys(missing):
    with pytest.raises(ValueError):
        conn.check_config("gmail", {k: v for k, v in CFG.items() if k != missing})


def test_the_kind_names_its_three_hosts_and_nothing_else():
    assert set(make().hosts()) == HOSTS and all(h.endswith(".googleapis.com") for h in HOSTS)
    assert "conn_gmail" in conn.KIND_MODULES


def test_the_kind_has_no_group_hook_since_a_mailbox_has_no_group_reader():
    assert not hasattr(make(), "members")


# ---- scopes and keys ----------------------------------------------------------------------------


def test_scopes_are_the_listed_mailboxes_the_directory_knows_and_never_public(un):
    assert un.c.scopes(un.http) == [(f"mbox:{ID_A}", False), (f"mbox:{ID_B}", False)]
    # an address the Directory does not list, a suspended user and an address in no listed domain
    # are not mirrored: no scope, so no item
    c = un.fresh(mailboxes=["a@firm.test", "ghost@firm.test", "c@firm.test"])
    assert c.scopes(un.http) == [(f"mbox:{ID_A}", False)]


def test_the_directory_failing_gives_no_scopes_never_a_part(un):
    un.fake.force["/admin/directory/v1/users"] = (500, b"{}")
    with pytest.raises(Transient):
        un.c.scopes(un.http)


def test_keys_are_the_newest_threads_of_a_mailbox_without_spam_trash_drafts_and_chats(un):
    assert set(un.c.keys(un.http, f"mbox:{ID_A}")) == A_THREADS
    assert set(un.fresh().keys(un.http, f"mbox:{ID_B}")) == B_THREADS
    assert un.c.keys(un.http, f"mbox:{ID_A}")[0] == tkey(ID_A, F)  # newest first


def test_keys_follow_pages_are_cut_at_max_threads_and_a_failing_page_returns_nothing(un):
    un.fake.page = 1
    assert set(un.c.keys(un.http, f"mbox:{ID_A}")) == A_THREADS
    assert un.fresh(max_threads=1).keys(un.http, f"mbox:{ID_A}") == [tkey(ID_A, F)]
    un.fake.force[THREADS_PATH] = (500, b"{}")
    with pytest.raises(Transient):
        un.fresh().keys(un.http, f"mbox:{ID_A}")


@pytest.mark.parametrize(
    "scope",
    ["", "x", "mbox:", "mbox:9999", "mbox:1003", "box:1001", "mbox:1001:x", f"mbox:{ID_A}/x"],
)
def test_keys_and_acl_of_an_unlisted_or_odd_mailbox_say_gone(un, scope):
    with pytest.raises(NotFound):
        un.c.keys(un.http, scope)
    with pytest.raises(NotFound):
        un.c.acl(un.http, scope, None)


# ---- the ACL: who reads a mailbox ---------------------------------------------------------------


def test_the_owner_and_an_accepted_delegate_read_and_nobody_else_does(un):
    a = un.c.acl(un.http, f"mbox:{ID_A}", None)
    # b accepted; d pending; the outsider is no Directory user; c is suspended; nobody is unknown
    assert a.readers == {u(ID_A), u(ID_B)} and a.public is False and a.scope == f"mbox:{ID_A}"
    assert un.c.acl(un.http, f"mbox:{ID_B}", None).readers == {u(ID_B)}  # no delegates at all
    assert "*" not in a.readers


@pytest.mark.parametrize(
    "status",
    ["pending", "rejected", "expired", "verificationStatusUnspecified", "ACCEPTED", "", None, 5],
)
def test_only_the_exact_word_accepted_makes_a_delegate(un, status):
    un.fake.delegates[BOX_A] = {
        "delegates": [{"delegateEmail": "d@firm.test", "verificationStatus": status}]
    }
    assert un.c.acl(un.http, f"mbox:{ID_A}", None).readers == {u(ID_A)}


def test_a_delegate_is_found_by_primary_email_in_any_case_and_an_odd_row_grants_nothing(un):
    un.fake.delegates[BOX_A] = {
        "delegates": [
            {"delegateEmail": "D@Firm.Test", "verificationStatus": "accepted"},
            {"verificationStatus": "accepted"},
            {"delegateEmail": 5, "verificationStatus": "accepted"},
            {"delegateEmail": "e@pending.example", "verificationStatus": "accepted"},
        ]
    }
    got = un.c.acl(un.http, f"mbox:{ID_A}", None).readers
    assert got == {u(ID_A), u("1004"), u("1005")}  # e is a Directory user; only mapping gates her


def test_a_delegate_list_that_is_not_whole_raises_and_never_returns_a_part(un):
    for bad in ({"delegates": "x"}, {"delegates": [5]}, {"delegates": {"a": 1}}, [], "x"):
        un.fake.force[DELEGATES_PATH] = (200, json.dumps(bad).encode())
        with pytest.raises(SyncError):
            un.c.acl(un.http, f"mbox:{ID_A}", None)
    un.fake.force[DELEGATES_PATH] = (200, b"not json")
    with pytest.raises(SyncError):
        un.c.acl(un.http, f"mbox:{ID_A}", None)
    rows = [
        {"delegateEmail": f"u{i}@firm.test", "verificationStatus": "accepted"} for i in range(1001)
    ]  # Gmail's cap is 1000 (raised from 25 in 2021): more is odd
    un.fake.force[DELEGATES_PATH] = (200, json.dumps({"delegates": rows}).encode())
    with pytest.raises(SyncError, match="too_many_delegates"):
        un.c.acl(un.http, f"mbox:{ID_A}", None)
    un.fake.force[DELEGATES_PATH] = (200, json.dumps({"delegates": rows[:26]}).encode())
    assert un.c.acl(un.http, f"mbox:{ID_A}", None).readers  # 26 is a list Gmail allows
    un.fake.force[DELEGATES_PATH] = (500, b"{}")
    with pytest.raises(Transient):
        un.c.acl(un.http, f"mbox:{ID_A}", None)


def test_an_unchanged_digest_is_unchanged_and_a_new_delegate_changes_it(un):
    a = un.c.acl(un.http, f"mbox:{ID_A}", None)
    with pytest.raises(conn.Unchanged):
        un.c.acl(un.http, f"mbox:{ID_A}", a.etag)
    un.fake.delegates[BOX_A]["delegates"][1]["verificationStatus"] = "accepted"  # d accepts
    b = un.c.acl(un.http, f"mbox:{ID_A}", a.etag)
    assert b.readers == a.readers | {u("1004")} and b.etag != a.etag


def test_readonly_is_asked_first_and_settings_basic_only_when_gmail_refuses_it(un):
    un.c.acl(un.http, f"mbox:{ID_A}", None)
    tokens = [c[5] for c in un.fake.calls if c[2] == DELEGATES_PATH]
    assert tokens == [frozenset({READ})]
    un.fake.need_settings = True
    got = un.fresh().acl(un.http, f"mbox:{ID_A}", None)
    assert got.readers == {u(ID_A), u(ID_B)}
    tokens = [c[5] for c in un.fake.calls if c[2] == DELEGATES_PATH][1:]
    assert tokens == [frozenset({READ}), frozenset({SETTINGS})]
    assert not un.fake.violations  # the settings token read the delegate list and nothing else


def test_if_both_scopes_are_refused_the_acl_raises(un):
    un.fake.need_settings = True
    un.fake.delegated.discard(SETTINGS)  # the token endpoint will not issue the settings scope
    with pytest.raises(Denied):
        un.c.acl(un.http, f"mbox:{ID_A}", None)
    un.fake.delegated.add(SETTINGS)
    un.fake.force[DELEGATES_PATH] = (403, raw_fx("error_scope"))
    with pytest.raises(Denied):
        un.fresh().acl(un.http, f"mbox:{ID_A}", None)


def test_no_other_write_scope_can_ever_be_asked_for(un):
    for bad in (
        "https://www.googleapis.com/auth/gmail.modify",
        "https://www.googleapis.com/auth/gmail.send",
        "https://www.googleapis.com/auth/gmail.settings.sharing",
        "https://mail.google.com/",
    ):
        with pytest.raises(Denied, match="bad_scope"):
            un.c.g.token(un.http, BOX_A, bad)
    assert conn_google.GMAIL_SETTINGS in conn_google.ALLOWED_SCOPES
    assert conn_google.ALLOWED_SCOPES - {conn_google.GMAIL_SETTINGS} <= {
        s for s in conn_google.ALLOWED_SCOPES if s.endswith(".readonly")
    }


# ---- changes: first listing, history, restarts ---------------------------------------------------


def test_the_first_sweep_lists_the_threads_each_mailbox_mirrors_and_no_other(un):
    got, cur = un.sweep()
    assert keys(got) == A_THREADS | B_THREADS and not keys(got, deleted=True)
    assert all(c.scope == f"mbox:{c.key.split(':')[1]}" for c in got)
    # spam, trash, drafts, chats and a thread holding a draft were never named
    assert not any(w in c.key for c in got for w in ("spam", "trash", "draft", "chat", "mixed"))
    st = json.loads(cur)
    assert set(st["m"]) == {ID_A, ID_B} and all("h" in v for v in st["m"].values())


def test_the_history_id_is_taken_before_the_listing_so_a_change_in_between_is_replayed(un):
    got, cur = un.sweep(limit=1)  # one thread per call: the listing spans many calls
    assert keys(got) == A_THREADS | B_THREADS
    first = json.loads(cur)["m"][ID_A]["h"]
    assert first == "1000"  # the id from before the listing, not from after it
    un.fake.add(BOX_A, "t-late", text="Late corpus lateword")  # arrives after the sweep
    got, cur = un.sweep(cur)
    assert keys(got) == {tkey(ID_A, "t-late")}
    assert json.loads(cur)["m"][ID_A]["h"] == "1001"


def test_history_names_new_label_changed_and_deleted_threads_and_a_page_may_span_calls(un):
    _, cur = un.sweep()
    un.fake.page = 2
    un.fake.add(BOX_A, "t-n1", text="n1 corpus")
    un.fake.add(BOX_A, "t-n2", text="n2 corpus")
    un.fake.reply(BOX_A, "t-html", "reply corpus")
    un.fake.trash(BOX_A, "t-n1")
    un.fake.delete(BOX_B, "t-b1")
    got, cur = un.sweep(cur, limit=2)
    assert keys(got) == {tkey(ID_A, t) for t in ("t-n1", "t-n2", "t-html")} | {tkey(ID_B, "t-b1")}
    assert not keys(got, deleted=True)  # a change names a thread; `text` says what became of it
    assert un.sweep(cur)[0] == []  # and the cursor moved past all of it


def test_a_trashed_or_labelled_thread_has_no_text_and_a_deleted_one_is_gone(un):
    assert un.c.text(un.http, tkey(ID_A, "t-html")) is not None
    un.fake.trash(BOX_A, "t-html")
    assert un.c.text(un.http, tkey(ID_A, "t-html")) is None
    un.fake.label(BOX_B, "t-b1", add=("SPAM",))
    assert un.c.text(un.http, tkey(ID_B, "t-b1")) is None
    un.fake.delete(BOX_B, "t-b2")
    with pytest.raises(NotFound):
        un.c.text(un.http, tkey(ID_B, "t-b2"))


def test_an_outdated_history_id_lists_the_mailbox_again_and_never_means_it_is_gone(un):
    _, cur = un.sweep()
    un.fake.hid[BOX_A] += 5
    un.fake.oldest[BOX_A] = un.fake.hid[BOX_A]  # Gmail has dropped everything before now
    n_threads = len(un.fake.paths(THREADS_PATH))
    got, cur2 = un.sweep(cur)
    assert keys(got) == A_THREADS  # listed again (B was not touched), nothing deleted, no error
    assert not keys(got, deleted=True)
    assert len(un.fake.paths(THREADS_PATH)) > n_threads
    st = json.loads(cur2)["m"][ID_A]
    assert st["h"] == str(un.fake.hid[BOX_A])
    assert un.c.scopes(un.http)[0] == (f"mbox:{ID_A}", False)  # the scope is still there


def test_a_history_page_naming_more_threads_than_a_page_holds_lists_the_mailbox_again(un):
    _, cur = un.sweep()
    un.fake.bulk(BOX_A, [f"bulk{i:03d}" for i in range(60)])
    got, _ = un.sweep(cur, limit=50)
    assert {f"thread:{ID_A}:bulk{i:03d}" for i in range(60)} <= keys(got)
    assert keys(got) >= A_THREADS  # the whole mailbox was listed again


def test_max_threads_keeps_the_newest_threads_of_each_mailbox(monkeypatch):
    un = Unit(monkeypatch, max_threads=1)
    got, _ = un.sweep()
    assert keys(got) == {tkey(ID_A, F), tkey(ID_B, "t-b2")}  # the newest of each


def test_a_listing_page_that_fails_raises_and_the_cursor_does_not_move(un):
    un.fake.page = 1
    got, cur = un.c.changes(un.http, None, 50)[0:2]  # the profile call
    un.fake.force[THREADS_PATH] = (500, b"{}")
    with pytest.raises(Transient):
        un.c.changes(un.http, cur, 50)
    un.fake.force.clear()
    got, cur2 = un.sweep(cur)
    assert keys(got) == A_THREADS | B_THREADS


def test_a_mailbox_added_or_removed_from_the_config_starts_or_drops_its_state(un):
    _, cur = un.sweep()
    c = un.fresh(mailboxes=[BOX_A])
    got, cur2, _ = c.changes(un.http, cur, 50)
    assert set(json.loads(cur2)["m"]) == {ID_A} and keys(got) == set()
    c = un.fresh()  # B is back: new, so it starts over (A is first in the round)
    _, cur3, _ = c.changes(un.http, cur2, 50)
    _, cur3, _ = c.changes(un.http, cur3, 50)
    assert set(json.loads(cur3)["m"]) == {ID_A, ID_B} and "i" in json.loads(cur3)["m"][ID_B]


@pytest.mark.parametrize(
    "cur",
    [
        "garbage",
        "[]",
        '{"p": "x", "m": 5}',
        '{"m": {"1001": {"h": 5}}}',
        '{"m": {"1001": {"i": "x"}}}',
        '{"p": 99, "m": {}}',
        "",
    ],
)
def test_a_damaged_cursor_only_restarts_the_listing(un, cur):
    got, _ = un.sweep(cur)
    assert keys(got) == A_THREADS | B_THREADS


def test_a_history_answer_that_is_not_whole_raises(un):
    _, cur = un.sweep()
    for bad in (
        {"history": [5], "historyId": "9"},
        {"history": "x", "historyId": "9"},
        {"history": [{"messages": [{"threadId": "a b"}]}], "historyId": "9"},
        {"history": [], "historyId": "x"},
        {"history": [], "nextPageToken": 5},
    ):
        un.fake.force["/gmail/v1/users/me/history"] = (200, json.dumps(bad).encode())
        with pytest.raises(SyncError):
            un.c.changes(un.http, cur, 50)


# ---- one thread's text --------------------------------------------------------------------------


def test_text_of_a_multipart_thread_takes_the_plain_part_and_skips_the_attachment(un):
    t = un.c.text(un.http, tkey(ID_A, F))
    assert (t.key, t.scope, t.kind, t.title) == (
        tkey(ID_A, F),
        f"mbox:{ID_A}",
        "thread",
        "Quarterly plan",
    )
    assert "planword" in t.body and "htmlword" not in t.body  # plain wins over the html twin
    assert "plan.pdf" not in t.body and "ANGjdJ" not in t.body
    assert t.body.startswith("From: pat@firm.test\n")
    assert t.url == f"https://mail.google.com/mail/u/0/#all/{F}" and t.author == ""
    assert t.origin == "external"  # a From header can be forged: mail is never "member"
    assert t.updated == "2026-11-30T00:53:20Z"


def test_text_of_an_html_only_message_is_reduced_to_its_text(un):
    t = un.c.text(un.http, tkey(ID_A, "t-html"))
    assert t.title == "Html report" and "htmlonlyword" in t.body
    assert "evil" not in t.body and "<" not in t.body and ".x{}" not in t.body


def test_a_reply_adds_to_the_thread_text_in_order(un):
    un.fake.reply(BOX_B, "t-b1", "answer corpus answerword")
    body = un.c.text(un.http, tkey(ID_B, "t-b1")).body
    assert body.index("bobword") < body.index("answerword") and body.count("From:") == 2


@pytest.mark.parametrize("label", ["SPAM", "TRASH", "DRAFT", "CHAT"])
def test_any_message_with_an_excluded_label_keeps_the_whole_thread_out(un, label):
    un.fake.reply(BOX_B, "t-b1", "second", labels=("INBOX", label))
    assert un.c.text(un.http, tkey(ID_B, "t-b1")) is None


@pytest.mark.parametrize(
    "key",
    [
        "",
        "x",
        "thread:",
        "thread:1001",
        "thread:1001:",
        "thread:1001:a b",
        "thread:9999:t-b1",
        f"thread:1003:{F}",
        f"thread:{ID_A}:{F}:x",
        f"mbox:{ID_A}",
        f"thread:../x:{F}",
        None,
        5,
    ],
)
def test_text_of_a_key_that_is_not_a_listed_mailboxs_thread_is_none(un, key):
    assert un.c.text(un.http, key) is None
    assert not un.fake.paths(THREADS_PATH)  # and nothing was asked of Gmail


def test_text_of_an_unreadable_thread_is_none_or_raises_never_half_a_thread(un):
    k = tkey(ID_B, "t-b1")
    un.fake.threads[BOX_B]["t-b1"][0]["labelIds"] = "INBOX"
    assert un.c.text(un.http, k) is None  # labels that cannot be read: not mirrored
    un.fake.threads[BOX_B]["t-b1"] = []
    assert un.c.text(un.http, k) is None  # no messages left
    un.fake.force[f"{THREADS_PATH}/t-b2"] = (200, b'{"id": "other", "messages": [{}]}')
    assert un.c.text(un.http, tkey(ID_B, "t-b2")) is None  # an answer for another thread
    un.fake.force[f"{THREADS_PATH}/t-b2"] = (200, b"not json")
    with pytest.raises(SyncError):
        un.c.text(un.http, tkey(ID_B, "t-b2"))
    un.fake.force[f"{THREADS_PATH}/t-b2"] = (500, b"{}")
    with pytest.raises(Transient):
        un.c.text(un.http, tkey(ID_B, "t-b2"))


def test_a_charset_a_bad_charset_and_bad_base64_never_crash_the_text(un):
    m = un.fake.threads[BOX_B]["t-b1"][0]
    m["payload"]["headers"].append(
        {"name": "Content-Type", "value": 'text/plain; charset="x-nope"'}
    )
    assert "bobword" in un.c.text(un.http, tkey(ID_B, "t-b1")).body
    m["payload"]["headers"][-1]["value"] = "text/plain; charset=iso-8859-1"
    m["payload"]["body"]["data"] = base64.urlsafe_b64encode(
        "caf\xe9 corpus".encode("latin-1")
    ).decode()
    assert "caf\xe9" in un.c.text(un.http, tkey(ID_B, "t-b1")).body
    m["payload"]["body"]["data"] = "a"  # one character is no base64
    assert un.c.text(un.http, tkey(ID_B, "t-b1")).body == "From: pat@firm.test\n"


def test_a_huge_mime_tree_and_a_deep_one_are_cut_not_followed(un):
    deep: dict = {"mimeType": "text/plain", "body": {"data": b64("deepword")}}
    for _ in range(40):
        deep = {"mimeType": "multipart/mixed", "parts": [deep]}
    un.fake.threads[BOX_B]["t-b1"][0]["payload"] = {**deep, "headers": []}
    assert "deepword" not in un.c.text(un.http, tkey(ID_B, "t-b1")).body
    wide = {
        "mimeType": "multipart/mixed",
        "headers": [],
        "parts": [{"mimeType": "text/plain", "body": {"data": b64(f"w{i}")}} for i in range(500)],
    }
    un.fake.threads[BOX_B]["t-b1"][0]["payload"] = wide
    body = un.c.text(un.http, tkey(ID_B, "t-b1")).body
    assert "w1" in body and "w499" not in body


# ---- rate limits and refusals through the real framework ----------------------------------------


def test_a_403_that_names_a_rate_reason_is_a_pause_and_any_other_403_is_a_refusal(un):
    un.fake.force[f"{THREADS_PATH}/t-b1"] = (403, raw_fx("error_rate_limit"))
    with pytest.raises(RateLimited):
        un.c.text(un.http, tkey(ID_B, "t-b1"))
    un.fake.force[f"{THREADS_PATH}/t-b1"] = (429, b"{}")
    with pytest.raises(RateLimited):
        un.fresh().text(un.http, tkey(ID_B, "t-b1"))
    un.fake.force[f"{THREADS_PATH}/t-b1"] = (403, raw_fx("error_scope"))
    with pytest.raises(Denied):
        un.fresh().text(un.http, tkey(ID_B, "t-b1"))


def test_a_denied_answer_drops_the_token_so_the_next_call_buys_a_new_one(un):
    n = len(un.fake.issued)
    un.fake.force[f"{THREADS_PATH}/t-b1"] = (403, raw_fx("error_scope"))
    with pytest.raises(Denied):
        un.c.text(un.http, tkey(ID_B, "t-b1"))
    un.fake.force.clear()
    un.c.text(un.http, tkey(ID_B, "t-b1"))
    assert len(un.fake.issued) == n + 3  # the directory's, the mailbox's, then a new one


def test_each_mailbox_gets_its_own_token_for_its_owner(un):
    un.c.text(un.http, tkey(ID_A, "t-html"))
    un.c.text(un.http, tkey(ID_B, "t-b1"))
    subs = {c[4] for c in un.fake.calls if c[2].startswith(THREADS_PATH)}
    assert subs == {BOX_A, BOX_B}


# ---- end to end through the sync job -------------------------------------------------------------


class World:
    """`conn_sync.sync_all` with the fake Gmail as `fetch`, a fake clock and a fake credential. The
    team has users a, b and d (the Directory's a@, b@ and d@): identities map them by email."""

    def __init__(self, root, monkeypatch, cfg=None, store=None, fake_setup=None):
        self.root, self.clock = root, conn_kit.Clock(T0)
        monkeypatch.setattr(conn_google, "_utcnow", self.clock)
        self.fake = FakeGmail(self.clock)
        if fake_setup:
            fake_setup(self.fake)
        self.team = store or Store(root)
        have = {x["email"]: x["id"] for x in self.team.users_list()}
        self.uid = {
            n: have.get(f"{n}@firm.test")
            or self.team.users_add(f"{n}@firm.test", n.upper(), "member")
            for n in ("a", "b", "d")
        }
        self.team.connectors_add(
            CID, "gmail", conn.check_config("gmail", {**CFG, **(cfg or {})}), ["*"], "t"
        )
        credstore.put(conn.cred_name(CID), SECRET)

    def sync(self):
        return conn_sync.sync_all(
            self.root, clock=self.clock, rng=lambda: 1.0, fetch=self.fake
        ).get(CID)

    def advance(self, **kw):
        self.clock.advance(**kw)

    def reader(self):
        return ConnStore.reader(self.root, CID, "gmail", self.clock)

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


def test_the_first_sync_shows_the_owner_the_delegate_and_nobody_else_their_mail(world):
    r = world.sync()
    assert r["error"] == "none" and r["scopes_failed"] == 0 and r["items"] == 4
    assert world.stored() == A_THREADS | B_THREADS
    assert world.visible("a") == A_THREADS  # the owner
    assert world.visible("b") == A_THREADS | B_THREADS  # an accepted delegate, and her own box
    assert world.visible("d") == set()  # a pending delegate
    assert world.visible("nobody") == set()
    s = world.reader()
    readers = {r[0] for r in s._q("SELECT principal FROM readers")}
    s.close()
    assert "*" not in readers and all(conn.reader_ok(CID, p, False) for p in readers)
    assert not world.fake.violations
    assert {c[5] for c in world.fake.calls} <= {
        frozenset({READ}),
        frozenset(conn_google.DIRECTORY_SCOPES),
        frozenset(),
    }  # settings.basic was never needed or asked
    assert {c[1] for c in world.fake.calls} == {"GET", "POST"}
    assert {c[2] for c in world.fake.calls if c[1] == "POST"} == {"/token"}


def test_a_delegate_removed_upstream_loses_the_mail_at_the_next_acl_pass(world):
    world.sync()
    assert world.visible("b") >= A_THREADS
    world.fake.delegates[BOX_A] = {
        "delegates": [
            x
            for x in world.fake.delegates[BOX_A]["delegates"]
            if x["delegateEmail"] != "b@firm.test"
        ]
    }
    world.advance(minutes=5)  # a changes pass, not yet an ACL pass: the last verified ACL stands
    world.sync()
    assert world.visible("b") >= A_THREADS
    world.advance(minutes=6)  # 11 minutes: one ACL pass
    world.sync()
    assert world.visible("b") == B_THREADS  # the delegation is gone, her own mailbox is not
    assert world.visible("a") == A_THREADS  # the owner never loses her mail
    assert world.stored() == A_THREADS | B_THREADS  # the mail itself did not change


def test_a_delegate_who_accepts_gains_the_mail_at_the_next_acl_pass(world):
    world.sync()
    assert world.visible("d") == set()
    world.fake.delegates[BOX_A]["delegates"][1]["verificationStatus"] = "accepted"
    world.advance(minutes=11)
    world.sync()
    assert world.visible("d") == A_THREADS


def test_an_acl_that_cannot_be_read_keeps_the_last_one_and_then_hides_the_mailbox(world):
    world.sync()
    world.fake.delegates[BOX_A] = {}  # the revoke happens while the read fails
    world.fake.fail_delegates = {BOX_A}
    world.advance(minutes=11)
    r = world.sync()
    assert r["scopes_failed"] == 1 and world.visible("b") >= A_THREADS  # the last good ACL stands
    for _ in range(5):
        world.advance(minutes=11)
        world.sync()
    assert world.visible("b") == B_THREADS and world.visible("a") == set()  # stale: nobody, not all
    world.fake.fail_delegates.clear()
    world.advance(minutes=11)
    world.sync()
    assert world.visible("a") == A_THREADS and world.visible("b") == B_THREADS  # healed; b revoked


def test_the_settings_scope_fallback_works_end_to_end(world):
    world.fake.need_settings = True
    r = world.sync()
    assert r["error"] == "none" and world.visible("b") == A_THREADS | B_THREADS
    assert not world.fake.violations
    used = {c[2] for c in world.fake.calls if SETTINGS in c[5]}
    assert used == {DELEGATES_PATH}


def test_a_trashed_thread_and_a_deleted_one_leave_at_the_next_changes_pass(world):
    world.sync()
    world.fake.trash(BOX_A, "t-html")
    world.fake.delete(BOX_B, "t-b1")
    world.advance(minutes=6)  # one changes pass, no ACL pass
    r = world.sync()
    assert r["deleted"] == 2
    assert world.stored() == {tkey(ID_A, F), tkey(ID_B, "t-b2")}


def test_a_new_message_in_a_thread_and_a_new_label_are_followed(world):
    world.sync()
    world.fake.reply(BOX_B, "t-b1", "answer corpus answerword")
    world.fake.add(BOX_A, "t-new", text="New corpus newword")
    world.fake.add(BOX_A, "t-new-spam", text="spam corpus", labels=("SPAM",))
    world.advance(minutes=6)
    world.sync()
    assert tkey(ID_A, "t-new") in world.stored() and tkey(ID_A, "t-new-spam") not in world.stored()
    s = world.reader()
    body = dict(s._q("SELECT ext, body FROM items"))[tkey(ID_B, "t-b1")]
    s.close()
    assert "answerword" in body
    world.fake.label(BOX_A, "t-new", add=("SPAM",))  # it turns out to be spam
    world.advance(minutes=6)
    world.sync()
    assert tkey(ID_A, "t-new") not in world.stored()


def test_a_thread_that_vanished_without_a_history_record_goes_at_the_reconcile(world):
    world.sync()
    world.fake.delete(BOX_A, "t-html", log=False)
    world.advance(minutes=6)
    world.sync()
    assert tkey(ID_A, "t-html") in world.stored()  # nothing told us, and it is not due yet
    world.advance(hours=25)
    world.sync()
    assert world.stored() == {tkey(ID_A, F)} | B_THREADS


def test_reconcile_deletes_what_a_scope_no_longer_lists_and_heals_what_it_lost(world):
    world.sync()
    store = ConnStore.writer(world.root, CID, "gmail", world.clock)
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
        world.fake.delete(BOX_A, "t-html", log=False)
        world.clock.advance(minutes=1)
        store.delete_item(tkey(ID_A, F))  # lost by a cut page
        conn_sync._reconcile_pass(run, c, 1, [f"mbox:{ID_A}"])
        assert store.keys_in(f"mbox:{ID_A}") == {tkey(ID_A, F)}
    finally:
        store.close()


def test_an_outdated_history_id_in_a_real_turn_deletes_nothing_and_keeps_the_scope(world):
    world.sync()
    world.fake.hid[BOX_A] += 3
    world.fake.oldest[BOX_A] = world.fake.hid[BOX_A]
    world.fake.add(BOX_A, "t-after", text="After corpus afterword")
    world.advance(minutes=6)
    r = world.sync()
    assert r["error"] == "none" and r["deleted"] == 0 and r["scopes_gone"] == 0
    assert world.stored() == A_THREADS | B_THREADS | {tkey(ID_A, "t-after")}
    assert world.visible("a") >= A_THREADS


def test_a_mailbox_removed_from_the_config_is_gone_and_its_items_are_deleted(world):
    world.sync()
    world.team.connectors_set(CID, config=conn.check_config("gmail", {**CFG, "mailboxes": [BOX_A]}))
    world.advance(minutes=11)
    r = world.sync()
    assert r["scopes_gone"] == 1 and world.stored() == A_THREADS
    assert world.visible("b") == A_THREADS  # b still reads A's mail; B's own are gone


def test_a_mailbox_whose_owner_leaves_the_directory_is_gone_at_the_next_pass(world):
    world.sync()
    world.fake.users["users"][1]["suspended"] = True  # b is suspended
    world.advance(hours=1)  # past the 10-minute snapshot
    r = world.sync()
    assert r["scopes_gone"] >= 1 and world.stored() == A_THREADS
    assert world.visible("b") == set()  # a suspended user maps to nothing


def test_a_rate_limit_pauses_the_connector_and_does_not_fail_the_scope(world):
    world.sync()
    world.fake.force[DELEGATES_PATH] = (403, raw_fx("error_rate_limit"))
    world.advance(minutes=11)
    r = world.sync()
    assert r["error"] == "rate_limited" and r["scopes_failed"] == 0
    assert world.sync() is None  # held until the pause is over
    world.fake.force.clear()
    world.advance(seconds=61)
    r = world.sync()
    assert r["error"] == "none" and r["scopes_failed"] == 0


def test_a_real_403_fails_that_mailbox_only_and_its_last_acl_stands(world):
    world.sync()
    world.fake.force[DELEGATES_PATH] = (403, raw_fx("error_scope"))
    world.advance(minutes=11)
    r = world.sync()
    assert r["scopes_failed"] == 2 and r["error"] == "none"  # both mailboxes: same refusal
    assert world.visible("b") >= A_THREADS  # the last good ACL stands
    for _ in range(5):
        world.advance(minutes=11)
        world.sync()
    assert world.visible("b") == set()  # past stale_after: hidden, never open


def test_a_stale_scope_is_invisible_for_everyone(world):
    world.sync()
    assert world.visible("a")
    world.advance(minutes=61)  # the job is dead: nothing verifies the scopes any more
    assert world.visible("a") == set() == world.visible("b")


def test_no_group_domain_or_star_principal_is_ever_written(world):
    world.sync()
    s = world.reader()
    rows = {r[0] for r in s._q("SELECT principal FROM readers")}
    s.close()
    assert rows == {u(ID_A), u(ID_B)}  # no group, no domain, no `*`
    assert world.visible("nobody") == set()


def test_no_secret_token_or_upstream_text_reaches_a_file_a_log_or_the_audit_chain(world, caplog):
    caplog.set_level(logging.DEBUG)
    r = world.sync()
    leak = f"upstream said {sorted(world.fake.issued)[0]} and {SECRET[:12]!r}".encode()
    world.fake.force[DELEGATES_PATH] = (403, leak)
    world.fake.force[f"{THREADS_PATH}/t-b1"] = (500, leak)
    world.fake.add(BOX_B, "t-b3", text="b3 corpus")
    world.fake.force[f"{THREADS_PATH}/t-b3"] = (403, leak)
    world.advance(minutes=11)
    r2 = world.sync()
    s = world.reader()
    errs = {x["ext"]: x["err"] for x in s.scopes()}
    s.close()
    assert set(errs.values()) == {"denied"}
    world.fake.force.clear()
    world.advance(minutes=11)
    r3 = world.sync()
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
    assert "googleapis.com" not in logs and "PRIVATE KEY" not in logs
    assert "Bearer" not in logs and "assertion" not in logs and "mail.google.com" not in logs
    for w in ("planword", "bobword", "htmlonlyword", "pat@firm.test", "outsider@other.example"):
        assert w not in logs  # no mail text and no delegate address in a log or a result


def test_errors_are_reason_words_that_carry_no_address_token_or_url(un):
    leak = b"secret-token-text ya29.x https://gmail.googleapis.com/q?access_token=abc a@firm.test"
    for status, exc in ((403, Denied), (500, Transient), (200, SyncError)):
        un.fake.force[DELEGATES_PATH] = (status, leak)
        with pytest.raises(exc) as e:
            un.fresh().acl(un.http, f"mbox:{ID_A}", None)
        text = str(e.value) + repr(e.value) + repr(e.value.__dict__)
        assert e.value.reason in text and "secret-token" not in text and "ya29" not in text
        assert "http" not in text and "firm.test" not in text and "access_token" not in text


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


def titles(w, who, q):
    return {h["title"] for h in run(w, who, federate.find, q)}


def test_a_thread_is_found_and_read_by_the_owner_and_the_delegate_and_nobody_else(gate):
    w, world = gate
    # the pair that differ in one thing: b is a delegate of A's mailbox, root is not
    assert titles(w, "a", "planword") == {"Quarterly plan"} == titles(w, "b", "planword")
    assert titles(w, "admin", "planword") == set()
    # the other pair: b owns B's mailbox, a is no delegate of it
    assert titles(w, "b", "bobword") == {"Bob first"}
    assert titles(w, "a", "bobword") == set() == titles(w, "admin", "bobword")
    ref = ref_of(world, tkey(ID_A, F))
    for who in ("a", "b"):
        out = run(w, who, federate.read, ref)
        assert out["space"] == "conn-gm" and "planword" in out["text"]
        assert out["origin"] == "external"
        assert out["url"] == f"https://mail.google.com/mail/u/0/#all/{F}"
    ghost = conn.make_ref(CID, "i-" + "0" * 26)
    for r in (ref, ghost):  # not a reader, and a missing id: one and the same error
        with pytest.raises(VaultError) as e:
            run(w, "admin", federate.read, r)
        assert e.value.code == "unknown_id" and str(e.value) == federate._missing(r).args[0]
    for q in ("planword", "quarterly plan", "team"):
        assert "planword" not in json.dumps(run(w, "admin", federate.find, q))
        assert "planword" not in json.dumps(run(w, "admin", federate.recall, q))
    # not mirrored, so nobody finds it: a spam thread, a trashed one and a draft
    for word in ("spamword", "trashword", "draftword", "chatword", "mixedword"):
        assert all(titles(w, who, word) == set() for who in ("a", "b", "admin"))


def test_a_revoked_delegate_no_longer_finds_or_reads_the_thread(gate):
    w, world = gate
    ref = ref_of(world, tkey(ID_A, F))
    assert run(w, "b", federate.read, ref)["text"]
    world.fake.delegates[BOX_A] = {"delegates": []}
    world.advance(minutes=11)
    world.sync()
    assert titles(w, "b", "planword") == set() and titles(w, "a", "planword")
    with pytest.raises(VaultError) as e:
        run(w, "b", federate.read, ref)
    assert e.value.code == "unknown_id"
    assert titles(w, "b", "bobword") == {"Bob first"}  # her own mailbox is untouched


def test_a_stale_scope_hides_for_members_too(gate):
    w, world = gate
    assert titles(w, "a", "planword")
    world.fake.force[DELEGATES_PATH] = (500, b"{}")
    for _ in range(6):
        world.advance(minutes=11)
        world.sync()
    assert titles(w, "a", "planword") == set()  # past stale_after: hidden, not open
