"""R48: the Slack connector, on hand-written fixtures (`tests/fixtures/slack/*.json`, shapes taken
from Slack's Web API docs, no recorded data). No network, no real credential store, no sleep:
`FakeSlack` is `egress.fetch_raw` for slack.com, with cursor paging, `ok: false` answers, HTTP
statuses and a record of every call with the fake clock's time. The unit tests drive the connector
through `Direct` (the status mapping of `conn_sync._Http`, plus its `run.clock`); the end-to-end
tests run `conn_sync.sync_all` and the member surfaces (`federate.find`, `federate.read`)."""

from __future__ import annotations

import json
import logging
import sys
import time
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qsl, urlsplit

import conn_kit
import pytest
from gate_kit import build_world, caller_of, sign_in_both
from keepfold_business import (
    conn,
    conn_slack,
    conn_store,
    conn_sync,
    egress,
    federate,
    local_auth,
    web_auth,
)
from keepfold_business.conn_slack import Slack
from keepfold_business.conn_store import ConnStore
from keepfold_business.conn_sync import Denied, NotFound, RateLimited, Transient
from keepfold_business.store import Store
from keepfold_business.web_member import indexes

from keepfold import credstore, seams
from keepfold.vault import VaultError

FIX = Path(__file__).parent / "fixtures" / "slack"
CID = "sl"
CFG = {"workspace": "acme"}
FAST = {"history_per_minute": 50, "page_size": 200}  # an internal app
TOKEN = b"xoxb-FIXTURE-0001-aaaa"
T0 = "2026-12-08T12:00:00Z"
PUB, PRIV, ARCH, LEFT, DM, GDM = (
    "C0PUB0001",
    "C0PRIV0002",
    "C0ARCH0003",
    "C0LEFT0004",
    "D0DIRECT01",
    "G0GROUPDM1",
)
THREAD, LONE, BOT, SECRET = (
    f"{PUB}:1796644800.000100",
    f"{PUB}:1796645000.000300",
    f"{PUB}:1796645500.000500",
    f"{PRIV}:1796644900.000100",
)
ALICE, BOB, ZED = "U0ALICE001", "U0BOB00002", "U0ZED00009"
U = {n: conn.principal(CID, "u", i) for n, i in (("alice", ALICE), ("bob", BOB), ("zed", ZED))}
WORDS = ("release", "lunch", "deploy", "budget")
MIN = timedelta(minutes=1)


def fx(name: str):
    return json.loads((FIX / f"{name}.json").read_text(encoding="utf-8"))


class FakeSlack:
    """`fetch_raw` for slack.com. `errors` (an `ok: false` word) and `status` (an HTTP status with
    `retry-after`) are keyed by method, or `method:channel`; `clamp` is the most objects a call
    returns (15 for a distributed app). Every call is recorded: (time, method, query, headers)."""

    def __init__(self, clock):
        self.clock = clock
        self.channels = fx("conversations_list")["channels"]
        self.members = {
            PUB: fx("members_public")["members"],
            PRIV: fx("members_private")["members"],
        }
        self.history = {
            PUB: fx("history_public")["messages"],
            PRIV: fx("history_private")["messages"],
        }
        self.replies = {(PUB, "1796644800.000100"): fx("replies_public")["messages"]}
        self.users = fx("users_list")["members"]
        self.errors: dict[str, str] = {}
        self.status: dict[str, int] = {}
        self.poison: dict[tuple, str] = {}  # (channel, root ts) -> the `ok: false` word
        self.retry_after = "120"
        self.clamp = 1000  # a distributed app's is 15
        self.calls: list[tuple] = []

    def of(self, method: str):
        return [(t, q) for t, m, q, _ in self.calls if m == method]

    def per_window(self, method: str) -> int:
        """The most calls of a method in any rolling minute."""
        ts = [t for t, _ in self.of(method)]
        return max((sum(1 for u in ts if t - MIN < u <= t) for t in ts), default=0)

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
        assert u.scheme == "https" and u.hostname in hosts == ("slack.com",), url
        assert method == "GET" and body is None and u.path.startswith("/api/"), url
        m, q = u.path[len("/api/") :], dict(parse_qsl(u.query))
        self.calls.append((self.clock(), m, q, {k.lower(): v for k, v in (headers or {}).items()}))
        if st := self.status.get(m):
            return st, {"retry-after": self.retry_after}, b'{"ok": false, "error": "ratelimited"}'
        if err := self.errors.get(f"{m}:{q.get('channel')}") or self.errors.get(m):
            return 200, {}, json.dumps({"ok": False, "error": err}).encode()
        return 200, {}, json.dumps(self.answer(m, q)).encode()

    def answer(self, m, q):
        ch, no = q.get("channel"), {"ok": False, "error": "channel_not_found"}
        if m == "conversations.list":
            assert q["types"] == "public_channel,private_channel"  # never `im` or `mpim`
            return self.page([c for c in self.channels if not c.get("is_archived")], "channels", q)
        if m == "conversations.members":
            return self.page(self.members[ch], "members", q) if ch in self.members else no
        if m == "conversations.history":
            if ch not in self.history:
                return no
            rows = sorted(
                (r for r in self.history[ch] if float(r["ts"]) >= float(q.get("oldest", 0))),
                key=lambda r: r["ts"],
                reverse=True,
            )
            return self.page(rows, "messages", q, self.clamp)
        if m == "conversations.replies":
            if (ch, q["ts"]) in self.poison:
                return {"ok": False, "error": self.poison[ch, q["ts"]]}
            rows = self.replies.get((ch, q["ts"])) or [
                r for r in self.history.get(ch, []) if r["ts"] == q["ts"]
            ]
            return (
                self.page(rows, "messages", q, self.clamp)
                if rows
                else {"ok": False, "error": "thread_not_found"}
            )
        assert m == "users.list", m
        return self.page(self.users, "members", q)

    @staticmethod
    def page(rows, key, q, cap=1000):
        n, off = min(int(q.get("limit", 100)), cap), int(q.get("cursor", 0) or 0)
        more = len(rows) > off + n
        return {
            "ok": True,
            key: rows[off : off + n],
            "response_metadata": {"next_cursor": str(off + n) if more else ""},
        }


