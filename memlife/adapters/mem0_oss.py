"""Mem0 OSS adapter for MemLife (S05). Pinned mem0ai 2.2.1, run in its own venv by `rival_base`.

WHAT RUNS: **Mem0 OSS, infer=False (no LLM fact extraction).** Each chat turn is stored raw as
`[date] role: text` with `Memory.add(..., infer=False)` (its local embedding plus BM25 slot, no
LLM call, no key). Mem0's own pitch is LLM fact extraction (`infer=True`); that is NOT what this
row measures, so a published number must carry the label "Mem0 OSS, infer=False". The label is
the `system_version` the runner writes into every result row.

Stack, fully local: fastembed `BAAI/bge-small-en-v1.5` (384 dims, English model) and embedded
Qdrant (`path=`, a folder, no server). `query` is `Memory.search` (Mem0 2.x hybrid: dense plus
BM25 plus entity boost; spaCy is not installed so no entity boost) with threshold 0; `forget`
searches the subject and `Memory.delete`s the hits holding every subject word (else the top
hit); `export` is `get_all`. No event-date model, origin, stale marks or not-found signal, so
those flags are false.

Optional `infer=True` (OFF by default, never used in the published runs): set env
`MEMLIFE_MEM0_INFER=1`, `MEMLIFE_MEM0_LLM_BASE_URL` and `MEMLIFE_MEM0_LLM_MODEL` (OpenAI-compatible
endpoint; key in `MEMLIFE_MEM0_LLM_KEY` if the endpoint needs one). Without both URL and model
`reset()` raises `RivalError`. The version label then reads `infer=True`.
"""

from __future__ import annotations

import os
from pathlib import Path

from .rival_base import RIVALS, RivalAdapter, RivalError

VERSION = "2.2.1"
LABEL_RAW = f"{VERSION} (Mem0 OSS, infer=False: no LLM fact extraction)"
LABEL_INFER = f"{VERSION} (Mem0 OSS, infer=True: LLM fact extraction)"
INFER_ENV = ("MEMLIFE_MEM0_LLM_BASE_URL", "MEMLIFE_MEM0_LLM_MODEL")


def infer_on() -> bool:
    return os.environ.get("MEMLIFE_MEM0_INFER") == "1"


class Mem0Adapter(RivalAdapter):
    name = "mem0"
    system_version = LABEL_RAW
    venv = "mem0"
    driver = "mem0_driver.py"

    def __init__(self, **kw: object) -> None:
        super().__init__(**kw)
        self.infer = infer_on()
        self.system_version = LABEL_INFER if self.infer else LABEL_RAW

    def _check(self) -> None:
        if self.infer and (missing := [v for v in INFER_ENV if not os.environ.get(v)]):
            raise RivalError(f"mem0 infer=True needs env var(s): {', '.join(missing)}")

    def reset(self) -> None:
        self._check()  # refuse before any temp folder or process exists
        super().reset()

    def _env(self, root: Path, *, offline: bool = True) -> dict[str, str]:
        self._check()
        home = str(root / "home")
        env = {
            "HOME": home,
            "USERPROFILE": home,
            "MEM0_DIR": str(root / "mem0"),
            "MEM0_TELEMETRY": "False",  # no PostHog events
            "FASTEMBED_CACHE_PATH": str(RIVALS / self.venv / "fastembed"),
            "XDG_CONFIG_HOME": str(root / "xdg" / "config"),
            "XDG_DATA_HOME": str(root / "xdg" / "data"),
            "XDG_CACHE_HOME": str(root / "xdg" / "cache"),
            "TEMP": str(root / "tmp"),
            "TMP": str(root / "tmp"),
            "TMPDIR": str(root / "tmp"),
            "MEMLIFE_MEM0_INFER": "1" if self.infer else "0",
        }
        if offline:
            env["HF_HUB_OFFLINE"] = "1"
        return env

    def _seed(self, root: Path) -> None:
        for d in ("home", "mem0"):
            (root / d).mkdir(exist_ok=True)

    @classmethod
    def warm(cls) -> Path:
        if infer_on():  # the model download needs no LLM; never warm with the LLM path armed
            raise RivalError("unset MEMLIFE_MEM0_INFER before warm")
        return super().warm()
