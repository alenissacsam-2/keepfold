"""keepfold_prime's blocks before Related, put in order into one character budget.

`core` is the entry point (`keepfold.prime.core`). Its blocks, in order: Core, Always, Profile,
Goals, Teaching contract, the claim legend, Preferences, Learned lately and the prompt's Attempt
first line. Learned lately and the morning letter keep their room from the start, so the blocks
above never crowd them out. Each step below puts one block and leaves the rest of the budget in
`run.left`. Part of `keepfold.prime`.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

from keepfold import claims, review
from keepfold.events import View, local_day
from keepfold.index import _neutralise, _wrap
from keepfold.vault import Vault

from . import (
    attempt,
    budget,
    claimlines,
    memo,
    morning_letter,
    pages,
    preferences,
    profile,
    standing,
    teaching,
)

__all__ = [
    "core",
]


@dataclass
class _Run:
    """One `core` call: its inputs, the folds it shares and what the blocks have decided."""

    vault: Vault
    prompt: str
    now: datetime
    day: str  # the Keepfold day of `now`
    events: list[dict]
    view: View | None  # the log's View, when `events` is it (or a copy of it)
    withheld: set[str]
    allow: Callable | None
    folds: dict  # memo._folds: what no prompt changes
    claim_rows: list[dict]
    served: dict
    ids: dict
    xs: dict  # the X-ray settings, with `mute` widened by the held and cross-app lines
    waits: set[str]  # the claim ids muted while their pair waits or another app guessed them
    parts: list[str]
    left: list[int]  # [characters left], shared with `put`
    put: Callable[..., None]
    total: int  # the budget these blocks share: `core`'s `total` less the room it keeps
    pinned: list[str] = field(default_factory=list)  # Core's lines
    always: list[tuple] = field(default_factory=list)  # Always' (line, id, bare text)
    kept: set[str] = field(default_factory=set)  # ids Always served: out of Profile, Preferences
    pref_cap: int = 0  # what Preferences may use after Core and Always
    new: list[str] = field(default_factory=list)  # Learned lately's lines
    slot: list[str] = field(default_factory=list)  # their ids
    room: int = 0  # kept for Learned lately
    letter_say: str = ""  # the morning letter's text, "" for none
    letter_room: int = 0  # kept for the letter
    summary: str = ""  # Profile's text
    goals: list[tuple] = field(default_factory=list)
    goal_ask: bool = False  # does the Goals block hold an (ask) line?
    ranked: list[list] = field(default_factory=list)  # preferences.pref_rows' rows
    prefs: list[str] = field(default_factory=list)  # the Preferences lines that fit
    attempt: str = ""  # the Attempt first line


def _start(
    vault: Vault,
    prompt: str,
    events,
    now: datetime,
    *,
    withheld,
    allow,
    client,
    reserve: int,
    total: int,
    keep: int,
) -> _Run:
    """The shared state: the folds of the log and the vault's me/ pages, and the muted ids."""
    parts: list[str] = []
    # `reserve`: the caller's own first block (handoff); `keep`: room it holds back for its own
    # later blocks (Related)
    left = [total - reserve - keep]
    view = memo.log_view(vault, events) if memo.MEMO else None
    events = events.events if isinstance(events, View) else events  # read-only: never mutated here
    day = local_day(now)
    folds = memo._folds(vault, events, view, day, client)
    if folds["ctx"] is not None:
        from keepfold import prime_specs

        cross = prime_specs.cached_cross_app(view, folds["ctx"])
    else:
        cross = claimlines.cross_app(vault, events, client, folds["rows"])
    # a line is muted while its pair waits for the owner's keep, and another app's guesses stay
    # muted until the owner says yes
    waits = folds["held"] | cross
    xs = {**folds["xs"], "mute": folds["xs"]["mute"] | waits}
    return _Run(
        vault=vault,
        prompt=prompt,
        now=now,
        day=day,
        events=events,
        view=view,
        withheld=withheld,
        allow=allow,
        folds=folds,
        claim_rows=folds["rows"],
        served=folds["served"],
        ids=folds["ids"],
        xs=xs,
        waits=waits,
        parts=parts,
        left=left,
        put=budget.putter(parts, left),
        total=total - keep,
    )


