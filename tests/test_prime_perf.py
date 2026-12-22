"""`prime.assemble.core` at 50k events with the memo warm, as the warm hook calls it (the log's view
read afresh each call), against the same calls with the memo off."""

import json
import statistics
import time
from datetime import UTC, datetime

import pytest

from keepfold import loop_eval, prime
from keepfold.events import EventLog

pytestmark = pytest.mark.usefixtures("home")


def _pad(root, n_files=500, per=100):
    """`n_files` session files over 10 months, `per` touch events each, as other processes left
    them."""
    for f in range(n_files):
        d = root / "events" / "2026" / f"{f % 10 + 1:02d}"
        d.mkdir(parents=True, exist_ok=True)
        (d / f"s_{f:026d}.jsonl").write_text(
            "".join(
                json.dumps(
                    {
                        "id": f"01JD{f * per + i:022d}",
                        "ts": "2026-10-13T13:00:00Z",
                        "day": "2026-10-13",
                        "session": "cli",
                        "kind": "log",
                        "source": "external",
                        "schema": 1,
                        "payload": {"kind": "touch", "topic": f"t{(f * per + i) % 300}"},
                    }
                )
                + "\n"
                for i in range(per)
            ),
            encoding="utf-8",
        )


def _median_ms(fn, prompts):
    times = []
    for p in prompts:
        t = time.perf_counter()
        fn(p)
        times.append(time.perf_counter() - t)
    return statistics.median(times) * 1000


@pytest.mark.slow
@pytest.mark.perf
def test_core_at_50k_events_with_the_memo_warm(tmp_path, monkeypatch, capsys):
    v = loop_eval._build_prime_vault(tmp_path / "v", loop_eval.load("prime.json"), True)
    _pad(v.root)
    log, now = EventLog(v), datetime.now(UTC)
    assert len(list(log.iter_events())) >= 50_000

    def call(prompt):
        return prime.core(v, prompt, list(log.iter_events()), now, client=loop_eval.CLIENT)

    prompts = list(dict.fromkeys(loop_eval.PRIME_PROMPTS))
    call("warm")
    on = _median_ms(call, prompts + prompts[:1])
    monkeypatch.setattr(prime, "MEMO", False)
    off = _median_ms(call, prompts[:5])
    with capsys.disabled():
        print(
            f"\nprime.core at 50k events, view read each call: memo warm {on:.0f} ms, "
            f"memo off {off:.0f} ms (medians of {len(prompts) + 1} and 5)"
        )
    # 94 ms warm and 399 off on the owner's PC with other workers running (29 Nov)
    assert on < 250


@pytest.mark.slow
@pytest.mark.perf
def test_core_on_a_vault_the_night_has_loaded(tmp_path, capsys):
    """The memo warm at 50k events on a vault with 300 chats, 300 of them filed by the night
    into 3 hubs: the time stays in the same band and the blocks stay within the budget."""
    from conftest import note

    from keepfold.night import record

    v = loop_eval._build_prime_vault(tmp_path / "v", loop_eval.load("prime.json"), True)
    for h in ("night-a", "night-b", "night-c"):
        note(
            v.root,
            f"notes/{h}.md",
            f'title: "{h}"\nkind: note\ntags: ["topic"]\nrelated: []\n',
            f"# {h}\n\nHand text.\n",
        )
    ids = [f"chat-2026-10-13-{i:03d}" for i in range(300)]
    for i in ids:
        note(
            v.root,
            f"resources/{i}.md",
            f'title: "Chat {i}"\nkind: resource\n',
            f"# Chat {i}\n\nTimeline: [[2026-10-01]] · Source: Claude · Date: 2026-10-13\n\n"
            "**Me:** a question about graphs\n",
        )
    done = record.file(v, "file", [(i, [f"night-{'abc'[n % 3]}"]) for n, i in enumerate(ids)])
    assert done["done"] == 300
    _pad(v.root)
    log, now = EventLog(v), datetime.now(UTC)

    def call(prompt):
        return prime.core(v, prompt, list(log.iter_events()), now, client=loop_eval.CLIENT)

    prompts = list(dict.fromkeys(loop_eval.PRIME_PROMPTS))
    call("warm")
    on = _median_ms(call, prompts)
    parts, left = call(prompts[0])
    with capsys.disabled():
        print(
            f"\nprime.core on the night-loaded vault, memo warm: {on:.0f} ms "
            f"(median of {len(prompts)}), {left[0]} chars of budget left"
        )
    assert left[0] >= 0 and not any("chat-2026" in p for p in parts)  # no chat id is served
    assert on < 250


