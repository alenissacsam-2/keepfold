"""R51 half A: the Zoom connector (`conn_zoom`), on hand-written fixtures
(`tests/fixtures/zoom/*.json`, shapes taken from Zoom's docs, no recorded data, no real names,
emails or ids). No network, no real credential store, no sleep: `FakeZoom` is
`egress.fetch_raw` for the token host and the API, and the connector runs under the real
`conn_sync._Http` (status typing, `auth=False`) with an injected clock. The unit tests drive the
connector through `Unit`; the end-to-end tests run `conn_sync.sync_all` and the member surfaces
(the store search, and `federate.find` for paired askers). Threat tests T34 and T35 live here,
not in the test_threats_* files."""

from __future__ import annotations

import base64
import copy
import json
import logging
import time
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlsplit

import conn_kit
import pytest
from gate_kit import build_world, caller_of, sign_in_both
from keepfold_business import (
    conn,
    conn_ids,
    conn_sync,
    conn_zoom,
    egress,
    federate,
    local_auth,
    web_auth,
)
from keepfold_business.conn_store import ConnStore
from keepfold_business.conn_sync import Denied, NotFound, RateLimited, Transient
from keepfold_business.conn_zoom import Zoom
from keepfold_business.store import Store
from keepfold_business.web_member import indexes

from keepfold import credstore, seams

FIX = Path(__file__).parent / "fixtures" / "zoom"
CID = "zm"
ACCOUNT = "AcctId_0001"
CFG = {"account_id": ACCOUNT}
T0 = "2026-12-11T12:00:00Z"
HOSTS = {"zoom.us", "api.zoom.us"}
SECRET = json.dumps({"client_id": "cid-123", "client_secret": "sec-456"}).encode()
MIN = timedelta(minutes=1)

SLASH, PLAN, BUDGET = "/SlashFirst+uuid==", "AbC123xyz/Q==", "BudgetNoSlash01=="
PENDING, GONE, ROOM, OCT = (
    "PendingHostUuid01==",
    "DeactivatedHost02==",
    "RoomHostUuid03==",
    "OldOctoberUuid04==",
)
ALL = {PLAN, SLASH, PENDING, GONE, ROOM, OCT}
WORDS = {
    PLAN: "launchword",
    SLASH: "budgetword",
    PENDING: "pendingword",
    GONE: "goneword",
    ROOM: "roomword",
    OCT: "octoberword",
}


def u(n: str) -> str:
    return conn.principal(CID, "u", n)


def fx(name: str):
    return json.loads((FIX / f"{name}.json").read_text(encoding="utf-8"))


def raw_fx(name: str) -> bytes:
    return (FIX / f"{name}.json").read_bytes()


def k(*uuids):
    return {f"sum:{x}" for x in uuids}