def _put_core_and_always(run: _Run) -> None:
    """Core, then Always: the user's own pinned and safety lines, whole, never shrunk."""
    mute = run.xs["mute"]
    run.pinned = standing.core_lines(run.vault, run.served, run.day, run.withheld, run.ids, mute)
    if run.pinned:
        run.put(standing.CORE_HEAD, "\n".join(run.pinned), "me/core", run.total)
    run.always = standing.always_lines(
        run.vault,
        run.served,
        run.day,
        run.ids,
        mute,
        withheld=run.withheld,
        allow=run.allow,
        pinned=run.pinned,
    )
    if run.always:  # whole lines within ALWAYS_MAX already, so never shrunk either
        run.put(standing.ALWAYS_HEAD, "\n".join(ln for ln, _, _ in run.always), "me", run.total)
    run.kept = {c for _, c, _ in run.always if c}  # served once: out of Profile and Preferences
    # the core and the always lines are the user's own preferences, so they come out of their cap
    run.pref_cap = max(0, budget.PRIME_CAPS["preferences"] - (run.total - run.left[0]))


def _reserve_learned(run: _Run) -> None:
    """Keep Learned lately's room from the start, outside the preferences cap; its lines leave
    Profile and Preferences (one place each)."""
    got = standing.learned(
        run.claim_rows,
        run.served,
        run.prompt,
        run.day,
        mute=run.xs["mute"],
        pins=run.xs["pin"],
        withheld=run.withheld,
        allow=run.allow,
    )[: standing.LEARNED_MAX]
    run.new = budget.fit([ln for ln, _ in got], "me", budget.PRIME_CAPS["learned"], run.left[0])
    run.slot = [c for _, c in got[: len(run.new)]]
    block = f"## {standing.LEARNED_HEAD}\n{_wrap('me', chr(10).join(run.new))}"
    run.room = len(block) + 2 if run.new else 0
    run.left[0] -= run.room


def _reserve_letter(run: _Run, letter: bool) -> None:
    """Keep the morning letter's room from the start too: its first whole lines that fit."""
    keep: list[str] = []
    # it covers the whole vault, so an app with its own profile (`allow`) gets none
    lines = (
        morning_letter.letter_lines(run.vault, run.events, run.now)
        if letter and run.allow is None
        else ()
    )
    for ln in lines:
        say = f"{morning_letter.LETTER_SAYS}\n{_wrap('letter', chr(10).join([*keep, ln]))}"
        head = f"## {morning_letter.LETTER_ONLY}\n{say}"
        if len(head) + 2 > min(morning_letter.LETTER_MAX, run.left[0]):
            break
        keep.append(ln)
    say = f"{morning_letter.LETTER_SAYS}\n{_wrap('letter', chr(10).join(keep))}" if keep else ""
    run.letter_say = say
    run.letter_room = len(f"## {morning_letter.LETTER_ONLY}\n{say}") + 2 if say else 0
    run.left[0] -= run.letter_room


def _put_profile(run: _Run) -> None:
    """The Profile block, without the lines Always and Learned lately already serve."""
    if "profile" in run.withheld:
        return
    skipped = run.waits | set(run.slot) | run.kept
    run.summary = profile.profile_summary(run.vault, run.day, run.served, skipped, run.prompt)
    if run.summary:
        run.put("Profile", run.summary, "me/profile", budget.PRIME_CAPS["profile"])


