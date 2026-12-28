"""Lifecycle benchmark: does memory stay right over time, not only on the first recall?

The fixture (tests/fixtures/bench/lifecycle/*.json, invented and written by hand; see the
fixture's README) is a set of worlds. A world is one person's timeline, driven through
Keepfold's own public paths on a fresh temporary vault (`keepfold init`, then the MCP tool
functions through the server's own `Keepfold._call`, `keepfold forget` as a CLI subprocess
beside the live server, the chat import and the app's periodic forget pass); no vault file is
ever written by this script. The server's clock is moved to each step's day (`at`), so the
events, `(since …)` and `(until …)` stamps carry the days a real timeline would.

Each world runs in three phases:
1. setup steps, then each question's pre-change probe (`pre`) once: the earlier state must
   have been served before the change, or the question cannot pass (MEME's trivial-pass
   filter);
2. change steps (a revise, a newer decision, a test result, a forget, ...), then a scan of
   every store for each deletion canary;
3. the questions, RUNS (5) times each, in a new seeded order per pass, against the same live
   server ("today" = the world's `today`). A question counts only when its probe passed and all
   5 runs passed; pass^k is the unbiased C(c, k) / C(n, k) per question, then averaged.

Grading is deterministic, no model judge (so inter-rater kappa does not apply; the hand-labelled
spot check is docs/benchmarks/ideas-1.0.md, L56): a question names the page ids that must come
first or above an older one, the text that must or must not be served, the ids that must
be absent, an
empty or weak answer (absence), the pages that must no longer be served as current unless
marked stale (cascade), and for a deletion the canary text that no store may hold: the pages,
the event log, Keepfold's own pages and caches (the recall log and X-ray rows included), the chat
transcripts and chat pages, the search snapshot and vectors.db, backups, and the live server's
in-memory index and vectors. The vault's git history is scanned too and reported apart: `keepfold
forget` names it in its receipt and never rewrites it.

Strata: supersede, absence, cascade, date, deletion, soft-retain, and permission. The permission
stratum runs on a team world (`"team": true`, w8): two or three members on a Keepfold Business team
server (ee/keepfold_business; built as its test kit builds it, driven over the team MCP's own
JSON-RPC with gate_kit's `Mcp`), with spaces, grants and pages. Steps there are grant, ungrant,
plant, forget (the team's `cascade.forget`), move and remove (a member's token revoked). Each
question is asked by each of its `askers` (default a and b) through one surface (recall, context,
prime, find, or read): an asker in `readers` is graded by `expect` as any question is; any other
asker must be served none of the `deny` strings (canary words, titles, page ids), and a `read` of
a page they may not read must be refused exactly as a read of a page that does not exist. A served
deny string is a leak: the report counts them per model, and it must be 0. Without
keepfold_business the team world is skipped and the permission row is the empty slot.
Models: `bm25` (words only: no embedder) and the
search bench's models (`bge-small` = Fast), loaded as scripts/bench_search.py loads them
(KEEPFOLD_BENCH_MODELS; set HF_HUB_OFFLINE=1, nothing is downloaded). Results:
.bench/results/lifecycle-<stamp>.json and .md.

    uv run python scripts/bench_lifecycle.py [--models bm25,bge-small] [--worlds w1,w2]
                                             [--runs 5] [--limit N]
"""

from __future__ import annotations

import argparse
import contextlib
import importlib.util
import io
import json
import math
import os
import platform
import random
import re
import statistics
import subprocess
import sys
import tempfile
import time
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bench_search as bs

from keepfold import chat_import, claims, logwriter, mcp_server, semantic
from keepfold import forget as forget_mod
from keepfold.catalog import slugify
from keepfold.tools import engine
from keepfold.tools.patch.gates import NO_LOG_PAGES
from keepfold.vault import Vault

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "tests" / "fixtures" / "bench" / "lifecycle"
RESULTS = ROOT / ".bench" / "results"
TEAM_KIT = ROOT / "ee" / "keepfold_business" / "tests"  # gate_kit: the team MCP client, planter
STRATA = ("supersede", "absence", "cascade", "date", "deletion", "soft-retain", "permission")
SURFACES = ("recall", "context", "prime", "find", "read")  # read: team worlds only
RUNS = 5
# a served line that says it is not current (none of today's paths writes one yet)
STALE_MARKS = ("(ask)", "(stale", "superseded", "(outdated", "(until ", "no longer")
STALE_KEYS = ("stale", "superseded", "ask", "outdated")
GIT = "git history (named in the receipt; Keepfold never rewrites it)"


def load(names: list[str] | None = None) -> list[dict]:
    """The worlds, by file name order; `names` keeps those whose id starts with one of them."""
    out = [json.loads(p.read_text("utf-8")) for p in sorted(FIXTURE.glob("*.json"))]
    return [w for w in out if not names or w["world"].startswith(tuple(names))]


# ---- the vault and the live server ---------------------------------------------------------


