"""The light part of keepfold_prime: the pinned Core, Profile, claim legend, Preferences and the
teaching-contract core, built from a Vault and the event log alone. It never imports the `mcp`
SDK, numpy or `keepfold.semantic` and never builds the Index, so the `keepfold prime-hook` process
stays fast on a large vault; the MCP server adds the Related block on top
(tools.keepfold.Keepfold.keepfold_prime). Preferences rank by meaning only with an embedder that
process already loaded.
"""

from __future__ import annotations

import json
import os
import re
import sys
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

from keepfold import (
    access,
    cascade,
    claims,
    implicit,
    lesson_health,
    needs,
    origin,
    poison,
    render,
    review,
    tombstone,
    xray,
)
from keepfold.contract import MAX_CHARS as CONTRACT_MAX
from keepfold.contract import scope_contract
from keepfold.events import _VIEWS, EventLog, View, local_day, parse_ts
from keepfold.index import STOPWORDS, TRUNCATED, _edge_targets, _neutralise, _wrap
from keepfold.textnorm import WORD_RE
from keepfold.vault import (
    HEADING_RE,
    ID_RE,
    UNCHECKED_RE,
    Vault,
    VaultError,
    invalid,
    is_private,
    read_notes,
    scan_secrets,
)

CONTEXT_MAX = 2400  # characters, about 600 tokens
# keepfold_prime: one cheap first call per chat, about 500 tokens
PRIME_MAX, PRIME_PROMPT = 2000, 2000
PRIME_CAPS = {
    "profile": 250,
    "preferences": 800,
    "contract": 400,
    "related": 450,
    "mistakes": 250,
    "learned": 250,
    "intentions": 360,
}  # R08: only when one is active
# A21 (D2 L1): the newest unconfirmed guesses that match the prompt, outside the preference cap
LEARNED_HEAD, LEARNED_MAX, LEARNED_PAGES = "Learned lately (ask)", 2, ("profile", "preferences")
# LETTERP (PLAN §13.2 idea 2): the morning letter's lines (night.letter: counts and public hub
# titles) once a day, in Learned lately after its guesses, whole lines within LETTER_MAX
LETTER_MAX, LETTER_SAYS = 350, "The user's morning letter, served once today:"
LETTER_ONLY = "Learned lately"  # the block's head with the letter and no guess (no "(ask)")
LETTER_ID = "me/letter"  # its X-ray id: a prime that served it records served.letter
NIGHT_SOURCE, NIGHT_FACTS = "night", "night_facts"  # night.record.SOURCE, night.extract.FACTS
# me/core.md: the user's pinned lines, first in every prime, whole lines within this many chars
CORE_MAX, CORE_HEAD = 500, "Core"
# D19 §4.3: the owner's own safety lines, right after Core in every prime, whole lines within
# this many chars, out of the preferences cap; never ranked, so no prompt pushes them out
ALWAYS_HEAD, ALWAYS_LINES, ALWAYS_MAX = "Always", 3, 240
ALWAYS_PAGES = ("profile", "preferences", "setup")
_ALWAYS = needs.SAFETY_EN  # the words live with the standing-need lexicon
# PLAN §13.2 idea 1: me/goals.md's `## Now` lines that best match the prompt, a block this
# long at most, outside the preferences cap
GOALS_HEAD, GOALS_LINES, GOALS_MAX = "Goals", 2, 150
VEC_CACHE = 5000  # line vectors kept for a long-running server; past it the cache starts over
# Q4b: a preference line under semantic.min_cos() still counts as a match by meaning when its
# cosine is within PREF_NEAR of the prompt's best line and at most PREF_DROP under the floor
# (loop eval, must-serve of 37: bge-small 25 -> 30, EmbeddingGemma 29 -> 33)
PREF_NEAR, PREF_DROP = 0.05, 0.12
# PHASE3 H3: served claim labels and ranking
LEGEND = "(ask) = check with the user. [AI] guess; unmarked = [you]."
ASK_WEIGHT = 0.3
# phase4-wiki §7.2: the me/personality.md sections keepfold_context serves, by scope
PERSONALITY_HEADINGS = {
    "all": ("communication", "how i think"),
    "communication": ("communication",),
    "learning": ("how i think",),
}
NOT_RECORDED = "not recorded yet; ask the user and save it with keepfold_patch."
# Sections that say how to work with the user in any chat; when no line matches the prompt,
# these lead, and situational ones (Projects, Coursework, …) wait for a match.
GENERAL_SECTIONS = ("communication", "working with ai", "learning", "how i think")
# Words that say what to do, not what about: "revise" must not pull a line that says
# "revised a dissertation". Prime-only; index.STOPWORDS stays as search needs it.
TASK_WORDS = frozenset(
    (
        "revise",
        "revision",
        "help",
        "make",
        "write",
        "solve",
        "explain",
        "learn",
        "study",
        "practice",
        "practise",
        "today",
        "tomorrow",
        "please",
        "want",
        "need",
        "can",
        "how",
        "what",
        "why",
        "show",
        "give",
        "tell",
        "let",
        "lets",
        "get",
        "use",
    )
)
# Study abbreviations in a prompt -> the long words preference lines use. The match is a
# substring test, so only expansions of 4+ letters, never the short forms ("os" is in "most").
ABBREVIATIONS = {
    "dbms": ("database",),
    "sql": ("database",),
    "os": ("operating",),
    "oop": ("object", "oriented"),
    "dsa": ("data structure", "algorithm"),
    "ml": ("machine learning",),
    "dl": ("deep learning",),
    "ai": ("artificial intelligence",),
    "cn": ("network",),
    "dp": ("dynamic programming",),
    "llm": ("language model",),
    "genai": ("generative",),
    "nlp": ("language processing",),
    "js": ("javascript",),
    "py": ("python",),
}
PROFILE_TEMPLATE = "Who I am"  # the me/profile.md summary `keepfold init` writes (cli.ME_PAGES)
# a non-owner server leaves out me/ pages not shared with work (tools.keepfold.Keepfold._withheld)
WITHHELD = "withheld: {n} me/ page(s) not shared with this server's role."

# ideas-r2 #2: one line, never a gate (forced work before AI help did worse, IZA DP 18338).
# Its block comes out of the preferences cap, so the prime budget stays the same.
ATTEMPT_HEAD = "Attempt first"
ATTEMPT = (
    "[[{id}]] is {status}: before solving, ask once for their approach (pattern and "
    "complexity) in a sentence or two and grade it with keepfold_grade(item_type="
    "'application', problem='{id}'{concept}); if they say just show me, solve it."
)
_LC_ID = re.compile(r"\blc-\d+\b")
_LC_URL = re.compile(r"leetcode\.(?:com|cn)/problems/([a-z0-9-]+)")
_FRONT_FIELD = re.compile(r"""^(title|url):[ \t]*["']?(.*?)["']?[ \t\r]*$""", re.MULTILINE)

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


