"""Shared fakes and fixtures for the Gmail connector tests, not collected by pytest."""

from __future__ import annotations

import base64
import copy
import json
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
from keepfold_business.store import Store
from keepfold_business.web_member import indexes

from keepfold import credstore, seams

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