class Direct:
    """What `conn_sync._Http` is to a connector: the fake's statuses as the typed errors, and the
    job's clock as `run.clock` (the connector paces itself by it)."""

    def __init__(self, fake: FakeSlack, auth: dict | None = None):
        self.fake, self.auth, self.run = fake, auth or {}, SimpleNamespace(clock=fake.clock)

    def __call__(self, url, *, method="GET", headers=None, body=None):
        s, h, raw = self.fake(
            url,
            hosts=("slack.com",),
            method=method,
            headers={**(headers or {}), **self.auth},
            body=body,
        )
        if s == 429:
            raise RateLimited(self.fake.clock() + timedelta(seconds=int(h["retry-after"])))
        if s in (404, 410):
            raise NotFound
        if s in (401, 403):
            raise Denied
        if s >= 500:
            raise Transient("server")
        return s, h, raw


def restart() -> None:
    """A new process: every in-memory cache of the connector and the job is empty."""
    for cache in (
        conn_slack._CALLS,
        conn_slack._PAGES,
        conn_slack._PART,
        conn_slack._LIST,
        conn_slack._ITEMS,
        conn_slack._SWEPT,
        conn_slack._LISTED,
        conn_slack._REFRESH,
        conn_slack._FAILS,
        conn_sync._WAKE,
    ):
        cache.clear()


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    restart()
    real = time.sleep

    def sleep(*a):  # a connector or the job never sleeps (the vault index may, elsewhere)
        if sys._getframe(1).f_globals["__name__"].startswith("keepfold_business.conn"):
            raise AssertionError("sleep")
        real(*a)

    monkeypatch.setattr(time, "sleep", sleep)
    creds = conn_kit.use_fake_creds()
    yield creds
    credstore.use(None)


@pytest.fixture
def sl():
    fake = FakeSlack(conn_kit.Clock(T0))
    return make(**FAST), fake, Direct(fake)


def make(**over) -> Slack:
    return Slack(conn.check_config("slack", {**CFG, **over}) | {"cid": CID})


def round_(c: Slack, http, cursor=None, calls=60):
    """Run `changes` until it says no more: (all changes, last cursor, number of calls)."""
    out, n = [], 0
    while n < calls:
        got, cursor, more = c.changes(http, cursor, 50)
        out += got
        n += 1
        if not more:
            return out, cursor, n
    raise AssertionError("no end")


# ---- config --------------------------------------------------------------------------------------


def test_config_defaults_and_cleaning():
    got = conn.check_config("slack", {**CFG, "in_prime": True, "stale_after_minutes": 30})
    assert got == {
        "workspace": "acme",
        "history_per_minute": 1,
        "page_size": 15,
        "thread_days": 1,
        "in_prime": True,
        "stale_after_minutes": 30,
    }
    assert (
        conn.check_config(
            "slack", {**CFG, "history_per_minute": 50, "page_size": 200, "thread_days": 0}
        )["history_per_minute"]
        == 50
    )


@pytest.mark.parametrize(
    "bad",
    [
        {},
        {"workspace": ""},
        {"workspace": "Acme"},
        {"workspace": "a.b"},
        {"workspace": "x" * 64},
        {"workspace": "acme.slack.com"},
        {"workspace": 5},
        {"workspace": "acme", "typo": 1},
        {"workspace": "acme", "history_per_minute": 0},
        {"workspace": "acme", "history_per_minute": 51},
        {"workspace": "acme", "history_per_minute": True},
        {"workspace": "acme", "history_per_minute": "1"},
        {"workspace": "acme", "history_per_minute": 1.5},
        {"workspace": "acme", "page_size": 0},
        {"workspace": "acme", "page_size": 201},
        {"workspace": "acme", "thread_days": -1},
        {"workspace": "acme", "thread_days": 31},
    ],
)
def test_config_refuses_zero_typos_and_out_of_range(bad):
    with pytest.raises(ValueError):
        conn.check_config("slack", bad)


def test_the_kind_is_registered_and_names_one_host(sl):
    c, _, _ = sl
    assert conn.find_kind("slack") is not None and "conn_slack" in conn.KIND_MODULES
    assert c.hosts() == ("slack.com",)
    assert any("slack.com" in row.dest for row in egress.REGISTRY)


# ---- credential ----------------------------------------------------------------------------------


def test_only_a_bot_token_is_accepted(sl):
    c, _, http = sl
    assert c.auth(TOKEN + b"\n", http) == {"Authorization": "Bearer xoxb-FIXTURE-0001-aaaa"}
    for bad in (
        b"xoxp-1234-5678-abcdef",
        b"",
        b"xoxb-",
        b"xoxb-\xff\xfe",
        b"Bearer xoxb-12345678",
        b"xoxb-a b-1234567",
        b"xapp-1-A0-1234-abcd",
    ):
        with pytest.raises(Denied) as e:
            c.auth(bad, http)
        assert e.value.reason == "bad_credential"
        assert not bad.strip() or bad.decode("latin1").strip() not in str(e.value)


# ---- the channels: DMs and the rest never become scopes ------------------------------------------


def test_scopes_are_the_live_channels_the_bot_is_in_and_never_public(sl):
    c, fake, http = sl
    got = c.scopes(http)
    assert got == [(f"chan:{PRIV}", False), (f"chan:{PUB}", False)]  # no `*`: members only
    ask = fake.of("conversations.list")
    assert ask and all(q["types"] == "public_channel,private_channel" for _, q in ask)
    # a DM or a group DM that Slack sent anyway (the fake lists them) is skipped, as is an
    # archived channel it sent anyway, and a channel the bot is not in
    fake.channels = [{**x, "is_archived": False} for x in fake.channels]
    got = {s for s, _ in make(**FAST).scopes(http)}
    assert got == {f"chan:{PRIV}", f"chan:{PUB}", f"chan:{ARCH}"}
    assert not any(DM in s or GDM in s or LEFT in s for s in got)


