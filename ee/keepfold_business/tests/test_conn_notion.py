"""R50: the Notion connector, on hand-written fixtures (`tests/fixtures/notion/*.json`, shapes from
developers.notion.com/reference, no recorded data). No network, no real credential store, no sleep:
`FakeNotion` is `egress.fetch_raw` for api.notion.com and expands a compact tree (pages, blocks,
databases, data sources) into Notion's objects, with cursor paging, statuses and a record of every
call. Unit tests drive the connector through `Direct` (the status mapping of `conn_sync._Http`); the
end-to-end tests run `conn_sync.sync_all` and the member surfaces (`federate.find` and `read`).

The tree: root A "Engineering wiki" (readers: Alice, group eng = Bob) holds a release page, a page
in a column, a database of two rows and a nested declared root B "Salary bands" (readers: Alice,
Carol) with one child page; root C "Handbook" (readers: the firm.test domain) holds two pages."""

from __future__ import annotations

import json
import logging
import sys
import time
from datetime import timedelta
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

import conn_kit
import pytest
from gate_kit import build_world, caller_of, sign_in_both
from keepfold_business import (
    conn,
    conn_notion,
    conn_sync,
    egress,
    federate,
    local_auth,
    web_auth,
)
from keepfold_business.conn_notion import Notion
from keepfold_business.conn_store import ConnStore
from keepfold_business.conn_sync import Denied, NotFound, RateLimited, Stop, Transient
from keepfold_business.store import Store
from keepfold_business.web_member import indexes

from keepfold import credstore, seams
from keepfold.vault import VaultError

FIX = Path(__file__).parent / "fixtures" / "notion"
CID = "nt"
TOKEN = b"ntn_FIXTURE0000000000000000000000000001"
T0 = "2026-12-08T12:00:00Z"
ALICE, BOB, CAROL, DAN = (f"{i * 8}-{i * 4}-4{i * 3}-8{i * 3}-{i * 12}" for i in "1234")
A, B, C = (
    "a0000000-0000-4000-8000-00000000000a",
    "b0000000-0000-4000-8000-00000000000b",
    "c0000000-0000-4000-8000-00000000000c",
)
REL, COL, DB, DS, R1, R2 = (
    "a1000000-0000-4000-8000-000000000001",
    "a2000000-0000-4000-8000-000000000002",
    "d0000000-0000-4000-8000-00000000000d",
    "e0000000-0000-4000-8000-00000000000e",
    "f1000000-0000-4000-8000-000000000001",
    "f2000000-0000-4000-8000-000000000002",
)
B1, C1, DEEP = (
    "b1000000-0000-4000-8000-000000000001",
    "c1000000-0000-4000-8000-000000000001",
    "c2000000-0000-4000-8000-000000000002",
)
BIG = "c3000000-0000-4000-8000-000000000003"
CFG = {
    "roots": [
        {"page": A, "readers": [f"user:{ALICE}", "group:eng"]},
        {"page": B, "readers": [f"user:{ALICE}", f"user:{CAROL}"]},
        {"page": C, "readers": ["domain:firm.test"]},
    ],
    "groups": {"eng": [BOB]},
}
WORDS = (
    "relcanary",
    "colcanary",
    "roadcanary",
    "bandcanary",
    "bandcanary2",
    "handbookcanary",
    "wiki",
    "Release",
    "Column",
    "Roadmap",
    "Salary",
    "Band",
    "Handbook",
    "Vacation",
    "Deeply",
    "second",
    "level1",
)
MIN = timedelta(minutes=1)


def hx(i: str) -> str:
    return i.replace("-", "")


def key(i: str) -> str:
    return f"page:{hx(i)}"


def p(who: str) -> str:
    return conn.principal(CID, "u", who)


A_KEYS = {key(x) for x in (A, REL, COL, R1, R2)}
B_KEYS = {key(x) for x in (B, B1)}
C_KEYS = {key(x) for x in (C, C1, DEEP)}
ALL = A_KEYS | B_KEYS | C_KEYS


def fx(name: str) -> dict:
    return json.loads((FIX / f"{name}.json").read_text(encoding="utf-8"))


