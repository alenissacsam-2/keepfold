"""Opening a file or an Obsidian note from the app: Obsidian when its URL handler is
registered, else this computer's own file opener."""

from __future__ import annotations

import os
import sys
import webbrowser
from pathlib import Path
from urllib.parse import quote

from keepfold import ai_apps

__all__ = (
    "_open",
    "_opener",
    "_open_path",
    "_obsidian",
    "_open_note",
)


_open = webbrowser.open  # tests replace this


def _opener() -> list[str] | None:
    """The OS's own file opener off Windows (Finder, the file manager), else None."""
    if sys.platform == "darwin":
        return ["open"]
    return ["xdg-open"] if sys.platform.startswith("linux") else None


def _open_path(p: Path) -> None:
    if sys.platform == "win32" and _open is webbrowser.open:
        os.startfile(p)
    elif _open is webbrowser.open and (cmd := _opener()):
        ai_apps._run([*cmd, str(p)], timeout=10)
    else:
        _open(p.as_uri())


def _obsidian() -> bool:  # tests replace this
    """An obsidian:// handler is registered: the Windows registry, Obsidian.app on macOS, or
    xdg-mime's default handler elsewhere."""
    if sys.platform == "darwin":
        try:
            return any(
                (d / "Applications" / "Obsidian.app").exists() for d in (Path("/"), Path.home())
            )
        except OSError, RuntimeError:  # no home, or a folder it may not read
            return False
    if sys.platform != "win32":
        ok, out = ai_apps._run(
            ["xdg-mime", "query", "default", "x-scheme-handler/obsidian"], timeout=5
        )
        return ok and bool(out)
    import winreg

    for hive, key in (
        (winreg.HKEY_CURRENT_USER, r"Software\Classes\obsidian"),
        (winreg.HKEY_CLASSES_ROOT, "obsidian"),
    ):
        try:
            winreg.CloseKey(winreg.OpenKey(hive, key))
            return True
        except OSError:
            pass
    return False


def _open_note(p: Path) -> dict:
    """A vault page or folder in Obsidian; without Obsidian, with this computer's default app
    (Explorer for a folder)."""
    if _obsidian():
        _open("obsidian://open?path=" + quote(str(p), safe=""))
        return {"ok": True, "obsidian": True}
    _open_path(p)
    return {"ok": True, "obsidian": False}
