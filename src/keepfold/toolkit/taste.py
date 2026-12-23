"""The owner's taste, read from the claims they already hold, and the questions still open.

Taste is not a new store. It is the lines of `me/preferences.md` (a style they like, where they get
components, a skill they never want for a kind of task), read for a query's kinds: a line the
owner confirmed is a fact; a line an AI app guessed, or one still waiting in Review (inbox.md's
`## About me (unconfirmed)`), is a question. An answer is saved the way every claim is, with
`keepfold_patch` and `user_confirmed=true`, so the existing confirm flow (the dialog, Approve in
the app) decides what is confirmed and the next prime serves it as a fact.

`seed` adds the candidates, from the owner's own data: the design-style skills they installed
(a family of three or more skills sharing a first word, its suffixes), the UI component servers
their apps run, and the style words their notes already use. Each goes to Review as a waiting
line; nothing is hard coded, and a line (or a rejected one) that already holds the words is
never asked again. `declines` reads "never use X for Y" lines into the toolkit's declines.
"""

from __future__ import annotations

import re
from collections import Counter

from keepfold import claims, origin, render
from keepfold.prime import matching
from keepfold.toolkit import kinds
from keepfold.vault import Vault

PAGE, SECTION = "preferences", "Design"
LINE_CHARS = 90
FAMILY_MIN = 3  # skills sharing a first word before its suffixes read as a list of styles
_NEGATIVE = re.compile(r"\b(?:don'?t|do not|never|stop|avoid|no)\b")
_USE = re.compile(r"\b(?:use|using|used)\b")


def _own(rows: list[dict]) -> list[dict]:
    """The preference lines the owner's word stands behind: live, not an app's guess."""
    return [r for r in rows if r["page"] == PAGE and origin.claim(r) == origin.YOU]


def _asked(row: dict, asked: tuple[str, ...]) -> bool:
    """Is the line about one of the kinds: its section or its words say so."""
    return bool(set(kinds.kinds_of(f"{row['section']} {claims.bare(row['text'])}")) & set(asked))


def facts(
    rows: list[dict], asked: tuple[str, ...], query: str, limit: int = 3, skip=frozenset()
) -> list[str]:
    """The owner's confirmed preference lines about the kinds in `asked`: plain one-line text,
    the ones that share words with `query` first, then the shortest (a short line fits the
    block), at most `limit`."""
    want = matching.stems(query)
    lines = dict.fromkeys(
        render.plain(claims.bare(r["text"]), LINE_CHARS)
        for r in _own(rows)
        if r["id"] not in skip and _asked(r, asked)
    )
    return sorted(lines, key=lambda s: (-len(want & matching.stems(s)), len(s), s))[:limit]


def questions(vault: Vault, rows: list[dict], asked: tuple[str, ...], today: str) -> list[str]:
    """Taste lines about the kinds in `asked` still waiting for the owner's yes: an app's
    guess on `me/preferences.md`, then each waiting line in Review for that page; plain
    one-line text, newest guess first, with no line twice."""
    from keepfold.review import inbox

    guesses = [
        render.plain(claims.bare(r["text"]), LINE_CHARS)
        for r in rows
        if r["page"] == PAGE and origin.claim(r) == origin.AI and _asked(r, asked)
    ]
    waiting = [
        render.plain(p["text"], LINE_CHARS)
        for p in inbox.pending(vault, today)
        if p["page"] == PAGE and set(kinds.kinds_of(f"{p['section']} {p['text']}")) & set(asked)
    ]
    return list(dict.fromkeys([*reversed(guesses), *waiting]))


def _decline_hits(rows: list[dict], snap: dict):
    """(claim id, skill name, kinds) for each owner's line that says not to use a skill."""
    for r in _own(rows):
        text = claims.bare(r["text"]).lower()
        if not (_NEGATIVE.search(text) and _USE.search(text)):
            continue
        for s in snap["skills"]:
            leaf = s["name"].rpartition(":")[2].lower()
            m = re.search(rf"(?<![\w-]){re.escape(leaf)}(?![\w-])", text)
            if not m:
                continue
            rest = text[m.end() :] if re.search(r"\b(?:for|on|in|when)\b", text[m.end() :]) else ""
            yield r["id"], s["name"], set(kinds.kinds_of(rest or r["section"])) or {"*"}


