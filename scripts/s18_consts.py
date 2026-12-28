"""E-S18's arms (docs/benchmarks/prereg/E-S18.md): name -> the module constants it sets.

`scripts/s18_arms.py` (MemLife) and `scripts/bench_search.py` / `bench_longmemeval.py` (their
`--rare` option takes these names beside E-RARE's) read this one table."""

from __future__ import annotations

import contextlib
import importlib

# arm name -> {"module:CONSTANT": value}; "default" is today's behaviour (no change)
RANK, FUSION = "keepfold.semantic.rank", "keepfold.semantic.fusion_table"
ARMS: dict[str, dict[str, object]] = {
    "default": {},  # what the code does now (E-S18: PAIR_ARM "entity")
    "off": {f"{RANK}:PAIR_ARM": "off"},  # before E-S18
    # A: the cover rule's share, 0.5 today
    "cov34": {f"{FUSION}:MIN_KW_COVER": 0.34},
    "cov40": {f"{FUSION}:MIN_KW_COVER": 0.40},
    # B: two of the PAIR_TOP best keyword pages that jointly hold MIN_KW_COVER pass the rule
    "pair2": {f"{RANK}:PAIR_ARM": "top", f"{RANK}:PAIR_TOP": 2},
    "pair4": {f"{RANK}:PAIR_ARM": "top", f"{RANK}:PAIR_TOP": 4},
    "pair2l": {f"{RANK}:PAIR_ARM": "top", f"{RANK}:PAIR_TOP": 2, f"{RANK}:PAIR_LIFT": True},
    "pair4l": {f"{RANK}:PAIR_ARM": "top", f"{RANK}:PAIR_TOP": 4, f"{RANK}:PAIR_LIFT": True},
    # C: the same, the partner a page that shares a rare name with it
    "ent4": {f"{RANK}:PAIR_ARM": "entity", f"{RANK}:PAIR_TOP": 4},
    "ent4l": {f"{RANK}:PAIR_ARM": "entity", f"{RANK}:PAIR_TOP": 4, f"{RANK}:PAIR_LIFT": True},
}


@contextlib.contextmanager
def applied(arm: str):
    """Set the arm's module constants, restore them after."""
    saved = []
    try:
        for key, value in ARMS[arm].items():
            mod, name = key.split(":")
            m = importlib.import_module(mod)
            saved.append((m, name, getattr(m, name)))
            setattr(m, name, value)
        yield
    finally:
        for m, name, old in reversed(saved):
            setattr(m, name, old)
