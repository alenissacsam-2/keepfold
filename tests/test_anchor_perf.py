"""S10b: what the anchor costs a keepfold_recall at 10,000 pages. The same questions run with
`anchor.place` live and patched to identity, alternating, three rounds; the median rise per
question is the cost. Bar: 0.5 ms or less on a question with no outside hit (a scan of tags that
are already computed), 3 ms or less on one with an outside hit (one keyword lookup, at most
ANCHOR_POOL origin checks). Synthetic vault only. Run alone: uv run pytest -m perf
tests/test_anchor_perf.py -q"""

import statistics
import time

import pytest
from test_index_perf import make_vault

from keepfold import anchor, semantic
from keepfold.events import EventLog
from keepfold.mcp_server import Keepfold
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

PAGES, AI_SHARE, CHATS, QUESTIONS, ROUNDS = 10_000, 100, 200, 100, 3
NO_OUTSIDE_MS, OUTSIDE_MS = 0.5, 3.0


def _plant(root) -> None:
    """1% of the pages written by an AI app (a change event each), and 200 "My turns only" chat
    pages of the user's own statements on the same questions."""
    v = Vault(root)
    log = EventLog(v)
    for k in range(AI_SHARE):
        (root / "notes").mkdir(exist_ok=True)
        (root / "notes" / f"ai-{k}.md").write_text(
            f"---\ntitle: AI note {k}\n---\n# AI note {k}\n\nThe zebramark{k} deadline is on "
            f"{k % 28 + 1} June. The quartzgate{k} form is due then.\n", encoding="utf-8")
        log.append(session="cli", kind="change", source="tutor", fields={"payload": {
            "change": {"id": f"ai-{k}", "kind": "note", "tool": "add", "op": "create"}}})
    for k in range(CHATS):
        j = k % AI_SHARE
        (root / "resources" / f"chat-own-{k}.md").write_text(
            f"---\ntitle: chat {k}\nkind: resource\n---\n# chat {k}\n\n"
            f"Timeline: [[2026-03-01]] · Source: Claude · Date: 2026-03-0{k % 9 + 1} · "
            f"My turns only\n\n**Me:** My zebramark{j} deadline is on {j % 28 + 2} July and "
            f"the quartzgate{j} form is done.\n", encoding="utf-8")


def _questions() -> list[tuple[str, bool]]:
    half = QUESTIONS // 2
    out = [(f"When is the zebramark{k} deadline and the quartzgate{k} form?", True)
           for k in range(half)]
    return out + [(f"What does page {k} say about oldword n{k}?", False) for k in range(half)]


def _ms(fn) -> float:
    t = time.perf_counter()
    fn()
    return (time.perf_counter() - t) * 1000


@pytest.mark.slow
@pytest.mark.perf
def test_anchor_costs_little_at_10k_pages(tmp_path, monkeypatch, capsys):
    root = make_vault(tmp_path, PAGES)
    _plant(root)
    monkeypatch.setattr(semantic, "_embedder", None)  # keyword only: no model is downloaded
    k = Keepfold(Vault(root))
    k._refresh_index()
    real = anchor.place
    live, off = {}, {}
    for text, _ in _questions()[:2]:  # warm the index, the caches and the memos
        k.keepfold_recall(text)
    for _round in range(ROUNDS):
        for text, _ in _questions():
            for mode, into in (("live", live), ("off", off)):
                monkeypatch.setattr(anchor, "place", real if mode == "live"
                                    else lambda hits, *a, **kw: hits)
                into.setdefault(text, []).append(_ms(lambda text=text: k.keepfold_recall(text)))
    monkeypatch.setattr(anchor, "place", real)
    rise = {text: statistics.median(live[text]) - statistics.median(off[text]) for text in live}
    got = {}
    for name, outside in (("outside", True), ("no outside", False)):
        rows = sorted(rise[t] for t, o in _questions() if o is outside)
        got[name] = (statistics.median(rows), rows[int(0.95 * (len(rows) - 1))])
    with capsys.disabled():
        print("\nanchor rise per recall at 10k pages (ms): " + "; ".join(
            f"{n}: median {m:.2f}, p95 {p:.2f}" for n, (m, p) in got.items()))
    assert got["no outside"][0] <= NO_OUTSIDE_MS
    assert got["outside"][0] <= OUTSIDE_MS