def test_a_dm_is_never_asked_for(sl):
    c, fake, http = sl
    round_(c, http)
    c.acl(http, f"chan:{PUB}", None)
    asked = {q.get("channel") for _, m, q, _ in fake.calls if "channel" in q}
    assert asked == {PUB, PRIV}
    with pytest.raises(NotFound):
        c.acl(http, f"chan:{DM}", None)
    with pytest.raises(NotFound):
        c.acl(http, f"chan:{LEFT}", None)
    assert c.text(http, f"{DM}:1796644800.000100") is None


# ---- who may read --------------------------------------------------------------------------------


def test_acl_is_the_members_as_principals_and_never_public(sl):
    c, fake, http = sl
    a = c.acl(http, f"chan:{PUB}", None)
    assert a.public is False and a.scope == f"chan:{PUB}"
    assert a.readers == frozenset(conn.principal(CID, "u", i) for i in (ALICE, BOB, "U0UNMAP009"))
    assert all(conn.PRINCIPAL_RE.fullmatch(p) for p in a.readers)  # the malformed id was dropped
    assert "*" not in a.readers
    with pytest.raises(conn.Unchanged):
        c.acl(http, f"chan:{PUB}", a.etag)
    fake.members[PUB].append("U0NEWCOMER")
    assert make(**FAST).acl(http, f"chan:{PUB}", a.etag).readers != a.readers


def test_a_members_list_that_cannot_be_read_whole_raises_never_a_part(sl):
    c, fake, http = sl
    fake.members[PUB] = [f"U0M{i:06}" for i in range(450)]
    assert len(c.acl(http, f"chan:{PUB}", None).readers) == 450  # three pages of 200
    fake.errors[f"conversations.members:{PUB}"] = "fetch_members_failed"
    with pytest.raises(Denied) as e:  # per channel: the pass goes on with the others
        make(**FAST).acl(http, f"chan:{PUB}", None)
    assert e.value.reason == "server_error"
    fake.errors[f"conversations.members:{PUB}"] = "missing_scope"
    with pytest.raises(Denied) as e:
        make(**FAST).acl(http, f"chan:{PUB}", None)
    assert e.value.reason == "missing_scope"
    fake.errors.clear()
    fake.status["conversations.members"] = 502
    with pytest.raises(Transient):
        make(**FAST).acl(http, f"chan:{PUB}", None)


def test_slack_error_words_map_to_typed_errors_and_never_carry_slack_text(sl):
    c, fake, http = sl
    leak = f"boom {TOKEN.decode()} <script>"
    for word, exc, reason in (
        ("channel_not_found", NotFound, "not_found"),
        ("not_in_channel", NotFound, "not_found"),
        ("invalid_auth", Denied, "bad_credential"),
        ("token_revoked", Denied, "bad_credential"),
        ("no_permission", Denied, "denied"),
        ("ratelimited", RateLimited, "rate_limited"),
        ("internal_error", Denied, "server_error"),
        (leak, Denied, "upstream_error"),
    ):
        fake.errors["conversations.members"] = word
        with pytest.raises(exc) as e:
            make(**FAST).acl(http, f"chan:{PUB}", None)
        assert e.value.reason == reason and TOKEN.decode() not in str(e.value) + repr(e.value)


# ---- changes: a thread is an item ----------------------------------------------------------------


def test_a_thread_is_one_item_with_its_replies_and_noise_is_left_out(sl):
    c, fake, http = sl
    got, cursor, _ = round_(c, http)
    assert sorted(x.key for x in got) == sorted([THREAD, LONE, BOT, SECRET])
    assert all(
        conn.KEY_RE.fullmatch(x.key) and x.scope == f"chan:{x.key.split(':')[0]}" for x in got
    )
    assert {x.updated for x in got if x.key == THREAD} == {"2026-12-07T12:10:00Z"}  # newest reply
    # no join, no broadcast copy of a reply, no tombstone
    assert not any(
        x.key.endswith(("1796645100.000400", "1796645400.000200", "1796645600.000600")) for x in got
    )
    t = c.text(http, THREAD)
    assert t.kind == "thread" and t.scope == f"chan:{PUB}" and t.origin == "member"
    assert t.title == "#general: Release plan for the quarter"
    assert t.body.splitlines()[0] == f"{ALICE}: Release plan for the quarter"
    assert f"{BOB}: Agreed, shipping Monday" in t.body and "Noting for the channel" in t.body
    assert t.url == "https://acme.slack.com/archives/C0PUB0001/p1796644800000100"
    assert t.author == ALICE and t.updated == "2026-12-07T12:10:00Z"
    lone = c.text(http, LONE)
    assert lone.kind == "message" and lone.body == f"{BOB}: Lunch menu on Friday"
    assert c.text(http, BOT).origin == "external"  # an app's text is never labelled ours
    assert json.loads(cursor)["p"] == 0


def test_a_shared_channel_is_all_external(sl):
    c, fake, http = sl
    fake.channels[0]["is_ext_shared"] = True
    got, _, _ = round_(make(**FAST), http)
    assert {c.text(http, x.key).origin for x in got if x.key.startswith(PUB)} == {"external"}


def test_a_thread_with_one_outside_reply_is_external(sl):
    c, fake, http = sl
    fake.replies[(PUB, "1796644800.000100")][1]["bot_id"] = "B0HOOK0001"
    got, _, _ = round_(c, http)
    assert c.text(http, THREAD).origin == "external"


