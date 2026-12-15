"""RR-36: every fixed string an agent can see, with its size, and the total per app profile
(`keepfold agent-text`), so a prompt-budget change shows up in one place. Only what the code and
the skill ship: server instructions, tool descriptions, `next` hints, SKILL.md, the prime hook's
templates and the rule-file block; vault text (claims, pages) is never part of it.
"""

from __future__ import annotations

from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SKILL = ("skills", "keepfold", "SKILL.md")  # a checkout only: the wheel does not ship the skill
HOOK_TEMPLATES = ("HEAD", "NEXT", "TAGGED", "NUDGE")  # keepfold.prime_hook's output
HINTS = ("OFFER", "MOCK_BRIEF", "ASK_FOCUS")  # tools.hints `next` text not named *_NEXT
# mcp_tools.add: a wrong-kind or undated add, and an application whose eligibility is unknown
ADD_HINTS = ("NO_DATE", "EXAM_HINT", "PLAN_HINT", "PROFILE_ASK")
# The channels that reach an app (by profiles.norm name): MCP reaches every client; the Claude
# Code plugin (skill and hooks) only Claude; Connect's rule file Cursor, VS Code and Codex.
PLUGIN_APPS = ("claude",)
RULE_APPS = ("cursor", "visualstudiocode", "copilot", "codex")
# The "five" tools profile (mcp.tools: five) sees its own instructions and descriptions instead of
# the full set; the skill's modes/*.md are read only when a mode runs, so they get their own row.
FIVE = "five"
MODES = "modes"
FULL_ONLY = ("mcp_server.INSTRUCTIONS", "mcp_server.DESCRIPTIONS[")  # label prefixes


def _text(v) -> str | None:
    if isinstance(v, str):
        return v
    if isinstance(v, dict) and v and all(isinstance(x, str) for x in v.values()):
        return "\n".join(f"{k}: {x}" for k, x in v.items())
    return None


def sources() -> list[tuple[str, str, str]]:
    """(label, channel mcp|plugin|rules, text) of every fixed agent-facing string."""
    from keepfold import mcp_server, packs, prime_hook
    from keepfold.tools import add, hints

    out = [
        ("mcp_server.INSTRUCTIONS", "mcp", mcp_server.INSTRUCTIONS),
        ("mcp_server.INSTRUCTIONS_FIVE", FIVE, mcp_server.INSTRUCTIONS_FIVE),
    ]
    out += [
        (f"mcp_server.FIVE_DESCRIPTIONS[{k}]", FIVE, v)
        for k, v in mcp_server.FIVE_DESCRIPTIONS.items()
    ]
    out += [(f"mcp_tools.add.{k}", "mcp", getattr(add, k)) for k in ADD_HINTS]
    out += [(f"mcp_server.DESCRIPTIONS[{k}]", "mcp", v) for k, v in mcp_server.DESCRIPTIONS.items()]
    out += [  # labelled mcp_server.X, where these lived, so reports compare across versions
        (f"mcp_server.{k}", "mcp", t)
        for k, v in sorted(vars(hints).items())
        if k.isupper() and (k.endswith("_NEXT") or k in HINTS) and (t := _text(v))
    ]
    if (p := REPO.joinpath(*SKILL)).is_file():
        out.append(("/".join(SKILL), "plugin", p.read_text(encoding="utf-8")))
    skill = REPO.joinpath(*SKILL).parent
    out += [
        ("/".join((*SKILL[:-1], "modes", f.name)), MODES, f.read_text(encoding="utf-8"))
        for f in sorted(skill.joinpath("modes").glob("*.md"))
    ]
    out += [(f"prime_hook.{k}", "plugin", getattr(prime_hook, k)) for k in HOOK_TEMPLATES]
    out.append(("packs.rule_block (no vault)", "rules", packs.rule_block(None)))
    out.append(("packs.USE_TEXT", "rules", packs.USE_TEXT))
    return out


def channels(app: str) -> set[str]:
    from keepfold.profiles import norm

    n = norm(app)
    return (
        {"mcp"}
        | ({"plugin"} if any(a in n for a in PLUGIN_APPS) else set())
        | ({"rules"} if any(a in n for a in RULE_APPS) else set())
        | ({n} & {FIVE, MODES})
    )


def sizes(data: dict, srcs: list[tuple[str, str, str]]) -> list[tuple[str, int]]:
    """(profile match or 'unknown', chars of fixed text that app can see) per profile, then the
    "five" tools profile (its own instructions and descriptions, the rest of MCP's text) and the
    skill's modes (read on demand, so in no app's row)."""
    names = [p["match"] for p in data["profiles"]] + ["unknown"]
    out = [(n, sum(len(t) for _, c, t in srcs if c in channels(n))) for n in names]
    five = sum(
        len(t) for lbl, c, t in srcs if c == FIVE or c == "mcp" and not lbl.startswith(FULL_ONLY)
    )
    return [*out, (FIVE, five), (MODES, sum(len(t) for _, c, t in srcs if c == MODES))]