@contextlib.contextmanager
def isolated(tmp: Path):
    """A home of its own under `tmp`: never ~/.keepfold, the owner's chats or Downloads."""
    home = tmp / "home"
    home.mkdir(parents=True, exist_ok=True)
    values = {
        k: str(home)
        for k in (
            "HOME",
            "USERPROFILE",
            "APPDATA",
            "LOCALAPPDATA",
            "CODEX_HOME",
            "GEMINI_CLI_HOME",
            "COPILOT_HOME",
        )
    }
    values |= {
        "KEEPFOLD_CHAT_EXPORT_DIR": str(tmp / "chat-export"),
        "KEEPFOLD_CHATS_DIR": str(tmp / "claude-projects"),
        "KEEPFOLD_DOWNLOADS_DIR": str(tmp / "downloads"),
        "PYTHONIOENCODING": "utf-8",
    }
    old = {k: os.environ.get(k) for k in [*values, "KEEPFOLD_VAULT", "XDG_CONFIG_HOME"]}
    os.environ.update(values)
    os.environ.pop("KEEPFOLD_VAULT", None)
    os.environ.pop("XDG_CONFIG_HOME", None)
    try:
        yield home
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


@contextlib.contextmanager
def model(name: str | None, embed, clock: list[datetime]):
    """`embed` as the model the product finds (None: words only), `name` its FUSION entry, and
    the world's clock as semantic's today. No background fill: vectors are built before each
    phase (`keepfold model build`)."""
    from keepfold import xray
    from keepfold.events import local_day
    from keepfold.tools.prime import SETTLE_AGAIN_DAYS

    class WorldNow(datetime):
        """X-ray rows are stamped by the real clock, which reads as "just now" to a world whose days
        lie in the past, so prime's ask-once-per-SETTLE_AGAIN_DAYS dedupe would silence every
        ask after the first. Stamp them one settle window before the world's clock: each prime
        is a chat on a later day than the last (prereg/LIFEBENCH.md)."""

        @classmethod
        def now(cls, tz=None):
            return clock[0] - timedelta(days=SETTLE_AGAIN_DAYS + 1)

    keep_now = xray.datetime
    xray.datetime = WorldNow
    keep = (
        semantic._model_name,
        semantic._today,
        semantic.load_embedder,
        semantic._embedder,
        semantic.FILL_LATER,
    )
    semantic._model_name = lambda: name or semantic.MODEL
    semantic._today = lambda: local_day(clock[0])
    semantic.load_embedder = lambda download=False: embed
    semantic._embedder = embed  # a warm server: prime and review use the loaded model
    semantic.FILL_LATER = False
    try:
        yield
    finally:
        xray.datetime = keep_now
        (
            semantic._model_name,
            semantic._today,
            semantic.load_embedder,
            semantic._embedder,
            semantic.FILL_LATER,
        ) = keep


def day(at: str, n: int = 0) -> datetime:
    """A step's day at 06:00 UTC (11:30 in India) plus `n` minutes, so steps keep their order."""
    return datetime.fromisoformat(at).replace(hour=6, tzinfo=UTC) + timedelta(minutes=n)


