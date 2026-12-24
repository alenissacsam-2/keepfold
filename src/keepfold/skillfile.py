"""A playbook as an agentskills.io skill: `<dest>/<name>/SKILL.md` with `name` and `description`
frontmatter and the playbook's body, so Claude Code, Codex and Hermes can run it. Read back
with `hermes_import.skills` (the same format). Only the owner's non-private playbooks."""

from __future__ import annotations

import re
from pathlib import Path

from keepfold import poison
from keepfold.prime import PLAYBOOK_TAG
from keepfold.prime.playbook_block import withheld_playbooks
from keepfold.vault import Vault, VaultError, is_private

NAME_MAX, DESC_MAX = 64, 1024  # agentskills.io limits


def warning(skill_md: Path) -> str | None:
    """A warning line when the body of the SKILL.md at `skill_md` reads like an instruction to
    the AI (poison.instruction_like), else None. Warn only: a skill may quote such a phrase."""
    if hit := poison.instruction_like(skill_md.read_text(encoding="utf-8")):
        return f"Warning: this skill reads like an instruction to the AI ({hit}); read it first."
    return None


def export(vault: Vault, playbook: str, dest: Path) -> Path:
    """Write playbook `playbook` as `<dest>/<name>/SKILL.md` and return that file. `dest` is
    checked like any export (outside the vault, new or empty). A page that is not a playbook,
    is private, or is an AI app's and unconfirmed (it may hold web text) is refused."""
    from keepfold.catalog import page_slug
    from keepfold.events import EventLog
    from keepfold.export_notes import check_dest

    n = vault.read("note", playbook)
    if PLAYBOOK_TAG not in (n.fields.get("tags") or []):
        raise VaultError("invalid_argument", f"{playbook} is not a playbook.")
    if is_private(n):
        raise VaultError("invalid_argument", f"{playbook} is private and is not exported.")
    if playbook in withheld_playbooks(vault, {playbook}, list(EventLog(vault).iter_events())):
        raise VaultError("invalid_argument", f"{playbook} came from an AI app; confirm it first.")
    root = check_dest(dest, vault)
    name = page_slug(playbook)[:NAME_MAX].rstrip("-") or "playbook"
    desc = " ".join(str(n.fields.get("summary") or n.fields.get("title") or playbook).split())
    out = root / name / "SKILL.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    desc = re.sub(r"[\"\n]", " ", desc)[:DESC_MAX]
    text = f"---\nname: {name}\ndescription: {desc}\n---\n\n{n.body.strip()}\n"
    out.write_bytes(text.encode())
    return out
