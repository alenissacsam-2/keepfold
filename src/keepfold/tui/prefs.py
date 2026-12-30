"""The settings the shell page edits, and the intro's once-a-day memory.

Reads and writes touch disk, so the loop never calls them: the Settings page runs `read` and
`write` through the spawner. Every config write goes through `taint.write_config` (the one
config writer); the language is stored as `app.language` the way the app's language route stores
it, the edition through `flags.set_edition`, the rest in the `shell:` block.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from pathlib import Path

from keepfold import kfhome
from keepfold.tui.canvas import Style, detect_depth

# (key, options), in the order the page lists them; app.language's options come from i18n
SHELL = {
    "shell.open": ("shell", "help"),
    "shell.intro": ("always", "daily", "never"),
    "shell.motion": ("full", "reduced", "off"),
    "shell.colour": ("auto", "16", "none"),
    "shell.accent": ("vermilion", "ink"),
}
DEFAULTS = {key: options[0] for key, options in SHELL.items()}
LANGUAGE, EDITION = "app.language", "edition"
AUTO = "auto"  # app.language not chosen: the OS decides
KEYS = (LANGUAGE, EDITION, *SHELL)
DRAFT_CODES: set[str] = set()  # drafts among the languages: `read` fills it, drawing only looks


def read() -> tuple[dict[str, str], dict[str, tuple[str, ...]]]:
    """(the current value of every key, the options of every key), from the config on disk."""
    from keepfold import flags, i18n, taint

    cfg = taint.config()
    block = _block(cfg, "shell")
    values = {key: block.get(key.split(".")[1]) for key in SHELL}
    values = {k: v if v in SHELL[k] else DEFAULTS[k] for k, v in values.items()}
    meta = i18n.languages()
    codes = tuple(m["code"] for m in meta)
    DRAFT_CODES.clear()
    DRAFT_CODES.update(m["code"] for m in meta if "draft" in (m.get("status") or ""))
    app = _block(cfg, "app")
    chosen = app.get("language")
    values[LANGUAGE] = chosen if chosen in codes else AUTO
    values[EDITION] = flags.edition()
    options = {**SHELL, LANGUAGE: (AUTO, *codes), EDITION: tuple(flags.EDITIONS)}
    return {k: values[k] for k in KEYS}, {k: options[k] for k in KEYS}


def write(key: str, value: str) -> None:
    """Store one setting. ValueError for a key or value that is not one of the choices."""
    from keepfold import flags, taint

    name = key.split(".")[-1]
    if key in SHELL and value in SHELL[key]:
        taint.write_config(lambda cfg: {"shell": {**_block(cfg, "shell"), name: value}})
    elif key == EDITION:
        flags.set_edition(value)
    elif key == LANGUAGE:
        taint.write_config(lambda cfg: {"app": _language(_block(cfg, "app"), value)})
        from keepfold.tui import messages

        messages.reset_language()
    else:
        raise ValueError(key)


def _block(cfg: dict, name: str) -> dict:
    block = cfg.get(name)
    return dict(block) if isinstance(block, dict) else {}


def _language(app: dict, value: str) -> dict:
    app.pop("language", None)
    return app if value == AUTO else {**app, "language": value}


def style_for(values: Mapping[str, str], env: Mapping[str, str]) -> Style:
    """How cells are written for these settings (NO_COLOR in `env` wins over `shell.colour`)."""
    return Style(detect_depth(env, values["shell.colour"]), values["shell.accent"])


# ---------- the intro, once a day ----------


def _day_file() -> Path:
    return kfhome.home() / "cache" / "shell-intro-day"


def intro_due(mode: str | None, today: date) -> bool:
    """Whether the intro plays: `always` (and anything unknown) yes, `never` no, `daily` only
    when it has not played yet on this local calendar day."""
    if mode == "never":
        return False
    if mode != "daily":
        return True
    try:
        return _day_file().read_text(encoding="ascii").strip() != today.isoformat()
    except OSError, ValueError:  # no record yet, or one that cannot be read
        return True


def mark_intro_played(today: date) -> None:
    """Remember that the intro played today. A failure only means it may play again."""
    path = _day_file()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(today.isoformat(), encoding="ascii")
    except OSError:
        pass