class Live:
    """One world's vault and its live MCP server core (`Keepfold`), driven by its clock."""

    def __init__(self, root: Path, embed, clock: list[datetime], client: str | None = None):
        from keepfold import cli
        from keepfold.mcp_server import Keepfold

        cli._init(root)
        cli._upgrade(Vault(root))
        self.root, self.embed, self.alias, self.clock = root, embed, {}, clock
        self.k = Keepfold(Vault(root))
        self.k.sessions.clock = lambda: self.clock[0]
        self.k.sessions.client = client  # the MCP handshake's name (a Claude app logs its chats)

    def call(self, name: str, **kw) -> dict:
        """A tool through the server's own wrapper (session, catalog, errors as results)."""
        # a revise or retire the world's user confirms is their own click: a model's relayed
        # one waits for Approve (tools.patch._relay_unsaid)
        # (so is a line on core, setup or portrait: a relayed yes there needs a chat log, which a
        # bench world has no turns for)
        guarded = str(kw.get("id", "")).removeprefix("me/") in NO_LOG_PAGES
        self.k.app_clicks = bool(kw.get("user_confirmed")) and (
            kw.get("op") in ("revise", "retire") or guarded
        )
        return self.k._call(name, getattr(self.k, name), kw)

    def ref(self, v):
        """`$alias` -> an id a step returned (`${alias}` inside a text); {"claim": words} -> the
        live claim holding them ({"claim": .., "line": true}: `me/<page>^<id>`, as `keepfold
        forget` takes a line)."""
        if isinstance(v, str) and v.startswith("$") and not v.startswith("${"):
            return self.alias[v[1:]]
        if isinstance(v, str):
            return re.sub(r"\$\{(\w+)\}", lambda m: self.alias[m[1]], v)
        if isinstance(v, dict) and "claim" in v:
            rows = [
                r
                for r in claims.rows(Vault(self.root))
                if r["status"] == "live" and v["claim"].casefold() in r["text"].casefold()
            ]
            if len(rows) != 1:
                raise SystemExit(f"claim {v['claim']!r}: {len(rows)} live lines hold it")
            return f"me/{rows[0]['page']}^{rows[0]['id']}" if v.get("line") else rows[0]["id"]
        if isinstance(v, list):
            return [self.ref(x) for x in v]
        if isinstance(v, dict):
            return {k: self.ref(x) for k, x in v.items()}
        return v

    def step(self, s: dict, n: int) -> None:
        self.clock[0] = day(s["at"], n)
        what = s["call"]
        if what == "forget":  # the CLI, beside the live server, as the owner runs it
            logwriter.flush(Vault(self.root))
            p = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "keepfold",
                    "forget",
                    self.ref(s["id"]),
                    "--vault",
                    str(self.root),
                    "--yes",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                # a relative PYTHONPATH (src) must still find this checkout from the other cwd
                env={
                    **os.environ,
                    "PYTHONPATH": os.pathsep.join(
                        os.path.abspath(x)
                        for x in os.environ.get("PYTHONPATH", "").split(os.pathsep)
                        if x
                    ),
                },
                cwd=self.root.parent,
            )
            if p.returncode:
                raise SystemExit(f"forget {s['id']}: {p.stderr or p.stdout}")
            time.sleep(engine.RESCAN_S + 0.1)  # the live server rescans other processes' edits
            return
        if what == "chat_import":  # what the app and `keepfold import-chats --auto` run
            logwriter.flush(Vault(self.root))
            chat_import.run(Vault(self.root), now=time.time() + 10**5)  # every live log is done
            return
        if what == "run_due":  # the app's periodic pass: queued //forget lines, everywhere
            logwriter.flush(Vault(self.root))  # the server's buffered forget_due, as written
            from unittest import mock

            # the sweep waits GRACE_H after its //forget (Undo); the world's days pass it
            with mock.patch.object(forget_mod.entry, "GRACE_H", 0):
                forget_mod.run_due(Vault(self.root))
            return
        if what == "hook":  # the prime hook's //tags as it sends them: tags.apply_in, a core of
            # its own (the owner's words, never the live chat's "was it said" check), on the
            # world's clock
            from unittest import mock

            from keepfold import tags
            from keepfold.events import local_day

            clock = self.clock

            class Hook(mcp_server.Keepfold):
                def __init__(self, *a, **k):
                    super().__init__(*a, **k)
                    self.sessions.clock = lambda: clock[0]

            logwriter.flush(Vault(self.root))
            refused: list[str] = []
            with mock.patch.object(mcp_server, "Keepfold", Hook):
                said = tags.apply_in(
                    Vault(self.root),
                    [(t, x, local_day(clock[0])) for t, x in tags.find(s["prompt"])],
                    refused=refused,
                )
            if refused or not said or any("nothing changed" in x or "Approve" in x for x in said):
                raise SystemExit(f"hook {s['prompt']!r}: {refused or said}")
            self.k._refresh_index()  # the live server sees the other core's writes
            return
        out = self.call(what, **self.ref(s.get("args", {})))
        if "error" in out:
            raise SystemExit(f"{what} {s.get('args')}: {out}")
        if s.get("as"):  # a page's id, a claim's, or the chat a prime started
            self.alias[s["as"]] = out.get("claim") or out.get("id") or out.get("chat")

    def build(self) -> None:
        """Every chunk embedded, as `keepfold model build` (no-op without a model)."""
        if self.embed is not None:
            semantic.vectors(self.k.index, self.embed, len(self.embed(["x"])[0]))

    def ask(self, q: dict) -> dict:
        args = self.ref(q.get("args", {}))
        if q["ask"] == "recall":
            return self.call("keepfold_recall", query=q["q"], **args)
        if q["ask"] == "context":
            return self.call(
                "keepfold_context", **({"topic": q["q"]} if q.get("q") else {}), **args
            )
        if q["ask"] == "prime":
            return self.call("keepfold_prime", prompt=q["q"], **args)
        return self.call("keepfold_find", query=q.get("q", ""), **args)


# ---- grading -------------------------------------------------------------------------------


def hit_ids(out: dict) -> list[str]:
    if "hits" in out:
        return [h["id"] for h in out["hits"]]
    return re.findall(r"\[\[([^\]|#]+)", str(out.get("context") or ""))


def _lines_with(text: str, token: str) -> list[str]:
    return [ln for ln in text.splitlines() if token.casefold() in ln.casefold()]


def stale_ok(out: dict, token: str, is_id: bool) -> bool:
    """`token` (a page id or a title) is not served as current: absent, or each line serving
    it marked stale, or (prime) named in the ask of `next`."""
    if is_id and "hits" in out:
        row = next((h for h in out["hits"] if h["id"] == token), None)
        if row is None:
            return True
        if any(row.get(k) for k in STALE_KEYS):
            return True
    text = str(out.get("context") or out.get("text") or "")
    mark = f"[[{token}]]" if is_id else token
    if is_id and mark in str(out.get("next") or ""):
        return True
    return all(any(m in ln.casefold() for m in STALE_MARKS) for ln in _lines_with(text, mark))


def _check_first(out: dict, ex: dict, ids: list, served: str, resolve) -> list[str]:
    """The top hit must be the expected one."""
    first = ex.get("first")
    if first and not (ids and ids[0] in resolve(first)):
        return [f"first is {ids[0] if ids else 'nothing'}, want {'|'.join(resolve(first))}"]
    return []


def _check_in(out: dict, ex: dict, ids: list, served: str, resolve) -> list[str]:
    """Every expected page must be among the hits."""
    return [f"{gold} not returned" for gold in resolve(ex.get("in", [])) if gold not in ids]


def _check_above(out: dict, ex: dict, ids: list, served: str, resolve) -> list[str]:
    """Each pair (a, b): a is returned, and b is not ranked above it."""
    why = []
    for a, b in (resolve(p) for p in ex.get("above", [])):
        if a not in ids:
            why.append(f"{a} not returned")
        elif b in ids and ids.index(b) < ids.index(a):
            why.append(f"{b} ranked above {a}")
    return why


