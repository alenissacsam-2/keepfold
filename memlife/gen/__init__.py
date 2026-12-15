"""MemLife dataset generator.

    uv run python -m memlife.gen --seed <s> --out <dir>

A world is one invented person's timeline of dated chat sessions. Typed facts (slots) are
planted from templates and rendered as turns; every answer key is a slot value, so scoring
is exact string matching. Same seed gives byte-identical files: only `random.Random` with a
string seed (sha512-seeded, not `hash()`), no clock, no locale, no set or dict iteration order.
"""

from .cli import main
from .constants import (
    DEV_SEED,
    FORMS,
    GEN_VERSION,
    KINDS17,
    KINDS18,
    POOL17,
    VERSIONS,
    WORLDS_PER_FORM,
)
from .dataset import dataset_hash, dumps, generate
from .rng import R, iso, last_wd, next_wd
from .world import World

__all__ = [
    "DEV_SEED",
    "FORMS",
    "GEN_VERSION",
    "KINDS17",
    "KINDS18",
    "POOL17",
    "VERSIONS",
    "WORLDS_PER_FORM",
    "R",
    "World",
    "dataset_hash",
    "dumps",
    "generate",
    "iso",
    "last_wd",
    "main",
    "next_wd",
]
