"""The night's plan proposals: a placement-prep plan filed as a project.

`plan` is pure: each project page (not private, not shipped or archived) whose title reads as
placement prep (loops.PLACEMENT_TITLE) and that no track links yet. `run` makes one `move_plan`
card per project (night.proposals.make_tidy), while `tidy.room` lasts. Create adds a track on
the placement path that links the project (night.tidy); the project stays. Nothing is written
before the click, and a card the owner dismissed never comes back."""

from __future__ import annotations

from collections import Counter
from datetime import datetime

from keepfold import loops
from keepfold.night import proposals, tidy
from keepfold.vault import VaultError, is_private

DONE = ("shipped", "archived")


def plan(vault) -> dict[str, str]:
    """{project id: title} of the placement-prep projects no track links (module docstring)."""
    linked = ""
    for path in vault.note_paths("track"):
        try:
            n = vault.read("track", path.stem)
        except VaultError:
            continue
        linked += f"{n.fields.get('summary') or ''}\n{n.body}\n"
    out = {}
    for path in sorted(vault.note_paths("project")):
        try:
            n = vault.read("project", path.stem)
        except VaultError:
            continue
        title = str(n.fields.get("title") or n.id)
        if (
            loops.PLACEMENT_TITLE.search(title)
            and not is_private(n)
            and n.fields.get("status") not in DONE
            and f"[[{n.id}" not in linked
        ):
            out[n.id] = title
    return out


def run(vault, *, now: datetime | None = None, until: float | None = None, guard=None) -> Counter:
    """One tick: a card per project `plan` finds, while `tidy.room` lasts. Counts
    {found, proposed}."""
    import time
    from contextlib import nullcontext

    found = plan(vault)
    out: Counter = Counter(found=len(found))
    left = tidy.room(vault, now)
    for pid, title in found.items():
        if left <= 0 or (until and time.monotonic() >= until):
            break
        with guard or nullcontext():
            made = proposals.make_tidy(
                vault,
                "move_plan",
                [pid],
                sources=[pid],
                quotes=[title],
                before=f"{title}: a project",
                after=f"{title}: a plan in Placement prep",
                why="the project reads as placement prep",
                extra={"name": title[:80], "project": pid},
                now=now,
            )
        left -= made is not None
        out["proposed"] += made is not None
    return out