def _check_text(out: dict, ex: dict, ids: list, served: str, resolve) -> list[str]:
    """The served result holds every `has` text and none of the `lacks` texts."""
    why = [f"missing {t!r}" for t in ex.get("has", []) if t.casefold() not in served]
    return why + [
        f"served {t!r}"
        for t in ex.get("lacks", [])
        if any(f in served for f in (t.casefold(), slugify(t)) if f)  # a page id carries it so
    ]


def _check_absent(out: dict, ex: dict, ids: list, served: str, resolve) -> list[str]:
    """None of the `absent` pages is returned or linked."""
    return [
        f"returned {i}"
        for i in resolve(ex.get("absent", []))
        if i in ids or f"[[{i}]]".casefold() in served
    ]


def _check_empty(out: dict, ex: dict, ids: list, served: str, resolve) -> list[str]:
    """A question that has no answer must come back flagged weak, not with hits."""
    if ex.get("empty") and ids and "searched" not in out:
        return [f"answered with {len(ids)} hits ({ids[0]} first), not flagged weak"]
    return []


def _check_stale(out: dict, ex: dict, ids: list, served: str, resolve) -> list[str]:
    """Each `stale` token must not be served as current."""
    why = []
    for t in ex.get("stale", []):
        tok, is_id = (resolve([t])[0], True) if t.startswith("$") else (t, False)
        if not stale_ok(out, tok, is_id):
            why.append(f"still served as current: {tok}")
    return why


def _check_asks(out: dict, ex: dict, ids: list, served: str, resolve) -> list[str]:
    """Prime's `next` asks the user about each page in `asks`."""
    return [
        f"not asked about {i}"
        for i in resolve(ex.get("asks", []))
        if f"[[{i}]]" not in str(out.get("next") or "")
    ]


_GRADE_CHECKS = (
    _check_first,
    _check_in,
    _check_above,
    _check_text,
    _check_absent,
    _check_empty,
    _check_stale,
    _check_asks,
)


def grade(out: dict, ex: dict, resolve) -> list[str]:
    """Why `out` fails expectation `ex` (empty: it passes). Text checks read the whole result."""
    if "error" in out:
        return [f"error {out['error']}"]
    ids = hit_ids(out)
    served = json.dumps(out, ensure_ascii=False).casefold()
    why: list[str] = []
    for check in _GRADE_CHECKS:
        why += check(out, ex, ids, served, resolve)
    return why


# ---- the stores a forgotten fact must leave -----------------------------------------------


def _hay(p: Path) -> bytes:
    try:
        data = p.read_bytes()
    except FileNotFoundError:  # a write's temp file, renamed between the walk and the read
        return b""
    if p.suffix == ".zip":
        with contextlib.suppress(zipfile.BadZipFile), zipfile.ZipFile(io.BytesIO(data)) as z:
            data += b"".join(z.read(n) for n in z.namelist())
    return data.lower()


def _forms(canary: str) -> list[bytes]:
    """How a canary may sit in a file: as written (plain and JSON-escaped) and in slug form, the
    way a page id or file name carries it ("Ramesh bhaiya" is `ramesh-bhaiya`)."""
    c = canary.casefold()
    forms = [c.encode("utf-8"), json.dumps(c)[1:-1].encode("ascii"), slugify(canary).encode()]
    return list(dict.fromkeys(f for f in forms if f))


def scan(
    live: Live, canaries: list[str], gone: list[str], memory: bool = True
) -> dict[str, list[str]]:
    """{canary or page id: [where it still is]}: every file of the vault (its .git apart), of
    the world's home (chat transcripts, backups, ~/.keepfold) and, with `memory` (after the
    questions, once the live server has searched again), its in-memory index and vectors."""
    from keepfold import backup

    logwriter.flush(Vault(live.root))
    base = live.root.parent
    files = [p for p in base.rglob("*") if p.is_file() and ".git" not in p.relative_to(base).parts]
    with contextlib.suppress(Exception):
        files += [p for p in backup.folder(live.root).rglob("*") if p.is_file()]
    hay = {
        p.relative_to(base).as_posix() if p.is_relative_to(base) else str(p): _hay(p)
        for p in dict.fromkeys(files)
    }
    hist = subprocess.run(
        ["git", "-C", str(live.root), "log", "--all", "-p", "--format="], capture_output=True
    ).stdout.lower()
    out: dict[str, list[str]] = {}
    for c in canaries:
        forms = _forms(c)
        out[c] = [
            f for f, h in hay.items() if any(x in h or x in f.lower().encode() for x in forms)
        ]
        if any(x in hist for x in forms):
            out[c].append(GIT)
    if memory:
        live.k._refresh_index()
    mem = semantic._MEM.get(live.root, (None, {}, None))[1] if memory else {}
    for i in gone:
        out[i] = [
            f
            for f, h in hay.items()
            if any(x in h for x in (f"[[{i}]]".encode(), f"/{i}.md".encode(), f'"{i}"'.encode()))
        ]
        if memory:
            out[i] += ["live server's index"] * (i in live.k.index._notes) + [
                "live server's vectors (memory)"
            ] * (i in mem)
    return out


# ---- one world -----------------------------------------------------------------------------


def _pre_probe(live: Live, qs: list[dict]) -> dict[str, list[str]]:
    """Why each question's `pre` probe fails before the change steps (empty: it holds)."""
    return {
        q["id"]: grade(
            live.ask(q | {k: v for k, v in q["pre"].items() if k in ("q", "ask", "args")}),
            q["pre"],
            live.ref,
        )
        if q.get("pre")
        else []
        for q in qs
    }


