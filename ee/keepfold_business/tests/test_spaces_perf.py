"""R71 brief H bench gate: a federated find across 5 spaces of 2k realistic pages (600 words each)
costs at most 40 ms (p95). The ratio to a find in one such space is printed, not gated: each space
needs its own FTS query, so it stays near 2.5-3x. Run alone:
`uv run pytest -m perf tests/test_spaces_perf.py -s`."""

from __future__ import annotations

import dataclasses
import os
import random
import statistics
import time

import kit
import pytest
from gate_kit import page
from keepfold_business import federate, policy, spaces
from keepfold_business import root as rootmod

from keepfold import seams, taint

pytestmark = [pytest.mark.perf, pytest.mark.slow]
PAGES, SPACES, CALLS, PAGE_WORDS, P95_MS = 2000, 5, 300, 600, 40
WORDS = [f"w{i:04d}" for i in range(4000)]
ZIPF = [1 / (i + 1) for i in range(len(WORDS))]  # a few common words, a long tail, as prose is


def p95(xs):
    return sorted(xs)[int(len(xs) * 0.95) - 1]


def test_federated_find_p95_under_40_ms(team_root):
    if os.environ.get("PYTEST_XDIST_WORKER"):
        pytest.skip("timing benchmark: run alone with uv run pytest -m perf")
    rootmod.set_setting(team_root, "team_id", "t-test")
    st = kit.store(team_root)
    ann = kit.user(st, "ann")
    rng = random.Random(7)
    for s in range(SPACES):
        sid = f"sp{s}"
        path = spaces.create(team_root, st, sid, sid, by=ann)
        st.grants_add(sid, ann, "read", ann)
        (path / "notes").mkdir(exist_ok=True)
        for i in range(PAGES):
            body = " ".join(rng.choices(WORDS, ZIPF, k=PAGE_WORDS))
            (path / "notes" / f"p{i}.md").write_text(page(f"Page {i}", body, "s", f"p{i}"), "utf-8")
    ix = spaces.Indexes(team_root)
    # what people search for: two words from the long tail (gated), and two of the common words,
    # which match most pages (printed only)
    sets = {
        "specific": [" ".join(rng.choices(WORDS[200:], k=2)) for _ in range(CALLS)],
        "common": [" ".join(rng.choices(WORDS[20:], ZIPF[20:], k=2)) for _ in range(CALLS)],
    }
    p = kit.principal(ann)
    full = policy.view_for(team_root, p)
    one = dataclasses.replace(full, read=frozenset({"sp0"}))
    assert len(full.read) == SPACES

    gated = None
    for name, queries in sets.items():
        single, fed = [], []
        # every team request runs under the pinned config; the two views alternate, so a loaded
        # machine slows both alike
        with taint.pinned({}):
            for view in (one, full):  # build (the first request) and warm
                with seams.acting_as(policy.Caller(p, view)):
                    for q in queries[:10]:
                        federate.find(view, ix, q, personal=False)
            for q in queries:
                for view, out in ((one, single), (full, fed)):
                    with seams.acting_as(policy.Caller(p, view)):
                        t = time.perf_counter()
                        federate.find(view, ix, q, personal=False)
                        out.append((time.perf_counter() - t) * 1000)
        s95, f95 = p95(single), p95(fed)
        print(
            f"\nfind p95, {name} words: 1 space {s95:.1f} ms (median "
            f"{statistics.median(single):.1f}), {SPACES} spaces {f95:.1f} ms (median "
            f"{statistics.median(fed):.1f}), ratio {f95 / s95:.2f}"
        )
        gated = f95 if gated is None else gated
    assert gated <= P95_MS, f"federated find p95 {gated:.1f} ms over the {P95_MS} ms gate"