def _put_goals(run: _Run) -> None:
    """The Goals block: whole lines (not `fit`: its 40-char heading room would cost this small
    block a line), else the user's own best line cut by `put` (a guess is never cut: its
    "(ask)")."""
    goals = standing.goal_lines(
        run.vault,
        run.prompt,
        run.served,
        run.day,
        ids=run.ids,
        mute=run.xs["mute"],
        withheld=run.withheld,
        allow=run.allow,
    )
    best = goals[:1]
    while goals and len(
        f"## {standing.GOALS_HEAD}\n" + _wrap("me/goals", "\n".join(ln for ln, _ in goals))
    ) > min(standing.GOALS_MAX, run.left[0]):
        goals.pop()
    goals = goals or [g for g in best if not g[0].endswith(" (ask)")]
    if goals:
        run.put(
            standing.GOALS_HEAD, "\n".join(ln for ln, _ in goals), "me/goals", standing.GOALS_MAX
        )
    run.goals = goals
    run.goal_ask = (
        any(ln.endswith(" (ask)") for ln, _ in goals)
        and bool(run.parts)
        and run.parts[-1].startswith(f"## {standing.GOALS_HEAD}\n")
    )


def _put_contract(run: _Run) -> None:
    """The Teaching contract block: the contract's rules, whole rules that fit, else the first
    one cut by `put`."""
    if "teaching-contract" in run.withheld:
        return
    ctx = run.folds["ctx"]
    outside = None if ctx is None else lambda: review.cached_outside_lines(run.view, ctx)
    rules = teaching.contract_core(teaching.contract(run.vault, set(), run.events, outside))
    if not rules:
        return
    cap = budget.PRIME_CAPS["contract"]
    lines = budget.fit(rules, "me/teaching-contract", cap, run.left[0], "contract") or rules[:1]
    run.put(
        "Teaching contract (core)",
        "\n".join(lines),
        "me/teaching-contract",
        cap,
        budget.more(len(rules) - len(lines), "contract"),
    )


def _put_preferences(run: _Run, rank: str | None) -> None:
    """The claim legend (only when an (ask) line can be served), then Preferences, which holds
    the owner's standing text first so it stays the same from chat to chat. The prompt's Attempt
    first line comes out of the preferences cap."""
    # the reinforcement fold and the use order come from the shared folds, once
    run.ranked = preferences.pref_rows(
        run.vault,
        run.prompt,
        run.served,
        run.day,
        [*run.pinned, *(f"- {b}" for _, _, b in run.always)],
        run.withheld,
        run.allow,
        run.ids,
        {**run.xs, "mute": run.xs["mute"] | set(run.slot) | run.kept},
        run.folds["back"],
        memo._use(run.vault, run.folds, run.view, run.events, run.day),
        rank != "words",
    )
    problem = attempt.named_problem(run.vault, run.prompt)
    run.attempt = attempt.attempt_line(problem) if problem else ""
    cap = run.pref_cap - (
        len(f"## {attempt.ATTEMPT_HEAD}\n{run.attempt}") + 2 if run.attempt else 0
    )
    # the legend only when an (ask) line can be served: the Preferences fit below has no more
    # room than this one, so it serves a prefix of these lines
    asks = {r[3] for r in run.ranked if r[4]}
    shown = budget.fit([r[3] for r in run.ranked], "me", cap, run.left[0])
    if asks.intersection(shown) or " (ask)" in run.summary or run.new or run.goal_ask:
        run.put("How to read the claims", claimlines.LEGEND)
    run.prefs = budget.fit([r[3] for r in run.ranked], "me", cap, run.left[0], "preference")
    if run.prefs:
        more = budget.more(len(run.ranked) - len(run.prefs), "preference")
        run.put("Preferences", "\n".join(run.prefs), "me", cap, more)
    elif n := len(run.withheld & {"preferences", "personality"}):
        run.put("Preferences", pages.WITHHELD.format(n=n))  # no "not recorded" nag


def _put_tail(run: _Run) -> None:
    """Learned lately, the morning letter after it, then the Attempt first line: the rooms kept
    from the start are given back first."""
    run.left[0] += run.room + run.letter_room
    if run.new:
        run.put(standing.LEARNED_HEAD, "\n".join(run.new), "me", budget.PRIME_CAPS["learned"])
    say = run.letter_say
    if say and run.new and run.parts and run.parts[-1].startswith(f"## {standing.LEARNED_HEAD}\n"):
        run.parts[-1] += f"\n{say}"  # Keepfold's own line, then the letter in its own note
        run.left[0] -= len(say) + 1
    elif say:
        run.parts.append(f"## {morning_letter.LETTER_ONLY}\n{say}")
        run.left[0] -= len(run.parts[-1]) + 2
    if run.attempt:
        run.put(attempt.ATTEMPT_HEAD, run.attempt)


