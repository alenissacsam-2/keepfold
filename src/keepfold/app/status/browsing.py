"""Adapter to `keepfold.browse` and `keepfold.browse_serve` for the Status board: the
browsing settings, the browser profiles found, and the last import. Counts, states and
dates only: nothing from browsing leaves as text."""

from __future__ import annotations

import logging
from dataclasses import replace
from pathlib import Path

from keepfold.vault import VaultError

from . import facts, login

log = logging.getLogger(__name__)

__all__ = [
    "browse_settings",
    "browse_state",
    "last_import",
    "history",
    "browse",
]


# ---- browsing (adapter to keepfold.browse and keepfold.browse_serve): counts and states only ----


def browse_settings() -> dict:
    """The browsing settings the page shows (lists, audiences, auto-import hours); `available` is
    False without the browse code."""
    try:
        from keepfold.browse import lists, load_settings
        from keepfold.browse_serve import auto_import_hours

        s = load_settings()
    except ImportError, OSError, ValueError:  # no browse code, an unreadable config
        return {"available": False}
    except Exception:  # noqa: BLE001
        log.exception("browse settings failed")
        return {"available": False}
    from keepfold.browse.privacy import audience

    return {
        "available": True,
        "visible_to_claude": s.visible_to_claude,
        "adult": s.adult,
        "sensitive": s.sensitive,
        "deny": list(s.deny),
        "allow": list(s.allow),
        "private": list(s.private),
        "categories": list(lists.CATEGORIES),
        "hidden_from_claude": list(s.hidden_from_claude),
        "skip_categories": list(s.skip_categories),
        "private_mcp": s.private_mcp,
        "auto_import_hours": auto_import_hours(),
        # per category as stored; with visible_to_claude off every kept one is local anyway
        "audience": {c: audience(c, replace(s, visible_to_claude=True)) for c in lists.CATEGORIES},
    }


def browse_state(root: Path) -> dict:
    """The browse import's saved state; empty when there is no vault or no state yet."""
    try:
        from keepfold.browse import build
        from keepfold.vault import Vault

        return build.load_state(Vault(root))
    except OSError, ValueError, VaultError:  # no vault or no state yet
        return {}
    except Exception:  # noqa: BLE001
        log.exception("browse state read failed")
        return {}


def last_import(root: Path) -> str | None:
    """When the last browse import ran (a date string), or None."""
    return facts.safe({"t": browse_state(root).get("last_run")}).get("t")


def history(root: Path | None, scanned: dict) -> dict:
    """The browser profiles on this computer (found by file, never read here), with the counts
    of the last scan: the "Import my past history" step."""
    try:
        from keepfold.browse import load_settings, sources

        found = sources.discover()
        skip = load_settings().skip_profiles
    except ImportError, OSError:
        return {"available": False, "sources": [], "imported": None}
    except Exception:  # noqa: BLE001
        log.exception("browser profile scan failed")
        return {"available": False, "sources": [], "imported": None}
    return {
        "available": True,
        "imported": last_import(root) if root is not None else None,
        "scanned": bool(scanned),
        "sources": [
            {
                "key": s.key,
                "browser": s.browser,
                "profile": s.profile,
                "skip": s.key in skip,
                **facts.safe(scanned.get(s.key, {})),
            }
            for s in found
        ],
    }


def browse(root: Path | None) -> dict:
    """The Browsing section: settings, the last import and Start at login (the receiver that
    imports in the background)."""
    out = {"settings": browse_settings(), "last_processed": None, "login": login.login_task()}
    out["available"] = _receiver_available()
    if not out["available"] or root is None:
        return out
    out["last_processed"] = last_import(root)
    if out["login"].get("supported"):
        out["login"]["command"] = login.login_shown(root)
    return out


def _receiver_available() -> bool:
    """Whether the browse receiver's code can be imported."""
    try:
        from keepfold import browse_serve  # noqa: F401
    except ImportError:
        return False
    except Exception:  # noqa: BLE001
        log.exception("browse receiver import failed")
        return False
    return True
