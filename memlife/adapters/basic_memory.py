"""Basic Memory adapter for MemLife (S05). Pinned 1.0.0, run in its own venv by `rival_base`.

Each chat turn is one Markdown note (`chat/<session>-<n>.md`, body `[date] role: text`) written
with the `bm_write` tool; `query` is `bm_search` in its default mode (hybrid: SQLite FTS plus
local fastembed bge-small vectors); `forget` searches the subject and `bm_delete`s the notes
holding every subject word (else the top hit). No LLM, no key. No event-date model, origin,
stale marks or not-found signal, so those flags are false. The fastembed model cache is a shared
read-only folder under the rivals dir (about 130 MB); every store, config and home is per-reset.
"""

from __future__ import annotations

from pathlib import Path

from .rival_base import RIVALS, RivalAdapter


class BasicMemoryAdapter(RivalAdapter):
    name = "basic-memory"
    system_version = "1.0.0"
    venv = "basic-memory"
    driver = "basic_memory_driver.py"

    def _env(self, root: Path, *, offline: bool = True) -> dict[str, str]:
        home = str(root / "home")
        env = {
            "HOME": home,
            "USERPROFILE": home,
            "BASIC_MEMORY_HOME": str(root / "bm"),
            "BASIC_MEMORY_CONFIG_DIR": str(root / "cfg"),
            "BASIC_MEMORY_NO_PROMOS": "1",
            "FASTEMBED_CACHE_PATH": str(RIVALS / self.venv / "fastembed"),
            "LOGFIRE_IGNORE_NO_CONFIG": "1",
            "XDG_CONFIG_HOME": str(root / "xdg" / "config"),
            "XDG_DATA_HOME": str(root / "xdg" / "data"),
            "XDG_CACHE_HOME": str(root / "xdg" / "cache"),
            "TEMP": str(root / "tmp"),
            "TMP": str(root / "tmp"),
            "TMPDIR": str(root / "tmp"),
        }
        if offline:
            env["HF_HUB_OFFLINE"] = "1"
        return env

    def _seed(self, root: Path) -> None:
        for d in ("home", "bm", "cfg"):
            (root / d).mkdir()