def test_the_second_sweep_reads_only_what_changed(sl):
    c, fake, http = sl
    wide = {**FAST, "thread_days": 2}
    _, cursor, _ = round_(make(**wide), http)
    fake.calls.clear()
    fake.clock.advance(minutes=10)
    got, cursor, _ = round_(make(**wide), http, cursor)
    assert got == [] and not fake.of("conversations.replies")  # in the window, but untouched
    assert len(fake.of("conversations.history")) == 2  # one call a channel: the newest page only
    new = conn_slack._ts(conn_slack._micro(fake.clock()) - 1_000_000)
    fake.replies[(PUB, "1796644800.000100")].append(
        {"user": BOB, "ts": new, "thread_ts": "1796644800.000100", "text": "One more thing"}
    )
    h = next(r for r in fake.history[PUB] if r["ts"] == "1796644800.000100")
    h |= {"reply_count": 3, "latest_reply": new}
    fake.clock.advance(minutes=10)
    c2 = make(**wide)
    got, cursor, _ = round_(c2, http, cursor)
    assert [x.key for x in got] == [THREAD] and len(fake.of("conversations.replies")) == 1
    assert "One more thing" in c2.text(http, THREAD).body


def test_thread_days_is_the_limit_of_how_far_back_a_late_reply_is_seen(sl):
    c, fake, http = sl
    _, cursor, _ = round_(make(**FAST, thread_days=0), http)
    fake.clock.advance(minutes=10)
    new = conn_slack._ts(conn_slack._micro(fake.clock()) - 1_000_000)
    fake.replies[(PUB, "1796644800.000100")].append(
        {"user": BOB, "ts": new, "thread_ts": "1796644800.000100", "text": "late"}
    )
    next(r for r in fake.history[PUB] if r["ts"] == "1796644800.000100").update(
        reply_count=3, latest_reply=new
    )
    assert round_(make(**FAST, thread_days=0), http, cursor)[0] == []  # 0: new roots only


def test_a_busy_channel_pages_by_cursor_and_is_cut_at_fifty_a_call(sl):
    c, fake, http = sl
    fake.history[PUB] = [
        {"user": ALICE, "ts": f"{1796645000 + i}.000100", "text": f"m{i}"} for i in range(120)
    ]
    fake.clamp = 40
    c = make(history_per_minute=50, page_size=40)
    out, calls, cursor = [], 0, None
    while True:
        got, cursor, more = c.changes(http, cursor, 50)
        assert len(got) <= 50
        out += got
        calls += 1
        if not more:
            break
    assert (
        len({x.key for x in out if x.key.startswith(PUB)})
        == 120
        == len([x for x in out if x.key.startswith(PUB)])
    )
    assert len(fake.of("conversations.history")) == 4  # 3 pages of 40 for one, 1 for the other


def test_a_channel_lost_between_the_list_and_the_history_is_skipped(sl):
    c, fake, http = sl
    fake.errors[f"conversations.history:{PRIV}"] = "channel_not_found"
    out, _, _ = round_(c, http)
    assert not any(x.key.startswith(PRIV) for x in out) and len(out) == 3


def test_text_fetches_a_thread_the_page_did_not_carry_and_remembers_it(sl):
    c, fake, http = sl
    t = c.text(http, THREAD)
    assert t.key == THREAD and "Agreed, shipping Monday" in t.body
    n = len(fake.of("conversations.replies"))
    assert c.text(http, THREAD) is t and len(fake.of("conversations.replies")) == n


@pytest.mark.parametrize(
    "key",
    [
        "",
        "x",
        f"{PUB}:1",
        f"{PUB}:abc",
        f"{LEFT}:1796644800.000100",
        f"{PUB}:1796644800.000100;drop",
        f"chan:{PUB}",
        "U0ALICE001:1",
    ],
)
def test_text_of_a_bad_key_or_a_lost_channel_is_none(sl, key):
    c, _, http = sl
    assert c.text(http, key) is None


def test_text_of_a_deleted_thread_is_gone_for_the_framework(sl):
    c, fake, http = sl
    with pytest.raises(NotFound):
        c.text(http, f"{PUB}:1796649999.000100")  # thread_not_found
    assert c.text(http, f"{PUB}:1796645600.000600") is None  # a tombstone is no item


# ---- pacing --------------------------------------------------------------------------------------


def test_history_and_replies_calls_stay_within_history_per_minute(sl):
    c, fake, http = sl
    c = make(history_per_minute=1)
    c._history(http, PUB, 0, "")
    with pytest.raises(RateLimited) as e:
        c._history(http, PUB, 0, "")
    assert e.value.until == fake.clock() + MIN and len(fake.of("conversations.history")) == 1
    fake.clock.advance(seconds=59)
    with pytest.raises(RateLimited):
        c._history(http, PUB, 0, "")
    c._thread(http, PUB, "1796644800.000100")  # replies have a window of their own
    fake.clock.advance(seconds=1)
    c._history(http, PUB, 0, "")
    assert fake.per_window("conversations.history") == 1
    three = make(history_per_minute=3)
    three._pace(http, "conversations.replies")
    three._pace(http, "conversations.replies")
    assert make(history_per_minute=3)._pace(http, "x") is None  # an unpaced method is never held
    with pytest.raises(RateLimited):
        three._pace(http, "conversations.replies")  # that makes 3 with the one above this minute