class FakeZoom:
    """`fetch_raw` for zoom.us and api.zoom.us. It checks the Basic header of the token request,
    hands out numbered tokens and accepts only those not revoked. `force` maps a path to
    `(status, body)`, `(status, headers, body)` or an exception to raise; `page` splits lists. The
    list filters on the meeting's start day, as the worst reading of Zoom's `from` and `to`."""

    def __init__(self, clock):
        self.clock = clock
        self.users = copy.deepcopy(fx("users")["users"])
        rows = fx("summaries_list_p1")["summaries"] + fx("summaries_list_p2")["summaries"]
        self.rows = {r["meeting_uuid"]: copy.deepcopy(r) for r in rows}
        self.full = {}
        for uuid, r in self.rows.items():
            self.full[uuid] = {
                **r,
                "summary_overview": f"Overview of {r['meeting_topic']} with "
                f"{WORDS[uuid]} and the corpus.",
                "summary_details": [],
                "next_steps": [],
            }
        self.full[PLAN] = fx("summary_ok")
        self.full[ROOM] = {**fx("summary_host_room"), "summary_overview": "A roomword corpus."}
        self.page = 3
        self.ignore_status = False  # answer inactive users to a `status=active` query
        self.force: dict[str, object] = {}
        self.issued: dict[str, str] = {}
        self.revoked: set[str] = set()
        self.calls: list[tuple] = []  # (time, method, raw path, query, headers)
        self.windows: list[tuple[date, date]] = []

    # -- the world, as an upstream user would change it

    def _now(self) -> str:
        return self.clock().strftime("%Y-%m-%dT%H:%M:%SZ")

    def add(
        self,
        uuid: str,
        host="zu-host",
        topic="Added meeting",
        word="addedword",
        days_ago=1,
        stamp=None,
        **fields,
    ) -> None:
        start = (self.clock() - timedelta(days=days_ago)).strftime("%Y-%m-%dT09:00:00Z")
        row = {
            "meeting_host_id": host,
            "meeting_host_email": "",
            "meeting_id": 1,
            "meeting_uuid": uuid,
            "meeting_topic": topic,
            "meeting_start_time": start,
            "summary_last_modified_time": stamp or self._now(),
            **fields,
        }
        self.rows[uuid] = row
        self.full[uuid] = {
            **row,
            "summary_overview": f"Overview with {word} and the corpus.",
            "summary_details": [],
            "next_steps": [],
        }
        WORDS[uuid] = word

    def edit(self, uuid: str, word: str, stamp=None) -> None:
        stamp = stamp or self._now()
        self.rows[uuid]["summary_last_modified_time"] = stamp
        self.full[uuid].update(
            summary_last_modified_time=stamp, summary_overview=f"Edited with {word} and the corpus."
        )

    def remove(self, uuid: str) -> None:
        del self.rows[uuid], self.full[uuid]

    def set_status(self, uid: str, status: str) -> None:
        next(x for x in self.users if x["id"] == uid)["status"] = status

    def revoke_all(self) -> None:
        self.revoked |= set(self.issued)

    def paths(self, prefix: str = "") -> list[str]:
        return [p for _, _, p, _, _ in self.calls if p.startswith(prefix)]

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
        self.calls.append((self.clock(), method, u_.path, q, hdr))
        if u_.hostname == "zoom.us":
            return self._token(u_.path, method, q, hdr, body)
        assert method == "GET" and body is None and u_.hostname == "api.zoom.us", url
        tok = hdr.get("authorization", "").removeprefix("Bearer ")
        if tok not in self.issued or tok in self.revoked:
            return 401, {}, raw_fx("error_bad_token")
        path = unquote(u_.path)
        if (f := self.force.get(path)) is not None:
            if isinstance(f, Exception):
                raise f
            return (f[0], {}, f[1]) if len(f) == 2 else f
        status, h, out = self._route(u_.path, q)
        if len(out) > max_bytes:
            raise egress.EgressError("too_large")
        return status, h, out

    def _token(self, path, method, q, hdr, body):
        assert (path, method, body) == ("/oauth/token", "POST", b"")
        assert q == {"grant_type": "account_credentials", "account_id": ACCOUNT}
        assert hdr["authorization"] == "Basic " + base64.b64encode(b"cid-123:sec-456").decode()
        out = dict(fx("token"))
        out["access_token"] += f"{len(self.issued) + 1:03d}"
        self.issued[out["access_token"]] = ACCOUNT
        return 200, {}, json.dumps(out).encode()

    @staticmethod
    def _j(d, status=200):
        return status, {}, json.dumps(d).encode()

    def _paged(self, rows, key, q):
        size = self.page or len(rows) or 1
        off = int(q.get("next_page_token") or 0)
        out = {key: rows[off : off + size], "next_page_token": ""}
        if off + size < len(rows):
            out["next_page_token"] = str(off + size)
        return self._j(out)

    def _route(self, raw_path, q):
        d = unquote(raw_path).removeprefix("/v2/")
        if d == "users":
            rows = [x for x in self.users if self.ignore_status or x["status"] == q["status"]]
            assert q["page_size"] == "300"
            return self._paged(rows, "users", q)
        if d == "meetings/meeting_summaries":
            lo, hi = date.fromisoformat(q["from"]), date.fromisoformat(q["to"])
            assert (hi - lo).days <= 30, "a window over 30 days"
            self.windows.append((lo, hi))
            rows = [
                r
                for r in self.rows.values()
                if lo <= date.fromisoformat(r["meeting_start_time"][:10]) <= hi
            ]
            return self._paged(sorted(rows, key=lambda r: r["meeting_uuid"]), "summaries", q)
        assert raw_path.startswith("/v2/meetings/") and raw_path.endswith("/meeting_summary")
        uuid = raw_path.removeprefix("/v2/meetings/").removesuffix("/meeting_summary")
        uuid = unquote(uuid)
        if "%" in uuid:  # a uuid with a leading or double slash is sent encoded twice
            uuid = unquote(uuid)
        elif uuid.startswith("/") or "//" in uuid:
            return 404, {}, raw_fx("error_not_found")  # it had to be double encoded
        if uuid not in self.full:
            return 404, {}, raw_fx("error_not_found")
        return self._j(self.full[uuid])


# ---- harness -------------------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _clean():
    conn_zoom._TOKENS.clear()
    conn_sync._WAKE.clear()
    WORDS.update(
        {
            PLAN: "launchword",
            SLASH: "budgetword",
            PENDING: "pendingword",
            GONE: "goneword",
            ROOM: "roomword",
            OCT: "octoberword",
        }
    )
    creds = conn_kit.use_fake_creds()
    yield creds
    credstore.use(None)