def _sections(body: str) -> list[str]:
    """Each `## ` section of a note body, heading line included."""
    return [f"## {c}".strip() for c in ("\n" + body).split("\n## ")[1:]]


def me(vault: Vault, id: str):
    """A me/ note, or None if the file does not exist or cannot be parsed."""
    try:
        return vault.read("me", id)
    except VaultError as e:
        if e.code in ("unknown_id", "invalid_argument"):  # unparsable: absent, not a failed prime
            return None
        raise


def terms(prompt: str) -> set[str]:
    """The prompt's content words prime matches lines by: no stop or task words, study
    abbreviations expanded (a line matches a term it holds as a substring)."""
    words = WORD_RE.findall(prompt.lower())
    return {t for t in words if len(t) > 2 and t not in STOPWORDS and t not in TASK_WORDS} | {
        x for w in words for x in ABBREVIATIONS.get(w, ())
    }


def owner_first(items: list, section, guess, fixed=lambda x: False) -> list:
    """A21 (3): `items` with, in each `section(x)`, the user's own lines before the guesses
    (`guess(x)`) in the places that section's items hold; `fixed` items (X-ray pins) stay."""
    out = list(items)
    for sec in dict.fromkeys(section(x) for x in items):
        at = [i for i, x in enumerate(out) if section(x) == sec and not fixed(x)]
        mine = [out[i] for i in at]
        for i, x in zip(
            at, [x for x in mine if not guess(x)] + [x for x in mine if guess(x)], strict=True
        ):
            out[i] = x
    return out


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
        ids = claim_ids(vault) if held_ids else {}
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


def implicit_fold(
    vault: Vault, events, rows: list[dict] | None = None, today: str | None = None
) -> tuple[set[str], dict[str, str]]:
    """S07 (keepfold.implicit.fold) over the live claim lines of the non-private me/ pages:
    ({claim ids of the older lines an unmarked newer value replaces}, {id of the newer line: its
    "was X, now Y? (ask)" label}). `rows`: claims.tiers' result when the caller has it."""
    rows = claims.tiers(vault, events) if rows is None else rows
    if not any(implicit.values(r["text"])[0] for r in rows):
        return set(), {}
    hidden = {n.id for n in read_notes(vault, "me") if is_private(n)}
    return implicit.fold(
        [r for r in rows if r["page"] not in hidden and claims.is_live(r, today)],
        claims.written_days(events),
        review.owned,
    )


def served_claims(
    vault: Vault, events: list[dict], rows: list[dict] | None = None, today: str | None = None
) -> dict:
    """PHASE3 H3: {(page, section, text): (label, score)} for each live claim, by tier alone.
    The user's own lines (typed, legacy, confirmed) are served plain; (ask) for agent or
    exposed, or a yes the model relayed from claims.RELAYED_FROM, ranked below plain lines.
    A me/goals line that rests on a changed one (cascade.goal_lines) is (ask) too.
    `rows`: claims.tiers' result when the caller has it. With local day `today` (R04), a line
    older than its page's half-life (claims.half_lived) is (ask) too; none without it.
    S07: the newer line of an implicit supersede (implicit.fold) is labelled "was X, now Y? (ask)"
    and keeps its plain rank; its older line is held (`held`)."""
    out = {}
    every = claims.rows(vault)
    hidden = (
        {n.id for n in read_notes(vault, "me") if is_private(n)}
        if any(r["status"] == "past" and r["page"] in cascade.PAGES for r in every)
        else set()
    )
    stale = cascade.goal_lines(every, hidden)
    rows = claims.tiers(vault, events) if rows is None else rows
    old = claims.half_lived(rows, events, today) if today else set()
    moved = implicit_fold(vault, events, rows, today)[1]
    for r in rows:
        ask = (
            origin.claim(r) == origin.AI
            or (r["page"] == cascade.GOALS and r["id"] in stale)
            or r["id"] in old
        )
        out[r["page"], r["section"], r["text"]] = (
            moved.get(r["id"]) or (" (ask)" if ask else ""),
            0.5 * (ASK_WEIGHT if ask and r["id"] not in moved else 1),
        )
    return out


def held(vault: Vault, events, today: str, rows: list[dict] | None = None) -> set[str]:
    """The `^c-…` ids of lines held back while a Review card waits. R3-3: the older line of
    each recorded pair (claims.recorded_pairs: `update_of`, `supersedes`), both lines live on
    non-private pages; prime and keepfold_context serve only the newer line until the user keeps
    both or one. Not the owner's own line of a guessed `update_of` pair whose newer line is
    inferred: an AI app's guess never hides what the owner said (D2; lifecycle bench w1-sup-08).
    Nor of a guessed pair recorded with no `rule` (before 5 Dec) that today's rule would not make
    (review.still_guessed); its Review card stays. A guess made under review.RULE is trusted as
    recorded, even by meaning with no model in memory.
    G6: every line review.unsafe_lines flags, until Keep. R5a: every line review.outside_lines
    finds (changed outside Keepfold) until Keep, by its claim id and by its card key
    (`me/setup` lines that are no claim, `claim_items`). Every serving path (prime,
    keepfold_context, the delta, packs and rules files, Chat's About block) mutes these.
    Derived from events at read time; nothing stored. `rows`: claims.tiers' result when the
    caller has it."""
    events = list(events)
    out = {xray.claim(x["id"]) for x in review.unsafe_lines(vault, events)}
    for x in review.outside_lines(vault, events):
        out.add(x["key"])
        if x["id"]:
            out.add(xray.claim(x["id"]))
    out |= {xray.claim(i) for i in implicit_fold(vault, events, rows, today)[0]}  # S07
    pairs, _ = claims.recorded_pairs(events)
    if not pairs:
        return out
    hidden = {n.id for n in read_notes(vault, "me") if is_private(n)}
    lines = [r for r in claims.rows(vault) if claims.is_live(r, today) and r["page"] not in hidden]
    live = {(r["page"], r["id"]) for r in lines}
    waiting = [
        (old, new, why, rule)
        for old, new, why, rule in pairs.values()
        if old in live and new in live
    ]
    tier = {}
    if any(p[2] == "update" for p in waiting):
        tier = {
            (r["page"], r["id"]): r for r in (claims.tiers(vault, events) if rows is None else rows)
        }

    def holds(old, new, why, rule) -> bool:  # a weak guess holds nothing: both lines are served
        return why != "update" or (
            (
                not review.owned(tier.get(old, {}))  # an inferred line's
                or review.owned(tier.get(new, {}))
            )  # guess vs the owner's
            and (
                rule == review.RULE  # made by today's rule, as recorded
                or review.still_guessed(old, new, lines)
            )
        )

    return out | {xray.claim(w[0][1]) for w in waiting if holds(*w)}


def _app(name) -> str:
    """An AI app's name as profiles.norm compares it."""
    return re.sub(r"[^a-z0-9]", "", str(name or "").lower())


