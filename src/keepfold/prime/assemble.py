"""keepfold_prime's blocks before Related, in order, within one character budget."""

from __future__ import annotations

from datetime import datetime

from keepfold import (
    claims,
    review,
)
from keepfold.events import View, local_day
from keepfold.index import _neutralise, _wrap
from keepfold.vault import (
    Vault,
)

from . import memo, morning_letter
from .attempt import ATTEMPT_HEAD, attempt_line, named_problem
from .budget import PRIME_CAPS, PRIME_MAX, PRIME_PROMPT, fit, more, putter
from .claimlines import LEGEND, cross_app
from .memo import _folds, _use, log_view
from .morning_letter import LETTER_ID, LETTER_MAX, LETTER_ONLY, LETTER_SAYS
from .pages import WITHHELD
from .preferences import pref_rows, warm
from .profile import profile_summary
from .standing import (
    ALWAYS_HEAD,
    CORE_HEAD,
    GOALS_HEAD,
    GOALS_MAX,
    LEARNED_HEAD,
    LEARNED_MAX,
    always_lines,
    core_lines,
    goal_lines,
    learned,
)
from .teaching import contract, contract_core

__all__ = [
    "core",
]


def core(
    vault: Vault,
    prompt: str,
    events: list[dict] | View,
    now: datetime,
    withheld: set[str] = frozenset(),
    xr: dict | None = None,
    allow=None,
    client: str | None = None,
    rank: str | None = None,
    letter: bool = False,
    reserve: int = 0,
) -> tuple[list[str], list[int]]:
    """keepfold_prime's blocks before Related, and the budget left: (parts, [chars left]).
    Order: Core, Always (D19 §4.3, `always_lines`, out of the preferences cap), Profile, Goals
    (`goal_lines`, GOALS_MAX, outside the preferences cap),
    Teaching contract (core), the legend, Preferences (the owner's
    standing text), Learned lately (A21: `learned`'s newest LEARNED_MAX lines, left out of
    Profile and Preferences), then the prompt's Attempt first line.
    `events`: the log as a list, or its View (R72: no copy, and the folds are K memos; a list
    that has the View's ids in its order is taken for the View). `withheld`: bare ids of me/
    pages left out (a non-owner server or an agent profile);
    `allow(page, heading)`: the preference and personality sections an agent profile allows
    (None: all). The X-ray's pinned claims lead Preferences and muted ones are left out; `xr`,
    if given, gets the `served` and `trimmed` ids by block (keepfold.xray). `client`: the AI app
    asking (R5d, `cross_app`; None: not known). `rank` (D12 B4): "words" ranks Preferences by
    words even with a warm embedder; else (None, "meaning") by meaning when this process has
    it (`similarity`). `xr` also gets the `rank` used. `letter` (LETTERP; the owner's full
    prime and the hook's first; never with `allow`): the morning letter's lines
    (`letter_lines`) follow Learned lately's guesses, inside their own untrusted_note, once a
    day: `xr`'s `served.letter` marks them served (delta.letter_served)."""
    prompt = prompt[:PRIME_PROMPT]
    parts: list[str] = []
    left = [PRIME_MAX - reserve]  # `reserve`: the caller's own first block (HANDOFF)
    put = putter(parts, left)
    view = log_view(vault, events) if memo.MEMO else None
    events = events.events if isinstance(events, View) else events  # read-only: never mutated here
    f = _folds(vault, events, view, local_day(now), client)
    rows, served, xs, ids = f["rows"], f["served"], f["xs"], f["ids"]
    if f["ctx"] is not None:
        from keepfold import prime_specs

        cross = prime_specs.cached_cross_app(view, f["ctx"])
    else:
        cross = cross_app(vault, events, client, rows)
    # R3-3: as muted while its pair waits; R5d: another app's guesses until the owner's yes
    waits = f["held"] | cross
    xs = {**xs, "mute": xs["mute"] | waits}
    if pinned := core_lines(vault, served, local_day(now), withheld, ids, xs["mute"]):
        put(CORE_HEAD, "\n".join(pinned), "me/core", PRIME_MAX)  # first and whole, never shrunk
    always = always_lines(vault, served, local_day(now), ids, xs["mute"], withheld, allow, pinned)
    if always:  # whole lines within ALWAYS_MAX already, so never shrunk either
        put(ALWAYS_HEAD, "\n".join(ln for ln, _, _ in always), "me", PRIME_MAX)
    kept = {c for _, c, _ in always if c}  # served once: out of Profile and Preferences
    # the core and the always lines are the user's own preferences, so they come out of their cap
    pref_cap = max(0, PRIME_CAPS["preferences"] - (PRIME_MAX - left[0]))
    # A21: the slot's lines leave Profile and Preferences (one place each); its room is kept
    # from the start, outside the preferences cap
    got = learned(rows, served, prompt, local_day(now), xs["mute"], xs["pin"], withheld, allow)[
        :LEARNED_MAX
    ]
    new = fit([ln for ln, _ in got], "me", PRIME_CAPS["learned"], left[0])
    slot = [c for _, c in got[: len(new)]]
    room = len(f"## {LEARNED_HEAD}\n{_wrap('me', chr(10).join(new))}") + 2 if new else 0
    left[0] -= room
    # LETTERP: the letter's room is kept from the start too, its first whole lines that fit
    keep: list[str] = []
    # it covers the whole vault, so an app with its own profile (`allow`) gets none
    for ln in morning_letter.letter_lines(vault, events, now) if letter and allow is None else ():
        say = f"{LETTER_SAYS}\n{_wrap('letter', chr(10).join([*keep, ln]))}"
        if len(f"## {LETTER_ONLY}\n{say}") + 2 > min(LETTER_MAX, left[0]):
            break
        keep.append(ln)
    say = f"{LETTER_SAYS}\n{_wrap('letter', chr(10).join(keep))}" if keep else ""
    lroom = len(f"## {LETTER_ONLY}\n{say}") + 2 if say else 0
    left[0] -= lroom
    summary = (
        ""
        if "profile" in withheld
        else profile_summary(vault, local_day(now), served, waits | set(slot) | kept, prompt)
    )
    if summary:
        put("Profile", summary, "me/profile", PRIME_CAPS["profile"])
    # PLAN §13.2 idea 1: whole lines (not fit: its 40-char heading room would cost this small
    # block a line), else the user's own best line cut by put (a guess is never cut: its "(ask)")
    goals = goal_lines(vault, prompt, served, local_day(now), ids, xs["mute"], withheld, allow)
    best = goals[:1]
    while goals and len(
        f"## {GOALS_HEAD}\n" + _wrap("me/goals", "\n".join(ln for ln, _ in goals))
    ) > min(GOALS_MAX, left[0]):
        goals.pop()
    goals = goals or [g for g in best if not g[0].endswith(" (ask)")]
    if goals:
        put(GOALS_HEAD, "\n".join(ln for ln, _ in goals), "me/goals", GOALS_MAX)
    goal_ask = (
        any(ln.endswith(" (ask)") for ln, _ in goals)
        and bool(parts)
        and parts[-1].startswith(f"## {GOALS_HEAD}\n")
    )
    if "teaching-contract" not in withheld and (
        rules := contract_core(
            contract(
                vault,
                set(),
                events,
                None if f["ctx"] is None else lambda: review.cached_outside_lines(view, f["ctx"]),
            )
        )
    ):
        # whole rules that fit, else the first one cut by put
        lines = (
            fit(rules, "me/teaching-contract", PRIME_CAPS["contract"], left[0], "contract")
            or rules[:1]
        )
        put(
            "Teaching contract (core)",
            "\n".join(lines),
            "me/teaching-contract",
            PRIME_CAPS["contract"],
            more(len(rules) - len(lines), "contract"),
        )
    # R13b's `back` and the use order: review.reinforced once (_folds)
    meaning = rank != "words"
    rows = pref_rows(
        vault,
        prompt,
        served,
        local_day(now),
        [*pinned, *(f"- {b}" for _, _, b in always)],
        withheld,
        allow,
        ids,
        {**xs, "mute": xs["mute"] | set(slot) | kept},
        f["back"],
        _use(vault, f, view, events, local_day(now)),
        meaning,
    )
    # the prompt's Attempt first line follows Preferences (the owner's standing text first, so
    # it stays the same from chat to chat) and still comes out of the preferences cap
    problem = named_problem(vault, prompt)
    attempt = attempt_line(problem) if problem else ""
    cap = pref_cap - (len(f"## {ATTEMPT_HEAD}\n{attempt}") + 2 if attempt else 0)
    # the legend only when an (ask) line can be served: the Preferences fit below has no more
    # room than this one, so it serves a prefix of these lines
    asks = {r[3] for r in rows if r[4]}
    shown = fit([r[3] for r in rows], "me", cap, left[0])
    if asks.intersection(shown) or " (ask)" in summary or new or goal_ask:
        put("How to read the claims", LEGEND)
    if prefs := fit([r[3] for r in rows], "me", cap, left[0], "preference"):
        put("Preferences", "\n".join(prefs), "me", cap, more(len(rows) - len(prefs), "preference"))
    elif n := len(withheld & {"preferences", "personality"}):
        put("Preferences", WITHHELD.format(n=n))  # no "not recorded" nag: /keepfold home asks
    left[0] += room + lroom
    if new:
        put(LEARNED_HEAD, "\n".join(new), "me", PRIME_CAPS["learned"])
    if say and new and parts and parts[-1].startswith(f"## {LEARNED_HEAD}\n"):
        parts[-1] += f"\n{say}"  # Keepfold's own line, then the letter in its own note
        left[0] -= len(say) + 1
    elif say:
        parts.append(f"## {LETTER_ONLY}\n{say}")
        left[0] -= len(parts[-1]) + 2
    if attempt:
        put(ATTEMPT_HEAD, attempt)
    if xr is not None:
        heads = {b.split("\n", 1)[0][3:] for b in parts}
        # A21: the profile's claim lines served whole, by id (a free-text summary: the page)
        body = set(next((b for b in parts if b.startswith("## Profile\n")), "").splitlines())
        prof = {f"- {claims.strip_since(t)}": c for (p, _, t), c in ids.items() if p == "profile"}
        lines = [
            prof[k]
            for ln in summary.splitlines()
            if (k := ln.removesuffix(" (ask)")) in prof and _neutralise(ln) in body
        ]
        xr["served"] = {
            "core": [
                c
                for (p, _, t), c in ids.items()
                if p == "core" and f"- {claims.strip_since(t)}" in pinned
            ],
            "always": [c for _, c, _ in always if c] * (ALWAYS_HEAD in heads),
            "profile": lines or ["me/profile"] * ("Profile" in heads),
            "learned": slot,
            "letter": [LETTER_ID] if say else [],
            "goals": [c for _, c in goals if c] * (GOALS_HEAD in heads),
            "preferences": [r[6] for r in rows[: len(prefs)] if r[6]],
            "contract": ["me/teaching-contract"] * ("Teaching contract (core)" in heads),
        }
        xr["trimmed"] = {"preferences": [r[6] for r in rows[len(prefs) :] if r[6]]}
        # shortcut: a model error inside similarity still says "meaning" here; it falls back
        # to words quietly, as before WB4
        xr["rank"] = "meaning" if meaning and warm() and rows else "words"
    return parts, left