def make(**over) -> Zoom:
    return Zoom(conn.check_config("zoom", {**CFG, **over}) | {"cid": CID})


class Unit:
    """A real `_Http` over the fake, a fake clock and a `Zoom` as `make` would build it."""

    def __init__(self, fake=None, **over):
        self.clock = conn_kit.Clock(T0)
        self.fake = fake or FakeZoom(self.clock)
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

    def fresh(self, **over) -> Zoom:
        """A new turn: the connector's per-turn memos are empty (`make` runs every turn)."""
        self.over = over or self.over
        self.c = make(**self.over)
        self.http.auth = self.c.auth(SECRET, self.http)
        return self.c

    def sweep(self, cursor=None, limit=50, rounds=60):
        out = []
        for _ in range(rounds):
            got, cursor, more = self.c.changes(self.http, cursor, limit)
            out += got
            if not more:
                return out, cursor
        raise AssertionError("no end")


@pytest.fixture
def un():
    return Unit()


def keys(changes):
    return {c.key for c in changes}


# ---- config and registration --------------------------------------------------------------------


def test_config_is_cleaned_and_defaults():
    assert conn.check_config("zoom", CFG) == {"account_id": ACCOUNT, "reconcile_every_minutes": 60}
    got = conn.check_config("zoom", {**CFG, "users": ["B@Firm.Test", "zu-x", "b@firm.test"]})
    assert got["users"] == ["b@firm.test", "zu-x"]
    kind = conn.find_kind("zoom")
    assert kind is not None and "conn_zoom" in conn.KIND_MODULES
    assert kind.email_verified is False  # Y6: Zoom does not vouch for an email
    assert dict(kind.defaults) == {"reconcile_every_minutes": 60}


@pytest.mark.parametrize(
    "over",
    [
        {"account_id": ""},
        {"account_id": 5},
        {"account_id": "a b"},
        {"account_id": "a" * 65},
        {"users": []},
        {"users": "x"},
        {"users": [5]},
        {"users": ["a b"]},
        {"users": ["u"] * 501},
        {"typo": 1},
        {"host": "x"},
        {"reconcile_every_minutes": 59},
    ],
)
def test_config_refuses_every_bad_value(over):
    with pytest.raises(ValueError):
        conn.check_config("zoom", {**CFG, **over})


def test_config_needs_the_account_id():
    with pytest.raises(ValueError):
        conn.check_config("zoom", {})


def test_the_kind_names_its_two_hosts_and_nothing_else():
    assert set(make().hosts()) == HOSTS


# ---- credential and token ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "secret",
    [
        b"",
        b"not json",
        b"[]",
        b"{}",
        b'{"client_id": "a"}',
        b'{"client_id": "a", "client_secret": ""}',
        b'{"client_id": "a:b", "client_secret": "c"}',
        b'{"client_id": 1, "client_secret": "c"}',
        b'{"client_id": "a", "client_secret": "c", "account_id": "x"}',
        '{"client_id": "é", "client_secret": "c"}'.encode(),
    ],
)
def test_a_bad_credential_is_refused_before_any_request(un, secret):
    with pytest.raises(Denied) as e:
        make().auth(secret, un.http)
    assert e.value.reason == "bad_credential" and not un.fake.calls


def test_the_token_request_is_one_post_with_basic_auth_to_the_token_host_only(un):
    un.c.scopes(un.http)
    posts = [c for c in un.fake.calls if c[1] == "POST"]
    assert [(p[2], p[3]) for p in posts] == [
        ("/oauth/token", {"grant_type": "account_credentials", "account_id": ACCOUNT})
    ]
    assert all(c[1] == "GET" and c[2].startswith("/v2/") for c in un.fake.calls if c[1] != "POST")
    assert all(
        "authorization" in c[4]
        and c[4]["authorization"].startswith("Basic " if c[1] == "POST" else "Bearer ")
        for c in un.fake.calls
    )


def test_the_token_is_kept_across_turns_and_bought_again_after_50_minutes(un):
    un.c.scopes(un.http)
    un.fresh().scopes(un.http)
    assert len(un.fake.issued) == 1
    un.clock.advance(minutes=51)
    un.fresh().scopes(un.http)
    assert len(un.fake.issued) == 2


def test_a_401_buys_a_new_token_once_and_a_second_refusal_fails_the_run(un):
    un.c.scopes(un.http)
    un.fake.revoke_all()
    un.fresh().scopes(un.http)  # one refusal: renewed, the call goes through
    assert len(un.fake.issued) == 2
    un.fake.force["/v2/users"] = (401, raw_fx("error_bad_token"))
    c = un.fresh()
    with pytest.raises(Denied):
        c.acl(un.http, f"sum:{PLAN}", None)  # refused with the new token too
    assert len(un.fake.issued) == 3  # one renewal, no more
    with pytest.raises(Denied):
        c.identities(un.http)  # the cache was dropped: one new token, but no second renewal
    assert len(un.fake.issued) == 4


