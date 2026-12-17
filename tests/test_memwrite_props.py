"""memwrite (R81 T2): properties of the writer over generated record lists, on a temp vault.

A write goes through a session and a git commit, so an example costs seconds, not milliseconds:
each vault here is a plain copy of vault_mini (no git) and each property draws 10 to 15 examples.
The reader's own properties (300 examples) are tests/test_memrec_props.py."""

from __future__ import annotations

import contextlib
import json
import shutil
import string
from datetime import date
from pathlib import Path

import pytest
from conftest import FIXTURES, events
from hypothesis import HealthCheck, Phase, given, settings
from hypothesis import strategies as st

from keepfold import claims, memrec, memwrite
from keepfold.browse import privacy
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

# no shrinking: an example costs seconds, and the printed failing case is already small
SLOW = {
    "deadline": None,
    "suppress_health_check": list(HealthCheck),
    "phases": (Phase.explicit, Phase.reuse, Phase.generate),
}
PROP = settings(max_examples=12, **SLOW)
SEED = (
    "\n## Past\n- Asha ate fish (until 2026-01-01) ^c-aaaaa\n\n"
    "## Not me\n- Asha hates tea (rejected 2026-01-02)\n"
)

words = st.sampled_from(
    [
        "tea",
        "coffee",
        "Pune",
        "Kochi",
        "violin",
        "cat",
        "exam",
        "chess",
        "Asha",
        "likes",
        "lives",
        "plays",
        "hates",
        "fish",
    ]
)
texts = st.lists(words, min_size=2, max_size=5).map(" ".join)
# chat_import cannot stamp a turn in the year 3000, so the days stop at 2100
days = st.dates(min_value=date(2020, 1, 1), max_value=date(2100, 1, 1)).map(lambda d: d.isoformat())
turn = st.builds(memrec.Turn, st.sampled_from(["user", "assistant"]), texts, st.none() | days)


@st.composite
def records(draw, n=(0, 6)) -> list[memrec.Record]:
    """Records of every kind and status, unique source ids, texts that may collide."""
    out = []
    for i in range(draw(st.integers(*n))):
        kind = draw(st.sampled_from(["claim"] * 4 + ["page", "playbook", "chat", "person", "link"]))
        out.append(
            memrec.Record(
                kind=kind,
                source_tool="mem0",
                source_id=f"id-{i}",
                origin="ai",
                text=draw(texts) if kind not in ("chat", "link") else "",
                title=draw(texts) if kind in ("page", "playbook") else "",
                turns=tuple(draw(st.lists(turn, min_size=1, max_size=3))) if kind == "chat" else (),
                links=(memrec.Link("x"),) if kind == "link" else (),
                status=draw(st.sampled_from(["live", "live", "past", "held", "deleted"])),
                time_source=draw(st.sampled_from(memrec.TIME_SOURCES)),
                valid_from=draw(st.none() | days),
                valid_to=draw(st.none() | days),
                source_time=draw(st.none() | days),
                supersedes=draw(st.sampled_from(["", "id-0", f"id-{i}", "id-1"])),
                kind_hint=draw(st.sampled_from(memrec.KIND_HINTS)),
                inference=draw(st.booleans()),
                tier_hint=draw(st.sampled_from(memrec.TIERS)),
            )
        )
    return out


def vault(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("v") / "vault"
    shutil.copytree(FIXTURES / "vault_mini", root)
    p = root / "me" / "profile.md"
    p.write_text(p.read_text("utf-8") + SEED, "utf-8")
    return root


def go(root, recs, **kw) -> memwrite.Result:
    return memwrite.run(
        Vault(root), "mem0", yes=True, records=iter(recs), settings=privacy.Settings(), **kw
    )


def state(root: Path) -> dict:
    v = Vault(root)
    return {
        "rows": [(r["page"], r["text"], r["status"]) for r in claims.rows(v)],
        "pages": sorted((k, p.stem) for k in ("resource", "note") for p in v.note_paths(k)),
    }


def rows(root: Path) -> list[dict]:
    """Every claim row, any status (the line number aside: a dropped line may leave a blank)."""
    return [{k: v for k, v in r.items() if k != "line_no"} for r in claims.rows(Vault(root))]


def files(root: Path) -> dict[str, bytes]:
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in root.rglob("*")
        if p.is_file() and ".git/" not in p.as_posix()
    }


