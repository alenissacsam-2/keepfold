"""R71 brief H: federated find, recall and read answer from the spaces' stores exactly as they did
from the per-request in-memory indexes.

`tests/fixtures/federate_parity/*.json` were recorded on the code before `Indexes.get` became a
view over each space's own store (`KEEPFOLD_WRITE_PARITY=1 uv run pytest
tests/test_federate_parity.py` writes them again). Three members (ann reads hr and eng, bob reads
eng, cy no space) run the same calls; ids, order, scores, texts and the prime/context blocks must
match."""

# ruff: noqa: F811  (the `w` fixture is imported from test_federate and then used as a parameter)
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from gate_kit import plant
from keepfold_business import federate, spaces
from test_federate import FakeEmbed, acting, w  # noqa: F401  (w is the fixture)

from keepfold import semantic

GOLD = Path(__file__).resolve().parent / "fixtures" / "federate_parity"
WRITE = bool(os.environ.get("KEEPFOLD_WRITE_PARITY"))
FINDS = [
    "headcount",
    "merger plan",
    "zebra",
    "quartz idea",
    "nothingmatches",
    '"headcount plan"',
    "headcount -cut",
    "hrcanaryword",
    "api team",
    "budget",
]
RECALLS = [
    "headcount",
    "merger plan",
    "zebra plan",
    "idea quartz",
    "hrcanaryword",
    "vehicle",
    "nothingmatches",
]
READS = [
    "idea-one",
    "misc",
    "@hr/hr-merger-plan",
    "@eng/eng-api",
    "@hr/hr-child",
    "@hr/nope",
    "@eng/hr-merger-plan",
    "no-such",
]


def _round(x):
    if isinstance(x, float):
        return round(x, 9)
    if isinstance(x, dict):
        return {k: _round(v) for k, v in x.items()}
    if isinstance(x, list):
        return [_round(v) for v in x]
    return x


def _try(fn, *a, **k):
    from keepfold.vault import VaultError

    try:
        return fn(*a, **k)
    except VaultError as e:
        return {"error": e.code, "text": str(e)}


def _world(w, monkeypatch):
    """The `w` world plus a linked page, a child, a long page and two pages a model embeds."""
    monkeypatch.setattr(semantic, "FILL_LATER", False)
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    plant(w.hr, "hub-note", "Hub note", "hublinkword points to [[hr-budget]]", "x")
    plant(w.hr, "hr-child", "Child", "child body", "kid")
    page = w.hr / "notes" / "hr-child.md"
    page.write_text(
        page.read_text("utf-8").replace('kind: "note"', 'kind: "note"\nparent: "hr-budget"'),
        "utf-8",
        newline="\n",
    )
    plant(w.hr, "long", "Long", "\n".join(f"line {i} " + "word " * 12 for i in range(60)), "l")
    plant(w.hr, "cars", "Cars", "automobile garage", "about cars")
    plant(w.eng, "cooking", "Cooking", "pasta in the kitchen", "b")
    assert spaces.save_snapshots(w.root) >= 1  # the SYSTEM job embeds the pages


def _record(w, who: str) -> dict:
    out = {}
    with acting(w, who) as v:
        for q in FINDS:
            out[f"find {q}"] = [
                (h["id"], h.get("kind"), h["space"], h["text"]) for h in federate.find(v, w.ix, q)
            ]
            out[f"find-shared {q}"] = [h["id"] for h in federate.find(v, w.ix, q, personal=False)]
        out["find limit 3"] = [h["id"] for h in federate.find(v, w.ix, "headcount", limit=3)]
        out["find kind note"] = [h["id"] for h in federate.find(v, w.ix, "headcount", "note")]
        out["find due"] = [h["id"] for h in federate.find(v, w.ix, "", kind="due")]
        for q in RECALLS:
            out[f"recall {q}"] = _round(federate.recall(v, w.ix, q))
        for ref in READS:
            out[f"read {ref}"] = _round(_try(federate.read, v, w.ix, ref))
        out["read long"] = _round(_try(federate.read, v, w.ix, "@hr/long", window=300))
        out["read section"] = _round(
            _try(federate.read, v, w.ix, "@hr/hr-merger-plan", sections=["Notes"])
        )
        for q in ("headcount", "hublinkword", "vehicle", "zzzznothing"):
            out[f"prime {q}"] = federate.prime_block(v, w.ix, q)
            out[f"context {q}"] = federate.context_block(v, w.ix, q, 700)
    return json.loads(json.dumps(out))


@pytest.mark.parametrize("who", ["ann", "bob", "cy"])
def test_federate_parity(w, monkeypatch, who):
    _world(w, monkeypatch)
    got = _record(w, who)
    f = GOLD / f"{who}.json"
    if WRITE:
        GOLD.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(got, indent=1, sort_keys=True, ensure_ascii=False) + "\n", "utf-8")
        return
    want = json.loads(f.read_text("utf-8"))
    assert set(got) == set(want)
    bad = [k for k in want if got[k] != want[k]]
    assert not bad, f"federated answers moved: {bad}"