def test_a_token_answer_that_is_not_a_bearer_token_is_refused(un):
    orig = un.fake._token
    un.fake._token = lambda *a: (
        200,
        {},
        b'{"access_token": "x y", "token_type": "bearer", "expires_in": 3600}',
    )
    with pytest.raises(Denied) as e:
        un.c.scopes(un.http)
    assert e.value.reason == "bad_token"
    un.fake._token = orig


# ---- scopes: the listing -------------------------------------------------------------------------


def test_scopes_are_every_summary_of_the_year_and_never_public(un):
    got = un.c.scopes(un.http)
    assert {s for s, _ in got} == k(*ALL) and not any(p for _, p in got)
    assert all(conn.KEY_RE.fullmatch(s) for s, _ in got)  # a uuid with / + = is a valid key


def test_the_list_walks_windows_of_at_most_30_days_and_follows_pages(un):
    un.c.scopes(un.http)
    w = sorted(set(un.fake.windows))  # a window repeats for each page of it
    assert w[0][0] == date(2025, 12, 11) and w[-1][1] == date(2026, 12, 11)
    assert all((b - a).days <= 29 for a, b in w) and len(w) >= 13
    assert all(
        w[i + 1][0] == w[i][1] + timedelta(days=1) for i in range(len(w) - 1)
    )  # none skipped
    assert un.fake.paths("/v2/meetings/meeting_summaries") and any(
        q.get("next_page_token") for _, _, p, q, _ in un.fake.calls
    )


def test_a_page_that_fails_gives_no_listing(un):
    un.fake.force["/v2/meetings/meeting_summaries"] = (500, b"{}")
    with pytest.raises(Transient):
        un.c.scopes(un.http)


@pytest.mark.parametrize(
    "body",
    [
        b"not json",
        b"[]",
        b'{"summaries": 5}',
        b'{"summaries": [1]}',
        b'{"summaries": [], "next_page_token": 5}',
    ],
)
def test_a_malformed_list_answer_is_an_error_never_a_part(un, body):
    un.fake.force["/v2/meetings/meeting_summaries"] = (200, body)
    with pytest.raises(conn_sync.SyncError):
        un.c.scopes(un.http)


def test_max_age_days_narrows_the_listing(un):
    assert k(OCT) == {s for s, _ in un.c.scopes(un.http)} & k(OCT)
    got = {s for s, _ in un.fresh(max_age_days=30).scopes(un.http)}
    assert got == k(*ALL) - k(OCT)


def test_users_limits_the_mirror_to_those_hosts(un):
    assert {s for s, _ in un.fresh(users=["zu-host"]).scopes(un.http)} == k(PLAN, SLASH)
    assert {s for s, _ in un.fresh(users=["TWO@firm.test"]).scopes(un.http)} == k(OCT)
    un.fake.rows[PLAN]["meeting_host_id"] = ""  # unknown host id, and no email: not wanted
    assert {s for s, _ in un.fresh(users=["zu-host"]).scopes(un.http)} == k(SLASH)


def test_keys_of_a_scope_is_its_own_key_while_the_summary_is_listed(un):
    assert un.c.keys(un.http, f"sum:{PLAN}") == [f"sum:{PLAN}"]
    un.fake.remove(PLAN)
    assert un.fresh().keys(un.http, f"sum:{PLAN}") == []
    for bad in ("", "x", "sum:", "sum:a b", "file:1", "sum:" + "a" * 65):
        with pytest.raises(NotFound):
            un.c.keys(un.http, bad)


# ---- the ACL: the host only ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("uuid", "want"),
    [
        (PLAN, {"zu-host"}),
        (SLASH, {"zu-host"}),
        (OCT, {"zu-other"}),
        (PENDING, set()),
        (GONE, set()),
        (ROOM, set()),
    ],
)
def test_the_host_is_the_only_reader_and_only_when_active(un, uuid, want):
    a = un.c.acl(un.http, f"sum:{uuid}", None)
    assert (
        a.readers == frozenset(u(x) for x in want)
        and a.public is False
        and a.scope == (f"sum:{uuid}")
        and "*" not in a.readers
    )


def test_no_settings_or_sharing_call_is_made_and_a_participant_never_reads(un):
    for uuid in ALL:
        a = un.c.acl(un.http, f"sum:{uuid}", None)
        assert not a.readers & {u("zu-other")} or uuid == OCT  # a mapped user who only attended
    paths = set(un.fake.paths("/v2/"))
    assert paths == {"/v2/users", "/v2/meetings/meeting_summaries"}  # no summary, no settings


