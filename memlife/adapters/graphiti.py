"""Graphiti adapter for MemLife (S05). Pinned graphiti-core 0.31.2 (extra `kuzu`), run in its own
venv by `rival_base`.

Graphiti builds a temporal knowledge graph and needs an LLM for every `add_episode`. This adapter
points it at an OpenAI-compatible endpoint named by env `MEMLIFE_GRAPHITI_LLM_BASE_URL` and
`MEMLIFE_GRAPHITI_LLM_MODEL` (key, if any, in `MEMLIFE_GRAPHITI_LLM_KEY`). When those are unset
`available()` is false and `reset()` raises `RivalError` naming them. Run with a key-less local
endpoint or a paid cloud one at the owner's choice; no key ships here and none is read from
anywhere else.

Each chat turn is one episode (`role: text`, reference time the session date); `query` is
`Graphiti.search` (hybrid cosine, BM25 and BFS, RRF-ranked) and returns the matching FACT edges,
not the raw turns; `forget` removes the episodes holding every subject word (else the episode
behind the top fact) with `remove_episode`; `export` is the raw episodes plus the fact edges. The
embedder is local fastembed `BAAI/bge-small-en-v1.5`; the graph is embedded Kuzu (a folder, no
server). Graphiti stores fact `valid_at`/`invalid_at` times, so `dates` is true; it has no origin,
stale marks, not-found signal or task surface.

Env `MEMLIFE_GRAPHITI_STUB=1` swaps in a stub LLM that extracts nothing, to test the protocol and
the byte scan with no key. The version label then says STUB and the numbers are not Graphiti's.
"""

from __future__ import annotations

import os
from pathlib import Path

from .rival_base import RIVALS, RivalAdapter, RivalError

VERSION = "0.31.2"
LLM_ENV = ("MEMLIFE_GRAPHITI_LLM_BASE_URL", "MEMLIFE_GRAPHITI_LLM_MODEL")


def stub_on() -> bool:
    return os.environ.get("MEMLIFE_GRAPHITI_STUB") == "1"


def missing_env() -> list[str]:
    return [v for v in LLM_ENV if not os.environ.get(v)]


class GraphitiAdapter(RivalAdapter):
    name = "graphiti"
    system_version = VERSION
    venv = "graphiti"
    driver = "graphiti_driver.py"
    base_support = {**RivalAdapter.base_support, "dates": True}

    def __init__(self, **kw: object) -> None:
        super().__init__(**kw)
        self.stub = stub_on()
        if self.stub:
            self.system_version = f"{VERSION} (STUB LLM: protocol test only, not Graphiti's result)"

    @classmethod
    def available(cls) -> bool:
        return (stub_on() or not missing_env()) and super().available()

    def _check(self) -> None:
        if (miss := missing_env()) and not self.stub:
            raise RivalError(f"graphiti needs env var(s): {', '.join(miss)} (see rivals/SUPPLY.md)")

    def reset(self) -> None:
        self._check()  # refuse before any temp folder or process exists
        super().reset()

    def _env(self, root: Path, *, offline: bool = True) -> dict[str, str]:
        self._check()
        home = str(root / "home")
        env = {
            "HOME": home,
            "USERPROFILE": home,
            "GRAPHITI_TELEMETRY_ENABLED": "false",  # no PostHog events
            "EMBEDDING_DIM": "384",
            "FASTEMBED_CACHE_PATH": str(RIVALS / self.venv / "fastembed"),
            "XDG_CONFIG_HOME": str(root / "xdg" / "config"),
            "XDG_DATA_HOME": str(root / "xdg" / "data"),
            "XDG_CACHE_HOME": str(root / "xdg" / "cache"),
            "TEMP": str(root / "tmp"),
            "TMP": str(root / "tmp"),
            "TMPDIR": str(root / "tmp"),
            "MEMLIFE_GRAPHITI_STUB": "1" if self.stub else "0",
        }
        if offline:
            env["HF_HUB_OFFLINE"] = "1"
        return env

    def _seed(self, root: Path) -> None:
        (root / "home").mkdir(exist_ok=True)

    @classmethod
    def warm(cls) -> Path:
        """Download the embedding model only; the LLM is never called."""
        import shutil

        w = RIVALS / cls.venv / "warm"
        shutil.rmtree(w, ignore_errors=True)
        a = cls()
        a._root = w / "r"
        a._root.mkdir(parents=True)
        a._seed(a._root)
        a.stub = True  # warm needs no LLM endpoint
        a._spawn(a._root, offline=False)
        a._call({"op": "warm"})
        a.stop()
        (w / "READY").write_text(cls.system_version, encoding="utf-8")
        return w
