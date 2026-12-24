"""The `/keepfold` skill copies Claude keeps (its Chat upload and the Claude Code plugin's cache)
compared with the skill this Keepfold ships, so a stale copy is reported."""

from __future__ import annotations

import os
from pathlib import Path

__all__ = (
    "CHAT_SKILL",
    "CODE_SKILL",
    "SKILL_ASSET",
    "SKILL_STALE",
    "_skill_hash",
    "skill_copies",
    "stale_skills",
    "check_skills",
    "check_skill_use",
)


# the skill copies Claude syncs or caches: claude.ai's uploaded skill (Chat, Cowork) under
# %LOCALAPPDATA%, and each cached version of the Claude Code plugin under ~/.claude
CHAT_SKILL = "Claude-Data/*/local-agent-mode-sessions/skills-plugin/*/*/skills/keepfold"
CODE_SKILL = ".claude/plugins/cache/keepfold/keepfold/*/skills/keepfold"
SKILL_ASSET = Path(__file__).parent.parent / "assets" / "skill"  # the wheel's copy (force-include)
SKILL_STALE = {
    "Claude Chat": "Your Claude Chat skill is older than this Keepfold: download "
    "keepfold-skill.zip and upload it again (Settings → Capabilities → Skills).",
    "Claude Code": "Your Claude Code plugin's skill is older than this Keepfold: run "
    "/plugin update keepfold@keepfold, then restart Claude Code.",
}


def _skill_hash(folder: Path, five: bool = False) -> str | None:
    """A hash of a skill folder's SKILL.md body (the frontmatter differs between copies by
    design) and its modes/*.md by name; `five`: as build_skills --five rewrites them. None
    when there is no SKILL.md or a file cannot be read."""
    import hashlib

    from keepfold.tools5 import five_text

    try:
        texts = {
            m.name: m.read_text(encoding="utf-8-sig")
            for m in sorted((folder / "modes").glob("*.md"))
        }
        body = (folder / "SKILL.md").read_text(encoding="utf-8-sig")
    except OSError:
        return None
    if body.startswith("---\n") and "\n---\n" in body[4:]:
        body = body[4:].split("\n---\n", 1)[1]
    h = hashlib.sha256()
    for name, text in [("SKILL.md", body), *texts.items()]:  # read_text made CRLF into LF
        h.update(f"{name}\0{five_text(text) if five else text}\0".encode())
    return h.hexdigest()


def skill_copies(
    local: str | Path | None = None, home: Path | None = None, shipped: Path | None = None
) -> dict[str, bool]:
    """App ("Claude Chat", "Claude Code") -> whether its installed keepfold skill matches
    this Keepfold's (`shipped`, either build), for each app with a copy found; a copy that
    matches is enough (old plugin versions stay cached). Read-only. {} when this Keepfold has
    no skill to compare with. `shipped` defaults to the wheel's copy (SKILL_ASSET), else the
    checkout's; `local` and `home` default to %LOCALAPPDATA% and the home folder."""
    from keepfold.update import CHECKOUT

    shipped = shipped or next(
        (p for p in (SKILL_ASSET, CHECKOUT / "skills" / "keepfold") if (p / "SKILL.md").is_file()),
        SKILL_ASSET,
    )
    want = {h for five in (False, True) if (h := _skill_hash(shipped, five))}
    if not want:
        return {}
    local = os.environ.get("LOCALAPPDATA") if local is None else local
    out = {}
    for app, base, pattern in (
        ("Claude Chat", local, CHAT_SKILL),
        ("Claude Code", home or Path.home(), CODE_SKILL),
    ):
        found = {_skill_hash(d) for d in Path(base).glob(pattern)} - {None} if base else set()
        if found:
            out[app] = bool(found & want)
    return out


def stale_skills(**kw) -> list[str]:
    """The message for each installed skill copy older than this Keepfold (skill_copies)."""
    return [SKILL_STALE[app] for app, ok in skill_copies(**kw).items() if not ok]


def check_skill_use() -> tuple[str, str, str, str]:
    """The honest limit of the toolkit's use counts: only Claude Code's hook records a skill run."""
    return (
        "PASS",
        "Skill use record",
        "hook-recorded on Claude Code only; Codex and Gemini rely on the model to log it",
        "",
    )


def check_skills(**kw) -> list[tuple[str, str, str, str]]:
    """One row per app with an installed keepfold skill: PASS when it matches this Keepfold's,
    else WARN with how to update it. No row when there is nothing to compare."""
    return [
        ("PASS", f"{app} skill", "same as this Keepfold", "")
        if ok
        else ("WARN", f"{app} skill", "older than this Keepfold", SKILL_STALE[app])
        for app, ok in skill_copies(**kw).items()
    ]