def test_a_host_the_users_answer_marks_pending_or_inactive_grants_nobody_even_if_listed(un):
    un.fake.ignore_status = True  # Zoom ignores the filter: the row's own status decides
    assert un.c.acl(un.http, f"sum:{PENDING}", None).readers == frozenset()
    assert un.fresh().acl(un.http, f"sum:{GONE}", None).readers == frozenset()
    assert set(un.fresh().identities(un.http)) == {
        ("zu-host", "email", "host.one@firm.test"),
        ("zu-other", "email", "two@firm.test"),
    }


def test_a_list_row_without_a_host_id_asks_the_summary_and_no_host_is_nobody(un):
    del un.fake.rows[PLAN]["meeting_host_id"]
    assert un.c.acl(un.http, f"sum:{PLAN}", None).readers == {u("zu-host")}  # from the summary
    assert f"/v2/meetings/{conn_zoom.quote(PLAN, safe='')}/meeting_summary" in un.fake.paths()
    del un.fake.full[PLAN]["meeting_host_id"]
    assert un.fresh().acl(un.http, f"sum:{PLAN}", None).readers == frozenset()
    un.fake.remove(PLAN)
    un.fake.rows[PLAN] = {**fx("summaries_list_p1")["summaries"][0], "meeting_host_id": ""}
    with pytest.raises(NotFound):  # listed, but the summary is gone
        un.fresh().acl(un.http, f"sum:{PLAN}", None)


def test_an_unchanged_acl_is_unchanged_and_a_changed_host_has_a_new_etag(un):
    a = un.c.acl(un.http, f"sum:{PLAN}", None)
    with pytest.raises(conn.Unchanged):
        un.fresh().acl(un.http, f"sum:{PLAN}", a.etag)
    un.fake.set_status("zu-host", "inactive")  # the host leaves the account
    b = un.fresh().acl(un.http, f"sum:{PLAN}", a.etag)
    assert b.readers == frozenset() and b.etag != a.etag


def test_a_users_listing_that_cannot_be_read_whole_gives_no_acl(un):
    un.fake.page = 1
    un.fake.force["/v2/users"] = (500, b"{}")
    with pytest.raises(Transient):
        un.c.acl(un.http, f"sum:{PLAN}", None)
    un.fake.force.clear()
    assert un.fresh().acl(un.http, f"sum:{PLAN}", None).readers == {u("zu-host")}


@pytest.mark.parametrize("scope", ["", "x", "repo:1", "sum:", "sum:a b", "sum:../x"])
def test_acl_of_a_bad_scope_is_gone(un, scope):
    with pytest.raises(NotFound):
        un.c.acl(un.http, scope, None)


def test_acl_of_a_summary_no_longer_listed_is_gone(un):
    un.fake.remove(PLAN)
    with pytest.raises(NotFound):
        un.c.acl(un.http, f"sum:{PLAN}", None)


def test_identities_are_the_active_users_and_a_shared_email_maps_to_nobody(un):
    assert un.c.identities(un.http) == [
        ("zu-host", "email", "host.one@firm.test"),
        ("zu-other", "email", "two@firm.test"),
    ]
    un.fake.users.append({"id": "zu-dup", "email": "TWO@firm.test", "type": 2, "status": "active"})
    assert un.fresh().identities(un.http) == [("zu-host", "email", "host.one@firm.test")]


# ---- changes -------------------------------------------------------------------------------------


def test_the_first_sweep_lists_every_summary_and_the_next_one_nothing(un):
    first, cur = un.sweep()
    assert keys(first) == k(*ALL) and all(c.scope == c.key and not c.deleted for c in first)
    assert un.sweep(cur)[0] == []
    un.fake.edit(PLAN, "newword")
    un.fresh()
    got, cur = un.sweep(cur)  # an edit is fetched again, and only it
    assert [c.key for c in got] == [f"sum:{PLAN}"] and got[0].updated.startswith("2026-12-11")
    assert un.sweep(cur)[0] == []
    assert "newword" in un.c.text(un.http, f"sum:{PLAN}").body


def test_a_small_page_loses_and_repeats_nothing(un):
    out, cur = [], None
    for _ in range(20):
        got, cur, more = un.c.changes(un.http, cur, 2)
        out += [c.key for c in got]
        assert len(got) <= 2
        if not more:
            break
    assert sorted(out) == sorted(k(*ALL))


def test_two_summaries_edited_in_the_same_second_are_both_seen_even_across_pages(un):
    stamp = "2026-12-10T10:00:00Z"
    for uuid in (PLAN, SLASH, PENDING):
        un.fake.edit(uuid, "tieword", stamp=stamp)
    _, cur = un.sweep(None, limit=50)
    un.fake.add("TieLaterButSmall==", stamp=stamp, word="lateword", days_ago=1)
    un.fresh()
    got, cur = un.sweep(cur, limit=1)
    assert [c.key for c in got] == ["sum:TieLaterButSmall=="]


