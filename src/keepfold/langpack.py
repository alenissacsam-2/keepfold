"""Language packs: one JSON file per language, assets/lang/<code>.json (format: its README.md).

`load` reads a pack lazily and caches it by file mtime, like `i18n._read`, so an edited file is
read again without a restart. A pack that cannot be used raises `PackError` naming the file;
nothing here guesses. `index_fields` hands `index_cols` the fields that change the search
index, which it hashes into `FOLDS`. Stdlib only: `index_cols` loads this at import time.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

DIR = Path(__file__).parent / "assets" / "lang"
# Fields that change what is stored in the index: an edit must re-derive old indexes.
INDEX_FIELDS = ("script", "fold", "loanwords")
# Fields only the query side reads: an edit changes no stored row, so they stay out of FOLDS.
QUERY_FIELDS = (
    "markers",
    "stopwords",
    "frames",
    "dates",
    "digits",
    "negators",
    "watch",
    "models",
)
FIELDS = ("@meta", *INDEX_FIELDS, *QUERY_FIELDS)
REQUIRED_META = ("code", "english", "name", "scripts", "status", "reviewed", "sources")

Pack = dict[str, Any]
_CACHE: dict[Path, tuple[int, Pack]] = {}


class PackError(ValueError):
    """A pack file that is missing, unreadable or does not follow the format."""


def codes() -> list[str]:
    """The language codes of every shipped pack, sorted."""
    return sorted(p.stem for p in DIR.glob("*.json"))


def load(code: str) -> Pack:
    """The pack of `code`. Raises `PackError` when there is none or the file is bad."""
    path = DIR / f"{code}.json"
    try:
        stamp = path.stat().st_mtime_ns
    except OSError:
        raise PackError(f"no language pack {path}") from None
    hit = _CACHE.get(path)
    if hit and hit[0] == stamp:
        return hit[1]
    pack = _parse(path, code)
    _CACHE[path] = (stamp, pack)
    return pack


def index_fields() -> dict[str, dict[str, Any]]:
    """For every shipped pack, the fields that change the index (absent ones left out)."""
    return {
        code: {k: pack[k] for k in INDEX_FIELDS if k in pack}
        for code in codes()
        for pack in (load(code),)
    }


def _parse(path: Path, code: str) -> Pack:
    try:
        pack = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as err:
        raise PackError(f"cannot read language pack {path}: {err}") from None
    if not isinstance(pack, dict):
        raise PackError(f"language pack {path} must be a JSON object")
    if unknown := sorted(set(pack) - set(FIELDS)):
        raise PackError(f"language pack {path} has unknown fields {unknown}")
    meta = pack.get("@meta")
    if not isinstance(meta, dict):
        raise PackError(f"language pack {path} has no @meta object")
    if missing := [k for k in REQUIRED_META if k not in meta]:
        raise PackError(f"language pack {path}: @meta lacks {missing}")
    if meta["code"] != code:
        raise PackError(f"language pack {path}: @meta.code is {meta['code']!r}, not {code!r}")
    return pack
