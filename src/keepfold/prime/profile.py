"""The Profile block: the `summary:` of me/profile.md, or its live claim lines.

Part of `keepfold.prime`. The init template's summary carries no fact, so for it the page's own
live claim lines stand in, best match for the prompt first.
"""

from __future__ import annotations

import re

from keepfold import claims, origin
from keepfold.vault import Vault

from . import claimlines, matching, pages

__all__ = [
    "PROFILE_TEMPLATE",
    "_NAV_LINE",
    "_first_paragraph",
    "profile_summary",
]

PROFILE_TEMPLATE = "Who I am"  # the me/profile.md summary `keepfold init` writes (cli.ME_PAGES)

# relink's navigation lines (`Up: [[x]]`, `People: [[people]]`, `Topics: [[a]], [[b]]`)
_NAV_LINE = re.compile(r"\s*\w+:\s*\[\[[^\]]*\]\](?:\s*,\s*\[\[[^\]]*\]\])*\s*")
SUMMARY_MAX = 300
# who the user is (course, year, goal) before where they can be found (handles, links)
_ABOUT = re.compile(r"course|degree|b\.?tech|major|student|year|semester|college|univers|goal|aim")
_HANDLE = re.compile(r"@|https?:|github|linkedin|twitter|handle|username|e-?mail|account")


def _rank(head: str, line: str) -> int:
    """0 for a line about the user's study or goal, 2 for an account handle or link, else 1."""
    text = f"{head} {line}".lower()
    return 2 if _HANDLE.search(text) else 0 if _ABOUT.search(text) else 1


def _first_paragraph(body: str) -> str:
    """The first paragraph of a note body that is not only headings or navigation links."""
    for para in body.strip().split("\n\n"):
        text = "\n".join(
            ln
            for ln in para.splitlines()
            if not ln.lstrip().startswith("#") and not _NAV_LINE.fullmatch(ln)
        )
        if text.strip():
            return text.strip()
    return ""


def _template_lines(vault: Vault, profile, labels: dict, held_ids: set[str], prompt) -> str:
    """The live claim lines of the profile page, less those whose id is in `held_ids`. With a
    `prompt`: best match first (the preference lines' word match), newest first on a tie, never
    a guess before the user's own line of its section. Course, year and goal lines come before
    account handles."""
    ids = claimlines.claim_ids(vault) if held_ids else {}
    lines = [
        (head, claims.strip_id(ln))
        for sec in pages._sections(profile.body)
        if (head := sec.partition("\n")[0][3:].strip()).lower() not in claims.RESERVED
        for ln in sec.splitlines()[1:]
        if ln.startswith("- ")
        and ids.get(("profile", head, claims.strip_id(ln)[2:].strip())) not in held_ids
    ]
    if prompt is None:
        lines = sorted(lines, key=lambda x: _rank(*x))
    else:
        want = matching.terms(prompt)
        # reversed() stays: the stable sort then keeps equal keys newest first
        lines = sorted(  # noqa: C414
            reversed(lines),
            key=lambda x: (-sum(t in f"{x[0]} {x[1][2:]}".lower() for t in want), _rank(*x)),
        )
        lines = matching.owner_first(lines, lambda x: x[0], lambda x: x[1][2:].strip() in labels)
    return "\n".join(ln for _, ln in lines)


def _labelled(ln: str, labels: dict) -> str:
    """A profile line as served: neutralised, and with its `(ask)` label when it has one."""
    lab = labels.get(claims.strip_id(ln)[2:].strip()) if ln.startswith("- ") else None
    if not lab:
        return origin.neutral(claims.strip_since(ln))
    framed = claimlines._guess_framed(origin.neutral(claims.strip_since(claims.strip_id(ln))), lab)
    return framed + lab


def profile_summary(
    vault: Vault,
    today: str,
    served: dict | None = None,
    held_ids: set[str] = frozenset(),
    prompt: str | None = None,
) -> str:
    """The `summary:` of me/profile.md, else its first paragraph, without lines past their
    `(until …)` day on local day `today`; "" when absent. The init template's summary carries
    no fact, so its live claim lines stand in for it, less those whose id is in `held_ids`
    (`held`); with a `prompt` best match first, newest first on a tie, never a guess before
    the user's own line of its section. A claim line gets its `served` label (an agent or
    exposed line is ` (ask)`, as in claim_items)."""
    profile = pages.me(vault, "profile")
    summary = str(profile.fields.get("summary") or "").strip() if profile else ""
    labels = {t: lab for (p, _, t), (lab, _) in (served or {}).items() if p == "profile" and lab}
    is_template = summary in ("", PROFILE_TEMPLATE) and profile is not None
    if is_template:  # no summary of its own: the claim lines, else the first paragraph
        text = _template_lines(vault, profile, labels, held_ids, prompt)
        is_template = bool(text) or summary == PROFILE_TEMPLATE
        text = text or _first_paragraph(profile.body)
    else:
        cut = len(summary) > SUMMARY_MAX  # a cut summary ends in an ellipsis, like every cut
        text = summary[: SUMMARY_MAX - 1].rstrip() + "…" if cut else summary
    # template claim lines are held (`held_ids`) until Keep; free text has no Keep
    return "\n".join(
        _labelled(ln, labels)
        for ln in text.splitlines()
        if not claims.expired(ln, today) and (is_template or not claims.unsafe(ln, "profile"))
    ).strip()