def test_a_pause_in_the_middle_of_a_page_keeps_what_was_done(sl):
    c, fake, http = sl
    fake.history[PUB].insert(
        0,
        {
            "user": BOB,
            "ts": "1796645700.000700",
            "thread_ts": "1796645700.000700",
            "reply_count": 1,
            "latest_reply": "1796645800.000800",
            "text": "Second thread",
        },
    )
    fake.replies[(PUB, "1796645700.000700")] = [
        fake.history[PUB][0],
        {"user": ALICE, "ts": "1796645800.000800", "thread_ts": "1796645700.000700", "text": "Yes"},
    ]
    c = make(history_per_minute=1, page_size=200)
    got1, cur1, more1 = c.changes(http, json.dumps({"p": 1, "c": {}}), 50)  # PUB is channel 2
    # the newest thread took the one replies call of this minute; the plain messages cost none;
    # the thread after them has to wait
    assert [x.key for x in got1] == [f"{PUB}:1796645700.000700", BOT, LONE]
    assert json.loads(cur1)["c"][PUB]["k"] >= 1
    with pytest.raises(RateLimited):  # nothing more to give now: it raises, losing nothing
        make(history_per_minute=1, page_size=200).changes(http, cur1, 50)
    assert len(fake.of("conversations.history")) == 1  # the page came from memory, not a new call
    fake.clock.advance(seconds=60)
    got2, cur2, _ = round_(make(history_per_minute=1, page_size=200), http, cur1)
    assert {x.key for x in got2} == {THREAD}
    assert (
        fake.per_window("conversations.history") == 1
        and fake.per_window("conversations.replies") == 1
    )


def test_a_long_thread_pauses_between_pages_and_resumes(sl):
    c, fake, http = sl
    root = {
        "user": ALICE,
        "ts": "1796645700.000700",
        "thread_ts": "1796645700.000700",
        "reply_count": 4,
        "text": "Long one",
    }
    fake.history[PUB] = [root]
    fake.replies[(PUB, root["ts"])] = [root] + [
        {"user": BOB, "ts": f"17966458{i:02}.000100", "thread_ts": root["ts"], "text": f"r{i}"}
        for i in range(4)
    ]
    c = make(history_per_minute=1, page_size=2)  # the strict limit: 2 messages a call
    with pytest.raises(RateLimited):
        c._thread(http, PUB, root["ts"])
    assert len(fake.of("conversations.replies")) == 1
    seen = []
    for _ in range(5):
        fake.clock.advance(seconds=60)
        try:
            msgs = c._thread(http, PUB, root["ts"])
            break
        except RateLimited:
            seen.append(1)
    assert [m["text"] for m in msgs] == ["Long one", "r0", "r1", "r2", "r3"]
    assert (
        len(fake.of("conversations.replies")) == 3 and fake.per_window("conversations.replies") == 1
    )


# ---- the reconcile listing -----------------------------------------------------------------------


def test_keys_lists_the_thread_roots_of_one_channel_and_never_a_dm(sl):
    c, fake, http = sl
    assert c.keys(http, f"chan:{PUB}") == sorted([THREAD, LONE, BOT])
    assert c.keys(http, f"chan:{PRIV}") == [SECRET]
    for scope in (f"chan:{DM}", f"chan:{LEFT}", "x", f"repo:{PUB}"):
        with pytest.raises(NotFound):
            c.keys(http, scope)


def test_a_listing_slowed_by_the_limit_resumes_and_ends_with_a_top_up(sl):
    c, fake, http = sl
    result = None
    for n in range(40):
        try:
            result = make(history_per_minute=1, page_size=1).keys(http, f"chan:{PUB}")
            break
        except RateLimited:
            if n == 0:  # a thread is posted while the listing is still reading the old pages
                new = f"{PUB}:{conn_slack._ts(conn_slack._micro(fake.clock()) + 30_000_000)}"
                fake.history[PUB].append({"user": ALICE, "ts": new.split(":")[1], "text": "late"})
            fake.clock.advance(seconds=60)
    assert result is not None and new in result  # never dropped by the reconcile that follows
    assert {THREAD, LONE, BOT} <= set(result)
    assert fake.per_window("conversations.history") == 1


def test_a_listing_that_fails_raises_and_starts_over(sl):
    c, fake, http = sl
    fake.errors[f"conversations.history:{PUB}"] = "internal_error"
    with pytest.raises(Denied):
        c.keys(http, f"chan:{PUB}")
    fake.errors.clear()
    assert len(make(**FAST).keys(http, f"chan:{PUB}")) == 3
    assert conn_slack._root("junk") is None and conn_slack._root({"ts": "1.5"}) is None
    fake.clock.advance(minutes=31)  # the finished listing above is kept for 30 minutes
    fake.history[PUB] = [{"ts": "1.5"}, {"ts": "1796644800.000100", "user": ALICE}]
    assert make(**FAST).keys(http, f"chan:{PUB}") == [THREAD]  # a malformed row is skipped


# ---- identities ----------------------------------------------------------------------------------


def test_identities_are_confirmed_emails_of_active_people(sl):
    c, fake, http = sl
    assert c.identities(http) == [
        (ALICE, "email", "alice@acme.test"),
        (BOB, "email", "bob@acme.test"),
    ]
    assert all(conn.EXT_RE.fullmatch(e) for e, _, _ in c.identities(http))


def test_a_refused_email_scope_grants_less_never_more(sl):
    c, fake, http = sl
    fake.errors["users.list"] = "missing_scope"
    assert make(**FAST).identities(http) == []
    fake.errors["users.list"] = "internal_error"
    assert make(**FAST).identities(http) == []
    fake.errors.clear()
    fake.status["users.list"] = 502
    with pytest.raises(Transient):  # an outage is an error, not a silent empty list
        make(**FAST).identities(http)


# ---- end to end through the sync job -------------------------------------------------------------


class World:
    """`conn_sync.sync_all` with the fake Slack as `fetch`, a fake clock and a fake credential."""

    def __init__(self, root, cfg=None, store=None):
        self.root, self.clock = root, conn_kit.Clock(T0)
        self.fake = FakeSlack(self.clock)
        self.team = store or Store(root)
        self.team.connectors_add(
            CID, "slack", conn.check_config("slack", {**CFG, **FAST, **(cfg or {})}), ["*"], "t"
        )
        credstore.put(conn.cred_name(CID), TOKEN)

    def sync(self):
        return conn_sync.sync_all(
            self.root, clock=self.clock, rng=lambda: 1.0, fetch=self.fake
        ).get(CID)

    def reader(self):
        return ConnStore.reader(self.root, CID, "slack", self.clock)

    def visible(self, who):
        s = self.reader()
        try:
            mine = {U[who]} if who in U else set()
            return {
                s.key_of(h["iid"])
                for w in WORDS
                for h in s.search(mine, w, stale_after=timedelta(hours=1), limit=200)
            }
        finally:
            s.close()