def test_an_edit_of_a_recent_meeting_is_seen_but_the_lookback_is_seven_days(un):
    _, cur = un.sweep()
    un.fresh()
    un.clock.advance(days=3)
    un.fake.edit(PLAN, "lateredit", stamp="2026-12-14T09:00:00Z")  # meeting of 9 Dec: in the window
    assert keys(un.sweep(cur)[0]) == k(PLAN)


@pytest.mark.parametrize(
    "cursor",
    [
        "",
        "x",
        "[]",
        "{}",
        '{"s": 5, "i": []}',
        '{"s": "no", "i": []}',
        '{"s": "", "i": "x"}',
        '{"s": "", "i": [5]}',
    ],
)
def test_a_damaged_cursor_only_restarts(un, cursor):
    assert keys(un.sweep(cursor)[0]) == k(*ALL)


def test_a_deletion_is_not_a_change_it_is_the_scopes_pass_and_the_reconcile(un):
    _, cur = un.sweep()
    un.fake.remove(PLAN)
    un.fresh()
    assert un.sweep(cur)[0] == []
    assert f"sum:{PLAN}" not in {s for s, _ in un.fresh().scopes(un.http)}
    assert un.fresh().keys(un.http, f"sum:{PLAN}") == []


# ---- one item's text -----------------------------------------------------------------------------


def test_text_is_the_topic_overview_details_and_next_steps(un):
    t = un.c.text(un.http, f"sum:{PLAN}")
    assert (t.key, t.scope, t.kind, t.title) == (f"sum:{PLAN}",) * 2 + ("summary", "Planning sync")
    assert t.origin == "external" and t.url == "" and t.updated.startswith("2026-12-09T09:40:00")
    for part in (
        "Meeting: Planning sync",
        "Overview",
        "launchword schedule",
        "Schedule",
        "Ship the beta on the first Monday.",
        "Vendor delay",
        "Next steps",
        "- Draft the plan",
        "- Book the review",
    ):
        assert part in t.body, part


def test_a_uuid_with_a_leading_or_double_slash_is_encoded_twice_in_the_path(un):
    assert un.c.text(un.http, f"sum:{SLASH}").title == "Budget review"
    un.fake.add("Mid//Double==", word="dblword")
    assert un.c.text(un.http, "sum:Mid//Double==") is not None
    asked = [p for p in un.fake.paths("/v2/meetings/") if p.endswith("/meeting_summary")]
    assert "/v2/meetings/%252FSlashFirst%252Buuid%253D%253D/meeting_summary" in asked
    assert any("%252F%252F" in p for p in asked)
    un.c.text(un.http, f"sum:{PLAN}")  # a plain uuid is encoded once
    assert "/v2/meetings/AbC123xyz%2FQ%3D%3D/meeting_summary" in un.fake.paths()


@pytest.mark.parametrize(
    "key", ["", "x", "sum:", "sum:a b", f"sum:{PLAN}:extra", "file:x", "sum:../x"]
)
def test_text_of_a_bad_key_is_none(un, key):
    assert un.c.text(un.http, key) is None


def test_text_of_a_summary_gone_upstream_is_gone_for_the_framework(un):
    with pytest.raises(NotFound):
        un.c.text(un.http, "sum:NoSuchUuid==")


def test_an_answer_that_is_not_json_too_big_or_a_redirect_skips_the_item(un):
    path = f"/v2/meetings/{conn_zoom.quote(PLAN, safe='')}/meeting_summary"
    un.fake.force[unquote(path)] = (200, b"<html>not json</html>")
    assert un.c.text(un.http, f"sum:{PLAN}") is None
    un.fake.force[unquote(path)] = (200, b"[1]")
    assert un.fresh().text(un.http, f"sum:{PLAN}") is None
    un.fake.force[unquote(path)] = egress.EgressError("redirect")
    assert un.fresh().text(un.http, f"sum:{PLAN}") is None
    un.fake.force[unquote(path)] = egress.EgressError("too_large")
    assert un.fresh().text(un.http, f"sum:{PLAN}") is None
    un.fake.force[unquote(path)] = (302, {}, b"")  # a 3xx status is not an answer
    with pytest.raises(conn_sync.SyncError):
        un.fresh().text(un.http, f"sum:{PLAN}")
    un.fake.force[unquote(path)] = egress.EgressError("timeout")
    with pytest.raises(Transient):  # any other network failure is an error, never a skip
        un.fresh().text(un.http, f"sum:{PLAN}")