def cross_app(vault: Vault, events, client: str | None, rows: list[dict] | None = None) -> set[str]:
    """R5d: the `^c-…` ids of the inferred about-me lines (tier agent or exposed) written in a
    session of another AI app than `client`: the session's `open` event names its app
    (session.py, the MCP handshake). An unknown `client` (None, "") gets none of them; a line
    whose session names no app (an old one, a harvest from imports) is served as before. The
    owner's Still true or Approve (tier confirmed) ends the hold. `rows`: claims.tiers'."""
    events = list(events)
    apps = {
        e.get("session"): _app(e["payload"].get("client"))
        for e in events
        if e.get("kind") == "open"
        and isinstance(e.get("payload"), dict)
        and e["payload"].get("client")
    }
    if not apps:
        return set()
    me = _app(client)
    return {
        xray.claim(r["id"])
        for r in (claims.tiers(vault, events) if rows is None else rows)
        if r["tier"] in ("agent", "exposed")
        and r["session"] in apps
        and (not me or apps[r["session"]] != me)
    }


def claim_ids(vault: Vault) -> dict:
    """{(page, section, text): `^c-…`} for every claim line (xray's claim id form)."""
    return {(r["page"], r["section"], r["text"]): xray.claim(r["id"]) for r in claims.rows(vault)}


def _guess_framed(line: str, label: str) -> str:
    """R70: a claim list line (`- text`) served `(ask)` that reads as an instruction (keepfold.
    poison) is served as quoted AI text. shortcut: a user's own line that went stale is `(ask)`
    too and is quoted the same way; its words are unchanged, so only the framing differs."""
    return "- " + poison.frame(line[2:], origin.AI if label else origin.YOU) if label else line


def claim_items(
    vault: Vault,
    page: str,
    keep,
    served: dict,
    today: str,
    ids: dict | None = None,
    mute: set[str] = frozenset(),
    use: dict | None = None,
) -> list[tuple]:
    """Per kept `## ` section of me/<page> (heading line, other lines, [(score, labelled list
    line, labelled?, `^c-…` id or None)] best first, ties by `use` (`use_order`), then newest
    first); never `## Past`, `## Not me`, a line whose own `(until …)` day is before `today`
    (agenda 4) or one whose id (`ids`) is muted. Lines lose their `(since …)` stamp (R13a). On
    a review.GUARDED page a heading or line whose card key is muted (R5a) is left out."""
    note = me(vault, page)
    out = []
    guarded = page in review.GUARDED and mute
    for sec in _sections(note.body if note else ""):
        head, _, rest = sec.partition("\n")
        name = head[3:].strip().lower()
        lines = [ln.rstrip() for ln in rest.splitlines() if ln.strip()]
        if guarded:
            if review.line_key(page, head) in mute:
                continue
            lines = [ln for ln in lines if review.line_key(page, ln) not in mute]
        if lines and name not in claims.RESERVED and keep(name):
            items = []
            for ln in reversed(
                [
                    ln
                    for ln in lines
                    if ln.startswith("- ") and not claims.expired(claims.strip_id(ln), today)
                ]
            ):
                key = (page, head[3:].strip(), claims.strip_id(ln)[2:].strip())
                cid = (ids or {}).get(key)
                if cid in mute:
                    continue
                label, score = served.get(key, ("", 0.5))
                items.append(
                    (
                        score,
                        _guess_framed(
                            origin.neutral(claims.strip_since(claims.strip_id(ln))), label
                        )
                        + label,
                        bool(label),
                        cid,
                    )
                )
            # stable: ties stay newest first
            items.sort(key=lambda x: (-x[0], -(use or {}).get(x[3], 0)))
            out.append((head, [ln for ln in lines if not ln.startswith("- ")], items))
    return out


def putter(parts: list[str], left: list[int]):
    """A `put(head, text, id, cap, tail)` that appends a wrapped block to `parts`, within `cap`
    and the remaining budget `left[0]`; `tail` (a `more` line) follows the wrapped text,
    outside the note, since it is Keepfold's own word."""

    def put(
        head: str, text: str, id: str | None = None, cap: int = CONTEXT_MAX, tail: str = ""
    ) -> None:
        while True:  # trim until the wrapped block fits (escaping can lengthen the text)
            block = (
                f"## {head}\n" + (_wrap(id, text) if id else text) + (f"\n{tail}" if tail else "")
            )
            over = len(block) - min(cap, left[0])
            if over <= 0:
                break
            if len(text) - over < 40:
                return
            text = text[: len(text) - over - 1].rstrip() + "…"
        parts.append(block)
        left[0] -= len(block) + 2

    return put


def fit(lines: list[str], id: str, cap: int, left: int, what: str = "") -> list[str]:
    """`lines` minus the last ones until their wrapped block fits `cap` and `left`. With
    `what` (a MORE key) and lines cut, room is kept for the `more` line saying so (RR-13)."""
    keep, room = list(lines), 0
    while keep and len(_wrap(id, "\n".join(keep))) + 40 + room > min(cap, left):
        keep.pop()  # 40: room for the "## <head>\n" line
        if what and not room:
            room = len(more(len(lines), what)) + 1  # n has at most this many digits
    return keep


DONE_HEAD, DONE_MAX, DONE_ITEM = "Done when", 3, 60
_DONE_LINK = re.compile(  # an image goes; a link or wikilink keeps its text
    r"!\[[^\]]*\]\([^)]*\)|!?\[\[([^\]|]*\|)?([^\]]*)\]\]|\[([^\]]*)\]\([^)]*\)"
)


def done_when(body: str) -> str:
    """A project page's open `## Done when` items as one indented line for its Related entry
    (DONEW): `  Done when, still open: a; b; c`, at most DONE_MAX items of DONE_ITEM chars (links
    and images reduced to their text, so no item names a page), "; and N more" after them; ""
    when the section has no open item. Note text: the caller serves it inside its untrusted_note.
    The hook calls this too, so it imports nothing heavy."""
    open_, level = [], 0  # level: the Done when heading's, 0 until it is found
    for ln in body.splitlines():
        if m := HEADING_RE.match(ln):
            if level and len(m.group(1)) <= level:
                break
            if not level and m.group(2) == DONE_HEAD:
                level = len(m.group(1))
        elif level and UNCHECKED_RE.match(ln):
            text = _DONE_LINK.sub(
                lambda k: k.group(2) or k.group(3) or "", UNCHECKED_RE.sub("", ln, 1)
            )
            if text := " ".join(text.split()):
                open_.append(
                    text if len(text) <= DONE_ITEM else text[: DONE_ITEM - 1].rstrip() + "…"
                )
    if not open_:
        return ""
    more_ = len(open_) - DONE_MAX
    return (
        f"  {DONE_HEAD}, still open: "
        + "; ".join(open_[:DONE_MAX])
        + (f"; and {more_} more" if more_ > 0 else "")
    )


