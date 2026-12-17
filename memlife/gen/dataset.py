"""Writing the dataset: canonical JSON bytes, the dataset hash and the whole file set.

`generate` builds every world of every form for one version and returns file name -> bytes with
the MANIFEST.json; `dataset_hash` is what `memlife verify` recomputes.
"""

import hashlib
import json

from .constants import FORMS, VERSIONS, WORLDS_PER_FORM
from .world import World


def dumps(obj) -> bytes:
    return (json.dumps(obj, sort_keys=True, ensure_ascii=False, indent=1) + "\n").encode("utf-8")


def dataset_hash(files: dict) -> str:
    h = hashlib.sha256()
    for name in sorted(files):
        h.update(f"{name} {hashlib.sha256(files[name]).hexdigest()}\n".encode())
    return h.hexdigest()


def generate(
    seed: str, worlds_per_form: int = WORLDS_PER_FORM, reveal: bool = False, version: int = 1
) -> dict:
    """File name -> bytes, MANIFEST.json included. version 1 is the frozen dataset;
    2 adds the cue-trigger and multi-hop strata; 3 is 2 with hand-written code-mixed text
    in the two roman forms; 4 adds procedural lessons; 5 is 4 with forget requests alone in
    their sessions."""
    if version not in VERSIONS:
        raise ValueError(f"unknown dataset version {version}")
    files = {}
    for form in FORMS:
        for k in range(1, worlds_per_form + 1):
            files[f"{form}-{k}.json"] = dumps(World(seed, form, k, version).to_json())
    manifest = {
        "dataset": "memlife",
        "generator_version": version,
        "worlds_per_form": worlds_per_form,
        "seed_sha256": hashlib.sha256(seed.encode("utf-8")).hexdigest(),
        "files": {n: hashlib.sha256(b).hexdigest() for n, b in sorted(files.items())},
        "dataset_hash": dataset_hash(files),
    }
    if reveal:
        manifest["seed"] = seed
    files["MANIFEST.json"] = dumps(manifest)
    return files