@pytest.fixture
def world(team_root):
    return World(team_root)


def test_the_first_sync_shows_each_person_only_the_channels_they_are_in(world):
    r = world.sync()
    assert r["error"] == "none" and r["items"] == 4
    assert world.visible("alice") == {THREAD, LONE, BOT, SECRET}
    assert world.visible("bob") == {THREAD, LONE, BOT}  # not in leadership
    assert world.visible("zed") == set() == world.visible("nobody")  # a public channel too
    assert world.fake.of("conversations.members")


def test_an_unmapped_member_widens_nothing(world):
    world.sync()
    s = world.reader()
    readers = {r[0] for r in s._q("SELECT principal FROM readers")}
    s.close()
    assert conn.principal(CID, "u", "U0UNMAP009") in readers  # held by no caller: grants nobody
    assert all(conn.reader_ok(CID, p, False) for p in readers) and "*" not in readers
    assert world.visible("zed") == set()


def test_a_person_who_left_a_channel_loses_it_at_the_next_acl_pass(world):
    world.sync()
    assert SECRET in world.visible("alice")
    world.fake.members[PRIV].remove(ALICE)
    world.clock.advance(minutes=11)
    world.sync()
    assert SECRET not in world.visible("alice") and THREAD in world.visible("alice")


def test_a_channel_whose_members_cannot_be_read_goes_stale_never_open(world):
    world.sync()
    world.fake.errors[f"conversations.members:{PRIV}"] = "internal_error"
    for _ in range(5):  # the last good ACL stands until stale_after, 60 minutes
        world.clock.advance(minutes=11)
        world.sync()
    assert SECRET in world.visible("alice")  # 55 minutes after the last verification
    world.clock.advance(minutes=11)
    world.sync()
    assert SECRET not in world.visible("alice") and THREAD in world.visible("alice")


def test_an_archived_channel_and_one_the_bot_left_are_gone_at_once(world):
    world.sync()
    world.fake.channels[0]["is_member"] = False  # the bot left general
    world.clock.advance(minutes=11)
    r = world.sync()
    assert r["scopes_gone"] == 1 and world.visible("alice") == {SECRET}
    world.fake.channels[1]["is_archived"] = True  # leadership archived
    world.clock.advance(minutes=11)
    world.sync()
    s = world.reader()
    assert s._q("SELECT count(*) FROM items")[0][0] == 0
    s.close()


def test_a_message_deleted_upstream_leaves_the_mirror_at_the_reconcile(world):
    world.sync()
    world.fake.history[PUB] = [m for m in world.fake.history[PUB] if m["ts"] != "1796645000.000300"]
    world.clock.advance(minutes=11)
    world.sync()
    assert LONE in world.visible("bob")  # history by `oldest` cannot see a deletion
    world.clock.advance(hours=24)
    r = world.sync()  # the full reconcile (every 24 hours by default)
    assert r["deleted"] >= 1 and LONE not in world.visible("bob")
    assert {THREAD, BOT, SECRET} <= world.visible("alice")


def test_a_thread_whose_root_was_deleted_is_a_tombstone_and_goes(world):
    world.sync()
    world.fake.history[PUB] = [
        {**m, "subtype": "tombstone", "text": "This message was deleted."}
        if m["ts"] == "1796644800.000100"
        else m
        for m in world.fake.history[PUB]
    ]
    world.clock.advance(hours=25)
    world.sync()
    assert THREAD not in world.visible("alice") and LONE in world.visible("alice")


def test_a_reconcile_that_cannot_finish_deletes_nothing(world):
    world.sync()
    world.fake.history[PUB] = []
    world.fake.errors[f"conversations.history:{PUB}"] = "internal_error"
    world.clock.advance(hours=25)
    world.sync()
    assert {THREAD, LONE, BOT} <= world.visible("alice")


def test_with_one_call_a_minute_the_limit_holds_and_the_mirror_still_fills(team_root):
    w = World(team_root, {"history_per_minute": 1, "page_size": 15})
    seen = []
    for _ in range(40):
        w.sync()
        seen.append(len(w.visible("alice")))
        w.clock.advance(seconds=20)
    assert w.fake.per_window("conversations.history") == 1
    assert w.fake.per_window("conversations.replies") == 1
    assert w.visible("alice") == {THREAD, LONE, BOT, SECRET}
    assert seen[0] < 4  # it took more than one turn


def test_a_429_sets_next_at_from_retry_after_and_the_job_waits(world):
    world.sync()
    world.clock.advance(minutes=6)
    world.fake.status["conversations.history"] = 429
    world.fake.calls.clear()
    r = world.sync()
    assert r["error"] == "rate_limited"
    s = world.reader()
    assert s.get_cursor("sync:next_at") == conn_store.stamp(world.clock() + timedelta(seconds=120))
    s.close()
    n = len(world.fake.calls)
    world.clock.advance(seconds=119)
    assert world.sync() is None and len(world.fake.calls) == n  # nothing asked while it waits
    world.fake.status.clear()
    world.clock.advance(seconds=2)
    assert world.sync()["error"] == "none"


def test_a_user_token_is_refused_before_any_request(world):
    credstore.put(conn.cred_name(CID), b"xoxp-1234-5678-abcdefgh")
    r = world.sync()
    assert r["error"] == "bad_credential" and world.fake.calls == []