def test_a_summary_of_another_meeting_is_not_stored_under_this_key(un):
    un.fake.full[PLAN] = {**un.fake.full[PLAN], "meeting_uuid": "SomeoneElse=="}
    assert un.c.text(un.http, f"sum:{PLAN}") is None


def test_hostile_fields_are_text_never_structure(un):
    un.fake.full[PLAN].update(
        meeting_topic=5,
        summary_overview=["x"],
        summary_details=[1, {"label": 2, "summary": None}, {"label": "L", "summary": "S"}],
        next_steps=[1, "", "ok"],
        summary_last_modified_time="not a time",
    )
    t = un.c.text(un.http, f"sum:{PLAN}")
    assert t.title == "Meeting summary" and "L\nS" in t.body and "- ok" in t.body
    assert t.updated == ""


# ---- rate limits ---------------------------------------------------------------------------------


def test_a_daily_429_pauses_until_retry_after_and_a_bare_one_for_60_seconds(un):
    un.fake.force["/v2/meetings/meeting_summaries"] = (
        429,
        {"retry-after": "120"},
        raw_fx("error_rate_limit_daily"),
    )
    with pytest.raises(RateLimited) as e:
        un.c.scopes(un.http)
    assert e.value.until == un.clock() + timedelta(seconds=120)
    un.fake.force["/v2/meetings/meeting_summaries"] = (429, {}, raw_fx("error_rate_limit_daily"))
    with pytest.raises(RateLimited) as e:
        un.fresh().scopes(un.http)
    assert e.value.until == un.clock() + timedelta(seconds=60)


# ---- threats T34 and T35 -------------------------------------------------------------------------


def test_t34_a_link_passcode_or_participant_share_names_nobody(un):
    """Whatever sharing a summary has upstream, the readers are the host and nobody else: the
    answers carry fields for it (share links, participant lists) and none of them is read."""
    row = un.fake.full[PLAN]
    row.update(
        share_link="https://zoom.us/rec/share/x",
        passcode="abc",
        share_with_participants=True,
        participants=[{"user_id": "zu-other", "email": "two@firm.test"}],
        meeting_participants=["zu-other"],
        shared_with=["zu-other"],
        is_public=True,
    )
    un.fake.rows[PLAN].update(share_link="x", participants=[{"user_id": "zu-other"}])
    a = un.c.acl(un.http, f"sum:{PLAN}", None)
    assert a.readers == {u("zu-host")} and a.public is False
    assert un.fake.paths("/v2/") and not [
        p for p in un.fake.paths("/v2/") if "setting" in p or "participant" in p or "share" in p
    ]


def test_t35_a_summary_of_an_unmapped_pending_or_deactivated_host_is_stored_with_no_reader(un):
    for uuid in (PENDING, GONE, ROOM):
        assert un.fresh().acl(un.http, f"sum:{uuid}", None).readers == frozenset()
    un.fake.users = [x for x in un.fake.users if x["id"] != "zu-host"]  # the host is deleted
    assert un.fresh().acl(un.http, f"sum:{PLAN}", None).readers == frozenset()


# ---- end to end through the sync job -------------------------------------------------------------


class World:
    """`conn_sync.sync_all` with the fake Zoom as `fetch`, a fake clock and a fake credential. The
    team has users a and b (the account's host.one@ and two@): their emails map because the team's
    domain is a `team_domains` entry (L4: Zoom does not vouch for an email)."""

    def __init__(self, root, store=None):
        self.root, self.clock = root, conn_kit.Clock(T0)
        self.fake = FakeZoom(self.clock)
        self.team = store or Store(root)
        if store is None:
            self.uid = {
                "a": self.team.users_add("host.one@firm.test", "Alice", "member"),
                "b": self.team.users_add("two@firm.test", "Bob", "member"),
            }
        else:
            by = {x["email"]: x["id"] for x in store.users_list()}
            self.uid = {"a": by["a@firm.test"], "b": by["b@firm.test"]}  # the gate world's people
            self.fake.users[0]["email"], self.fake.users[1]["email"] = "a@firm.test", "b@firm.test"
        self.team.connectors_add(CID, "zoom", conn.check_config("zoom", CFG), ["*"], "t")
        credstore.put(conn.cred_name(CID), SECRET)

    def sync(self, domains=frozenset({"firm.test"})):
        return conn_sync.sync_all(
            self.root, clock=self.clock, rng=lambda: 1.0, fetch=self.fake, team_domains=domains
        ).get(CID)

    def advance(self, **kw):
        self.clock.advance(**kw)

    def reader(self):
        return ConnStore.reader(self.root, CID, "zoom", self.clock)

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
def world(team_root):
    return World(team_root)