class FakeNotion:
    """`fetch_raw` for api.notion.com. `status` (an HTTP status with `retry-after`) is keyed by a
    path prefix; `gone` holds ids that answer 404; `size` is the most rows a list call returns.
    Every call is recorded: (time, method, path, query, headers)."""

    def __init__(self, clock):
        self.clock = clock
        d = fx("workspace")
        self.pages = {hx(k): v for k, v in d["pages"].items()}
        self.blocks = {hx(k): v for k, v in d["blocks"].items()}
        self.dbs = {hx(k): v for k, v in d["databases"].items()}
        self.sources = {hx(k): [hx(x) for x in v] for k, v in d["data_sources"].items()}
        self.users = fx("users")["results"]
        self.status: dict[str, int] = {}
        self.gone: set[str] = set()
        self.trash: dict[str, str] = {}  # page id -> the flag that marks it trashed
        self.size = 100
        self.calls: list[tuple] = []

    def of(self, prefix: str):
        return [c for c in self.calls if c[2].startswith(prefix)]

    # -- expansion into API objects

    @staticmethod
    def dashed(h: str) -> str:
        return f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:]}"

    def parent(self, spec: dict) -> dict:
        if "page" in spec:
            return {"type": "page_id", "page_id": spec["page"]}
        if "block" in spec:
            return {"type": "block_id", "block_id": spec["block"]}
        if "data_source" in spec:
            return {
                "type": "data_source_id",
                "data_source_id": spec["data_source"],
                "database_id": spec["database"],
            }
        return {"type": "workspace", "workspace": True}

    def page(self, h: str) -> dict:
        s = self.pages[h]
        flag = self.trash.get(h)
        return {
            "object": "page",
            "id": self.dashed(h),
            "created_time": "2026-11-01T09:00:00.000Z",
            "last_edited_time": s["edited"],
            "parent": self.parent(s["parent"]),
            "archived": flag == "archived",
            "in_trash": flag == "in_trash",
            "properties": {
                "Name": {
                    "id": "title",
                    "type": "title",
                    "title": [{"type": "text", "plain_text": s["title"]}],
                }
            },
            "url": f"https://www.notion.so/{h}",
            "public_url": f"https://pub.notion.site/{h}",
        }

    def block(self, b: dict) -> dict:
        t = b["type"]
        out = {
            "object": "block",
            "id": b["id"],
            "type": t,
            "has_children": hx(b["id"]) in self.blocks
            and t not in ("child_page", "child_database"),
            "in_trash": b.get("trash", False),
        }
        if t == "child_page":
            out["child_page"] = {"title": b["title"]}
        elif t == "child_database":
            out["child_database"] = {"title": b["title"]}
        elif t != "column_list" and t != "column":
            out[t] = {"rich_text": [{"type": "text", "plain_text": b.get("text", "")}]}
        else:
            out[t] = {}
        return out

    def block_parent(self, h: str):
        for par, lst in self.blocks.items():
            if any(hx(b["id"]) == h for b in lst):
                kind = "page_id" if par in self.pages else "block_id"
                return {"type": kind, kind: self.dashed(par)}
        return None

    # -- the transport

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
        assert (
            u.scheme == "https" and u.hostname == "api.notion.com" and hosts == ("api.notion.com",)
        ), url
        assert u.path.startswith("/v1/") and not u.username, url
        path, q = u.path[3:], dict(parse_qsl(u.query))
        h = {k.lower(): v for k, v in (headers or {}).items()}
        self.calls.append((self.clock(), method, path, q, h))
        assert h.get("notion-version") == "2026-03-11" and h["authorization"].startswith("Bearer ")
        assert method == "GET" or (method == "POST" and path.endswith("/query")), (method, path)
        for prefix, st in self.status.items():
            if path.startswith(prefix):
                return st, {"retry-after": "120"}, b'{"object": "error", "status": %d}' % st
        parts = path.strip("/").split("/")
        got = self.answer(parts, q, json.loads(body) if body else {})
        if got is None:
            return 404, {}, b'{"object": "error", "code": "object_not_found"}'
        return 200, {}, json.dumps(got).encode()

    def paged(self, rows: list, q: dict) -> dict:
        n = min(int(q.get("page_size", 100)), self.size)
        off = int(q.get("start_cursor") or 0)
        more = len(rows) > off + n
        return {
            "object": "list",
            "results": rows[off : off + n],
            "has_more": more,
            "next_cursor": str(off + n) if more else None,
        }

    def answer(self, parts, q, body):
        kind, ident = parts[0], hx(parts[1]) if len(parts) > 1 else ""
        if ident in self.gone:
            return None
        if kind == "users":
            return self.paged(self.users, q)
        if kind == "pages":
            return self.page(ident) if ident in self.pages else None
        if kind == "blocks" and len(parts) == 3:
            if ident not in self.pages and not self.block_parent(ident):
                return None
            return self.paged([self.block(b) for b in self.blocks.get(ident, [])], q)
        if kind == "blocks":
            par = self.block_parent(ident)
            return {"object": "block", "id": self.dashed(ident), "parent": par} if par else None
        if kind == "databases":
            d = self.dbs.get(ident)
            return d and {
                "object": "database",
                "id": self.dashed(ident),
                "parent": self.parent(d["parent"]),
                "data_sources": [
                    {"id": self.dashed(hx(x)), "name": "Roadmap"} for x in d["data_sources"]
                ],
            }
        if kind == "data_sources" and len(parts) == 3:
            assert parts[2] == "query" and set(body) <= {"page_size", "start_cursor"}
            rows = [
                self.page(r)
                for r in self.sources.get(ident, [])
                if not self.trash.get(r) and r not in self.gone
            ]
            return self.paged(
                rows,
                {"page_size": body.get("page_size", 100), "start_cursor": body.get("start_cursor")},
            )
        raise AssertionError(parts)