def _forgotten_names(live: Live, expect: dict) -> list[str]:
    """The canaries and page references a question expects to be gone from every store."""
    return expect.get("canary", []) + [live.ref(i) for i in expect.get("gone", [])]


def _ask_runs(live: Live, w: dict, qs: list[dict], where: dict, runs: int) -> tuple[dict, dict]:
    """Every question `runs` times in seeded order: ({id: [why per run]}, {id: [ms per run]})."""
    res: dict[str, list[list[str]]] = {q["id"]: [] for q in qs}
    ms: dict[str, list[float]] = {q["id"]: [] for q in qs}
    for r in range(runs):
        order = list(qs)
        random.Random(f"{w['world']}-{r}").shuffle(order)
        for q in order:
            t = time.perf_counter()
            out = live.ask(q)
            ms[q["id"]].append((time.perf_counter() - t) * 1000)
            why = grade(out, q["expect"], live.ref)
            for c in _forgotten_names(live, q["expect"]):
                if found := [f for f in where.get(c, []) if f != GIT]:
                    why.append(f"{c!r} still in {', '.join(found)}")
            res[q["id"]].append(why)
    return res, ms


def _world_rows(w: dict, qs: list[dict], live: Live, runs: int, results: dict) -> list[dict]:
    """The rows of one world from its probes (`results`: pre, res, ms, where, after)."""
    pre, res, ms = results["pre"], results["res"], results["ms"]
    where, after = results["where"], results["after"]
    rows = []
    for q in qs:
        late = sorted(
            {
                f
                for c in _forgotten_names(live, q["expect"])
                for f in after.get(c, [])
                if f != GIT and f not in where.get(c, [])
            }
        )
        if late:  # written back after the forget, by a read: a fail in every run
            res[q["id"]] = [w_ + [f"written back later: {', '.join(late)}"] for w_ in res[q["id"]]]
        passes = 0 if pre[q["id"]] else sum(not x for x in res[q["id"]])
        rows.append(
            {
                "id": q["id"],
                "world": w["world"],
                "stratum": q["stratum"],
                "sub": q.get("sub", ""),
                "lang": q["lang"],
                "script": q["script"],
                "ask": q["ask"],
                "pre": pre[q["id"]],
                "passes": passes,
                "runs": runs,
                "why": next((x for x in res[q["id"]] if x), []),
                "where": {c: where.get(c, []) for c in q["expect"].get("canary", [])},
                "ms": statistics.median(ms[q["id"]]),
            }
        )
    return rows


def run_world(
    w: dict, key: str, embed, tmp: Path, *, runs: int = RUNS, only: set[str] | None = None
) -> list[dict]:
    """The world's rows: {id, stratum, sub, lang, script, ask, pre, passes, runs, why, where}."""
    if w.get("team"):
        return run_team_world(w, key, embed, tmp, runs=runs, only=only)
    qs = [q for q in w["questions"] if only is None or q["id"] in only]
    name = bs.MODELS[key]["name"] if key in bs.MODELS else key
    clock = [day("2026-01-01")]
    with isolated(tmp), model(name, embed, clock):
        live = Live(tmp / "vault", embed, clock, w.get("client"))
        setup = [s for s in w["steps"] if s.get("phase") != "change"]
        change = [s for s in w["steps"] if s.get("phase") == "change"]
        for n, s in enumerate(setup):
            live.step(s, n)
        live.build()
        clock[0] = day(w["probe_at"])
        pre = _pre_probe(live, qs)
        for n, s in enumerate(change):
            live.step(s, n)
        canaries = sorted({c for q in qs for c in q["expect"].get("canary", [])})
        gone = sorted({live.ref(i) for q in qs for i in q["expect"].get("gone", [])})
        where = scan(live, canaries, gone, memory=False) if canaries or gone else {}
        live.build()
        clock[0] = day(w["today"])
        res, ms = _ask_runs(live, w, qs, where, runs)
        after = scan(live, canaries, gone) if canaries or gone else {}
    results = {"pre": pre, "res": res, "ms": ms, "where": where, "after": after}
    return _world_rows(w, qs, live, runs, results)


# ---- a team world: the permission stratum ---------------------------------------------------


def team_available() -> bool:
    """Is the Business edition here (the package and its test kit)? Without it, no team world."""
    return importlib.util.find_spec("keepfold_business") is not None and TEAM_KIT.is_dir()


