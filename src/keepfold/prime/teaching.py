"""The Teaching contract block: me/teaching-contract.md cut to its core rules."""

from __future__ import annotations

import re

from keepfold import (
    review,
)
from keepfold.contract import MAX_CHARS as CONTRACT_MAX
from keepfold.contract import scope_contract
from keepfold.events import EventLog
from keepfold.index import TRUNCATED
from keepfold.vault import (
    Vault,
)

__all__ = [
    "contract",
    "_CORE_HEAD",
    "_RULE",
    "_SENTENCE_END",
    "contract_core",
]


def contract(vault: Vault, domains: set, events=None, outside=None) -> str:
    """me/teaching-contract.md with the overrides of `domains`, cut at CONTRACT_MAX, without
    the lines changed outside Keepfold (R5a, review.outside_lines over `events`, else the log)
    until the owner keeps them. `outside`: a function that gives that fold's result (core's K
    memo), used instead of the fold."""
    p = vault.root / "me/teaching-contract.md"
    raw = p.read_bytes().decode("utf-8") if p.is_file() else ""
    if raw:
        if outside is None:
            evs = EventLog(vault).iter_events() if events is None else events
            lines = review.outside_lines(vault, evs)
        else:
            lines = outside()
        out = {x["key"] for x in lines if x["page"] == "teaching-contract"}
        if out:
            raw = "".join(
                ln
                for ln in raw.splitlines(keepends=True)
                if review.line_key("teaching-contract", ln) not in out
            )
    text = scope_contract(raw, domains)
    if len(text) > CONTRACT_MAX:
        text = text[: CONTRACT_MAX - len(TRUNCATED)].rstrip() + TRUNCATED
    return text


_CORE_HEAD = re.compile(r"##\s+core(\s+rules)?\s*", re.IGNORECASE)
_RULE = re.compile(r"(\d+[.)]|[-*+])\s+(.*)")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s")


def contract_core(text: str) -> list[str]:
    """CONSENSUS item 3: the contract's rules, not its title or preamble. The lines of a
    `## Core rules` (or `## Core`) section if there is one, else each top-level numbered or
    bulleted rule's lead (its leading bold text, else its first sentence), in order."""
    lines = text.splitlines()
    if lines and lines[0].strip() == "---":  # frontmatter
        end = next((i for i, ln in enumerate(lines[1:], 1) if ln.strip() == "---"), 0)
        lines = lines[end + 1 :]
    at = next((i for i, ln in enumerate(lines) if _CORE_HEAD.fullmatch(ln.rstrip())), None)
    if at is not None:
        out = []
        for ln in lines[at + 1 :]:
            if ln.startswith("#"):
                break
            if ln.strip():
                out.append(ln.rstrip())
        return out
    out = []
    for ln in lines:
        if not (m := _RULE.fullmatch(ln.rstrip())):  # indented lines are sub-points
            continue
        body = m.group(2)
        bold = re.match(r"\*\*(.+?)\*\*", body)
        lead = bold.group(0) if bold else _SENTENCE_END.split(body, maxsplit=1)[0]
        out.append(f"{m.group(1)} {lead}")
    return out
