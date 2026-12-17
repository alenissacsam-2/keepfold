"""The settings a backup carries: the allow-listed part of config.yaml, filtered by key name and by
what a value looks like, written into the zip as one small file, read back filtered again, and the
diff and apply steps a restore offers the caller."""

from __future__ import annotations

import logging
import re
import zipfile

from keepfold import taint
from keepfold.vault import VaultError

from . import paths

__all__ = (
    "MAX_SETTINGS",
    "SETTINGS_KEYS",
    "DENY",
    "_SECRETISH",
    "_DROP",
    "_clean",
    "settings",
    "_flat",
    "settings_diff",
    "apply_settings",
    "_settings_text",
    "_read_settings",
)


log = logging.getLogger("keepfold.backup")  # one name for the whole package, as before the split

MAX_SETTINGS = 1 << 20
# config.yaml keys a backup may carry; never `vault`, `backup`, `cloudllm`, `privacy`, `web`...
SETTINGS_KEYS = ("exclude", "browse", "chat", "mcp", "localllm", "git")
# inside them, a key whose name holds one of these is dropped (secrets, and any address: the
# localllm `url`, a cloud model's `base_url`)
DENY = (
    "key",
    "token",
    "secret",
    "passw",
    "credential",
    "auth",
    "cookie",
    "bearer",
    "url",
    "uri",
    "endpoint",
    "address",
    "host",
)
_SECRETISH = re.compile(r"AGE-SECRET-KEY-|\bsk-[A-Za-z0-9_-]{16,}|\bBearer\s", re.IGNORECASE)

_DROP = object()


def _clean(v, key: str = ""):
    """`v` without what must not travel: a dict key that holds a DENY word, a string that holds
    a link or looks like a key (an address, a secret), and what that leaves empty."""
    if isinstance(v, dict):
        out = {
            k: c
            for k, x in v.items()
            if isinstance(k, str)
            and not any(d in k.lower() for d in DENY)
            and (c := _clean(x, k)) is not _DROP
        }
        return out or _DROP
    if isinstance(v, list):
        out = [c for x in v if (c := _clean(x)) is not _DROP]
        return out or _DROP
    if isinstance(v, str) and ("://" in v or _SECRETISH.search(v)):
        return _DROP
    return v


def settings(cfg: dict | None = None) -> dict:
    """The part of config.yaml (`cfg`, default the live one) a backup carries: `SETTINGS_KEYS`
    only, each through `_clean`. Limit: a secret kept under an innocent key name and shaped like
    nothing in `_SECRETISH` is not caught; none of these sections holds one today."""
    cfg = taint.config() if cfg is None else cfg
    return {k: c for k in SETTINGS_KEYS if k in cfg and (c := _clean(cfg[k])) is not _DROP}


def _flat(d: dict, pre: str = "") -> dict[str, object]:
    """`d` as {dotted.key: leaf}; a list is one leaf."""
    out: dict[str, object] = {}
    for k, v in d.items():
        out.update(_flat(v, f"{pre}{k}.") if isinstance(v, dict) else {f"{pre}{k}": v})
    return out


def settings_diff(new: dict) -> list[tuple[str, object, object]]:
    """(key, this computer's value or None, the backup's value) for each setting in `new` that
    would change the live config."""
    old = _flat(taint.config())
    return [(k, old.get(k), v) for k, v in _flat(new).items() if old.get(k) != v]


def apply_settings(new: dict) -> None:
    """Write `new` (already allowed by `settings`: filtered again here) into config.yaml through
    `taint.write_config`: a section merges into this computer's, so what a backup never carries
    (an address, a key) stays as it is here."""
    new = settings(new)

    def merge(cfg: dict) -> dict:
        return {
            k: ({**cfg[k], **v} if isinstance(v, dict) and isinstance(cfg.get(k), dict) else v)
            for k, v in new.items()
        }

    taint.write_config(merge)


def _settings_text(cfg: dict) -> str:
    import io

    from ruamel.yaml import YAML

    if not (got := settings(cfg)):
        return ""
    buf = io.StringIO()
    YAML(typ="safe").dump(got, buf)
    return buf.getvalue()


def _read_settings(z: zipfile.ZipFile, warn: list[str] | None) -> dict | None:
    """The backup's settings, filtered again (a crafted zip must not slip a key in); None when
    there are none or the file is too big or unreadable (a warning then)."""
    try:
        info = z.getinfo(paths.SETTINGS_MEMBER)
    except KeyError:
        return None
    from ruamel.yaml import YAML, YAMLError

    try:
        if info.file_size > MAX_SETTINGS:
            raise ValueError
        got = YAML(typ="safe").load(z.read(info).decode("utf-8"))
        if not isinstance(got, dict):
            raise ValueError
        return settings(got) or None
    except ValueError, YAMLError, OSError, zipfile.BadZipFile, VaultError:
        msg = "The settings in this backup could not be read, so none were offered."
        log.warning("%s", msg)
        if warn is not None:
            warn.append(msg)
        return None