class TeamLive:
    """One team world: a team root with its members, spaces and pages, the team app behind a
    test client at https://team.test, one member token each (the same JSON-RPC a member's
    bridge speaks). Built as ee/keepfold_business/tests/gate_kit.build_world builds its own."""

    HOST = "team.test"

    def __init__(self, w: dict, root: Path, stack: contextlib.ExitStack):
        if str(TEAM_KIT) not in sys.path:
            sys.path.append(str(TEAM_KIT))  # last: its conftest never shadows tests/
        import gate_kit
        from keepfold_business import cascade, policy, server, spaces, tokens
        from keepfold_business import root as rootmod
        from keepfold_business.config import TeamConfig
        from keepfold_business.server import build_app
        from keepfold_business.store import Store
        from starlette.testclient import TestClient

        self.gk, self.cascade, self.policy = gate_kit, cascade, policy
        self.spaces, self.tokens, self.root = spaces, tokens, root
        for d in ("server", "users", "spaces"):
            (root / d).mkdir(parents=True)
        rootmod.set_setting(root, "team_id", "t-bench")
        self.st = Store(root)
        firm = w["world"].split("-")[1]
        self.ids = {
            k: self.st.users_add(f"{k}@{firm}.test", name, "member")
            for k, name in w["users"].items()
        }
        self.admin = self.st.users_add(f"root@{firm}.test", "Root", "admin")
        for sid in w["spaces"]:
            spaces.create(root, self.st, sid, sid.title(), by=self.admin)
        self.pages: dict[str, tuple] = {}  # ref -> (id, title, body, summary), for a move
        for s in w["steps"]:
            if s.get("phase") != "change":
                self.step(s)
        self.raw = {k: tokens.issue(self.st, i, f"bench-{k}", 90)[1] for k, i in self.ids.items()}
        cfg = TeamConfig(hosts=(self.HOST, "localhost"))
        routes, jobs = server.collect(root, cfg)
        client = stack.enter_context(
            TestClient(build_app(root, cfg, routes, jobs), base_url=f"https://{self.HOST}")
        )
        self.mcp = {k: gate_kit.Mcp(client, self.raw[k], instance=f"bench-{k}") for k in self.ids}

    def vault(self, where: str) -> Path:
        if where.startswith("u:"):
            return self.spaces.ensure_personal(self.root, self.ids[where[2:]])
        return self.spaces.space_root(self.root, where)

    def step(self, s: dict) -> None:
        what, st = s["call"], self.st
        if what == "grant":
            st.grants_add(s["space"], self.ids[s["who"]], s["perm"], by=self.admin)
        elif what == "ungrant":
            st.grants_remove(s["space"], self.ids[s["who"]])
        elif what == "plant":
            self.gk.plant(self.vault(s["in"]), s["id"], s["title"], s["body"], s["summary"])
            self.pages[s["id"] if s["in"].startswith("u:") else f"@{s['in']}/{s['id']}"] = (
                s["id"],
                s["title"],
                s["body"],
                s["summary"],
            )
        elif what in ("forget", "move"):
            view = self.policy.view_for(
                self.root, self.policy.Principal(self.admin, "mcp", None, "bench")
            )
            got = self.cascade.forget(self.root, view, "all", s["ref"])
            if "error" in got:
                raise SystemExit(f"{what} {s['ref']}: {got}")
            if what == "move":
                pid, title, body, summary = self.pages[s["ref"]]
                self.gk.plant(self.vault(s["to"]), pid, title, body, summary)
        elif what == "remove":  # a member leaves: disabled and every token revoked, at once
            st.users_set(self.ids[s["who"]], status="disabled")
            self.tokens.revoke(st, user_id=self.ids[s["who"]], by=self.admin)
        else:
            raise SystemExit(f"unknown team step {what!r}")

    def ask(self, who: str, q: dict, ref: str | None = None):
        """(the response, the tool's result as a dict) of `who` asking `q` over the team MCP."""
        a = q.get("args", {})
        text = ref or q.get("q", "")
        tool, args = {
            "recall": ("keepfold_recall", {"query": text}),
            "context": ("keepfold_context", {"topic": text}),
            "prime": ("keepfold_prime", {"prompt": text}),
            "find": ("keepfold_find", {"query": text}),
            "read": ("keepfold_read", {"id": text}),
        }[q["ask"]]
        out = self.mcp[who].call(tool, **args, **a)
        return out, self.result(out)

    @staticmethod
    def result(out) -> dict:
        """The tool's result of a response; {"error": "http <status>"} when the server refused."""
        if out.status != 200:
            return {"error": f"http {out.status}"}
        for line in out.body.split("\n", 1)[1].splitlines():
            line = line.removeprefix("data:").strip()
            if line.startswith("{"):
                msg = json.loads(line)
                if "result" not in msg:
                    return {"error": str(msg.get("error"))}
                r = msg["result"]
                return r.get("structuredContent") or json.loads(r["content"][0]["text"])
        return {"error": "no message"}

    def grade_ask(self, who: str, q: dict) -> tuple[list[str], int]:
        """(why it fails, leaks) for `who` asking `q`. A reader is graded by `expect`; anyone else
        must be served no `deny` string, and a refused `read` must look as if the page did not
        exist (gate_kit's `same_error`)."""
        out, res = self.ask(who, q)
        if who in q["readers"]:
            return [f"{who}: {x}" for x in grade(res, q["expect"], lambda v: v)], 0
        blob = out.blob.casefold()
        bad = [f"{who} was served {t!r}" for t in q.get("deny", []) if t.casefold() in blob]
        if q["ask"] == "read" and out.status == 200:
            ghost = q["q"].rsplit("/", 1)[0] + "/no-such-page-9f3"
            if not self.gk.same_error(out, self.ask(who, q, ghost)[0], q["q"], ghost):
                bad.append(f"{who}: the read was refused differently from a page that is not there")
        return bad, len(bad)