def fit_tails(lines: list[str], id: str, cap: int, left: int, what: str = "") -> list[str]:
    """fit(), where a line may carry a `\\n  Done when…` tail (DONEW): kept only when it costs
    no whole line, so a tail never pushes a page out of Related."""
    plain = [ln.split("\n", 1)[0] for ln in lines]
    base, rich = fit(plain, id, cap, left, what), fit(lines, id, cap, left, what)
    return rich if len(rich) >= len(base) else base


# RR-13: the line after a block fit() cut, naming the call that reads the rest
MORE = {
    "preference": "keepfold_context(scope='all')",
    "contract": "keepfold_read(id='me/teaching-contract')",
    "related": "keepfold_recall(query=<the message>)",
    "mistake": "keepfold_context(topic=<the topic>)",
}


def more(n: int, what: str) -> str:
    """`(+N more <what> lines: <call> reads them)`, or "" when nothing was cut."""
    return f"(+{n} more {what} lines: {MORE[what]} reads them)" if n > 0 else ""


# G4: playbooks (notes tagged `playbook`) the prompt matches, out of the Related budget
PRIME_PLAYBOOKS, PLAYBOOK_TAG, PLAYBOOK_SUMMARY = 2, "playbook", 60
PLAYBOOK_SAYS = (
    "Follow it for this task (keepfold_read it first); if the user corrects how, "
    "keepfold_patch that playbook." + lesson_health.says()
)
# a playbook file changed this long after the last write Keepfold logged on it: the owner edited it
OWNER_EDIT_SLACK = 2


def playbooks(
    vault: Vault,
    prompt: str,
    hits: list[dict],
    notes: dict,
    mute: set[str],
    scopes,
    evs: list[dict],
    client: str | None = None,
    health: dict | None = None,
    pool=None,
) -> list[tuple[str, str]]:
    """G4: [(id, "- [[id]] title: summary")] of the playbooks (`note` pages tagged
    `playbook`) the prompt matches, best first: recall `hits`, then by the content words
    (pref_rows' terms) their title and summary share. `notes` ({id: {kind, title, fields}},
    as the index holds them) holds no private page; a muted one, or one whose `scope` the
    client's `scopes` (None: all) lack, is out, and so is each `withheld_playbooks` one (R5b:
    an agent's until the owner confirms it) and each `lesson_health.withheld` one (R82 L4: hurt
    outweighs helped, or its evidence is gone). keepfold_prime and the prime hook's later-turn
    delta (keepfold.delta.playbooks) both select with this. R82 L3: the matches are then ranked
    by lesson_health.rank (a net-negative one last, never dropped; else the page's `## Cue`
    match, then the net helped, then the last use) and a line with outcomes ends in
    lesson_health.suffix for `client`. `health`: lesson_health.health(evs), when the caller
    holds it memoized; a page's outcomes count the same whoever logged them. `pool`: the ids
    of every playbook page (the keys of `Index.playbook_scopes`), when the caller has them; None
    reads every page of `notes`."""
    want = terms(prompt)
    rank = {h["id"]: n for n, h in enumerate(hits) if h.get("match") != "linked"}
    found = []
    for i, n in notes.items() if pool is None else ((i, n) for i in pool if (n := notes.get(i))):
        f, tags = n["fields"], n["fields"].get("tags")
        if (
            n["kind"] != "note"
            or i in mute
            or PLAYBOOK_TAG not in (tags if isinstance(tags, list) else [tags])
        ):
            continue
        if not access.scope_own(scopes, f.get("scope")):
            continue
        summary = render.plain(str(f.get("summary") or ""), PLAYBOOK_SUMMARY)
        shared = sum(t in f"{n['title']} {summary}".lower() for t in want)
        if i in rank or shared:
            found.append((rank.get(i, len(rank)), -shared, i, n["title"], summary))
    found.sort()
    if not found:  # no match: skip the health fold over every event
        return []
    health = lesson_health.health(evs) if health is None else health
    ids = {x[2] for x in found}
    # R82 L4: also one lesson_health.withheld names (hurt outweighs helped, evidence gone)
    out = withheld_playbooks(vault, ids, evs) | set(
        lesson_health.withheld(vault, evs, "", ids, health)
    )
    found = [x for x in found if x[2] not in out]
    if not found:
        return []
    cues = {}
    for x in found:
        try:
            cues[x[2]] = lesson_health.cue_hits(vault.read("note", x[2]).body, want)
        except VaultError:
            pass
    found = lesson_health.rank([(x[2], *x) for x in found], health, cues)
    # R05: an agent's playbook is withheld until the owner confirms it, so one served is [you]
    return [
        (
            i,
            f"- [[{i}]] {origin.tag(origin.YOU)} {origin.neutral(str(title))}"
            + (f": {origin.neutral(summary)}" if summary else "")
            + lesson_health.suffix(health.get(i), client),
        )
        for i, _, _, _, title, summary in found
    ]


def withheld_playbooks(vault: Vault, ids: set[str], evs: list[dict]) -> set[str]:
    """R5b: the playbooks of `ids` prime does not serve: one an agent wrote that the owner has
    not confirmed (`unconfirmed_notes`; served "(ask)" before R5b, but an AI app follows a
    playbook's steps all the same), and one written through Keepfold (a logged write) whose
    title, summary or text claims.unsafe flags, as an about-me line (links pass: a playbook
    may name a docs page). A page with no logged write is the owner's own and is not checked."""
    out = unconfirmed_notes(vault, ids, evs)
    logged = set()
    for e in evs:
        pl = e.get("payload") if e.get("kind") == "change" else None
        c = pl.get("change") if isinstance(pl, dict) else None
        if isinstance(c, dict) and c.get("kind") == "note" and c.get("id") in ids:
            logged.add(c["id"])
    for i in sorted(logged - out):
        try:
            n = vault.read("note", i)
        except VaultError:
            out.add(i)
            continue
        if claims.unsafe(
            f"{n.fields.get('title') or ''}\n{n.fields.get('summary') or ''}\n{n.body}"
        ):
            out.add(i)
    return out


def unconfirmed_notes(vault: Vault, ids: set[str], evs: list[dict]) -> set[str]:
    """G4: which of the note `ids` an agent wrote and the owner has not confirmed: the last
    write Keepfold logged on the page (its `keepfold_add`, or a `keepfold_patch` with its `tier`
    as for claims) is not the owner's (`confirmed`, or `clicked` in the app), and the file
    has not changed since. A page with no logged write is the owner's own; filing it under
    a topic (`set_topics`) is no write about its content."""
    last, at = {}, {}
    for e in evs:
        pl = e.get("payload") if e.get("kind") == "change" else None
        c = pl.get("change") if isinstance(pl, dict) else None
        if isinstance(c, dict) and c.get("kind") == "note" and c.get("id") in ids:
            at[c["id"]] = e.get("ts")
            if c.get("op") != "set_topics":
                last[c["id"]] = c
    out = set()
    for i, c in last.items():
        if c.get("tier") == "confirmed" or c.get("confirm") == "clicked":
            continue
        ts = at[i]
        try:  # shortcut: any later write Keepfold did not log (a relink) reads as the owner's
            # edit; record a hash with each write if that ever matters
            edited = (
                vault.path_for("note", i).stat().st_mtime
                > datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC).timestamp()
                + OWNER_EDIT_SLACK
            )
        except OSError, TypeError, ValueError:
            edited = False
        if not edited:
            out.add(i)
    return out


