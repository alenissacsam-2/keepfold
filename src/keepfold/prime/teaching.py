"""The Teaching contract block: me/teaching-contract.md cut to its core rules.

Part of `keepfold.prime`: `contract` reads the page (without the lines changed outside Keepfold
until the owner keeps them) and `contract_core` keeps its rules, not its title or preamble.
"""

from __future__ import annotations

import re

from keepfold import review
from keepfold.contract import MAX_CHARS as CONTRACT_MAX
from keepfold.contract import scope_contract
from keepfold.events import EventLog
from keepfold.index import TRUNCATED
from keepfold.vault import Vault, page_file

__all__ = [
    "contract",
    "_CORE_HEAD",
    "_RULE",
    "_SENTENCE_END",
    "contract_core",
]


def contract(vault: Vault, domains: set, events=None, outside=None) -> str:
    """me/teaching-contract.md with the overrides of `domains`, cut at CONTRACT_MAX, without
    the lines changed outside Keepfold (review.outside_lines over `events`, else the log)
    until the owner keeps them. `outside`: a function that gives that fold's result (core's K
    memo), used instead of the fold."""
    p = page_file(vault.root, "me", "teaching-contract")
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


def _core_section(lines: list[str], at: int) -> list[str]:
    """The non-blank lines of the `## Core rules` section whose heading is `lines[at]`."""
    out = []
    for ln in lines[at + 1 :]:
        if ln.startswith("#"):
            break
        if ln.strip():
            out.append(ln.rstrip())
    return out


def _rule_leads(lines: list[str]) -> list[str]:
    """The lead of each top-level numbered or bulleted rule: its leading bold text, else its
    first sentence."""
    out = []
    for ln in lines:
        if not (m := _RULE.fullmatch(ln.rstrip())):  # indented lines are sub-points
            continue
        body = m.group(2)
        bold = re.match(r"\*\*(.+?)\*\*", body)
        lead = bold.group(0) if bold else _SENTENCE_END.split(body, maxsplit=1)[0]
        out.append(f"{m.group(1)} {lead}")
    return out


def contract_core(text: str) -> list[str]:
    """The contract's rules, not its title or preamble: the lines of a `## Core rules` (or
    `## Core`) section if there is one, else each top-level rule's lead, in order."""
    lines = text.splitlines()
    if lines and lines[0].strip() == "---":  # frontmatter
        end = next((i for i, ln in enumerate(lines[1:], 1) if ln.strip() == "---"), 0)
        lines = lines[end + 1 :]
    at = next((i for i, ln in enumerate(lines) if _CORE_HEAD.fullmatch(ln.rstrip())), None)
    return _rule_leads(lines) if at is None else _core_section(lines, at)