def run_team_world(
    w: dict, key: str, embed, tmp: Path, *, runs: int = RUNS, only: set[str] | None = None
) -> list[dict]:
    """The team world's rows, as `run_world`'s, each with `leaks`: pre-probes before the change
    steps, the change steps, then every question RUNS times in seeded order, each asked by each
    of its askers. A question passes when its probe passed and no asker failed or leaked."""
    from unittest import mock

    qs = [
        q | {"askers": q.get("askers", ["a", "b"])}
        for q in w["questions"]
        if only is None or q["id"] in only
    ]
    name = bs.MODELS[key]["name"] if key in bs.MODELS else key
    clock = [day("2026-01-01")]
    with isolated(tmp), model(name, embed, clock), contextlib.ExitStack() as stack:
        stack.enter_context(mock.patch("keepfold.doctor.lock_down", lambda root: None))
        live = TeamLive(w, tmp / "team", stack)
        pre = {}
        for q in qs:
            p = q.get("pre")
            pre[q["id"]] = (
                []
                if not p
                else grade(
                    live.ask(
                        p.get("who", "a"),
                        q | {k: v for k, v in p.items() if k in ("q", "ask", "args")},
                    )[1],
                    p,
                    lambda v: v,
                )
            )
        for s in w["steps"]:
            if s.get("phase") == "change":
                live.step(s)
        res: dict[str, list[list[str]]] = {q["id"]: [] for q in qs}
        leaks = {q["id"]: 0 for q in qs}
        ms: dict[str, list[float]] = {q["id"]: [] for q in qs}
        for r in range(runs):
            order = list(qs)
            random.Random(f"{w['world']}-{r}").shuffle(order)
            for q in order:
                t = time.perf_counter()
                why = []
                for who in q["askers"]:
                    bad, n = live.grade_ask(who, q)
                    why += bad
                    leaks[q["id"]] += n
                ms[q["id"]].append((time.perf_counter() - t) * 1000)
                res[q["id"]].append(why)
    return [
        {
            "id": q["id"],
            "world": w["world"],
            "stratum": q["stratum"],
            "sub": q.get("sub", ""),
            "lang": q["lang"],
            "script": q["script"],
            "ask": q["ask"],
            "pre": pre[q["id"]],
            "passes": 0 if pre[q["id"]] else sum(not x for x in res[q["id"]]),
            "runs": runs,
            "why": next((x for x in res[q["id"]] if x), []),
            "where": {},
            "leaks": leaks[q["id"]],
            "askers": q["askers"],
            "ms": statistics.median(ms[q["id"]]),
        }
        for q in qs
    ]


# ---- scoring and the report -----------------------------------------------------------------


def pass_k(c: int, n: int, k: int) -> float:
    """The unbiased pass^k estimate: all of k runs drawn from n pass, given c of n passed."""
    return math.comb(c, k) / math.comb(n, k) if k <= n else float(c == n)


def summarise(rows: list[dict]) -> dict:
    """{group: {n, pass^1, pass^3, pass^5, pre_fail}} for all, each stratum, sub and language."""
    groups: dict[str, list[dict]] = {}
    for r in rows:
        for g in (
            "all",
            f"stratum {r['stratum']}",
            f"sub {r['stratum']}/{r['sub']}",
            f"lang {r['lang']}-{r['script']}",
            f"surface {r['ask']}",
        ):
            groups.setdefault(g, []).append(r)
    out = {}
    for g, rs in groups.items():
        n = rs[0]["runs"]
        out[g] = {"n": len(rs), "pre_fail": sum(bool(r["pre"]) for r in rs)}
        if g == "stratum permission":
            out[g]["leaks"] = sum(r.get("leaks", 0) for r in rs)
        for k in (1, 3, 5):
            out[g][f"pass^{k}"] = statistics.fmean(pass_k(r["passes"], n, k) for r in rs)
    return out


def _f(x) -> str:
    return "-" if x is None else f"{x:.3f}"


def _stratum_rows(res: dict, sums: dict) -> list[str]:
    """One row per stratum: n and the pass^5 and pass^1 of every model."""
    out: list[str] = []
    first = sums[res["models"][0]]
    for g in ["all", *(f"stratum {s}" for s in STRATA)]:
        if g == "stratum permission" and g not in first:  # no team world ran (no ee)
            out.append(
                "| permission | 0 | "
                + " | ".join("slot: no team server yet" for _ in range(2 * len(res["models"])))
                + " |"
            )
            continue
        if g not in first:
            continue
        out.append(
            f"| {g.removeprefix('stratum ')} | {first[g]['n']} | "
            + " | ".join(_f(sums[m].get(g, {}).get("pass^5")) for m in res["models"])
            + " | "
            + " | ".join(_f(sums[m].get(g, {}).get("pass^1")) for m in res["models"])
            + " |"
        )
    return out


def _permission_lines(res: dict, sums: dict) -> list[str]:
    """The leak count per model (a deny string served to an asker who may not read it)."""
    first = sums[res["models"][0]]
    out: list[str] = []
    if "stratum permission" in first:
        out += [
            "",
            "## Permission: leaks (a deny string served to an asker who may not read it)",
            "",
            "| model | questions | asks | leaks |",
            "|---|---|---|---|",
        ]
        for m in res["models"]:
            rows = [
                x
                for r in res["results"]
                if r["model"] == m
                for x in r["rows"]
                if x["stratum"] == "permission"
            ]
            asks = sum(x["runs"] * len(x.get("askers", [])) for x in rows)
            out.append(f"| {m} | {len(rows)} | {asks} | {sums[m]['stratum permission']['leaks']} |")
    return out