def decline_ids(rows: list[dict], snap: dict) -> set[str]:
    """The ids of the lines `declines` reads: they are orders to Keepfold, not taste to show."""
    return {cid for cid, _, _ in _decline_hits(rows, snap)}


def declines(rows: list[dict], snap: dict) -> dict[str, set[str]]:
    """{skill: kinds} from the owner's lines that say not to use a skill for a kind of task
    ("Never use the impeccable skill for slides"). The kinds are the ones the line names after
    the skill, else the line's section's; none at all means every kind ("*"). Plus the
    declines the owner set with `keepfold toolkit decline`."""
    out: dict[str, set[str]] = {n: set(k) for n, k in snap["declined"].items()}
    for _, name, named in _decline_hits(rows, snap):
        out.setdefault(name, set()).update(named)
    return out


def declined_for(table: dict[str, set[str]], asked: tuple[str, ...]) -> dict[str, set[str]]:
    """`table` with "*" read as every asked kind, for match()."""
    return {n: (set(asked) if "*" in ks else ks) for n, ks in table.items()}


# ---- seeding -----------------------------------------------------------------------------


def _families(snap: dict) -> list[tuple[str, str]]:
    """(style words, skill name) for each skill of a family: three or more design skills whose
    names share a first word (`design-claymorphism`, `design-glassmorphism`, ...)."""
    design = [s["name"].rpartition(":")[2] for s in snap["skills"] if "design" in s["kinds"]]
    heads = Counter(n.split("-", 1)[0] for n in design if "-" in n)
    return [
        (n.split("-", 1)[1].replace("-", " "), n)
        for n in sorted(design)
        if "-" in n and heads[n.split("-", 1)[0]] >= FAMILY_MIN
    ]


def _evidence(vault: Vault, words: str) -> int:
    """How many pages of the owner's own notes, their titles and tags, hold the words."""
    from keepfold.vault import read_notes

    want = words.lower()
    return sum(
        want in f"{n.fields.get('title') or ''} {n.fields.get('tags') or ''} {n.id}".lower()
        for n in read_notes(vault, "note")
    )


def candidates(vault: Vault, snap: dict, rows: list[dict], today: str) -> list[str]:
    """New taste lines to ask about, best first: a style of a skill family the owner's notes
    already mention, then each UI component server their apps run. A line is left out when a
    live line, a rejected one or one waiting in Review already holds its words."""
    from keepfold.review import inbox

    seen = " ".join(
        [
            *(claims.bare(r["text"]).lower() for r in claims.rows(vault)),
            *(p["text"].lower() for p in inbox.pending(vault, today)),
        ]
    )
    out = []
    styles = [(w, _evidence(vault, w)) for w, _ in _families(snap)]
    for words, n in sorted(styles, key=lambda x: (-x[1], x[0])):
        if n and words.lower() not in seen:
            out.append(f"Likes the {words} design style")
    for m in snap["mcp"]:
        name = m["name"]
        if "design" in kinds.kinds_of(name) and name.lower() not in seen:
            out.append(f"Gets UI components from {name}")
    return out


def seed(vault: Vault, snap: dict, rows: list[dict], today: str, limit: int = 5) -> list[str]:
    """Write up to `limit` new candidates as waiting lines in Review (as `keepfold_patch` does
    for an app's unconfirmed line: `- Design: <text> (proposed DAY, me/preferences)`); returns
    their texts. Nothing is confirmed here."""
    from types import SimpleNamespace

    from keepfold.tools.patch.claim_lines import ClaimLines

    made = []
    for text in candidates(vault, snap, rows, today)[:limit]:
        line = f"- {SECTION}: {text} (proposed {today}, me/{PAGE})"
        ClaimLines._propose(SimpleNamespace(vault=vault), line, page=PAGE)
        made.append(text)
    return made
