"""The `chat:` settings in ~/.keepfold/config.yaml: defaults, validation, read and save."""

from __future__ import annotations

import math

from keepfold import ask, taint

__all__ = ["LENGTH", "DEFAULTS", "_valid", "get_settings", "save_settings"]

LENGTH = {"short": 300, "normal": 700, "long": 1500}  # answer length -> max_tokens

DEFAULTS = {
    "length": "normal",
    "temperature": 0.2,
    "passages": 5,  # of ask.PASSAGE characters
    "sources": dict(ask.SOURCES),
    "history": True,
}


def _valid(key: str, v) -> bool:
    num = isinstance(v, int | float) and not isinstance(v, bool) and math.isfinite(v)
    return {
        "length": lambda: v in LENGTH,
        "temperature": lambda: num and 0 <= v <= 1,
        "passages": lambda: num and v == int(v) and 4 <= v <= 12,
        "history": lambda: isinstance(v, bool),
        "sources": lambda: (
            isinstance(v, dict)
            and set(v) <= set(ask.SOURCES)
            and all(isinstance(x, bool) for x in v.values())
        ),
    }.get(key, lambda: False)()


def get_settings(config: dict | None = None) -> dict:
    """The chat settings; a missing or bad value is its default."""
    cfg = (taint.config() if config is None else config).get("chat")
    cfg = cfg if isinstance(cfg, dict) else {}
    out = {k: cfg[k] if k in cfg and _valid(k, cfg[k]) else v for k, v in DEFAULTS.items()}
    out["sources"] = {**ask.SOURCES, **out["sources"]}
    out["passages"] = int(out["passages"])
    return out


def save_settings(body: dict) -> dict:
    """Validate `body` (some of DEFAULTS' keys), merge it into the saved settings and return
    them; ValueError names the first bad field."""
    if extra := set(body) - set(DEFAULTS):
        raise ValueError(f"unknown setting {sorted(extra)[0]!r}")
    for k, v in body.items():
        if not _valid(k, v):
            raise ValueError(
                {
                    "length": "length must be short, normal or long",
                    "temperature": "temperature must be a number from 0 to 1",
                    "passages": "passages must be a whole number from 4 to 12",
                    "history": "history must be true or false",
                    "sources": "sources must map notes, chats, browsing and private "
                    "to true or false",
                }[k]
            )

    def merge(cfg: dict) -> dict:  # under the config lock
        cur, old = get_settings(cfg), cfg.get("chat")
        new = {**cur, **body, "sources": {**cur["sources"], **body.get("sources", {})}}
        return {"chat": {**(old if isinstance(old, dict) else {}), **new}}

    taint.write_config(merge)
    return get_settings()
