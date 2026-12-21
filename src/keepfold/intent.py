"""First-run screen 1: "What brings you to Keepfold?".

The picks are a UI hint, never served: `<vault>/.keepfold/intent.json` (`{"picks": [...]}`),
written through keepfold.vault like xray.json, and read only by the Keepfold app's own pages. No
pick reaches prime, context, the X-ray or any AI app. The follow-up answers are the user's own
words: the app saves each as a user-confirmed me/ line (`lines`), the goal under `## Now` in
me/goals.md, the study, work and research lines in me/profile.md."""

from __future__ import annotations

import hashlib
import json

from keepfold.vault import Vault

FILE = ".keepfold/intent.json"
PICKS = ("student", "learning", "working", "research", "goals", "remember")
FOLLOW = ("goals", "student", "working", "learning", "research")  # the order of the boxes
MAX_FOLLOW = 2
MAX_CHARS = 300  # one line, as a //fact (tags.MAX_CHARS)
# pick -> (me/ page, section, the line's lead); "remember" alone: Home's one line about you
WHERE = {
    "goals": ("goals", "Now", ""),
    "student": ("profile", "Background", "Studying: "),
    "working": ("profile", "Current focus", "Working on: "),
    "learning": ("profile", "Current focus", "Learning: "),
    "research": ("profile", "Current focus", "Researching: "),
    "remember": ("profile", "Background", ""),
}


def check(picks) -> list[str]:
    """The picks as sent (a list of PICKS, each once, in the user's order), or ValueError."""
    if (
        not isinstance(picks, list)
        or not all(isinstance(p, str) and p in PICKS for p in picks)
        or len(set(picks)) != len(picks)
    ):
        raise ValueError(f"picks must list some of {', '.join(PICKS)}, each once.")
    return picks


def follow_ups(picks: list[str]) -> list[str]:
    """The follow-up boxes the picks ask: at most MAX_FOLLOW, in FOLLOW order; "remember" alone
    asks the one line about you."""
    return [p for p in FOLLOW if p in picks][:MAX_FOLLOW] or (
        ["remember"] if picks == ["remember"] else []
    )


def lines(picks: list[str], answers) -> list[tuple[str, str, str]]:
    """(page, section, line) for each answered follow-up box, in box order; an empty answer is
    skipped. ValueError for an answer to a box the picks do not ask, or one over MAX_CHARS."""
    if not isinstance(answers, dict) or not all(isinstance(v, str) for v in answers.values()):
        raise ValueError("answers must map a follow-up to its line.")
    asked = follow_ups(picks)
    if extra := set(answers) - set(asked):
        raise ValueError(f"no follow-up box asks {sorted(extra)[0]!r} for these picks.")
    out = []
    for p in asked:
        text = " ".join(answers.get(p, "").split())
        if len(text) > MAX_CHARS:
            raise ValueError(f"Keep each answer to {MAX_CHARS} characters.")
        if text:
            page, section, lead = WHERE[p]
            out.append((page, section, lead + text))
    return out


def key(page: str, line: str) -> str:
    """keepfold_patch's key for a saved answer: sending the same screen again writes nothing."""
    return "intent:" + hashlib.sha1(f"{page}\n{line.casefold()}".encode()).hexdigest()[:16]


def load(vault: Vault) -> list[str]:
    """The stored picks; [] when there are none or the file is broken."""
    try:
        d = json.loads((vault.root / FILE).read_text("utf-8"))
    except OSError, ValueError:
        return []
    picks = d.get("picks") if isinstance(d, dict) else None
    return [p for p in picks if p in PICKS] if isinstance(picks, list) else []


def save(vault: Vault, picks: list[str]) -> None:
    with vault.lock():  # the lock creates .keepfold/
        vault.write_text(vault.root / FILE, json.dumps({"picks": check(picks)}) + "\n")


# pick -> Home's board group (dashboard.HOME_GROUPS); goals and remember have none
GROUP = {"student": "study", "learning": "study", "working": "build", "research": "research"}
# pick -> the starter playbooks (assets/playbooks ids) the gallery ticks first
PLAYBOOKS = {
    "student": ("study-session", "explain-at-my-level"),
    "learning": ("study-session", "explain-at-my-level"),
    "working": (
        "review-code-my-way",
        "debug-with-me",
        "write-in-my-voice",
        "build-an-app",
        "design-an-app",
    ),
    "research": ("explain-at-my-level", "weekly-review"),
    "goals": ("weekly-review",),
    "remember": ("write-in-my-voice",),
}


def group_order(picks: list[str]) -> list[str]:
    """Home's board groups in the order the picks name them, each once."""
    return list(dict.fromkeys(GROUP[p] for p in picks if p in GROUP))


def playbook_ticks(picks: list[str]) -> list[str]:
    """Playbook ids the picks pre-tick, in pick order, each once."""
    return list(dict.fromkeys(t for p in picks for t in PLAYBOOKS.get(p, ())))


def edition_for(picks: list[str]) -> str | None:
    """The edition the first-run question starts on, from the picks already saved: studying or
    learning is Student, any other pick is Personal, no picks no suggestion (the page's
    mapping is the same three lines)."""
    if not picks:
        return None
    return "student" if "student" in picks or "learning" in picks else "personal"