def kinds(root: Path) -> list[str]:
    return sorted(e["kind"] for e in events(root) if e["kind"] in ("change", "log"))


def ledger(root: Path) -> list[tuple]:
    p = root / ".keepfold" / "imports" / "mem0.jsonl"
    rows = [json.loads(x) for x in p.read_text("utf-8").splitlines()] if p.is_file() else []
    return sorted((r["source_id"], r["sha"], r["status"], r.get("reason", "")) for r in rows)


@PROP
@given(records(), st.data())
def test_import_then_undo_leaves_every_claim_row_as_it_was(tmp_path_factory, recs, data):
    root = vault(tmp_path_factory)
    before, pages = rows(root), state(root)["pages"]
    inbox = (root / "inbox.md").read_text("utf-8")
    r = go(root, recs)
    if r.landed:
        memwrite.undo_batch(Vault(root), r.batch)
    assert rows(root) == before  # every status, `not_me` and `past` included
    assert state(root)["pages"] == pages
    assert (root / "inbox.md").read_text("utf-8") == inbox


@PROP
@given(records())
def test_running_twice_equals_running_once(tmp_path_factory, recs):
    root = vault(tmp_path_factory)
    go(root, recs)
    before, n = files(root), len(events(root))
    again = go(root, recs)
    assert again.landed == 0
    assert files(root) == before and len(events(root)) == n


CRASH = st.sampled_from(
    ["Ledger.flush", "Writer.done", "Writer.finish_past", "Writer.log_add", "Writer._chat_event"]
)


@PROP
@given(records(), CRASH, st.integers(1, 4))
def test_a_crash_after_any_item_then_a_rerun_equals_one_clean_run(
    tmp_path_factory, monkeypatch, recs, where, k
):
    clean = vault(tmp_path_factory)
    go(clean, recs)
    root = vault(tmp_path_factory)
    cls, name = where.split(".")
    real, calls = getattr(getattr(memwrite, cls), name), []

    def crash(*a, **kw):
        calls.append(1)
        if len(calls) >= k:  # from the k-th call on, as a dead process stays dead
            raise RuntimeError("crash")
        return real(*a, **kw)

    with monkeypatch.context() as m:
        m.setattr(getattr(memwrite, cls), name, crash)
        with contextlib.suppress(RuntimeError):
            go(root, recs)
    go(root, recs)  # the resumed run
    assert state(root) == state(clean)
    assert ledger(root) == ledger(clean)
    assert kinds(root) == kinds(clean)  # nothing landed twice, nothing missing


@PROP
@given(records())
def test_a_past_record_never_lands_live_and_a_deleted_one_never_lands(tmp_path_factory, recs):
    root = vault(tmp_path_factory)
    uniq = [
        memrec.Record(
            **{
                **{f: getattr(r, f) for f in memrec.Record.__dataclass_fields__},
                "text": f"{r.text} #{i}" if r.text else "",
            }
        )
        for i, r in enumerate(recs)
    ]
    go(root, uniq)
    live = {claims.bare(r["text"]): r["status"] for r in claims.rows(Vault(root))}
    for r in uniq:
        if r.kind != "claim" or not r.text:
            continue
        got = live.get(claims.bare(" ".join(r.text.split())))
        if r.status == "past":
            assert got in (None, "past")
        elif r.status == "deleted":
            assert got is None