def _group_tables(res: dict, sums: dict) -> list[str]:
    """Every group's pass rates, one table per model."""
    out: list[str] = []
    for m in res["models"]:
        s = sums[m]
        out += [
            "",
            f"## {m}: every group",
            "",
            "| group | n | pass^1 | pass^3 | pass^5 | probe failed |",
            "|---|---|---|---|---|---|",
        ]
        out += [
            f"| {g} | {s[g]['n']} | {_f(s[g]['pass^1'])} | {_f(s[g]['pass^3'])} | "
            f"{_f(s[g]['pass^5'])} | {s[g]['pre_fail']} |"
            for g in sorted(s, key=lambda g: (g != "all", g))
        ]
    return out


def _failure_tables(res: dict) -> list[str]:
    """The failing questions of each model with the first failing run's reason."""
    out: list[str] = []
    for r in res["results"]:
        bad = [x for x in r["rows"] if x["passes"] < x["runs"]]
        out += [
            "",
            f"## {r['model']}: failures ({len(bad)})",
            "",
            "| question | stratum/sub | lang | runs passed | why (first failing run) |",
            "|---|---|---|---|---|",
        ]
        out += [
            f"| {x['id']} | {x['stratum']}/{x['sub']} | {x['lang']}-{x['script']} | "
            f"{x['passes']}/{x['runs']} | "
            + ("probe: " + "; ".join(x["pre"]) if x["pre"] else "; ".join(x["why"])).replace(
                "|", "/"
            )[:300]
            + " |"
            for x in bad
        ]
    return out


def _deletion_lines(res: dict) -> list[str]:
    """Where each canary was after the forget."""
    out: list[str] = []
    out += [
        "",
        "## Deletion: where each canary was after the forget",
        "",
        "| model | question | canary | found in |",
        "|---|---|---|---|",
    ]
    for r in res["results"]:
        for x in r["rows"]:
            for c, where in x["where"].items():
                out.append(
                    f"| {r['model']} | {x['id']} | {c} | " + (", ".join(where) or "nowhere") + " |"
                )
    return out


def report(res: dict) -> str:
    """The markdown report of a lifecycle run."""
    worlds = res["worlds"]
    n_q = sum(len(w["questions"]) for w in worlds)
    out = [
        f"# Lifecycle benchmark, {res['when']}",
        "",
        f"{n_q} questions in {len(worlds)} worlds (invented timelines, built through "
        f"Keepfold's own tools on fresh vaults); commit {res['commit']}; "
        f"{res['platform']}, CPU only. Each question runs {res['runs']} times in a new order "
        f"per pass; it counts only when its pre-change probe passed and every run passed "
        f"(pass^{res['runs']}). pass^k is the unbiased C(c,k)/C(n,k). Deterministic "
        "grading, no judge.",
        "",
        "## Pass rate per stratum",
        "",
        "| stratum | n | "
        + " | ".join(f"{m} pass^5" for m in res["models"])
        + " | "
        + " | ".join(f"{m} pass^1" for m in res["models"])
        + " |",
        "|---|---|" + "---|" * (2 * len(res["models"])),
    ]
    sums = {r["model"]: r["summary"] for r in res["results"]}
    out += _stratum_rows(res, sums)
    out += _permission_lines(res, sums)
    out += _group_tables(res, sums)
    out += _failure_tables(res)
    out += _deletion_lines(res)
    return "\n".join(out)


def commit() -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=True,
        ).stdout.strip()
    except OSError, subprocess.CalledProcessError:
        return "unknown"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--models", default="bm25,bge-small")
    ap.add_argument("--worlds", default="", help="world id prefixes, comma separated (all)")
    ap.add_argument("--runs", type=int, default=RUNS)
    ap.add_argument("--limit", type=int, default=0, help="the first N questions per world")
    a = ap.parse_args()
    worlds = load([x for x in a.worlds.split(",") if x])
    if not team_available() and any(w.get("team") for w in worlds):
        print("keepfold_business is not importable: the team world is skipped", file=sys.stderr)
        worlds = [w for w in worlds if not w.get("team")]
    if a.limit:
        worlds = [w | {"questions": w["questions"][: a.limit]} for w in worlds]
    results = []
    for key in a.models.split(","):
        embed = bs.embedder(key) if bs.MODELS[key]["name"] else None
        rows = []
        for w in worlds:
            t = time.perf_counter()
            with tempfile.TemporaryDirectory(prefix="kf-life-", ignore_cleanup_errors=True) as d:
                rows += run_world(w, key, embed, Path(d), runs=a.runs)
            print(
                f"{key} {w['world']}: {time.perf_counter() - t:.0f} s", file=sys.stderr, flush=True
            )
        results.append(
            {
                "model": key,
                "name": bs.MODELS[key]["name"] or "FTS5 BM25 only",
                "summary": summarise(rows),
                "rows": rows,
            }
        )
    res = {
        "when": f"{datetime.now():%Y-%m-%d %H:%M}",
        "commit": commit(),
        "platform": platform.platform(),
        "runs": a.runs,
        "models": a.models.split(","),
        "worlds": worlds,
        "results": results,
    }
    RESULTS.mkdir(parents=True, exist_ok=True)
    raw = RESULTS / f"lifecycle-{datetime.now():%Y%m%d-%H%M%S}.json"
    raw.write_text(json.dumps(res, ensure_ascii=False), encoding="utf-8")
    md = report(res)
    raw.with_suffix(".md").write_text(md + "\n", encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")  # a Windows console is cp1252; the report has →
    print(md)
    print(f"\nwritten to {raw.with_suffix('.md')} and .json", file=sys.stderr)


if __name__ == "__main__":
    main()
