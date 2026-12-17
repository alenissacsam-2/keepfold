"""The synthetic vault of the scale bench: a Zipf vocabulary of made-up words, so a query
matches some pages and not all, optionally the rich mix from `gen_vault.py` (`RICH`) and a
graph fill (`GRAPH`). Synthetic data only; nothing here reads a real vault."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
from bench_scale_env import HERE

_SYL = "ka lo mi ne ru sa te vi zo ba de fi gu ho ja ku le mo nu pi".split()


VOCAB = np.array(sorted({a + b + c for a in _SYL for b in _SYL for c in _SYL}))[:4000]


GRAPH = {"on": False, "names": False}  # --graph / --names


_PLACE = "Bay Hall Lane Court Ridge Mill Quay Park Hill Row".split()


def scale_vault(root: Path, pages: int, seed: int = 3) -> None:
    """`pages` notes and resources of ~1.5 KB each (Zipf-drawn words from VOCAB, so a query
    word is common or rare as in real text), linked in chains of ten as `bench_vault`'s. Fast
    enough for --pages 1000000 (numpy draws, one write per page; ~6 ms a page on Windows)."""
    rng = np.random.default_rng(seed)
    for d in ("notes", "resources"):
        (root / d).mkdir(exist_ok=True)
    for i in range(pages):
        kind = "note" if i % 2 else "resource"
        link = f'related: ["[[page-{i - 1}]]"]\n' if i % 10 else ""
        words = VOCAB[(rng.zipf(1.2, 216) - 1) % len(VOCAB)]
        body = "\n".join(" ".join(words[j : j + 12]) for j in range(0, 216, 12))
        if GRAPH["names"]:  # --names: 6 capitalised two-word names a page, Zipf over 4,000 of them
            nm = (rng.zipf(1.3, 6) - 1) % 4000
            body += (
                "\nWe met "
                + ", ".join(f"{VOCAB[n].title()} {_PLACE[n % len(_PLACE)]}" for n in nm)
                + " again.\n"
            )
        (root / f"{kind}s" / f"page-{i}.md").write_text(
            f'---\nid: page-{i}\ntitle: "Page {i}"\nkind: {kind}\n{link}---\n'
            f"# Page {i}\n\n{body}\n",
            encoding="utf-8",
        )


RICH = {"on": False, "plant": None, "notes": []}  # --rich / --plant: scripts/gen_vault.py


def _fill(root: Path, pages: int) -> None:
    """The bench's vault: `scale_vault`'s, or with --rich gen_vault's (events, concepts, chats,
    mistakes, people, journal; --plant adds the search fixture corpus)."""
    if not RICH["on"]:
        scale_vault(root, pages)
        return
    sys.path.insert(0, str(HERE))
    import gen_vault

    RICH["notes"] = gen_vault.generate(root, pages, seed=3, plant=RICH["plant"])["notes"]


def _queries(n: int) -> list[str]:
    """n two-word queries of mid-frequency words (Zipf ranks 20-400): each matches some pages."""
    rng = np.random.default_rng(5)
    return [f"{VOCAB[a]} {VOCAB[b]}" for a, b in rng.integers(20, 400, (n, 2))]


def _check_big(pages: int, tmp_root: str | None) -> None:
    """A big vault goes on D: (or, off Windows, in an explicit --tmp); never the system temp."""
    if pages >= 100_000 and not (tmp_root and Path(tmp_root).resolve().drive.upper() in ("D:", "")):
        raise SystemExit("--pages 100000 or more needs --tmp (or KEEPFOLD_BENCH_TMP) on D:")
