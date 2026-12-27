"""Remove Keepfold's own data (`~/.keepfold` folders) for `keepfold uninstall --remove-app-data`
and the Windows uninstaller. Stdlib only: installer/setup_appdata.py loads this file too.
Never touches the learner's vault: a folder that is, holds or sits inside it is skipped."""

from __future__ import annotations

import contextlib
import os
import re
import shutil
from pathlib import Path

BACKUPS = "backups"
# this computer's own data that used to sit in the vault (keepfold.localstate: browsing store,
# local Chat history, chat-import state, night ledger, recall log) and the pointers to it: owner
# data, so an uninstall keeps them like the vault; delete the folders by hand to be rid of them
KEPT = ("local-state", "state-ptr")


def size(p: Path) -> int:
    """Bytes under p (os.scandir walk; links are not followed)."""
    n = 0
    try:
        with os.scandir(p) as it:
            for e in it:
                with contextlib.suppress(OSError):
                    n += (
                        size(Path(e.path))
                        if e.is_dir(follow_symlinks=False)
                        else e.stat(follow_symlinks=False).st_size
                    )
    except OSError:
        pass
    return n


def human(n: float) -> str:
    for u in ("B", "KB", "MB", "GB"):
        if n < 1024 or u == "GB":
            return f"{n:.0f} {u}" if u == "B" else f"{n:.1f} {u}"
        n /= 1024
    return ""


def config_vault(home: Path) -> Path | None:
    """The `vault:` line of config.yaml, read without a YAML parser (shortcut: a quoted or
    plain top-level scalar only)."""
    try:
        text = (home / "config.yaml").read_text(encoding="utf-8")
    except OSError:
        return None
    m = re.search(r"^vault:\s*(['\"]?)(.+?)\1\s*$", text, re.MULTILINE)
    return Path(m.group(2)) if m else None


def holds_vault(p: Path) -> bool:
    """A vault's own `.keepfold/` folder at `p` or one level down: kept even when config.yaml
    is missing or cannot be read (the config is not the only guard)."""
    return (p / ".keepfold").is_dir() or any(c.is_dir() for c in p.glob("*/.keepfold"))


def folders(home: Path, vault: Path | None) -> list[tuple[Path, int, bool]]:
    """(folder, bytes, is_vault_related) for every folder in `home`; sorted by name."""
    v = None
    if vault is not None:
        try:
            v = vault.resolve()
        except OSError:
            v = None
    out = []
    if not home.is_dir():
        return out
    for p in sorted(home.iterdir()):
        if p.is_dir() and not p.is_symlink():
            r = p.resolve()
            near = v is not None and (r == v or r in v.parents or v in r.parents)
            out.append((p, size(p), near or holds_vault(p)))
    return out


def remove(home: Path, vault: Path | None, say, *, backups: bool) -> bool:
    """Delete the folders `folders` lists, except vault-related ones, `KEPT` and `backups/`
    unless `backups`. Locked files are reported and skipped; True when anything stayed."""
    stayed = False

    def on_err(func, path, exc):  # rmtree's onexc: report and go on
        nonlocal stayed
        stayed = True
        say(f"could not remove {path}: {exc}")

    for p, _n, is_vault in folders(home, vault):
        if is_vault:
            say(f"kept {p}: it holds or is your vault")
        elif p.name == BACKUPS and not backups:
            say(f"kept {p}")
        elif p.name in KEPT:
            say(f"kept {p}: it holds this computer's own Keepfold data, not a cache")
        else:
            shutil.rmtree(p, onexc=on_err)
            if p.exists():
                stayed = True
            else:
                say(f"removed {p}")
    return stayed
