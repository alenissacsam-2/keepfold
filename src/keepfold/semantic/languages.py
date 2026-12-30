"""The language picker's rule: which languages a person writes in decides which search model
Setup recommends. Nothing here downloads or loads a model; Setup starts the download itself."""

from __future__ import annotations

from keepfold.i18n import t

from . import presets

__all__ = ["NAMES", "BENCHED", "WARN_MB", "offered", "valid", "pick"]

# English first, then the Indian languages whose packs ship in assets/lang (owner rule 19 Dec:
# English and Indian languages before any other).
NAMES = {
    "en": "English", "hi": "Hindi", "ml": "Malayalam", "bn": "Bengali", "ta": "Tamil",
    "te": "Telugu", "mr": "Marathi", "gu": "Gujarati", "kn": "Kannada", "pa": "Punjabi",
    "or": "Odia", "as": "Assamese", "ur": "Urdu", "ne": "Nepali", "sd": "Sindhi",
    "ks": "Kashmiri", "sa": "Sanskrit", "bho": "Bhojpuri", "mai": "Maithili", "kok": "Konkani",
    "doi": "Dogri", "brx": "Bodo", "mni": "Manipuri", "sat": "Santali",
}  # fmt: skip
# the languages with rows in docs/benchmarks/search.md; the others carry a "not measured" flag
BENCHED = frozenset({"en", "hi", "ml", "bn", "ta", "te", "mr", "ur", "ne"})
WARN_MB = 300  # a download over this gets the hostel-and-hotspot warning


def offered() -> list[dict]:
    """Every language the picker lists, with whether search has been measured on it."""
    return [{"code": c, "name": t(n), "measured": c in BENCHED} for c, n in NAMES.items()]


def valid(codes) -> list[str]:
    """`codes` as a list of offered codes, without repeats; ValueError for anything else."""
    if not isinstance(codes, list) or not all(isinstance(c, str) and c in NAMES for c in codes):
        raise ValueError("languages must be a list of offered language codes")
    return list(dict.fromkeys(codes))


def pick(codes: list[str], ram_gb: float | None) -> dict:
    """The model for a person who writes in `codes` on a computer with `ram_gb` of memory (None:
    unknown, taken as enough). English alone keeps Fast. Any other language takes Best for
    meaning when the memory allows it, else Fast, which reads those notes by their words only.
    `why` is "english", "covers" or "low_ram"; `unmeasured`: the names with no bench row."""
    meaning = presets.PRESETS["meaning"]
    if all(c in presets.PRESETS[presets.DEFAULT]["covers"] for c in codes):
        preset, why = presets.DEFAULT, "english"
    elif ram_gb is not None and ram_gb < meaning["min_ram_gb"]:
        preset, why = presets.DEFAULT, "low_ram"
    else:
        preset, why = "meaning", "covers"
    mb = presets.PRESETS[preset]["mb"]
    return {
        "preset": preset,
        "why": why,
        "mb": mb,
        "warn": mb > WARN_MB,
        "unmeasured": [t(NAMES[c]) for c in codes if c not in BENCHED],
    }