def _profile_ids(run: _Run) -> list[str]:
    """The claim ids of the profile lines served whole (a free-text summary has none: the page
    counts)."""
    body = set(next((b for b in run.parts if b.startswith("## Profile\n")), "").splitlines())
    prof = {f"- {claims.strip_since(t)}": c for (p, _, t), c in run.ids.items() if p == "profile"}
    return [
        prof[k]
        for ln in run.summary.splitlines()
        if (k := ln.removesuffix(" (ask)")) in prof and _neutralise(ln) in body
    ]


def _record_served(run: _Run, xr: dict, rank: str | None) -> None:
    """Tell the X-ray which claim ids each block served or trimmed, and how Preferences ranked."""
    heads = {b.split("\n", 1)[0][3:] for b in run.parts}
    prefs = run.prefs
    xr["served"] = {
        "core": [
            c
            for (p, _, t), c in run.ids.items()
            if p == "core" and f"- {claims.strip_since(t)}" in run.pinned
        ],
        "always": [c for _, c, _ in run.always if c] * (standing.ALWAYS_HEAD in heads),
        "profile": _profile_ids(run) or ["me/profile"] * ("Profile" in heads),
        "learned": run.slot,
        "letter": [morning_letter.LETTER_ID] if run.letter_say else [],
        "goals": [c for _, c in run.goals if c] * (standing.GOALS_HEAD in heads),
        "preferences": [r[6] for r in run.ranked[: len(prefs)] if r[6]],
        "contract": ["me/teaching-contract"] * ("Teaching contract (core)" in heads),
    }
    xr["trimmed"] = {"preferences": [r[6] for r in run.ranked[len(prefs) :] if r[6]]}
    # shortcut: a model error inside similarity still says "meaning" here; it falls back to words
    # quietly
    xr["rank"] = "meaning" if rank != "words" and preferences.warm() and run.ranked else "words"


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
    total: int = budget.PRIME_MAX,
    keep: int = 0,
) -> tuple[list[str], list[int]]:
    """keepfold_prime's blocks before Related, and the budget left: (parts, [chars left]), in
    the order the module docstring gives. `events`: the log as a list, or its View (no copy, and
    the folds come from the fold caches; a list that has the View's ids in its order is taken
    for the View). `withheld`: bare ids of me/ pages left out (a non-owner server or an agent
    profile); `allow(page, heading)`: the preference and personality sections an agent profile
    allows (None: all). The X-ray's pinned claims lead Preferences and muted ones are left out;
    `xr`, if given, gets the `served` and `trimmed` ids by block, and the `rank` used.
    `client`: the AI app asking (`cross_app`; None: not known). `rank`: "words" ranks
    Preferences by words even with a warm embedder; else by meaning when this process has it
    (`similarity`). `letter` (the owner's full prime and the hook's first; never with `allow`):
    the morning letter's lines follow Learned lately's guesses, once a day. `reserve`:
    characters the caller keeps for its own first block. `total`: the character budget (the AI
    app's profile `prime_chars`); `keep`: of it, characters held back from these blocks for the
    caller's own later ones, left out of `left` and not counted against the Preferences cap."""
    run = _start(
        vault,
        prompt[: budget.PRIME_PROMPT],
        events,
        now,
        withheld=withheld,
        allow=allow,
        client=client,
        reserve=reserve,
        total=total,
        keep=keep,
    )
    _put_core_and_always(run)
    _reserve_learned(run)
    _reserve_letter(run, letter)
    _put_profile(run)
    _put_goals(run)
    _put_contract(run)
    _put_preferences(run, rank)
    _put_tail(run)
    if xr is not None:
        _record_served(run, xr, rank)
    return run.parts, run.left