def test_the_first_sync_shows_each_host_only_their_own_summaries(world):
    r = world.sync()
    assert r["error"] == "none" and r["scopes_failed"] == 0 and r["items"] == len(ALL)
    assert world.stored() == k(*ALL)  # the pending, deactivated and room ones are stored ...
    assert world.visible("a") == k(PLAN, SLASH)  # ... and nobody reads them
    assert world.visible("b") == k(OCT)
    assert world.visible("nobody") == set()
    s = world.reader()
    readers = {r[0] for r in s._q("SELECT principal FROM readers")}
    s.close()
    assert readers == {u("zu-host"), u("zu-other")} and "*" not in readers


def test_an_email_that_the_team_does_not_own_maps_to_nobody(world):
    world.sync(domains=frozenset())  # L4: no team domain, no email mapping
    assert world.visible("a") == set() == world.visible("b")


def test_an_edited_summary_is_fetched_again_and_a_deleted_one_goes_with_the_scope(world):
    world.sync()
    world.fake.edit(PLAN, "freshword", stamp="2026-12-11T12:30:00Z")
    world.advance(minutes=6)
    r = world.sync()
    assert r["updated"] == 1 and r["error"] == "none"
    s = world.reader()
    assert (
        "freshword"
        in s.read(
            {u("zu-host")},
            s._q("SELECT iid FROM items WHERE ext=?", (f"sum:{PLAN}",))[0][0],
            stale_after=timedelta(hours=1),
        )["text"]
    )
    s.close()
    world.fake.remove(SLASH)
    world.advance(minutes=11)
    world.sync()
    assert world.stored() == k(*ALL) - k(SLASH) and world.visible("a") == k(PLAN)


def test_a_host_who_leaves_the_account_loses_the_summaries_at_the_next_acl_pass(world):
    world.sync()
    assert world.visible("a") == k(PLAN, SLASH)
    world.fake.set_status("zu-host", "inactive")
    world.advance(minutes=11)
    world.sync()
    assert world.visible("a") == set() and world.stored() == k(*ALL)


def test_a_429_pauses_the_connector_and_does_not_fail_the_scope(world):
    world.sync()
    world.fake.force["/v2/users"] = (429, {"retry-after": "300"}, raw_fx("error_rate_limit_daily"))
    world.advance(minutes=11)
    r = world.sync()
    assert r["error"] == "rate_limited" and r["scopes_failed"] == 0
    assert world.sync() is None  # held until the pause is over
    world.fake.force.clear()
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
    leak = f"upstream said {sorted(world.fake.issued)[0]} and sec-456".encode()
    world.fake.force["/v2/users"] = (500, leak)
    world.fake.force[f"/v2/meetings/{PLAN}/meeting_summary"] = (403, leak)
    world.advance(minutes=11)
    r2 = world.sync()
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
    assert b"sec-456" not in blobs and "sec-456" not in logs and b"cid-123" not in blobs
    assert b"upstream said" not in blobs and "upstream said" not in logs
    assert "zoom.us" not in logs and "Bearer" not in logs and "Basic" not in logs


# ---- the member surfaces: find and read, as paired askers -------------------------------------


@pytest.fixture
def gate(team_root, team_cfg, https_app, monkeypatch):
    monkeypatch.setattr(web_auth, "limiter", local_auth.Limiter(limit=10_000))
    w = sign_in_both(build_world(team_root, team_cfg, https_app))
    world = World(w.root, store=w.store)
    monkeypatch.setattr(federate, "_now", world.clock)
    assert world.sync()["error"] == "none"
    return w, world


def run(w, who, fn, *a, **kw):
    p = caller_of(w, who)
    with seams.acting_as(p):
        return fn(p.view, indexes(w.root), *a, **kw)


def test_a_summary_is_found_by_its_host_and_nobody_else_paired_askers(gate):
    w, world = gate
    titles = {
        who: {h["title"] for h in run(w, who, federate.find, "launchword")}
        for who in ("a", "b", "admin")
    }
    assert titles["a"] == {"Planning sync"} and titles["b"] == set() == titles["admin"]
    # an unreadable summary (a pending host) is found by nobody, however it is asked
    for who in ("a", "b", "admin"):
        for q in ("pendingword", "goneword", "roomword", "pending host call"):
            assert run(w, who, federate.find, q) == []
    assert {h["title"] for h in run(w, "b", federate.find, "octoberword")} == {"October retro"}
    assert run(w, "a", federate.find, "octoberword") == []


def test_a_stale_scope_hides_for_members_too(gate):
    w, world = gate
    assert run(w, "a", federate.find, "launchword")
    world.fake.force["/v2/users"] = (500, b"{}")
    for _ in range(6):
        world.advance(minutes=11)
        world.sync()
    assert run(w, "a", federate.find, "launchword") == []  # past stale_after: hidden, not open
