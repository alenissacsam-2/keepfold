"""D12 B3: prime.core at 50k events with the memo warm, as the warm hook calls it (the log's view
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
        (d / f"s_{f:026d}.jsonl").write_text("".join(json.dumps({
            "id": f"01JD{f * per + i:022d}", "ts": "2026-10-13T13:00:00Z", "day": "2026-10-13",
            "session": "cli", "kind": "log", "source": "external", "schema": 1,
            "payload": {"kind": "touch", "topic": f"t{(f * per + i) % 300}"}}) + "\n"
            for i in range(per)), encoding="utf-8")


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
        print(f"\nprime.core at 50k events, view read each call: memo warm {on:.0f} ms, "
              f"memo off {off:.0f} ms (medians of {len(prompts) + 1} and 5)")
    # 94 ms warm and 399 off on the owner's PC with other workers running (29 Nov)
    assert on < 250