def test_no_secret_and_no_slack_text_reaches_a_file_a_log_or_the_audit_chain(world, caplog):
    caplog.set_level(logging.DEBUG)
    leak = f"upstream said {TOKEN.decode()} and {SECRET}"
    world.fake.errors[f"conversations.members:{PRIV}"] = leak
    r = world.sync()
    s = world.reader()
    assert {x["ext"]: x["err"] for x in s.scopes()}[f"chan:{PRIV}"] == "upstream_error"
    s.close()
    world.fake.errors.clear()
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
    # the token is only in the fake credential store (and in the `Authorization` the fake saw)
    assert TOKEN not in blobs and TOKEN.decode() not in logs and "upstream said" not in logs
    assert b"upstream said" not in blobs
    assert all(
        h.get("authorization") == "Bearer " + TOKEN.decode() for _, _, _, h in world.fake.calls
    )


# ---- the member surfaces: find and read, as paired askers ----------------------------------------


@pytest.fixture
def gate(team_root, team_cfg, https_app, monkeypatch):
    monkeypatch.setattr(web_auth, "limiter", local_auth.Limiter(limit=10_000))
    w = sign_in_both(build_world(team_root, team_cfg, https_app))
    world = World(w.root, store=w.store)
    monkeypatch.setattr(federate, "_now", world.clock)  # the stale bound runs on the fake clock
    for ext, who in ((ALICE, "a"), (BOB, "b")):  # `admin` is mapped to nobody
        w.store.conn_ids_set(CID, ext, w.ids[who], "admin", "t")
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


def test_a_private_channel_is_found_and_read_by_its_members_only(gate):
    w, world = gate
    titles = {
        who: {h["title"] for h in run(w, who, federate.find, "budget")}
        for who in ("a", "b", "admin")
    }
    assert titles["a"] == {"#leadership: Budget cuts for next year secretcanary"}
    assert titles["b"] == set() == titles["admin"]
    secret = ref_of(world, SECRET)
    out = run(w, "a", federate.read, secret)
    assert out["space"] == "conn-sl" and "secretcanary" in out["text"] and out["origin"] == "member"
    assert out["url"] == "https://acme.slack.com/archives/C0PRIV0002/p1796644900000100"
    ghost = conn.make_ref(CID, "i-" + "0" * 26)
    for who in ("b", "admin"):  # not a member, and a missing id: one and the same error
        for r in (secret, ghost):
            with pytest.raises(VaultError) as e:
                run(w, who, federate.read, r)
            assert e.value.code == "unknown_id" and str(e.value) == federate._missing(r).args[0]
        for q in ("secretcanary", "budget cuts", "leadership"):
            assert "secretcanary" not in json.dumps(run(w, who, federate.find, q))
            assert "secretcanary" not in json.dumps(run(w, who, federate.recall, q))


def test_a_public_channel_is_narrower_here_than_in_slack(gate):
    w, world = gate
    assert {h["title"] for h in run(w, "a", federate.find, "release")} == {
        "#general: Release plan for the quarter"
    }
    assert {h["title"] for h in run(w, "b", federate.find, "release")} == {
        "#general: Release plan for the quarter"
    }
    assert run(w, "admin", federate.find, "release") == []  # a Keepfold admin, not in the channel
    out = run(w, "b", federate.read, ref_of(world, THREAD))
    assert "Agreed, shipping Monday" in out["text"]


def test_an_outside_message_reads_as_external_and_a_dm_is_nowhere(gate):
    w, world = gate
    hit = next(h for h in run(w, "a", federate.find, "deploy"))
    assert hit["origin"] == "external"
    seen = json.dumps(
        [
            run(w, who, federate.find, q)
            for who in ("a", "b", "admin")
            for q in ("release", "lunch", "deploy", "budget", "alice", "mpdm")
        ]
    )
    s = world.reader()
    assert not s._q("SELECT 1 FROM scopes WHERE ext LIKE '%D0DIRECT01%' OR ext LIKE '%G0GROUPDM1%'")
    s.close()
    assert "D0DIRECT01" not in seen and "G0GROUPDM1" not in seen
    assert not {q.get("channel") for _, _, q, _ in world.fake.calls} & {DM, GDM}


def test_a_stale_scope_hides_for_members_too(gate):
    w, world = gate
    assert run(w, "a", federate.find, "budget")
    world.fake.errors[f"conversations.members:{PRIV}"] = "internal_error"
    for _ in range(6):
        world.clock.advance(minutes=11)
        world.sync()
    assert run(w, "a", federate.find, "budget") == []  # past stale_after: hidden, not open
    assert run(w, "a", federate.find, "release")


# ---- old threads that get a late reply: the reconcile queues them, the sweep reads them first ---

A_TS = "1796644800.000100"


def body_of(world, key) -> str:
    s = world.reader()
    try:
        return s._q("SELECT body FROM items WHERE ext = ?", (key,))[0][0]
    finally:
        s.close()


def late_reply(world, chan, root_ts, text, when=None):
    """A reply now to a thread: its history row (reply count, latest reply) and its replies."""
    new = conn_slack._ts(conn_slack._micro(when or world.clock()))
    world.fake.replies[(chan, root_ts)].append(
        {"user": BOB, "ts": new, "thread_ts": root_ts, "text": text}
    )
    row = next(r for r in world.fake.history[chan] if r["ts"] == root_ts)
    row.update(reply_count=len(world.fake.replies[(chan, root_ts)]) - 1, latest_reply=new)


def run_until(world, done, turns=200, **step):
    for _ in range(turns):
        world.sync()
        if done():
            return
        world.clock.advance(**(step or {"seconds": 20}))
    raise AssertionError("not settled")


def test_a_reply_three_days_after_its_root_shows_after_one_reconcile_and_one_changes_turn(world):
    world.sync()
    world.clock.advance(days=2)
    world.sync()  # a quiet sweep and the first reconcile
    world.clock.advance(minutes=10)
    late_reply(world, PUB, A_TS, "three days later")  # the root is 3 days old: outside the window
    world.clock.advance(hours=24)
    n = len(world.fake.of("conversations.replies"))
    world.sync()  # the sweep passes the thread by; the reconcile sees its newer reply and queues it
    assert "three days later" not in body_of(world, THREAD)
    assert len(world.fake.of("conversations.replies")) == n
    assert list(conn_slack._REFRESH[CID, PUB]) == [A_TS]
    world.clock.advance(minutes=6)
    world.sync()  # one changes turn: the queue is read before the sweep
    assert "three days later" in body_of(world, THREAD)
    assert len(world.fake.of("conversations.replies")) == n + 1
    assert not conn_slack._REFRESH[CID, PUB]
    assert world.visible("bob") >= {THREAD}


