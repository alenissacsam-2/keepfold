"""The "about you" interview: six short questions, one at a time, each skippable and resumable.

An answer is the user's own words, saved exactly as a typed `//fact:` or `//pref:` is
(tags.apply_in: a user-confirmed me/ line, undoable). `.keepfold/interview.json` keeps only
which questions are settled (`{"done": [...], "skipped": [...]}`), a UI hint:
what the interview asks next, never served to an AI app. Nothing derived is stored."""

from __future__ import annotations

import json

from keepfold import tags
from keepfold.i18n import t
from keepfold.vault import Vault

FILE = ".keepfold/interview.json"
# (id, question, tag, the line's lead): "pref" lines land in me/preferences, "fact" in me/profile
QUESTIONS = (
    ("work", "What do you study or work on?", "fact", "Studies or works on: "),
    ("goals", "What are you aiming for in the next few months?", "fact", "Aiming for: "),
    ("learn", "How do you like to learn?", "pref", "Learns best by: "),
    ("tools", "Which tools and apps do you use most?", "fact", "Uses: "),
    ("schedule", "What does your week look like, and when are you free?", "fact", "Schedule: "),
    ("never", "What should AI apps never do with or for you?", "pref", "AI apps should never: "),
)
IDS = tuple(q[0] for q in QUESTIONS)
# the leads worded when a line is saved (t(lead.rstrip())); the i18n check reads this list
I18N_KEYS = (
    "Studies or works on:",
    "Aiming for:",
    "Learns best by:",
    "Uses:",
    "Schedule:",
    "AI apps should never:",
)


def _state(vault: Vault) -> dict[str, list[str]]:
    """The settled questions; a missing or broken file settles none."""
    try:
        d = json.loads((vault.root / FILE).read_text("utf-8"))
    except OSError, ValueError:
        d = None
    d = d if isinstance(d, dict) else {}
    return {
        k: [i for i in d.get(k, []) if i in IDS] if isinstance(d.get(k), list) else []
        for k in ("done", "skipped")
    }


def status(vault: Vault) -> dict:
    """{"next": {id, text, n} | None, "of": 6, "answered": n, "skipped": n}: `next` is the first
    question neither answered nor skipped, so a stopped interview resumes there."""
    s = _state(vault)
    settled = set(s["done"]) | set(s["skipped"])
    nxt = next(
        (
            {"id": q[0], "text": q[1], "n": i + 1}
            for i, q in enumerate(QUESTIONS)
            if q[0] not in settled
        ),
        None,
    )
    return {
        "next": nxt,
        "of": len(QUESTIONS),
        "answered": len(s["done"]),
        "skipped": len(s["skipped"]),
    }


def _mark(vault: Vault, kind: str, qid: str) -> None:
    s = _state(vault)
    s[kind].append(qid)
    with vault.lock():  # the lock creates .keepfold/
        vault.write_text(vault.root / FILE, json.dumps(s) + "\n")


def record(vault: Vault, qid: str, answer: str | None, today: str) -> dict:
    """Settle question `qid`: save `answer` as a confirmed line, or skip it when `answer` is None.
    ValueError for an unknown or already settled id, an empty or over-long answer, or a line
    Keepfold refuses (a secret, an instruction): then nothing is settled. Returns `status`."""
    if qid not in IDS or qid in {i for v in _state(vault).values() for i in v}:
        raise ValueError("That question is not waiting.")
    if answer is not None:
        _, _, tag, lead = next(q for q in QUESTIONS if q[0] == qid)
        text = " ".join(str(answer).split())
        if not text:
            raise ValueError("Write an answer, or skip the question.")
        if len(text) > tags.MAX_CHARS:
            raise ValueError(f"Keep each answer to {tags.MAX_CHARS} characters.")
        refused: list[str] = []
        tags.apply_in(vault, [(tag, t(lead.rstrip()) + " " + text, today)], refused=refused)
        if refused:
            raise ValueError(refused[0])
    _mark(vault, "done" if answer is not None else "skipped", qid)
    return status(vault)