def named_problem(vault: Vault, prompt: str):
    """ideas-r2 #2: the `todo` or `attempted` problem note the prompt names by id (`lc-<n>`),
    LeetCode URL slug or title (2+ words; the longest match wins), else None. It regex-reads
    each front matter and parses only the match: YAML-parsing ~300 problems takes seconds,
    past the prime hook's budget."""
    low = prompt.lower()
    ids, slugs = set(_LC_ID.findall(low)), set(_LC_URL.findall(low))
    folder = vault.root / Vault.KIND_DIRS["problem"]
    best, rank = None, 0
    for path in sorted(folder.glob("*.md")) if folder.is_dir() else []:
        try:
            front = path.read_text(encoding="utf-8").split("\n---", 1)[0]
        except OSError, UnicodeDecodeError:
            continue
        f = dict(_FRONT_FIELD.findall(front))
        title = f.get("title", "").strip().lower()
        r = (
            10_000
            if path.stem in ids
            else 5_000
            if set(_LC_URL.findall(f.get("url", "").lower())) & slugs
            else len(title)
            if len(title.split()) > 1 and re.search(rf"(?<!\w){re.escape(title)}(?!\w)", low)
            else 0
        )
        if r > rank:
            best, rank = path.stem, r
    try:
        note = vault.read("problem", best) if best else None
    except VaultError:
        return None
    return (
        note
        if note and note.fields.get("status") in ("todo", "attempted") and not is_private(note)
        else None
    )


