"""MemPalace adapter for MemLife (S05). Pinned 3.12.0, run in its own venv by `rival_base`.

Each chat turn is filed as one verbatim drawer (`[date] role: text`) with `tool_add_drawer`;
`query` is `tool_search` (MemPalace's default hybrid of MiniLM vectors and BM25); `forget`
searches the subject and deletes the drawers holding every subject word (else the top hit) with
`tool_delete_drawer`. No LLM, no key. MemPalace has no event-date model, no origin, no stale
marks and no not-found signal, so those flags are false.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from .rival_base import RIVALS, RivalAdapter


class MemPalaceAdapter(RivalAdapter):
    name = "mempalace"
    system_version = "3.12.0"
    venv = "mempalace"
    driver = "mempalace_driver.py"

    def _env(self, root: Path, *, offline: bool = True) -> dict[str, str]:
        home = str(root / "home")
        env = {
            "HOME": home,
            "USERPROFILE": home,
            "MEMPALACE_PALACE_PATH": str(root / "palace"),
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
        cache = RIVALS / self.venv / "warm" / "r" / "home" / ".cache"
        if cache.is_dir():  # chroma's MiniLM lives under <home>/.cache, found via Path.home()
            shutil.copytree(cache, root / "home" / ".cache")
