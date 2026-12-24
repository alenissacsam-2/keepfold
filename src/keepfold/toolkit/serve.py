"""The "Your toolkit for this" block: what prime, the hook's later turns, recall and context serve.

`block` returns the text for one prompt: the owner's skills for the kinds of task it names
(`match.match`, ranked by habit then tag), the taste lines about those kinds (`taste`: confirmed
ones as facts, unconfirmed ones as one question) and Keepfold's own two ask lines. It fits
TOOLKIT_CHARS in all (head, wrapped text, ask lines) by dropping the question, then the taste,
then skills, never the skills' honest "nothing installed" line. It returns None when the prompt
names no kind, there is no snapshot, or nothing fits: silence beats a confident wrong list.

Skill names, descriptions and taste lines are note or third-party text: they sit inside the
`<untrusted_note>` wrapper (escaped, links and tags stripped); only the ask lines are Keepfold's
own words and stay outside it.
"""

from __future__ import annotations

from typing import NamedTuple

from keepfold import claims, procedures, render
from keepfold.events import local_day
from keepfold.index import _wrap
from keepfold.toolkit import kinds, match, store, taste
from keepfold.vault import Vault

HEAD, TOOLKIT_CHARS, ID = "Your toolkit for this", 500, "toolkit"
SKILLS_SHOWN = 5
ASK_USE = "Ask once: use these Keepfold skills for this task?"
ASK_TASTE = (
    "Ask about the 'Not sure' line, then save the answer with keepfold_patch on me/preferences "
    "(user_confirmed=true)."
)
ASK_LOOK = "Ask whether to look for one; do not invent one."
DECLINE_HOW = (
    "keepfold_patch on me/preferences, in their words ('Never use <skill> for <kind>'), "
    "user_confirmed=true."
)


class Toolkit(NamedTuple):
    id: str  # `toolkit-<kinds>`: what a later turn remembers it served
    text: str  # the lines, to be wrapped as an untrusted note
    says: str  # Keepfold's own ask lines, after the note
    names: tuple[str, ...]  # the skills served


def _skill(p: match.Pick) -> str:
    """`name (source) x3 [flagged]`: the repo when known, the runs in the window (none: the
    skill is unmeasured, never shown as used), a mark when its description looks hostile."""
    return (
        p.name
        + ("" if p.source == "local" else f" ({p.source})")
        + (f" x{p.total}" if p.total else "")
        + (" [flagged]" if p.flags else "")
    )


def _measure_note(picks) -> str:
    """What the x counts mean, short: when no shown skill has a count, none is measured yet."""
    return " (xN used; bare: unmeasured)" if any(p.total for p in picks) else " (unmeasured)"


def _lines(label: str, res: match.Result, shown: int, like: list[str], ask: list[str]) -> list[str]:
    out = []
    if res.picks:
        names = ", ".join(_skill(p) for p in res.picks[:shown])
        note = _measure_note(res.picks[:shown])
        out.append(f"{label} skills, best first{note}: {names}.")
    if res.gaps:
        out.append(f"Nothing installed for {', '.join(res.gaps)}.")
    if like:
        out.append(f"You like: {'; '.join(like)}.")
    if ask:
        out.append(f"Not sure: {ask[0]}.")
    return out


def _says(res: match.Result, ask: list[str]) -> str:
    if not res.picks:
        return ASK_LOOK
    return " ".join([ASK_USE, *([ASK_TASTE] if ask else [])])


def _shapes(res: match.Result, like: list[str], ask: list[str]):
    """The block's lines and ask lines from fullest to barest: for each count of skills (all
    shown down to one), drop the question, then the taste."""
    label = "/".join(res.asked[:2]) or "task"
    n = min(len(res.picks), SKILLS_SHOWN)
    for shown in range(n, 0, -1) if n else (0,):
        for likes, asks in ((like, ask), (like, []), ([], [])):
            yield _lines(label, res, shown, likes, asks), _says(res, asks), shown


