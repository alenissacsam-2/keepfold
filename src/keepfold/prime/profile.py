"""The Profile block: the `summary:` of me/profile.md or its live claim lines."""

from __future__ import annotations

import re

from keepfold import (
    claims,
    origin,
)
from keepfold.vault import (
    Vault,
)

from . import claimlines
from .claimlines import _guess_framed
from .matching import owner_first, terms
from .pages import _sections, me

__all__ = [
    "PROFILE_TEMPLATE",
    "_NAV_LINE",
    "_first_paragraph",
    "profile_summary",
]


PROFILE_TEMPLATE = "Who I am"  # the me/profile.md summary `keepfold init` writes (cli.ME_PAGES)

# relink's navigation lines (`Up: [[x]]`, `People: [[people]]`, `Topics: [[a]], [[b]]`)
_NAV_LINE = re.compile(r"\s*\w+:\s*\[\[[^\]]*\]\](?:\s*,\s*\[\[[^\]]*\]\])*\s*")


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


def profile_summary(
    vault: Vault,
    today: str,
    served: dict | None = None,
    held_ids: set[str] = frozenset(),
    prompt: str | None = None,
) -> str:
    """The `summary:` of me/profile.md, else its first paragraph, without lines past their
    `(until …)` day on local day `today` (agenda 4); "" when absent. The init template's
    summary carries no fact, so its live claim lines stand in for it, less those whose id is
    in `held_ids` (R3-3, `held`); with a `prompt` (A21) best match first (pref_rows' word
    match), newest first on a tie, never a guess before the user's own line of its section.
    A claim line gets its `served` label (B3: an agent or exposed line is ` (ask)`, as in
    claim_items)."""
    profile = me(vault, "profile")
    summary = str(profile.fields.get("summary") or "").strip() if profile else ""
    labels = {t: lab for (p, _, t), (lab, _) in (served or {}).items() if p == "profile" and lab}
    if summary == PROFILE_TEMPLATE:
        ids = claimlines.claim_ids(vault) if held_ids else {}
        lines = [
            (head, claims.strip_id(ln))
            for sec in _sections(profile.body)
            if (head := sec.partition("\n")[0][3:].strip()).lower() not in claims.RESERVED
            for ln in sec.splitlines()[1:]
            if ln.startswith("- ")
            and ids.get(("profile", head, claims.strip_id(ln)[2:].strip())) not in held_ids
        ]
        if prompt is not None:
            want = terms(prompt)
            lines = sorted(
                reversed(lines), key=lambda x: -sum(t in f"{x[0]} {x[1][2:]}".lower() for t in want)
            )  # stable: newest first
            lines = owner_first(lines, lambda x: x[0], lambda x: x[1][2:].strip() in labels)
        text = "\n".join(ln for _, ln in lines)
    else:
        text = summary or (_first_paragraph(profile.body) if profile else "")

    def label(ln: str) -> str:
        lab = labels.get(claims.strip_id(ln)[2:].strip()) if ln.startswith("- ") else None
        if not lab:
            return origin.neutral(claims.strip_since(ln))
        return _guess_framed(origin.neutral(claims.strip_since(claims.strip_id(ln))), lab) + lab

    # G6: template claim lines are held (`held_ids`) until Keep; free text has no Keep
    return "\n".join(
        label(ln)
        for ln in text.splitlines()
        if not claims.expired(ln, today)
        and (summary == PROFILE_TEMPLATE or not claims.unsafe(ln, "profile"))
    ).strip()
