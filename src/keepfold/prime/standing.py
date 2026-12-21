"""The owner's standing lines: Core, Always, Goals and Learned lately.

Small blocks put in front of the ranked Preferences, each outside the preferences cap so that no
prompt pushes them out: the pinned Core lines, the owner's own safety lines (Always), the goals
that match the prompt, and the newest unconfirmed guesses that match it. Part of `keepfold.prime`.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date

from keepfold import claims, needs, origin, poison, xray
from keepfold.planner.assessments import _upcoming
from keepfold.planner.plans import ended
from keepfold.vault import Vault, is_private

from . import claimlines, matching, pages

__all__ = [
    "LEARNED_HEAD",
    "LEARNED_MAX",
    "LEARNED_PAGES",
    "CORE_MAX",
    "CORE_HEAD",
    "ALWAYS_HEAD",
    "ALWAYS_LINES",
    "ALWAYS_MAX",
    "ALWAYS_PAGES",
    "_ALWAYS",
    "GOALS_HEAD",
    "GOALS_LINES",
    "GOALS_MAX",
    "core_lines",
    "always_match",
    "always_lines",
    "goal_lines",
    "learned",
]

# the newest unconfirmed guesses that match the prompt, outside the preference cap
LEARNED_HEAD, LEARNED_MAX, LEARNED_PAGES = "Learned lately (ask)", 2, ("profile", "preferences")
# me/core.md: the user's pinned lines, first in every prime, whole lines within this many chars
CORE_MAX, CORE_HEAD = 500, "Core"
# the owner's own safety lines, right after Core in every prime, whole lines within this many
# chars, out of the preferences cap; never ranked, so no prompt pushes them out
ALWAYS_HEAD, ALWAYS_LINES, ALWAYS_MAX = "Always", 3, 240
ALWAYS_PAGES = ("profile", "preferences", "setup")
_ALWAYS = needs.SAFETY_EN  # the words live with the standing-need lexicon
# me/goals.md's `## Now` lines that best match the prompt, a block this long at most, outside the
# preferences cap
GOALS_HEAD, GOALS_LINES, GOALS_MAX = "Goals", 2, 150


def core_lines(
    vault: Vault,
    served: dict,
    today: str,
    withheld: set[str] = frozenset(),
    ids: dict | None = None,
    mute: set[str] = frozenset(),
) -> list[str]:
    """me/core.md's live lines the user wrote or confirmed (the ones `served` labels plain),
    verbatim (claim id and `(since …)` stripped) in page order, as many whole lines as fit
    CORE_MAX; [] with no page, a withheld or private page. Agent, exposed or relayed lines are
    never pinned, and a line whose id (`ids`) is muted in the X-ray is left out."""
    note = None if "core" in withheld else pages.me(vault, "core")
    if note is None or is_private(note):
        return []
    out, size = [], 0
    for (page, sec, text), (label, _) in served.items():
        line = f"- {claims.strip_since(text)}"
        if (
            page != "core"
            or label
            or claims.expired(text, today)
            or (ids or {}).get((page, sec, text)) in mute
        ):
            continue
        if size + bool(out) + len(line) <= CORE_MAX:  # a line that does not fit is dropped whole
            size += bool(out) + len(line)
            out.append(line)
    return out


def always_match(line: str) -> bool:
    """Does `line` name a safety need (an allergy, an intolerance, a diet, accessibility, a
    medical matter)? A guess is asked this before its "Keep in every chat?"."""
    return bool(_ALWAYS.search(line))


def _always_items(
    vault: Vault, page: str, *, served: dict, today: str, ids: dict, mute: set[str], withheld, allow
) -> Iterator[tuple[str, str, bool, str | None]]:
    """(section name, labelled list line, labelled?, `^c-…` id or None) of the claim lines of one
    page the always tier reads; nothing for a withheld or private page. `allow` (an agent
    profile's sections) does not limit the profile page, which is served as `learned`."""
    if page in withheld or (note := pages.me(vault, page)) is None or is_private(note):
        return
    ok = (lambda h: True) if allow is None or page == "profile" else (lambda h, p=page: allow(p, h))
    for head, _, items in claimlines.claim_items(vault, page, ok, served, today, ids, mute):
        name = head[3:].strip()
        for _, line, lab, cid in items:
            yield name, line, lab, cid


def always_lines(
    vault: Vault,
    served: dict,
    today: str,
    ids: dict,
    mute: set[str],
    *,
    withheld: set[str] = frozenset(),
    allow=None,
    pinned: list[str] = (),
) -> list[tuple[str, str | None, str]]:
    """The always tier: [(served line, `^c-…` id or None, bare text)] of the user's own lines
    (served plain: never a guess) on ALWAYS_PAGES that `always_match` (section name included),
    ALWAYS_LINES whole lines within ALWAYS_MAX at most, page order, newest first in a section.
    Computed per call after `mute` (X-ray mutes, held and cross-app lines), `withheld` and
    private pages and `allow` (an agent profile's sections; the profile page as `learned`);
    never a `pinned` (Core) line again."""
    seen = {claims.norm(ln) for ln in pinned}
    out, size = [], 0
    for page in ALWAYS_PAGES:
        items = _always_items(
            vault,
            page,
            served=served,
            today=today,
            ids=ids,
            mute=mute,
            withheld=withheld,
            allow=allow,
        )
        for name, line, lab, cid in items:
            bare = line[2:]
            text = f"- [{name}] {bare}"
            if lab or claims.norm(bare) in seen or not always_match(f"{name}: {bare}"):
                continue
            if len(out) < ALWAYS_LINES and size + bool(out) + len(text) <= ALWAYS_MAX:
                size += bool(out) + len(text)
                out.append((text, cid, bare))
                seen.add(claims.norm(bare))
    return out


def goal_lines(
    vault: Vault,
    prompt: str,
    served: dict,
    today: str,
    *,
    ids: dict,
    mute: set[str],
    withheld: set[str] = frozenset(),
    allow=None,
) -> list[tuple]:
    """[(labelled line, `^c-…` id)] of me/goals.md's live `## Now` lines (claim_items: muted
    ones out), the ones sharing more prompt words (`matching.terms`, the preference lines' word
    match) first, else claim_items' order, never a guess (`(ask)`) before the user's own line;
    GOALS_LINES at most. With no live `## Now` line, one derived line (`_derived_goal`, no id).
    [] for a withheld, missing or private page, or a `## Now` that `allow(page, heading)` (an agent
    profile) refuses."""
    if "goals" in withheld or (note := pages.me(vault, "goals")) is None or is_private(note):
        return []
    if allow is not None and not allow("goals", "now"):
        return []
    want = matching.terms(prompt)
    items = sorted(
        [
            (line, cid)
            for _, _, got in claimlines.claim_items(
                vault, "goals", lambda h: h == "now", served, today, ids, mute
            )
            for _, line, _, cid in got
        ],
        key=lambda x: -sum(t in x[0].removesuffix(" (ask)").lower() for t in want),
    )
    items = matching.owner_first(items, lambda x: "now", lambda x: x[0].endswith(" (ask)"))
    return items[:GOALS_LINES] or _derived_goal(vault, today)


def _derived_goal(vault: Vault, today: str) -> list[tuple]:
    """One computed line (never written): the open tracks' titles and the next dated
    assessment. [] when there is neither."""
    tracks = [
        origin.neutral(str(n.fields.get("title") or n.id))
        for n in vault.iter_notes("track")
        if not is_private(n) and not ended(n)
    ]
    test = next((a for a in _upcoming(vault, date.fromisoformat(today)) if not a["private"]), None)
    parts = [f"Studying {', '.join(tracks[:3])}"] if tracks else []
    if test:
        name = origin.neutral(test["title"] or test["company"] or test["id"])
        parts.append(f"next: {name} on {test['date'][:10]}")
    return [("- " + "; ".join(parts), "")] if parts else []


def learned(
    rows: list[dict],
    served: dict,
    prompt: str,
    today: str,
    *,
    mute: set[str],
    pins: set[str],
    withheld: set[str] = frozenset(),
    allow=None,
) -> list[tuple]:
    """The "Learned lately" candidates, newest first: [(served line, `^c-…` id)] of the live
    unconfirmed guesses (served ` (ask)`) on LEARNED_PAGES that share a prompt word
    (`matching.terms`, with their section's name as the preference lines match), never a muted,
    X-ray pinned (Preferences leads with it), withheld or `allow`-refused one.
    `rows`: claims.tiers'."""
    want, out = matching.terms(prompt), []
    for r in rows:
        key, cid = (r["page"], r["section"], r["text"]), xray.claim(r["id"])
        # a guess or a late relay: a line only past its half-life is no "learned lately"
        if (
            r["page"] in LEARNED_PAGES
            and r["page"] not in withheld
            and served.get(key, ("",))[0]
            and (r["tier"] in ("agent", "exposed") or claims.late_relay(r))
            and cid not in mute
            and cid not in pins
            and not claims.expired(r["text"], today)
            and (allow is None or r["page"] == "profile" or allow(r["page"], r["section"]))
            and any(t in f"{r['section']} {r['text']}".lower() for t in want)
        ):
            line = origin.neutral(f"- [{r['section']}] ") + poison.frame(
                origin.neutral(claims.strip_since(r["text"])), origin.AI
            )
            out.append((str(r["day"] or ""), r["line_no"], line + " (ask)", cid))
    out.sort(reverse=True)
    return [(line, cid) for _, _, line, cid in out]