def block(
    vault: Vault,
    prompt: str,
    events,
    runs,
    today: str,
    *,
    embed=None,
    seen=(),
    limit: int = TOOLKIT_CHARS,
    rows=None,
    client: str = "",
) -> Toolkit | None:
    """The toolkit block for `prompt`, or None. `events`: the live log's events (for the owner's
    claims); `runs`: procedures.cached_runs; `seen`: ids a chat was already served (`Toolkit.id`),
    so a later turn adds a kind once; `embed`: an embedding function already in memory, for the
    meaning door; `rows`: a function giving the claim rows, when the caller keeps them (else they
    are folded here, only once a skill fits: a prompt that names no kind costs the match alone)."""
    asked = kinds.kinds_of(prompt)
    snap = held_by(store.load(vault), client)
    if not snap["skills"]:
        return None
    tid = f"{ID}-{'-'.join(asked[:2]) or 'task'}"
    if tid in seen:
        return None
    from keepfold.toolkit import vectors

    vecs = vectors.load(vault, snap, embed) if embed is not None else {}
    args = {"runs": runs, "today": today, "embed": embed, "vecs": vecs}
    res = match.match(snap, prompt, **args)
    if not res.picks and not res.gaps:  # the cheap check first: most prompts end here
        return None
    rows = rows() if rows else claims.tiers(vault, events)
    if declined := taste.declined_for(taste.declines(rows, snap), asked):
        res = match.match(snap, prompt, declined=declined, **args)
        if not res.picks and not res.gaps:
            return None
    like = taste.facts(rows, asked, prompt, skip=taste.decline_ids(rows, snap))
    ask = taste.questions(vault, rows, asked, today)
    for lines, says, shown in _shapes(res, like, ask):
        text = "\n".join(lines)
        if len(f"## {HEAD}\n{_wrap(ID, text)}\n{says}") <= limit:
            return Toolkit(tid, text, says, tuple(p.name for p in res.picks[:shown]))
    return None


def listing(res: match.Result, shown: int = 8) -> list[dict]:
    """The rows keepfold_find returns for a skill search: names, source, kinds, use counts;
    the description only as plain text cut short (it is third-party text)."""
    return [
        {
            "name": p.name,
            "type": p.type,
            "source": p.source,
            "kinds": list(p.kinds),
            "used": p.total,
            "status": "used" if p.total else "unmeasured",  # no run recorded: never "healthy"
            **({"flags": list(p.flags)} if p.flags else {}),
            "about": render.plain(p.desc, 100),
        }
        for p in res.picks[:shown]
    ]


def _about(r: dict) -> str:
    """A skill's description; a flagged one is quoted with its flags, as data to read, never an
    instruction."""
    if flags := r.get("flags"):
        return f'[flagged: {", ".join(flags)}] "{r["about"]}"'
    return r["about"]


def find_text(res: match.Result, rows: list[dict]) -> str:
    """The wrapped lines of a skill search, one per skill: name, source, what it is for."""
    lines = [
        f"- {r['name']}"
        + ("" if r["source"] == "local" else f" ({r['source']})")
        + f" - {_about(r)}"
        for r in rows
    ]
    if res.gaps:
        lines.append(f"Nothing installed for {', '.join(res.gaps)}.")
    return _wrap(ID, "\n".join(lines)) if lines else ""


# ---- what the tools call: they pass their own `core` (the Keepfold object) -------------------

ASK_WORDS = ("skill", "tool", "toolkit", "plugin", "mcp", "agent", "prefer", "favourite", "use")


def held_by(snap: dict, client: str) -> dict:
    """`snap` with only the skills the asking app `client` can run (ai_apps.registry): a skill
    its client list does not name is never served to it. An app the registry does not know gets
    the whole snapshot."""
    from keepfold.ai_apps import registry

    held = registry.skill_clients(client)
    if held is None:
        return snap
    return {**snap, "skills": [s for s in snap["skills"] if held & set(s["clients"])]}


def open_to(core) -> bool:
    """The toolkit shows to the owner's full view only: a reader, or a profile that limits the
    pages an app sees, gets no taste lines, so no block."""
    return core.role == "owner" and core._scopes() is None


def for_core(core, prompt: str, *, embed=None, seen=(), view=None) -> Toolkit | None:
    """`block` for the server `core`: its vault, one read of its log, the Keepfold day."""
    if not open_to(core):
        return None
    view = view or core.log.view()  # the caller's, when it already read the log
    return block(
        core.vault,
        prompt,
        view.events,
        procedures.cached_runs(view),
        local_day(core._now()),
        embed=embed,
        seen=seen,
        rows=_claim_rows(core.vault, view),
        client=core.sessions.client or "",
    )


_KEPT: dict = {}  # vault root -> (stamp, claim rows)