def test_a_restart_before_the_reconcile_loses_nothing(world):
    world.sync()
    world.clock.advance(days=2)
    world.sync()
    world.clock.advance(minutes=10)
    late_reply(world, PUB, A_TS, "after a restart")
    restart()  # no `_SWEPT`, no `_LISTED`: the listing looks back one reconcile interval
    world.clock.advance(hours=24)
    world.sync()
    world.clock.advance(minutes=6)
    world.sync()
    assert "after a restart" in body_of(world, THREAD)


def test_a_restart_after_the_refresh_refetches_nothing_extra(world):
    world.sync()
    world.clock.advance(days=2)
    world.sync()
    world.clock.advance(minutes=10)
    late_reply(world, PUB, A_TS, "refreshed once")
    world.clock.advance(hours=24)
    world.sync()
    world.clock.advance(minutes=6)
    world.sync()
    assert "refreshed once" in body_of(world, THREAD)
    restart()
    n = len(world.fake.of("conversations.replies"))
    world.clock.advance(hours=25)
    world.sync()
    world.clock.advance(minutes=6)
    world.sync()
    assert len(world.fake.of("conversations.replies")) == n and not conn_slack._REFRESH.get(
        (CID, PUB)
    )


def test_the_refresh_queue_obeys_history_per_minute(team_root):
    w = World(team_root, {"history_per_minute": 1, "page_size": 15})
    olds = [f"17963{i:05}.000100" for i in range(3)]  # 4 to 5 days before the first sweep
    for i, ts in enumerate(olds):
        root = {
            "user": ALICE,
            "ts": ts,
            "thread_ts": ts,
            "reply_count": 1,
            "latest_reply": ts[:-6] + "5.000200",
            "text": f"release old thread {i}",
        }
        w.fake.history[PUB].append(root)
        w.fake.replies[(PUB, ts)] = [
            root,
            {"user": BOB, "ts": ts[:-6] + "5.000200", "thread_ts": ts, "text": "first reply"},
        ]
    keys = [f"{PUB}:{ts}" for ts in olds]
    run_until(w, lambda: all(len(w.visible("alice") & {k}) for k in keys + [THREAD]))
    w.clock.advance(days=2)
    run_until(w, lambda: (CID, PUB) in conn_slack._LISTED)  # a reconcile with nothing new yet
    for i, ts in enumerate(olds):
        late_reply(w, PUB, ts, f"late reply {i}")
    w.clock.advance(hours=25)
    run_until(w, lambda: all(f"late reply {i}" in body_of(w, k) for i, k in enumerate(keys)))
    assert w.fake.per_window("conversations.replies") == 1
    assert w.fake.per_window("conversations.history") == 1


# ---- a thread whose replies keep failing must not stall the channels ---------------------------


@pytest.mark.parametrize("word", ["weird_thing", "internal_error"])
def test_a_poison_thread_stalls_two_turns_and_the_third_moves_on(world, caplog, word):
    caplog.set_level(logging.WARNING)
    root = {
        "user": ALICE,
        "ts": "1796645900.000900",
        "thread_ts": "1796645900.000900",
        "reply_count": 1,
        "latest_reply": "1796645950.000100",
        "text": "poison",
    }
    world.fake.history[PRIV].insert(0, root)  # PRIV is first in id order: PUB waits behind it
    world.fake.poison[PRIV, root["ts"]] = word
    for _ in range(2):
        r = world.sync()
        assert r["error"] in ("upstream_error", "server_error")
        assert world.visible("alice") == set()  # the whole round is held, PUB too
        world.clock.advance(hours=3)  # past the backoff
    assert not [x for x in caplog.records if x.name == conn_slack.__name__]
    assert world.sync()["error"] == "none"
    assert world.visible("alice") == {SECRET, THREAD, LONE, BOT}  # the others arrived; not the root
    warned = [x for x in caplog.records if x.name == conn_slack.__name__]
    assert len(warned) == 1 and "poison" not in warned[0].getMessage()
    assert word not in warned[0].getMessage().replace("upstream_error", "").replace(
        "server_error", ""
    ) and ("upstream_error" in warned[0].getMessage() or "server_error" in warned[0].getMessage())
    assert f"{PRIV}:{root['ts']}" not in world.visible("alice")


def test_a_success_resets_the_count_and_an_auth_word_is_never_skipped(world):
    root = {
        "user": ALICE,
        "ts": "1796645900.000900",
        "thread_ts": "1796645900.000900",
        "reply_count": 1,
        "latest_reply": "1796645950.000100",
        "text": "budget denied",
    }
    world.fake.history[PRIV].insert(0, root)
    world.fake.poison[PRIV, root["ts"]] = "no_permission"
    for _ in range(5):
        assert world.sync()["error"] == "denied"
        world.clock.advance(hours=3)
    assert world.visible("alice") == set() and not conn_slack._FAILS
    world.fake.poison[PRIV, root["ts"]] = "weird_thing"
    world.sync()
    world.clock.advance(hours=3)
    assert conn_slack._FAILS == {(CID, PRIV, root["ts"]): 1}
    del world.fake.poison[PRIV, root["ts"]]
    world.fake.replies[(PRIV, root["ts"])] = [
        root,
        {"user": BOB, "ts": "1796645950.000100", "thread_ts": root["ts"], "text": "ok"},
    ]
    assert world.sync()["error"] == "none" and not conn_slack._FAILS
    assert f"{PRIV}:{root['ts']}" in world.visible("alice")