@PROP
@given(records())
def test_every_item_is_counted_once_and_exit_one_means_nothing_landed(tmp_path_factory, recs):
    root = vault(tmp_path_factory)
    r = go(root, recs)
    assert r.read == len(recs)
    assert r.landed + r.already + r.duplicate + sum(r.skipped.values()) + len(r.failed) == len(
        recs
    ), r
    assert (r.exit_code == 1) <= (r.landed == 0)
    assert not r.failed


SECRETS = st.one_of(
    st.text(alphabet=string.ascii_uppercase + string.digits, min_size=16, max_size=16).map(
        "AKIA{}".format
    ),
    st.text(alphabet=string.ascii_letters + string.digits, min_size=24, max_size=30).map(
        "sk-{}".format
    ),
    st.text(alphabet=string.ascii_letters + string.digits, min_size=24, max_size=30).map(
        "ghp_{}".format
    ),
)


@PROP
@given(SECRETS, st.sampled_from(["claim", "page", "playbook"]), st.integers(0, 2))
def test_a_generated_secret_never_reaches_a_vault_file(tmp_path_factory, secret, kind, where):
    root = vault(tmp_path_factory)
    f = [f"the key is {secret} ok", f"t {secret}", f"a-{secret}"]
    go(
        root,
        [
            memrec.Record(
                kind=kind,
                source_tool="mem0",
                text=f[0],
                title=f[1],
                source_id=f[2],
                tags=(f[where],),
                category=f[1],
                note=f[0],
                extra={"k": f[0]},
            )
        ],
    )
    for p in files(root).items():
        assert secret.encode() not in p[1], p[0]


@PROP
@given(
    st.lists(
        st.text(alphabet="0123456789ABCDEFGHJKMNPQRSTVWXYZ", min_size=26, max_size=26),
        min_size=1,
        max_size=4,
        unique=True,
    ),
    days,
)
def test_no_input_value_becomes_an_event_id_ts_or_day(tmp_path_factory, ids, day):
    root = vault(tmp_path_factory)
    recs = [
        memrec.Record(
            kind="claim",
            source_tool="mem0",
            source_id=i,
            text=f"Asha lives {n}",
            extra={"id": i, "ts": day, "day": day},
            source_time=day,
            time_source="created",
        )
        for n, i in enumerate(ids)
    ]
    go(root, recs)
    for e in events(root):
        assert e["id"] not in ids and e["session"] not in ids
        assert not any(i in json.dumps(e) for i in ids)  # a source id is ledger text only
        assert not (e["day"] == day and day < "2026-01-01")  # the server stamps its own day


@settings(max_examples=15, **SLOW)
@given(
    st.lists(
        st.tuples(st.sampled_from(["a", "b", "c", "d"]), st.sampled_from(["a", "b", "c", "d", ""])),
        min_size=2,
        max_size=8,
    )
)
def test_a_supersedes_cycle_terminates(tmp_path_factory, edges):
    root = vault(tmp_path_factory)
    recs = [
        memrec.Record(
            kind="claim",
            source_tool="mem0",
            source_id=f"{s}{i}",
            text=f"Asha item {s} {i}",
            supersedes=f"{t}{i}" if t else "",
        )
        for i, (s, t) in enumerate(edges)
    ]
    assert go(root, recs).landed == len(recs)


def test_two_held_records_with_one_text_run_twice_land_once(tmp_path_factory):
    """Pinned from a Hypothesis counterexample: id-1 and id-2 say the same line, to different
    pages, both held. Run one lands id-1 and counts id-2 a duplicate (no ledger row); run two
    must not land id-2 now that id-1's line sits in Review."""
    root = vault(tmp_path_factory)
    recs = [
        memrec.Record(
            kind="claim",
            source_tool="mem0",
            source_id=f"id-{i}",
            origin="ai",
            text="chess violin violin",
            inference=True,
            kind_hint=hint,
        )
        for i, hint in ((1, "episode"), (2, "goal"))
    ]
    assert go(root, recs).landed == 1
    before, n = files(root), len(events(root))
    again = go(root, recs)
    assert again.landed == 0
    assert files(root) == before and len(events(root)) == n
