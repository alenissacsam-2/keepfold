"""Skill vectors: what the embedding model makes of each skill's name and description.

Kept in `.keepfold/toolkit-vec.json` ({"model", "rows": {skill: {"h": text hash, "v": float16
vector as base64}}}), a disposable cache of the snapshot: a changed description or another model
rebuilds only the rows it touches. `build` embeds what is missing (the CLI scan, the night shift
and the app's warm-up call it with a model in hand); `load` only reads, so a prime never embeds
a skill. A skill with no vector simply has no meaning score and is found by its tags and words.
"""

from __future__ import annotations

import base64
import hashlib
import json

from keepfold._lazynp import lazy_np
from keepfold.vault import Vault

np = lazy_np(globals())  # numpy loads on first use

PATH = ".keepfold/toolkit-vec.json"


def _text(skill: dict) -> str:
    return f"{skill['name']}: {skill['desc']}"


def _hash(skill: dict) -> str:
    return hashlib.sha1(_text(skill).encode()).hexdigest()[:12]


def _read(vault: Vault, model: str) -> dict:
    try:
        data = json.loads((vault.root / PATH).read_text("utf-8"))
    except OSError, ValueError:
        return {}
    rows = data.get("rows") if isinstance(data, dict) and data.get("model") == model else None
    return rows if isinstance(rows, dict) else {}


def load(vault: Vault, snap: dict, embed) -> dict:
    """{skill name: unit vector} of the skills whose cached vector matches their text, for the
    model of `embed`. Never embeds a skill."""
    rows, out = _read(vault, _model(embed)), {}
    for s in snap["skills"]:
        row = rows.get(s["name"])
        if isinstance(row, dict) and row.get("h") == _hash(s):
            out[s["name"]] = np.frombuffer(base64.b64decode(row["v"]), dtype=np.float16).astype(
                np.float32
            )
    return out


def build(vault: Vault, snap: dict, embed) -> int:
    """Embed each skill with no current vector and save the cache; returns how many were
    embedded. Rows of skills no longer in the snapshot are dropped."""
    model = _model(embed)
    rows = _read(vault, model)
    todo = [s for s in snap["skills"] if (rows.get(s["name"]) or {}).get("h") != _hash(s)]
    if todo:
        got = np.asarray(embed([_text(s) for s in todo]), dtype=np.float32)
        for s, v in zip(todo, got, strict=True):
            n = float(np.linalg.norm(v)) or 1.0
            rows[s["name"]] = {
                "h": _hash(s),
                "v": base64.b64encode((v / n).astype(np.float16).tobytes()).decode(),
            }
    live = {s["name"] for s in snap["skills"]}
    kept = {k: v for k, v in rows.items() if k in live}
    if todo or len(kept) != len(rows):
        vault.write_text(vault.root / PATH, json.dumps({"model": model, "rows": kept}))
    return len(todo)


def _model(embed) -> str:
    """The model an embed function stands for; a test's fake has none."""
    return str(getattr(embed, "model", "fake"))