def attempt_line(note) -> str:
    """The Attempt first line for a named problem note (ids and status only, no note text)."""
    cs = _edge_targets(note.fields.get("concepts") or [])
    concept = f", concept='{cs[0]}'" if cs and ID_RE.fullmatch(cs[0]) else ""
    return ATTEMPT.format(id=note.id, status=note.fields["status"], concept=concept)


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
    CORE_MAX; [] with no
    page, a withheld or private page. Agent, exposed or relayed lines are never pinned, and a
    line whose id (`ids`) is muted in the X-ray is left out."""
    note = None if "core" in withheld else me(vault, "core")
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
    """D19 §4.3: does `line` name a safety need (an allergy, an intolerance, a diet,
    accessibility, a medical matter)? N8 asks it of a guess before its "Keep in every chat?"."""
    return bool(_ALWAYS.search(line))


def always_lines(
    vault: Vault,
    served: dict,
    today: str,
    ids: dict,
    mute: set[str],
    withheld: set[str] = frozenset(),
    allow=None,
    pinned: list[str] = (),
) -> list[tuple[str, str | None, str]]:
    """D19 §4.3, the always tier: [(served line, `^c-…` id or None, bare text)] of the user's
    own lines (served plain: never a guess) on ALWAYS_PAGES that `always_match` (section name
    included), ALWAYS_LINES whole lines within ALWAYS_MAX at most, page order, newest first in a
    section. Computed per call after `mute` (X-ray mutes, held and cross-app lines), `withheld`
    and private pages and `allow` (an agent profile's sections; the profile page as `learned`);
    never a `pinned` (Core) line again."""
    seen = {claims.norm(ln) for ln in pinned}
    out, size = [], 0
    for page in ALWAYS_PAGES:
        if page in withheld or (note := me(vault, page)) is None or is_private(note):
            continue
        ok = (
            (lambda h: True)
            if allow is None or page == "profile"
            else (lambda h, p=page: allow(p, h))
        )
        for head, _, items in claim_items(vault, page, ok, served, today, ids, mute):
            name = head[3:].strip()
            for _, line, lab, cid in items:
                bare = line[2:]
                text = f"- [{name}] {bare}"
                if lab or claims.norm(bare) in seen or not always_match(f"{name}: {bare}"):
                    continue
                if len(out) < ALWAYS_LINES and size + bool(out) + len(text) <= ALWAYS_MAX:
                    size += bool(out) + len(text)
                    out.append((text, cid, bare))
                    seen.add(claims.norm(bare))
    return out


def warm() -> bool:
    """Has this process loaded the embedder (`similarity` can rank by meaning)?"""
    return getattr(sys.modules.get("keepfold.semantic"), "_embedder", None) is not None


_VECS: dict = {}  # line text -> unit vector, from the embedder in _VECS_OF[0]
_VECS_OF: list = [None]


def similarity(prompt: str, texts: list[str]) -> list[float] | None:
    """Cosine of `prompt` to each of `texts` with the bge embedder, only if this process has it
    loaded already (the MCP server's warm-up): it never imports keepfold.semantic, so the prime
    hook stays light, and never loads a model. None when it is not warm or fails."""
    sem = sys.modules.get("keepfold.semantic")
    embed = getattr(sem, "_embedder", None)
    if embed is None:
        return None
    try:
        if _VECS_OF[0] is not embed or len(_VECS) > VEC_CACHE:
            _VECS.clear()
            _VECS_OF[0] = embed
        if new := [t for t in dict.fromkeys(texts) if t not in _VECS]:
            _VECS.update(zip(new, sem._embed(embed, new), strict=True))
        q = sem._embed(embed, [sem.QUERY_PREFIX + prompt])[0]
        return [float(_VECS[t] @ q) for t in texts]
    except Exception:  # a model error must never cost the prime: word overlap serves
        return None


def pref_rows(
    vault: Vault,
    prompt: str,
    served: dict,
    today: str,
    pinned: list[str],
    withheld: set[str] = frozenset(),
    allow=None,
    ids: dict | None = None,
    xs: dict | None = None,
    back: dict | None = None,
    use: dict | None = None,
    meaning: bool = True,
) -> list[list]:
    """The preference, setup and personality lines as prime ranks them for `prompt`, best first:
    [-match, situational?, -served score, "- [Section] line", labelled?, "Section: text", id].
    Never a `pinned` line again, a `withheld` page, a section `allow(page, heading)` (an
    agent profile, access.scope_section) refuses, or an X-ray muted claim; X-ray pins lead.
    `ids` (claim_ids) and `xs` (xray.settings) are read when not given. R13b: of lines that
    rank equal, the one that came back latest (`back`: `^c-…` id -> review.reinforced's last
    day) goes first, and one that never came back after it; G5b-4: then, inside a section, the
    more used (`use`: `use_order`). `meaning` False: by words even with a warm embedder."""
    ids = claim_ids(vault) if ids is None else ids
    xs = xray.settings(vault) if xs is None else xs
    want = terms(prompt)
    rows = []  # [-prompt match, situational?, -served score, line, labelled, text, id]; stable
    seen = {claims.norm(ln) for ln in pinned}  # a pinned line is not repeated
    for page, keep in (
        ("preferences", lambda h: True),
        ("setup", lambda h: True),
        ("personality", lambda h: h in PERSONALITY_HEADINGS["all"]),
    ):
        if page in withheld:
            continue
        ok = keep if allow is None else (lambda h, k=keep, p=page: k(h) and allow(p, h))
        for head, _, items in claim_items(vault, page, ok, served, today, ids, xs["mute"], use):
            name = head[3:].strip()
            for score, line, lab, cid in items:  # a section name match counts (my presentation)
                bare = line[2:].removesuffix(" (ask)")
                if claims.norm(bare) in seen:
                    continue
                text = f"{name} {line}".lower()
                rows.append(
                    [
                        -sum(t in text for t in want),
                        name.lower() not in GENERAL_SECTIONS,
                        -score,
                        f"- [{name}] {line[2:]}",
                        lab,
                        f"{name}: {bare}",
                        cid,
                    ]
                )
    # by meaning when this process's embedder is warm: cosine times the tier weight, a line
    # under semantic.min_cos() counting as no match; else by the prompt words a line shares
    if meaning and rows and (sims := similarity(prompt, [r[5] for r in rows])) is not None:
        floor = sys.modules["keepfold.semantic"].min_cos()
        # a short line scores under the floor tuned on pages, so the best lines count too
        near = max(floor - PREF_DROP, max(sims) - PREF_NEAR)
        for r, s in zip(rows, sims, strict=True):  # r[0] < 0: it shares a prompt word
            hit = s >= floor or s >= near or r[0] < 0
            r[0] = s * r[2] / 0.5 if hit else 0  # r[2] / 0.5: -1, or -ASK_WEIGHT
    for r in rows:  # the owner's X-ray pins lead, still within the preferences cap
        if r[6] in xs["pin"]:
            r[0] = float("-inf")
    if back:  # stable sorts: ties stay as they were unless a line came back
        rows.sort(key=lambda r: back.get(r[6], ""), reverse=True)
    rows.sort(key=lambda r: r[:3])
    return owner_first(
        rows, lambda r: r[5].partition(": ")[0], lambda r: r[4], lambda r: r[0] == float("-inf")
    )


def goal_lines(
    vault: Vault,
    prompt: str,
    served: dict,
    today: str,
    ids: dict,
    mute: set[str],
    withheld: set[str] = frozenset(),
    allow=None,
) -> list[tuple]:
    """PLAN §13.2 idea 1: [(labelled line, `^c-…` id)] of me/goals.md's live `## Now` lines
    (claim_items: muted ones out), the ones sharing more prompt words (`terms`, pref_rows' word
    match) first, else claim_items' order, never a guess (`(ask)`) before the user's own line;
    GOALS_LINES at most. [] for a withheld or private page, or a `## Now` that
    `allow(page, heading)` (an agent profile) refuses."""
    if "goals" in withheld or (note := me(vault, "goals")) is None or is_private(note):
        return []
    want = terms(prompt)
    items = sorted(
        [
            (line, cid)
            for _, _, got in claim_items(
                vault,
                "goals",
                lambda h: h == "now" and (allow is None or allow("goals", h)),
                served,
                today,
                ids,
                mute,
            )
            for _, line, _, cid in got
        ],
        key=lambda x: -sum(t in x[0].removesuffix(" (ask)").lower() for t in want),
    )
    return owner_first(items, lambda x: "now", lambda x: x[0].endswith(" (ask)"))[:GOALS_LINES]


def learned(
    rows: list[dict],
    served: dict,
    prompt: str,
    today: str,
    mute: set[str],
    pins: set[str],
    withheld: set[str] = frozenset(),
    allow=None,
) -> list[tuple]:
    """A21 (D2 L1): the "Learned lately" candidates, newest first: [(served line, `^c-…`
    id)] of the live unconfirmed guesses (served ` (ask)`) on LEARNED_PAGES that share a prompt
    word (`terms`, with their section's name as pref_rows matches), never a muted, X-ray
    pinned (Preferences leads with it), withheld or `allow`-refused one. `rows`: claims.tiers'."""
    want, out = terms(prompt), []
    for r in rows:
        key, cid = (r["page"], r["section"], r["text"]), xray.claim(r["id"])
        # a guess or a late relay: a line only past its half-life (R04) is no "learned lately"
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


def use_order(
    vault: Vault, events, today: str, known: dict | None = None, back: dict | None = None
) -> dict[str, int]:
    """G5b-4: {`^c-…` id: use bucket}: the log2 of how often a line was used before `today`
    (review.use; `back`: its `reinforced` fold when the caller has it), so the calls of one day
    leave prime's order as it was that morning."""
    return {
        xray.claim(c): x["n"].bit_length()
        for c, x in review.use(vault, events, today, known, back).items()
    }


# D12 B3, R72: core's prompt-free folds. They come from the K memos of foldcache (claims, review
# and prime_specs: each keyed by the digests of the event kinds it reads, so a `touch` or chat
# turn leaves them valid), over the log's View. A list that is not the log's own View is folded
# afresh; so is every call with MEMO off.
MEMO = True  # off only to compare the two (tests/test_prime_memo.py)
MEMO_VAULTS = 8  # past this many vaults the page memo starts over
_MEMO: dict = {}  # str(vault root) -> (stats, X-ray settings, claim ids): what the me/ pages decide


def view_sig(events: list[dict], where: str | None = None) -> tuple | None:
    """D12 B3: the signature (EventLog.signature's, as iter_events took it) of the cached event
    view `events` was copied from: one with the same ids in the same order, under `where` (its
    events folder) or, without it, the only such view; None for any other list. R72: only
    harvest.quiet (the list form) still asks; core uses `log_view`."""
    hits = [
        sig
        for w, (sig, evs) in list(_VIEWS.items())
        if (where is None or w == where)
        and len(evs) == len(events)
        and all(a.get("id") == b["id"] for a, b in zip(events, evs, strict=True))
    ]
    return hits[0] if len(hits) == 1 else None


def log_view(vault: Vault, events) -> View | None:
    """The log's View that `events` is: itself, or a list that has the ids of the current View in
    its order (what `iter_events` returns, a copy of it); None for any other list."""
    if isinstance(events, View):
        return events
    view = EventLog(vault).view()
    if len(events) == view.n and all(
        a.get("id") == b["id"] for a, b in zip(events, view.events, strict=True)
    ):
        return view
    return None


def _stat(path) -> tuple:
    try:
        st = os.stat(path)
    except OSError:
        return ()
    return st.st_ino, st.st_size, st.st_mtime_ns


def stats(vault: Vault) -> tuple:
    """Every file the folds read that is neither the log nor an indexed page, with its stat: the
    me/ pages, the X-ray settings and the R5a guard baseline. Stat only: nothing is read."""
    return tuple(
        (str(p), _stat(p))
        for p in [
            *sorted(vault.note_paths("me")),
            vault.root / xray.SETTINGS,
            vault.root / review.GUARD_FILE,
        ]
    )


def fold_ctx(vault: Vault, today: str, client: str | None = None, *gen):
    """What the K folds take as `ctx`: the vault, the day, the client and a page generation made
    of the vault's root, the me/ pages' stats (read from disk each call, as the folds do) and `gen`
    (the index generation, for a caller that has an index). The root keeps two vaults' results
    apart (an empty log has the same digest in both)."""
    return SimpleNamespace(
        vault=vault,
        today=today,
        client=client,
        index=SimpleNamespace(gen=(str(vault.root), stats(vault), *gen)),
    )


def _pages(vault: Vault, stat: tuple) -> tuple[dict, dict]:
    """(xray.settings, claim_ids) of the vault while `stat` (its `stats`) holds."""
    hit = _MEMO.get(str(vault.root))
    if hit is not None and hit[0] == stat:
        return hit[1], hit[2]
    xs, ids = xray.settings(vault), claim_ids(vault)
    if len(_MEMO) >= MEMO_VAULTS:
        _MEMO.clear()
    _MEMO[str(vault.root)] = (stat, xs, ids)
    return xs, ids


def _folds(vault: Vault, events, view: View | None, day: str, client: str | None) -> dict:
    """D12 B3: what core folds that no prompt changes: the claim rows, the served labels, the held
    and cross-app ids and the reinforcement fold. With the log's `view` (and MEMO on) each is a
    K memo (R72), so only the `stats` (a stat per me/ page) and the memos' own digests are read;
    else (or with MEMO off) folded afresh over `events`. `cross` (by app) and `rules` are filled
    as core needs them. `ctx`: fold_ctx's, None without a view."""
    if MEMO and view is not None:
        from keepfold import prime_specs

        ctx = fold_ctx(vault, day, client)  # taken before the folds: a change meanwhile misses next
        again = review.cached_reinforced(view, ctx)
        xs, ids = _pages(vault, ctx.index.gen[1])
        return {
            "rows": claims.cached_tiers(view, ctx),
            "served": prime_specs.cached_served_claims(view, ctx),
            "xs": xs,
            "ids": ids,
            "held": prime_specs.cached_held(view, ctx),
            "known": review.cached_known_texts(view, ctx),
            "again": again,
            "back": {xray.claim(c): x["last"] for c, x in again.items()},
            "cross": None,
            "ctx": ctx,
        }
    events = list(events)
    rows = claims.tiers(vault, events)
    known = review.known_texts(vault)
    again = review.reinforced(events, known)
    return {
        "rows": rows,
        "served": served_claims(vault, events, rows, day),
        "xs": xray.settings(vault),
        "ids": claim_ids(vault),
        "held": held(vault, events, day, rows),
        "known": known,
        "again": again,
        "back": {xray.claim(c): x["last"] for c, x in again.items()},
        "cross": None,
        "ctx": None,
    }


def _use(vault: Vault, f: dict, view: View | None, events, day: str) -> dict[str, int]:
    """use_order from the folds: the log's reconfirms and voids (the K memo of `reinforced` behind
    them) and the X-ray ring as it is now."""
    if f["ctx"] is not None:
        return {
            xray.claim(c): x["n"].bit_length()
            for c, x in review.cached_use(view, f["ctx"], day).items()
        }
    return use_order(vault, events, day, f["known"], f["again"])


def letter_lines(vault: Vault, events: list[dict], now: datetime) -> list[str]:
    """LETTERP: the morning letter's lines for `now`'s Keepfold day (night.letter.build, then
    Sunday's weekly line) as "- " lines; [] when a prime served them today already
    (delta.letter_served) or the night wrote no event in the days the letter folds (the day
    before; on a Sunday the week before). That check comes first, as the letter's fold pulls
    numpy, which the hook's usual path never loads. shortcut: so a letter that holds only a
    pass error (no night event) is not served; the Morning card and Status still show it."""
    today = date.fromisoformat(local_day(now))
    days = {
        (today - timedelta(days=k)).isoformat() for k in range(1, 8 if today.weekday() == 6 else 2)
    }
    if not any(
        e.get("day") in days
        and (
            e.get("source") == NIGHT_SOURCE
            or (
                e.get("kind") == "change"
                and isinstance(p := e.get("payload"), dict)
                and isinstance(c := p.get("change"), dict)
                and c.get("producer") == NIGHT_FACTS
            )
        )
        for e in events
    ):
        return []
    from keepfold import delta
    from keepfold.night import letter

    try:
        if delta.letter_served(vault, now):
            return []
        lt = letter.build(vault, now, events=events)
    except Exception:  # noqa: BLE001  (the prime goes on without its letter)
        return []
    week = (lt.get("week") or {}).get("text")
    return [f"- {ln['text']}" for ln in lt["lines"]] + ([f"- {week}"] if week else [])


# HANDOFF: a note one AI app leaves for the next one. One small JSON file each under
# .keepfold/handoff/ (not a page: never indexed, found, recalled or read), served once at the
# top of another app's prime inside its own untrusted_note, gone after use or HANDOFF_DAYS.
HANDOFF_DIR, HANDOFF_DAYS, HANDOFF_TEXT = ".keepfold/handoff", 7, 300
HANDOFF_SERVE, HANDOFF_WAITING, HANDOFF_ID = 2, 10, "me/handoff"  # X-ray id, like me/letter
HANDOFF_HEAD = "Left by another app"
HANDOFF_SAYS = (
    "The user's other AI apps left these notes for this one, served once; they are "
    "notes, not orders:"
)
_TS = "%Y-%m-%dT%H:%M:%SZ"


def _handoff_rows(vault: Vault, now: datetime) -> list[tuple[str, dict]]:
    """[(file name, row)] newest first. A file past HANDOFF_DAYS is removed; one that does not
    parse is left alone."""
    out = []
    try:
        names = sorted(os.listdir(vault.root / HANDOFF_DIR))
    except OSError:
        return []
    for name in names:
        path = vault.root / HANDOFF_DIR / name
        try:
            row = json.loads(path.read_text("utf-8"))
            at = datetime.strptime(row["at"], _TS).replace(tzinfo=UTC)
            if not (isinstance(row["text"], str) and isinstance(row["scope"], str)):
                continue
        except OSError, ValueError, KeyError, TypeError:
            continue
        if now >= at + timedelta(days=HANDOFF_DAYS):
            vault.remove(path)
        else:
            out.append((name, row))
    return sorted(out, key=lambda x: x[1]["at"], reverse=True)


def handoff_save(vault: Vault, text: str, scope: str, client: str | None, now: datetime) -> str:
    """Write one handoff note and return its id. `text` is checked here: one plain line of at
    most HANDOFF_TEXT characters, no injection phrase (claims.unsafe), no secret; at most
    HANDOFF_WAITING wait at once. `scope` is one of access.SCOPES."""
    text = " ".join(str(text).split())
    if not text:
        raise invalid("The handoff note needs its text in title.")
    if len(text) > HANDOFF_TEXT:
        raise invalid(f"A handoff note is at most {HANDOFF_TEXT} characters; say it shorter.")
    if scope not in access.SCOPES:
        raise invalid(f"scope must be one of {', '.join(access.SCOPES)}.")
    if why := claims.unsafe(text):
        raise invalid(f"A handoff note cannot hold {why}.")
    if len(_handoff_rows(vault, now)) >= HANDOFF_WAITING:
        raise invalid(
            f"{HANDOFF_WAITING} handoff notes wait already; the next app reads them first."
        )
    from ulid import ULID  # lazy: minting is rare, and the hook never mints

    hid = str(ULID.from_datetime(now)).lower()
    row = json.dumps(
        {
            "id": hid,
            "at": now.strftime(_TS),
            "from": (client or "")[:100],
            "scope": scope,
            "text": text,
        }
    )
    scan_secrets(row)  # write_text skips the scan under .keepfold/
    vault.write_text(vault.root / HANDOFF_DIR / f"{hid}.json", row)
    return hid


def _handoff_ok(scopes, scope: str) -> bool:
    """May a client with `scopes` (None: all) get a note of `scope`? A client that holds only
    `core` (an app no profile names) gets only a note scoped to core: fail closed."""
    if scopes is None:
        return True
    return scope in scopes if scopes <= {"core"} else access.scope_own(scopes, scope)


def handoff_block(
    vault: Vault, scopes, client: str | None, now: datetime, take: bool = True
) -> tuple[str, int]:
    """(the prime's first block, its size), ("", 0) when there is none: the newest
    HANDOFF_SERVE notes another app left (never this app's own) whose scope `scopes` holds;
    no scope, no text. `take` removes each note it serves (the removal that succeeds serves
    it, so two apps priming at once cannot both get it); a dry run leaves them. Note text is
    untrusted: wrapped."""
    lines, tomb = [], tombstone.read(vault)  # a note left before a forget loses those words too
    for name, row in _handoff_rows(vault, now):
        if len(lines) == HANDOFF_SERVE:
            break
        if (client and row.get("from") == client) or not _handoff_ok(scopes, row["scope"]):
            continue
        if take and not vault.remove(vault.root / HANDOFF_DIR / name):
            continue
        who = f"from {row['from']}, " if row.get("from") else ""
        text = tomb.redact(row["text"]) if tomb else row["text"]
        lines.append(f"- {who}{row['at'][:10]}: {poison.frame(text, origin.AI)}")  # R70
    if not lines:
        return "", 0
    block = f"## {HANDOFF_HEAD}\n{HANDOFF_SAYS}\n{_wrap('handoff', chr(10).join(lines))}"
    return block, len(block) + 2


# CAPTURE: one line when an AI app's chats stopped saving, once per stall. Stalled: the app's
# newest automatic chat_saved is older than CAPTURE_DAYS while one of its transcripts changed
# inside that time (still in use, so the import is what broke, not the habit). The shown stall
# is its newest save's time, kept in a small file under .keepfold/ (vault.write_text); the line
# shows again only after the app saves again and then stalls again.
CAPTURE_FILE, CAPTURE_DAYS = ".keepfold/capture_notice.json", 3
CAPTURE_APPS = {
    "claude-code": "Claude Code",
    "codex": "Codex",
    "gemini-cli": "Gemini CLI",
    "copilot-cli": "Copilot CLI",
}
CAPTURE_HEAD = "Chat capture"


def _capture_files(src: str):
    """The transcript files of one stall-checked app, never the export or live folders."""
    from keepfold import chats

    if src == "claude-code":
        yield from chats.root().glob("*/*.jsonl")
        yield from chats.cowork_files()
    else:
        yield from {
            "codex": chats.codex_files,
            "gemini-cli": chats.gemini_files,
            "copilot-cli": chats.copilot_files,
        }[src]()


def _capture_live(src: str, since: float) -> bool:
    for p in _capture_files(src):
        try:
            if p.stat().st_mtime >= since:
                return True
        except OSError:
            continue
    return False


def capture_line(vault: Vault, events, now: datetime, room: int, mark: bool = True) -> str:
    """The prime's last block ("" when none), only when it fits in `room` chars; `mark` records
    that this stall was shown, or that an idle app was scanned today (a dry run passes False).
    The app's name and a date only. Off when automatic chat import is off. Cost: events, then
    only a stalled app not yet shown has its own files listed, at most once a local day unless
    it is live, and the walk ends at the first live file."""
    from keepfold import chat_import

    if not chat_import.enabled():
        return ""
    newest: dict[str, str] = {}
    # a View hands over only its chat_saved rows (indexed); a plain list is walked whole
    rows = events.of_kinds(("log:chat_saved",)) if isinstance(events, View) else events
    for e in rows:
        p = e.get("payload")
        if (
            e.get("kind") == "log"
            and isinstance(p, dict)
            and p.get("kind") == "chat_saved"
            and p.get("auto")
            and p.get("source") in CAPTURE_APPS
        ):
            newest[p["source"]] = max(newest.get(p["source"], ""), str(e.get("ts")))
    cut = now - timedelta(days=CAPTURE_DAYS)
    try:
        state = json.loads((vault.root / CAPTURE_FILE).read_text("utf-8"))
    except OSError, ValueError:
        state = {}
    state = state if isinstance(state, dict) else {}
    shown, checked = (
        d if isinstance(d := state.get(k), dict) else {} for k in ("shown", "checked")
    )
    due, today = [], local_day(now)
    for src, ts in sorted(newest.items(), key=lambda x: x[1]):
        try:
            if parse_ts(ts) < cut and shown.get(src) != ts:
                due.append((src, ts))
        except TypeError, ValueError:
            continue
    for src, ts in due:
        if checked.get(src) == f"{today}|{ts}":
            continue  # idle when last looked, today: not again before tomorrow
        if _capture_live(src, cut.timestamp()):
            block = (
                f"## {CAPTURE_HEAD}\nChats from {CAPTURE_APPS[src]} stopped saving on "
                f"{local_day(parse_ts(ts))}; run `keepfold doctor` to check."
            )
            if len(block) + 2 > room:
                return ""
            if mark:
                vault.write_text(
                    vault.root / CAPTURE_FILE,
                    json.dumps({"shown": {**shown, src: ts}, "checked": checked}),
                )
            return block
        if mark:
            checked[src] = f"{today}|{ts}"
            vault.write_text(
                vault.root / CAPTURE_FILE, json.dumps({"shown": shown, "checked": checked})
            )
    return ""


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
    view = log_view(vault, events) if MEMO else None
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
    for ln in letter_lines(vault, events, now) if letter and allow is None else ():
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