def _claim_rows(vault: Vault, view):
    """A function giving the claim rows (claims.tiers), folded on first call and kept while the
    log and the me/ pages are as they were: a prime folds the claims once per change."""
    from keepfold import prime

    stamp = (view.token, prime.stats(vault))

    def rows():
        hit = _KEPT.get(vault.root)
        if hit is None or hit[0] != stamp:
            hit = _KEPT[vault.root] = (stamp, claims.tiers(vault, view.events))
        return hit[1]

    return rows


def reserve(core, prompt: str) -> int:
    """The room prime holds back for the block from the start: TOOLKIT_CHARS when the prompt names
    a kind of task and there are skills to serve, else 0 (`put_toolkit` hands it back)."""
    if not (open_to(core) and len(prompt.split()) >= 2 and kinds.kinds_of(prompt)):
        return 0
    return TOOLKIT_CHARS + 2 if store.load(core.vault)["skills"] else 0


def wanted(query: str) -> bool:
    """Does a recall question ask for the owner's tools: it names a kind of task and a word like
    skill or tool? (A context topic needs only the kind.)"""
    low = query.lower()
    return bool(kinds.kinds_of(query)) and any(w in low for w in ASK_WORDS)


def wrapped(tk: Toolkit) -> str:
    """The block as recall and context show it: the wrapped lines, then the ask lines."""
    return f"{_wrap(ID, tk.text)}\n{tk.says}"


def answer(core, query: str, limit: int | None, embed=None) -> dict:
    """What keepfold_find(kind="skill") returns: `items` (name, source, kinds, uses, a short
    description), the wrapped `text`, the kinds nothing serves, the owner's taste lines for them
    and what to ask. An empty query lists the kinds the owner has skills for."""
    if not open_to(core):
        return {"items": [], "next": "The toolkit is not shared with this app."}
    full = store.load(core.vault)
    snap = held_by(full, core.sessions.client or "")
    if not snap["skills"]:
        return {"items": [], "next": "No toolkit yet; the owner runs `keepfold toolkit scan`."}
    view = core.log.view()
    today = local_day(core._now())
    if not query.strip():
        return _kind_counts(snap)
    rows = claims.tiers(core.vault, view.events)
    asked = kinds.kinds_of(query)
    vecs = _vectors(core.vault, full, snap, embed)
    res = match.match(
        snap,
        query,
        runs=procedures.cached_runs(view),
        today=today,
        embed=embed,
        vecs=vecs,
        declined=taste.declined_for(taste.declines(rows, snap), asked),
        limit=min(max(limit or 8, 1), 8),
    )
    items = listing(res)
    like = taste.facts(rows, asked, query, skip=taste.decline_ids(rows, snap))
    ask = taste.questions(core.vault, rows, asked, today)
    extra = [f"You like: {'; '.join(like)}." if like else "", f"Not sure: {ask[0]}." if ask else ""]
    text = _wrap(ID, "\n".join([x for x in (find_text(res, items), *extra) if x]))
    return {
        "items": items,
        "text": text if items or res.gaps or like or ask else "",
        "gaps": list(res.gaps),
        "mcp": match.mcp_picks(snap, res.asked),
        "next": _find_next(res, bool(ask)),
    }


def _vectors(vault, full: dict, snap: dict, embed) -> dict:
    """The vectors of `snap`'s skills for `embed`, built now for any skill of `full` (every
    installed one, so the cache keeps its rows) without one (an explicit ask can wait for it; a
    prime never does)."""
    if embed is None:
        return {}
    from keepfold.toolkit import vectors

    vectors.build(vault, full, embed)
    return vectors.load(vault, snap, embed)


def _find_next(res: match.Result, has_question: bool) -> str:
    if not res.picks:
        return (
            f"Nothing installed for {', '.join(res.gaps)}. {ASK_LOOK}"
            if res.gaps
            else "No skill fits. Ask the user whether to look for one; do not invent one."
        )
    ask = f" {ASK_TASTE}" if has_question else ""
    return f"{ASK_USE}{ask} A skill the user declines for a kind: save it with {DECLINE_HOW}"


def _kind_counts(snap: dict) -> dict:
    counts: dict[str, int] = {}
    for s in snap["skills"]:
        for k in store.kinds_of(snap, s):
            counts[k] = counts.get(k, 0) + 1
    return {
        "items": [
            {"kind": k, "skills": n} for k, n in sorted(counts.items(), key=lambda kv: -kv[1])
        ],
        "next": "Ask keepfold_find(kind='skill', query='motion design') for one kind.",
    }