# ---- T5 gates: keepfold_prime and keepfold_find after an append -----------------------


def _synthetic(root, total: int, seed: int = 7):
    """The prime fixture vault plus `total` events over 730 days and 300 concepts in the probe's
    mix of kinds (touch, ask, grade, taught, chat_saved, change with claim tiers, open): the log
    of a long-used vault, so every fold on the prime path has real work."""
    import random
    import shutil
    from datetime import timedelta

    from keepfold import claims

    v = loop_eval._build_prime_vault(root, loop_eval.load("prime.json"), True)
    shutil.rmtree(root / "events", ignore_errors=True)
    rnd, cids = random.Random(seed), sorted({r["id"] for r in claims.rows(v)})
    start = datetime(2024, 12, 2, tzinfo=UTC)
    mix = (
        [("log", "touch")] * 47
        + [("ask", None)] * 12
        + [("grade", None)] * 12
        + [("log", "chat_saved")] * 10
        + [("log", "change")] * 12
        + [("log", "taught")] * 3
        + [("open", None)] * 4
    )
    files: dict[str, list[bytes]] = {}
    for i in range(total):
        t = start + timedelta(seconds=i * (730 * 86400) // total)
        kind, pk = rnd.choice(mix)
        e = {
            "id": f"01JD{i:022d}",
            "key": f"01JD{i:022d}",
            "ts": t.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "day": t.date().isoformat(),
            "session": "cli",
            "kind": kind,
            "source": "self",
            "schema": 1,
        }
        if kind in ("ask", "grade"):
            e["object"] = f"concept:c{rnd.randrange(300)}"
            e["verdict"] = rnd.choice(["correct", "correct", "partial", "wrong"])
        if kind == "ask":
            e["question"] = f"question {i}?"
        if kind == "open":
            e["payload"] = {"client": rnd.choice(["Claude", "Gemini", "codex-mcp-client"])}
        elif pk == "change":
            e["kind"] = "change"
            e["payload"] = {
                "change": (
                    {"id": "preferences", "kind": "me", "tier": "agent", "claim": rnd.choice(cids)}
                    if rnd.random() < 0.3
                    else {
                        "id": f"page-{rnd.randrange(400)}",
                        "kind": "note",
                        "tool": "add",
                        "op": "create",
                    }
                )
            }
        elif pk:
            e["payload"] = {"kind": pk, "text": "x" * 60}
            if pk == "touch":
                e["payload"]["ids"] = [f"page-{rnd.randrange(400)}"]
        files.setdefault(f"{t:%Y}/{t:%m}", []).append(
            (json.dumps(e, separators=(",", ":")) + "\n").encode()
        )
    for month, lines in files.items():
        p = root / "events" / month / "cli.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"".join(lines))
    return v


def _p95(times: list[float]) -> float:
    return sorted(times)[min(len(times) - 1, int(len(times) * 0.95))] * 1000


def _after_an_append(v, call, rounds: int = 20) -> list[float]:
    """Seconds of `call(n)` for each of `rounds` calls, each after another process appended a
    `touch` (a chat turn's log): the first two calls only warm the process. The touch is stamped
    now, as a real one is: a stamp in the future would sort after the server's own `retrieval`
    events and make each of them re-index the log."""
    log, out = EventLog(v), []
    for n in range(rounds + 2):
        log.append(
            session="cli",
            kind="log",
            source="external",
            now=datetime.now(UTC),
            fields={"payload": {"kind": "touch", "ids": ["page-1"]}},
        )
        t = time.perf_counter()
        call(n)
        out.append(time.perf_counter() - t)
    return out[2:]


@pytest.mark.slow
@pytest.mark.perf
def test_full_prime_after_an_append_at_10k(tmp_path, capsys):
    """T5 gate: a full keepfold_prime after an append at 10k events, p95 under 250 ms (
    takes it to 200). Not under -n: the box's load is in the number."""
    from keepfold.mcp_server import Keepfold

    v = _synthetic(tmp_path / "v", 10_000)
    k = Keepfold(v)
    k.over_mcp, k.sessions.client = True, loop_eval.CLIENT
    prompts = list(dict.fromkeys(loop_eval.PRIME_PROMPTS))
    times = _after_an_append(v, lambda n: k.keepfold_prime(prompts[n % len(prompts)]))
    with capsys.disabled():
        print(
            f"\nfull keepfold_prime after an append, 10k events: median "
            f"{statistics.median(times) * 1000:.0f} ms, p95 {_p95(times):.0f} ms, "
            f"max {max(times) * 1000:.0f} ms (20 calls)"
        )
    assert _p95(times) < 250


@pytest.mark.slow
@pytest.mark.perf
@pytest.mark.parametrize("total, bound", [(10_000, 60), (50_000, 150)])
def test_find_after_an_append(tmp_path, capsys, total, bound):
    """T5 gate: keepfold_find after an append, median under 60 ms at 10k events and under
    150 ms at 50k."""
    from keepfold.mcp_server import Keepfold

    v = _synthetic(tmp_path / "v", total)
    k = Keepfold(v)
    k.over_mcp, k.sessions.client = True, loop_eval.CLIENT
    queries = ["dijkstra", "editor", "graphs", "rust", "format", "phone"]
    times = _after_an_append(v, lambda n: k.keepfold_find(queries[n % len(queries)]))
    with capsys.disabled():
        print(
            f"\nkeepfold_find after an append, {total} events: median "
            f"{statistics.median(times) * 1000:.0f} ms, p95 {_p95(times):.0f} ms, "
            f"max {max(times) * 1000:.0f} ms (20 calls)"
        )
    assert statistics.median(times) * 1000 < bound


@pytest.mark.slow
@pytest.mark.perf
def test_core_with_the_view_at_50k_events_after_an_append(tmp_path, capsys):
    """prime.core handed the log's View (no copy of the log) after an append: the memo gate's
    250 ms, with the folds K memos instead of one memo keyed by the whole view."""
    from datetime import timedelta

    v = _synthetic(tmp_path / "v", 50_000)
    log = EventLog(v)
    prompts = list(dict.fromkeys(loop_eval.PRIME_PROMPTS))
    times = []
    for n in range(12):
        log.append(
            session="cli",
            kind="log",
            source="external",
            now=datetime.now(UTC) + timedelta(seconds=n),
            fields={"payload": {"kind": "touch", "ids": ["page-1"]}},
        )
        t = time.perf_counter()
        prime.core(
            v, prompts[n % len(prompts)], log.view(), datetime.now(UTC), client=loop_eval.CLIENT
        )
        times.append(time.perf_counter() - t)
    with capsys.disabled():
        print(
            f"\nprime.core on the View at 50k events after an append: median "
            f"{statistics.median(times[2:]) * 1000:.0f} ms, max {max(times[2:]) * 1000:.0f} ms"
        )
    assert statistics.median(times[2:]) * 1000 < 250


@pytest.mark.slow
@pytest.mark.perf
def test_retrieval_events_add_under_5_percent_to_the_fold(tmp_path, capsys):
    """W2-4 gate: 10% more events at 6k, all `retrieval` and `cited` (the server's own, one per
    answer and one per read), add under 5% to `prime.core`'s fold: no fold reads them."""
    v = _synthetic(tmp_path / "v", 6_000)
    log, now = EventLog(v), datetime.now(UTC)
    prompts = list(dict.fromkeys(loop_eval.PRIME_PROMPTS))

    def median() -> float:
        def call(p):
            return prime.core(v, p, list(log.iter_events()), now, client=loop_eval.CLIENT)

        call("warm")
        return _median_ms(call, prompts + prompts[:1])

    before = median()
    for n in range(300):
        for payload in (
            {"kind": "retrieval", "tool": "keepfold_recall", "rid": f"r{n}", "ids": ["page-1"]},
            {"kind": "cited", "rid": f"r{n}", "id": "page-1", "how": "read"},
        ):
            log.append(
                session="cli", kind="log", source="tutor", fields={"payload": payload}, now=now
            )
    after = median()
    with capsys.disabled():
        print(f"\nprime.core at 6k events: {before:.0f} ms, +600 retrieval/cited: {after:.0f} ms")
    assert after < before * 1.05