class Direct:
    """What `conn_sync._Http` is to a connector: the fake's statuses as the typed errors."""

    def __init__(self, fake: FakeNotion, auth: dict | None = None):
        self.fake = fake
        self.auth = auth or {
            "Authorization": "Bearer " + TOKEN.decode(),
            "Notion-Version": conn_notion.API_VERSION,
        }

    def __call__(self, url, *, method="GET", headers=None, body=None):
        s, h, raw = self.fake(
            url,
            hosts=("api.notion.com",),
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
    conn_sync._WAKE.clear()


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


def make(cfg: dict | None = None) -> Notion:
    return Notion(conn.check_config("notion", CFG if cfg is None else cfg) | {"cid": CID})


@pytest.fixture
def nt():
    fake = FakeNotion(conn_kit.Clock(T0))
    return make(), fake, Direct(fake)


def round_(cfg, http, cursor=None, calls=400):
    """Run `changes` (a new connector each call, as each turn) until it says no more: (all
    changes, last cursor, the connectors used, number of calls)."""
    out, used = [], []
    for n in range(1, calls):
        c = make(cfg)
        used.append(c)
        got, cursor, more = c.changes(http, cursor, 50)
        out += got
        if not more:
            return out, cursor, used, n
    raise AssertionError("no end")


def texts(cfg, http, changes, used):
    """`text` of each live change, through the connector that walked it."""
    by = {}
    for ch in changes:
        if not ch.deleted:
            by[ch.key] = next(c for c in used if ch.key in c._pages).text(http, ch.key)
    return by


# ---- config --------------------------------------------------------------------------------------


def test_config_is_cleaned_and_reconcile_defaults_to_hourly():
    got = conn.check_config(
        "notion",
        {
            "roots": [
                {
                    "page": A.upper().replace("-", ""),
                    "readers": [
                        f"user:{ALICE.upper()}",
                        "domain:Firm.Test",
                        "group:eng",
                        "group:eng",
                    ],
                }
            ],
            "groups": {"eng": [BOB.upper(), BOB], "ops": [ALICE]},
            "in_prime": True,
        },
    )
    assert got == {
        "roots": [{"page": hx(A), "readers": [f"user:{ALICE}", "domain:firm.test", "group:eng"]}],
        "groups": {"eng": [BOB], "ops": [ALICE]},
        "in_prime": True,
        "reconcile_every_minutes": 60,
    }
    assert conn.check_config("notion", {}) == {
        "roots": [],
        "groups": {},
        "reconcile_every_minutes": 60,
    }


@pytest.mark.parametrize(
    "bad",
    [
        {"roots": [{"page": A, "readers": []}]},  # a root without readers is refused
        {"roots": [{"page": A}]},
        {"roots": [{"readers": [f"user:{ALICE}"]}]},
        {"roots": [{"page": A, "readers": [f"user:{ALICE}"], "extra": 1}]},
        {"roots": [{"page": "not-an-id", "readers": [f"user:{ALICE}"]}]},
        {"roots": [{"page": A, "readers": [f"user:{ALICE}"]}] * 2},  # one root twice
        {"roots": [{"page": A, "readers": ["group:nobody"]}]},  # a group nobody declared
        {"roots": [{"page": A, "readers": ["user:alice"]}]},
        {"roots": [{"page": A, "readers": ["*"]}]},
        {"roots": [{"page": A, "readers": ["everyone"]}]},
        {"roots": [{"page": A, "readers": ["domain:a..b"]}]},
        {"roots": [{"page": A, "readers": ["domain:"]}]},
        {"roots": [{"page": A, "readers": "user"}]},
        {"roots": "x"},
        {"roots": {}},
        {
            "roots": [{"page": A, "readers": [f"user:{ALICE}"]}]
            + [{"page": f"{i:032x}", "readers": [f"user:{ALICE}"]} for i in range(1, 51)]
        },
        {"groups": {"Eng": [BOB]}},
        {"groups": {"eng": []}},
        {"groups": {"eng": ["bob"]}},
        {"groups": {"eng": BOB}},
        {"groups": []},
        {"groups": {"a:b": [BOB]}},
        {"typo": 1},
        {"host": "x.test"},
        {"token": "ntn_x"},
    ],
)
def test_config_refuses_empty_readers_typos_and_junk(bad):
    with pytest.raises(ValueError):
        conn.check_config("notion", bad)


def test_the_kind_is_registered_unverified_and_names_one_host(nt):
    c, _, _ = nt
    k = conn.find_kind("notion")
    assert k is not None and "conn_notion" in conn.KIND_MODULES
    assert k.email_verified is False and k.defaults["reconcile_every_minutes"] == 60  # L4, X6
    assert c.hosts() == ("api.notion.com",)
    assert any("api.notion.com" in row.dest for row in egress.REGISTRY)


# ---- credential ----------------------------------------------------------------------------------


def test_the_token_is_checked_and_sent_with_the_pinned_version(nt):
    c, _, http = nt
    assert c.auth(TOKEN + b"\n", http) == {
        "Authorization": "Bearer " + TOKEN.decode(),
        "Notion-Version": "2026-03-11",
    }
    for bad in (
        b"",
        b"short",
        b"ntn_has space in it 000000000",
        b"ntn_\xff\xfe00000000000000000",
        b"Bearer " + TOKEN,
        b"ntn_\n00000000000000000000",
    ):
        with pytest.raises(Denied) as e:
            c.auth(bad, http)
        assert e.value.reason == "bad_credential"
        assert not bad.strip() or bad.decode("latin1").strip() not in str(e.value)


# ---- scopes: the declared roots, never public ----------------------------------------------------


def test_scopes_are_the_declared_roots_never_public_and_need_no_call(nt):
    c, fake, http = nt
    assert c.scopes(http) == [(f"root:{hx(x)}", False) for x in (A, B, C)]
    assert fake.calls == []
    assert make({}).scopes(http) == []  # no roots declared: nothing is mirrored


# ---- who may read: the declared readers, and the intersection for a nested root ------------------


def test_acl_is_the_declared_readers_as_principals(nt):
    c, fake, http = nt
    a = c.acl(http, f"root:{hx(A)}", None)
    assert a.public is False and a.scope == f"root:{hx(A)}"
    assert a.readers == frozenset({p(ALICE), conn.principal(CID, "g", "eng")})
    assert c.acl(http, f"root:{hx(C)}", None).readers == frozenset(
        {conn.principal(CID, "d", "firm.test")}
    )
    assert all(conn.PRINCIPAL_RE.fullmatch(x) for x in a.readers) and "*" not in a.readers
    with pytest.raises(conn.Unchanged):
        c.acl(http, f"root:{hx(A)}", a.etag)
    new = {**CFG, "roots": [{"page": A, "readers": [f"user:{ALICE}"]}, *CFG["roots"][1:]]}
    assert make(new).acl(http, f"root:{hx(A)}", a.etag).readers == frozenset({p(ALICE)})


def test_a_nested_root_gets_the_intersection_of_every_root_above_it(nt):
    c, fake, http = nt
    b = c.acl(http, f"root:{hx(B)}", None)
    # A = {Alice, eng = Bob}; B = {Alice, Carol}: only Alice is in both
    assert b.readers == frozenset({p(ALICE)})
    # a group in both is expanded: Bob reads B when B declares eng too
    b_eng = {"page": B, "readers": ["group:eng", f"user:{CAROL}"]}
    both = {**CFG, "roots": [CFG["roots"][0], b_eng, CFG["roots"][2]]}
    assert make(both).acl(http, f"root:{hx(B)}", None).readers == frozenset({p(BOB)})
    # an empty intersection reads for nobody, it is not an error
    none = {
        **CFG,
        "roots": [CFG["roots"][0], {"page": B, "readers": [f"user:{CAROL}"]}, CFG["roots"][2]],
    }
    assert make(none).acl(http, f"root:{hx(B)}", None).readers == frozenset()
    # a domain reader meets only the same domain reader (no email is known here)
    dom = {
        **CFG,
        "roots": [
            {"page": A, "readers": ["domain:firm.test"]},
            {"page": B, "readers": [f"user:{ALICE}", "domain:firm.test"]},
        ],
    }
    assert make(dom).acl(http, f"root:{hx(B)}", None).readers == frozenset(
        {conn.principal(CID, "d", "firm.test")}
    )


def test_the_chain_survives_an_unreadable_ancestor_page(nt):
    c, fake, http = nt
    fake.gone.add(hx(A))  # the climb names A before it fetches it, so A still narrows B
    assert c.acl(http, f"root:{hx(B)}", None).readers == frozenset({p(ALICE)})
    with pytest.raises(NotFound):  # but A itself is gone
        make().acl(http, f"root:{hx(A)}", None)


def test_a_root_that_is_gone_or_trashed_or_unknown_is_not_found(nt):
    c, fake, http = nt
    fake.trash[hx(C)] = "in_trash"
    for scope in (f"root:{hx(C)}", f"root:{hx(REL)}", "root:xyz", "junk"):
        with pytest.raises(NotFound):
            c.acl(http, scope, None)
    fake.trash.clear()
    fake.status["/pages"] = 502
    with pytest.raises(Transient):
        make().acl(http, f"root:{hx(C)}", None)


def test_groups_are_fed_to_the_framework_without_a_call(nt):
    c, fake, http = nt
    assert c.members(http) == [("eng", BOB)]
    assert fake.calls == []


# ---- changes: the walk ---------------------------------------------------------------------------


def test_the_walk_finds_every_page_a_column_a_database_and_each_roots_own_pages(nt):
    c, fake, http = nt
    got, cursor, used, n = round_(CFG, http)
    assert {x.key for x in got} == ALL and len(got) == len(ALL)  # each once
    scope = {x.key: x.scope for x in got}
    assert {k for k, s in scope.items() if s == f"root:{hx(A)}"} == A_KEYS  # B's pages are B's
    assert {k for k, s in scope.items() if s == f"root:{hx(B)}"} == B_KEYS
    assert {k for k, s in scope.items() if s == f"root:{hx(C)}"} == C_KEYS
    assert all(conn.KEY_RE.fullmatch(x.key) and conn_notion.KEY_RE.fullmatch(x.key) for x in got)
    assert json.loads(cursor)["i"] == 0 and json.loads(cursor)["q"] == []
    assert [x for x in fake.calls if x[1] == "POST"] and all(
        x[1] == "GET" or x[2] == f"/data_sources/{hx(DS)}/query" for x in fake.calls
    )


def test_a_page_reads_as_plain_text_without_its_child_pages(nt):
    c, fake, http = nt
    got, _, used, _ = round_(CFG, http)
    t = texts(CFG, http, got, used)
    rel = t[key(REL)]
    assert rel.kind == "page" and rel.scope == f"root:{hx(A)}" and rel.title == "Release process"
    assert rel.body.splitlines() == [
        "# Release process",
        "Ship on Monday relcanary",
        "More detail",
        "nested toggle text",
    ]
    assert rel.url == f"https://www.notion.so/{hx(REL)}" and rel.origin == "member"
    assert "public" not in rel.url and rel.updated == "2026-12-02T10:00:00.000Z"
    assert t[key(COL)].body == "inside a column colcanary" and t[key(COL)].scope == f"root:{hx(A)}"
    assert t[key(R1)].title == "Roadmap item one" and t[key(R1)].body == "Roadmap body roadcanary"
    assert "Column page" not in rel.body and "bandcanary" not in t[key(A)].body
    assert t[key(B1)].scope == f"root:{hx(B)}" and t[key(B1)].body == "detail bandcanary2"


def test_the_second_walk_emits_only_what_was_edited(nt):
    c, fake, http = nt
    _, cursor, _, _ = round_(CFG, http)
    got, cursor2, used, _ = round_(CFG, http, cursor)
    # the newest page of each root is seen again: the time has minute resolution
    assert {x.key for x in got} == {key(R2), key(B1), key(DEEP)}
    fake.pages[hx(C1)]["edited"] = "2026-12-06T10:00:00.000Z"
    got, cursor3, used, _ = round_(CFG, http, cursor2)
    assert {x.key for x in got} == {key(R2), key(B1), key(C1), key(DEEP)}  # DEEP: the old newest
    assert texts(CFG, http, got, used)[key(C1)].updated == "2026-12-06T10:00:00.000Z"
    assert json.loads(cursor3)["s"][hx(C)] == "2026-12-06T10:00:00"


def test_a_trashed_page_and_its_subtree_are_deleted_or_left_alone(nt):
    c, fake, http = nt
    round_(CFG, http)
    fake.trash[hx(REL)], fake.trash[hx(C1)] = "in_trash", "archived"  # the old flag counts too
    got, _, _, _ = round_(CFG, http)
    deleted = {x.key for x in got if x.deleted}
    assert deleted == {key(REL), key(C1)}
    assert key(COL) not in {x.key for x in got}  # under a trashed page: not walked
    assert all(x.scope for x in got if x.deleted)


def test_a_page_that_answers_404_is_deleted_whatever_the_reason(nt):
    c, fake, http = nt
    fake.gone.add(hx(C1))  # still listed in its parent's blocks, but the page itself is not there
    got, _, _, _ = round_(CFG, http)
    assert [x.key for x in got if x.deleted] == [key(C1)] and len(got) == len(ALL)


def test_a_walk_cut_by_the_budget_resumes_from_its_cursor(nt):
    c, fake, http = nt
    cursor, seen, n = None, set(), 0
    while True:  # one call a "turn", the connector rebuilt each time
        got, cursor, more = make().changes(http, cursor, 50)
        assert len(got) <= 50
        seen |= {x.key for x in got}
        n += 1
        if not more:
            break
    assert seen == ALL and n > 10
    with pytest.raises(Stop):  # a call that may not fit the budget waits for the next turn
        make().changes(http, None, conn_notion.BUDGET_NEED - 1)
    assert make({}).changes(http, None, 50) == ([], None, False)


def test_a_garbled_cursor_starts_over_and_a_removed_root_is_forgotten(nt):
    c, fake, http = nt
    for bad in ("{", "[]", '{"i": "x", "q": 5, "s": 1}', '{"q": [["p", "zz", 0]], "r": 7}'):
        got, _, _, _ = round_(CFG, http, bad)
        assert {x.key for x in got} == ALL
    _, cursor, _, _ = round_(CFG, http)
    one = {**CFG, "roots": [CFG["roots"][2]]}
    _, cursor, _, _ = round_(one, http, cursor)
    assert list(json.loads(cursor)["s"]) == [hx(C)]


def test_database_rows_page_by_cursor_and_the_page_cap_holds(nt):
    c, fake, http = nt
    for i in range(130):
        rid = f"f9{i:06x}-0000-4000-8000-000000000000"
        fake.pages[hx(rid)] = {
            "title": f"row {i}",
            "parent": {"data_source": DS, "database": DB},
            "edited": "2026-12-03T12:00:00.000Z",
        }
        fake.sources[hx(DS)].append(hx(rid))
    got, _, _, _ = round_(CFG, http)
    assert len(got) == len(ALL) + 130 and len({x.key for x in got}) == len(got)
    assert {c[3].get("start_cursor") for c in fake.calls if c[1] == "GET"} <= {None, "", "0"}


def test_the_page_depth_and_page_count_caps_leave_out_not_fail(nt, monkeypatch):
    c, fake, http = nt
    monkeypatch.setattr(conn_notion, "PAGE_DEPTH", 1)  # a root, its children, no more
    got, _, _, _ = round_(CFG, http)
    assert key(COL) not in {x.key for x in got} and key(REL) in {x.key for x in got}
    assert make().keys(http, f"root:{hx(A)}") == sorted(
        {key(A), key(REL), key(R1), key(R2)}
    )  # the same cut for the reconcile: nothing is deleted
    monkeypatch.setattr(conn_notion, "PAGE_DEPTH", 10)
    monkeypatch.setattr(conn_notion, "MAX_PAGES", 3)
    assert len(make().keys(http, f"root:{hx(A)}")) <= 4


def test_text_stops_at_five_levels_and_two_thousand_blocks(nt):
    c, fake, http = nt
    got, _, used, _ = round_(CFG, http)
    body = texts(CFG, http, got, used)[key(DEEP)].body
    assert body.splitlines() == [f"level{i}" for i in range(1, 6)]  # six and seven are cut
    fake.pages[hx(BIG)] = {
        "title": "Big",
        "parent": {"page": C},
        "edited": "2026-12-05T13:00:00.000Z",
    }
    fake.blocks[hx(BIG)] = [
        {"id": f"c3100000-0000-4000-8000-{i:012x}", "type": "paragraph", "text": f"line {i}"}
        for i in range(2100)
    ]
    fake.blocks[hx(C)].append({"id": BIG, "type": "child_page", "title": "Big"})
    big = make().text(http, key(BIG))
    assert big.scope == f"root:{hx(C)}" and len(big.body.splitlines()) == 2000
    assert big.body.splitlines()[-1] == "line 1999"
    assert len(fake.of(f"/blocks/{hx(BIG)}/children")) == 20  # 2000 blocks, 100 a page, no more


# ---- one item --------------------------------------------------------------------------------


def test_text_of_a_key_the_walk_did_not_carry_finds_its_root_by_climbing(nt):
    c, fake, http = nt
    assert make().text(http, key(COL)).scope == f"root:{hx(A)}"  # up through a column block
    assert make().text(http, key(R2)).scope == f"root:{hx(A)}"  # up through a data source
    assert make().text(http, key(B1)).scope == f"root:{hx(B)}"  # the nearest declared root
    assert make().text(http, key(B)).scope == f"root:{hx(B)}"
    assert make().text(http, key(C1)).body == "vacation handbookcanary"
    fake.pages[hx(BIG)] = {
        "title": "Elsewhere",
        "parent": {"workspace": True},
        "edited": "2026-12-05T13:00:00.000Z",
    }
    fake.trash[hx(C1)] = "in_trash"
    for k in (key(BIG), key(C1), "page:" + "0" * 32, "page:xyz", "issue:1", "page:" + hx(BIG)[:-1]):
        assert make().text(http, k) is None  # not under a root, trashed, unknown, malformed
    fake.status["/blocks"] = 502
    with pytest.raises(Transient):
        make().text(http, key(REL))


# ---- reconcile listing ---------------------------------------------------------------------------


def test_the_listing_is_every_live_page_of_the_root_and_not_a_nested_roots(nt):
    c, fake, http = nt
    assert c.keys(http, f"root:{hx(A)}") == sorted(A_KEYS)
    assert make().keys(http, f"root:{hx(B)}") == sorted(B_KEYS)
    fake.trash[hx(C1)] = "in_trash"
    fake.gone.add(hx(DEEP))
    assert make().keys(http, f"root:{hx(C)}") == [key(C)]
    for scope in (f"root:{hx(REL)}", "x", f"repo:{hx(A)}"):
        with pytest.raises(NotFound):
            make().keys(http, scope)
    fake.gone.add(hx(C))
    with pytest.raises(NotFound):  # the root itself is gone: its scope goes
        make().keys(http, f"root:{hx(C)}")


def test_a_listing_that_fails_raises_never_returns_a_part(nt):
    c, fake, http = nt
    fake.status[f"/blocks/{hx(REL)}"] = 502
    with pytest.raises(Transient):
        c.keys(http, f"root:{hx(A)}")
    fake.status.clear()
    fake.status["/data_sources"] = 403
    with pytest.raises(Denied):
        make().keys(http, f"root:{hx(A)}")


# ---- identities ----------------------------------------------------------------------------------


def test_identities_are_the_emails_of_people_only(nt):
    c, fake, http = nt
    got = c.identities(http)
    assert got == [
        (ALICE, "email", "a@firm.test"),
        (BOB, "email", "b@firm.test"),
        (CAROL, "email", "carol@firm.test"),
        (DAN, "email", "dan@other.test"),
    ]
    assert all(conn.EXT_RE.fullmatch(e) for e, _, _ in got)  # no bot, nobody without an email
    fake.size = 2  # paged: the same answer
    assert make().identities(http) == got
    fake.status["/users"] = 502
    with pytest.raises(Transient):  # an outage is an error, not a silent empty list
        make().identities(http)
    fake.status["/users"] = 403
    with pytest.raises(Denied):
        make().identities(http)


# ---- end to end through the sync job -------------------------------------------------------------


class World:
    """`conn_sync.sync_all` with the fake Notion as `fetch`, a fake clock and a fake credential."""

    def __init__(self, root, cfg=None, store=None):
        self.root, self.clock = root, conn_kit.Clock(T0)
        self.fake = FakeNotion(self.clock)
        self.team = store or Store(root)
        self.team.connectors_add(CID, "notion", conn.check_config("notion", cfg or CFG), ["*"], "t")
        credstore.put(conn.cred_name(CID), TOKEN)

    def sync(self, **kw):
        return conn_sync.sync_all(
            self.root, clock=self.clock, rng=lambda: 1.0, fetch=self.fake, **kw
        ).get(CID)

    def reader(self):
        return ConnStore.reader(self.root, CID, "notion", self.clock)

    def visible(self, *who, group=False, domain=False):
        s = self.reader()
        try:
            mine = {p(w) for w in who}
            if domain:
                mine.add(conn.principal(CID, "d", "firm.test"))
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


def test_the_first_sync_shows_each_person_only_what_their_root_declares(world):
    r = world.sync()
    assert r["error"] == "none" and r["items"] == len(ALL)
    assert world.visible(ALICE) == A_KEYS | B_KEYS  # A directly, B through both roots
    assert world.visible(BOB) == A_KEYS  # eng: a group grant, not B (it is not in both roots)
    assert world.visible(CAROL) == set()  # named in B, but A above it does not name her
    assert world.visible(DAN) == set() == world.visible("nobody")  # mapped or not: undeclared
    assert world.visible(CAROL, domain=True) == C_KEYS  # a domain reader reads the handbook


def test_nothing_is_public_and_an_undeclared_reader_widens_nothing(world):
    world.sync()
    s = world.reader()
    readers = {r[0] for r in s._q("SELECT principal FROM readers")}
    s.close()
    assert "*" not in readers and all(conn.reader_ok(CID, x, False) for x in readers)
    assert readers == {
        p(ALICE),
        conn.principal(CID, "g", "eng"),
        conn.principal(CID, "d", "firm.test"),
    }  # exactly the declaration, and B's intersection is Alice alone


def test_an_edit_of_the_declaration_revokes_at_the_next_acl_pass(world):
    world.sync()
    assert key(REL) in world.visible(ALICE)
    cfg = {**CFG, "roots": [{"page": A, "readers": [f"user:{BOB}"]}, *CFG["roots"][1:]]}
    world.team.connectors_set(CID, config=conn.check_config("notion", cfg))
    world.clock.advance(minutes=11)
    world.sync()
    assert world.visible(ALICE) == set() and world.visible(BOB) == A_KEYS


def test_a_dead_job_hides_every_grant_at_stale_after_a_group_grant_included(world):
    world.sync()
    assert world.visible(BOB) == A_KEYS and world.visible(ALICE)
    world.clock.advance(minutes=59)  # the job is dead: nothing syncs
    assert world.visible(BOB) == A_KEYS
    world.clock.advance(minutes=2)
    s = world.reader()
    mine = {p(BOB)}
    assert s.search(mine, "relcanary", stale_after=timedelta(minutes=60), limit=10) == []
    assert s.search({p(ALICE)}, "relcanary", stale_after=timedelta(minutes=60), limit=10) == []
    s.close()


def test_a_page_trashed_in_notion_leaves_the_mirror_at_the_next_changes_pass(world):
    world.sync()
    world.fake.trash[hx(C1)] = "in_trash"
    world.clock.advance(minutes=6)
    r = world.sync()
    assert r["deleted"] == 1 and key(C1) not in world.visible(CAROL, domain=True)


def test_a_page_that_turns_404_is_deleted(world):
    world.sync()
    assert key(C1) in world.visible(CAROL, domain=True)
    world.fake.gone.add(hx(C1))  # still listed in its parent's blocks, but the page is not there
    world.clock.advance(minutes=6)
    r = world.sync()
    assert r["deleted"] == 1 and key(C1) not in world.visible(CAROL, domain=True)


def test_a_page_moved_out_of_the_tree_goes_at_the_hourly_reconcile(world):
    world.sync()
    assert key(COL) in world.visible(ALICE)
    world.fake.blocks[hx("a1200000-0000-4000-8000-000000000002")] = []  # not in the column any more
    world.clock.advance(minutes=30)
    world.sync()
    assert key(COL) in world.visible(ALICE)  # no change event says so, and the reconcile is hourly
    world.clock.advance(minutes=31)
    world.sync()
    assert key(COL) not in world.visible(ALICE) and key(REL) in world.visible(ALICE)


def test_a_root_removed_from_notion_takes_its_scope_with_it(world):
    world.sync()
    world.fake.gone.add(hx(C))
    world.clock.advance(minutes=11)
    r = world.sync()
    assert r["scopes_gone"] == 1 and world.visible(CAROL, domain=True) == set()
    assert world.visible(ALICE) == A_KEYS | B_KEYS


def test_a_429_sets_next_at_from_retry_after_and_the_job_waits(world):
    world.fake.status["/pages"] = 429
    r = world.sync()
    assert r["error"] == "rate_limited"
    n = len(world.fake.calls)
    world.clock.advance(seconds=60)
    assert world.sync() is None and len(world.fake.calls) == n  # inside the 120 s pause
    world.fake.status.clear()
    world.clock.advance(seconds=61)
    assert world.sync()["error"] == "none" and world.visible(ALICE)


def test_a_blind_root_goes_stale_never_open(world):
    world.sync()
    world.fake.status[f"/pages/{hx(C)}"] = 502  # its ACL cannot be verified
    for _ in range(5):
        world.clock.advance(minutes=11)
        world.sync()
    assert world.visible(CAROL, domain=True) == C_KEYS  # the last good ACL stands: 55 minutes
    world.clock.advance(minutes=11)
    world.sync()
    assert world.visible(CAROL, domain=True) == set() and key(REL) in world.visible(ALICE)


def test_no_secret_and_no_notion_text_reaches_a_file_a_log_or_the_audit_chain(world, caplog):
    caplog.set_level(logging.DEBUG)
    r = world.sync()
    world.fake.status[f"/pages/{hx(C)}"] = 503
    world.fake.pages[hx(C1)]["edited"] = "2026-12-09T10:00:00.000Z"
    world.clock.advance(minutes=11)
    r2 = world.sync()
    s = world.reader()
    assert {x["ext"]: x["err"] for x in s.scopes()}[f"root:{hx(C)}"] == "server"
    s.close()
    blobs = b"".join(
        f.read_bytes()
        for f in Path(world.root).rglob("*")
        if f.is_file()
        and f.suffix in (".db", ".jsonl", ".yaml", ".log", "")
        and "-wal" not in f.name
        and "-shm" not in f.name
    )
    logs = caplog.text + repr(r) + repr(r2)
    assert TOKEN not in blobs and TOKEN.decode() not in logs
    assert b"pub.notion.site" not in blobs and "pub.notion.site" not in logs  # `public_url` unread
    assert all(c[4]["authorization"] == "Bearer " + TOKEN.decode() for c in world.fake.calls)
    assert not any(x[1] not in ("GET", "POST") for x in world.fake.calls)


def test_a_bad_credential_is_refused_before_any_request(world):
    credstore.put(conn.cred_name(CID), b"short")
    r = world.sync()
    assert r["error"] == "bad_credential" and world.fake.calls == []


# ---- identity mapping through the job: L4 --------------------------------------------------------


@pytest.fixture
def gate(team_root, team_cfg, https_app, monkeypatch):
    monkeypatch.setattr(web_auth, "limiter", local_auth.Limiter(limit=10_000))
    w = sign_in_both(build_world(team_root, team_cfg, https_app))
    world = World(w.root, store=w.store)
    monkeypatch.setattr(federate, "_now", world.clock)  # the stale bound runs on the fake clock
    w.store.users_add("dan@other.test", "Dan", "member")  # Notion's Dan has this email
    return w, world


def run(w, who, fn, *a, **kw):
    p_ = caller_of(w, who)
    with seams.acting_as(p_):
        return fn(p_.view, indexes(w.root), *a, **kw)


def mapped(w):
    return {r["ext"]: r["user_id"] for r in w.store.conn_ids_list(cid=CID)}


def test_an_unverified_email_maps_only_for_a_team_domain(gate):
    w, world = gate
    assert world.sync(team_domains=frozenset({"firm.test"}))["error"] == "none"
    # a@ and b@ are firm.test: mapped. Dan's other.test is not a team domain: nobody, though
    # Keepfold has a user with that very address. Carol has no Keepfold user.
    assert mapped(w) == {ALICE: w.ids["a"], BOB: w.ids["b"]}
    assert {h["title"] for h in run(w, "a", federate.find, "Release")} == {"Release process"}
    assert run(w, "a", federate.find, "bandcanary") and not run(w, "b", federate.find, "bandcanary")
    assert {h["title"] for h in run(w, "b", federate.find, "Release")} == {"Release process"}
    assert run(w, "admin", federate.find, "Release") == []


def test_no_listed_team_domain_means_no_email_maps_and_an_admin_mapping_still_works(gate):
    w, world = gate
    assert world.sync()["error"] == "none"  # no team_domains at all
    assert mapped(w) == {}
    assert run(w, "a", federate.find, "Release") == []
    assert run(w, "a", federate.find, "Handbook") == []
    w.store.conn_ids_set(CID, ALICE, w.ids["a"], "admin", "t")  # an admin names Alice's id
    world.clock.advance(minutes=11)
    world.sync(team_domains=frozenset({"other.test"}))  # Alice's own domain is not listed
    assert mapped(w) == {ALICE: w.ids["a"]}
    assert {h["title"] for h in run(w, "a", federate.find, "Release")} == {"Release process"}
    assert run(w, "b", federate.find, "Release") == []


def test_paired_askers_see_only_what_their_declaration_grants(gate):
    w, world = gate
    world.sync(team_domains=frozenset({"firm.test"}))
    s = world.reader()
    iid = dict(s._q("SELECT ext, iid FROM items"))
    s.close()
    band, rel, vac = (conn.make_ref(CID, iid[key(x)]) for x in (B1, REL, C1))
    out = run(w, "a", federate.read, band)  # Alice is in both roots above Band detail
    assert "bandcanary2" in out["text"] and out["space"] == "conn-nt" and out["origin"] == "member"
    assert out["url"] == f"https://www.notion.so/{hx(B1)}"
    ghost = conn.make_ref(CID, "i-" + "0" * 26)
    for who in ("b", "admin"):  # not a reader, and a missing id: one and the same error
        for r in (band, ghost):
            with pytest.raises(VaultError) as e:
                run(w, who, federate.read, r)
            assert e.value.code == "unknown_id" and str(e.value) == federate._missing(r).args[0]
        for q in ("bandcanary", "bandcanary2", "Salary", "Band detail"):
            assert "bandcanary" not in json.dumps(run(w, who, federate.find, q))
            assert "bandcanary" not in json.dumps(run(w, who, federate.recall, q))
    assert "Ship on Monday" in run(w, "b", federate.read, rel)["text"]  # Bob: the group grant
    assert "vacation" in run(w, "b", federate.read, vac)["text"]  # a domain reader, mapped
    assert run(w, "admin", federate.find, "vacation") == []  # not mapped: no domain principal


def test_a_stale_scope_hides_for_members_too(gate):
    w, world = gate
    world.sync(team_domains=frozenset({"firm.test"}))
    assert run(w, "a", federate.find, "Handbook")
    world.fake.status[f"/pages/{hx(C)}"] = 502
    for _ in range(6):
        world.clock.advance(minutes=11)
        world.sync(team_domains=frozenset({"firm.test"}))
    assert run(w, "a", federate.find, "Handbook") == []  # past stale_after: hidden, not open
    assert run(w, "a", federate.find, "Release")
