"""The Study page's in-app review (no chat): the due concepts that have a past question to ask.

A card's question is the latest `ask` event on the concept (its own words, never made up); a
concept with no past ask has no card. The answer is that ask's `answer_key`, else the first lines
of the concept page. Everything shown is plain text (links, images and markup stripped), and a
private concept never gets a card. Reads only; the grade itself goes through keepfold_grade (the
app's `study_review_grade`)."""

from __future__ import annotations

from datetime import datetime

from keepfold import planner
from keepfold.access import Audience, audience_of_study
from keepfold.catalog import Catalog
from keepfold.events import EventLog, live, local_day
from keepfold.render import plain
from keepfold.vault import Vault, VaultError

CARDS_MAX = 20  # a 5-minute review: the most overdue first
QUESTION_MAX = 400
ANSWER_MAX = 400
ANSWER_LINES = 3  # the page's first lines, when the ask holds no answer key

# Again, Hard, Good, Easy -> (verdict, confidence, the words recorded as the answer): Again is a
# miss with no claim of sureness; the other three are right at confidence 2, 3 and 4
RATINGS = {
    1: ("wrong", None, "Again"),
    2: ("correct", 2, "Hard"),
    3: ("correct", 3, "Good"),
    4: ("correct", 4, "Easy"),
}


def asks(vault: Vault) -> dict[str, dict]:
    """Concept id -> its latest ask that has a question."""
    out: dict[str, dict] = {}
    for e in live(EventLog(vault).iter_events()):  # oldest first, so the last one wins
        kind, _, cid = str(e.get("object", "")).partition(":")
        if e.get("kind") == "ask" and kind == "concept" and plain(str(e.get("question") or "")):
            out[cid] = e
    return out


def _page_lines(vault: Vault, cid: str) -> str:
    """The concept page's summary, else its first body lines that are not headings."""
    try:
        n = vault.read("concept", cid)
    except VaultError:
        return ""
    lines = [str(n.fields.get("summary") or "")]
    lines += [ln for ln in n.body.splitlines() if not ln.lstrip().startswith("#")]
    shown = [plain(ln, ANSWER_MAX).lstrip("-*+> ").strip() for ln in lines if ln.strip()]
    return "\n".join([s for s in shown if s][:ANSWER_LINES])[:ANSWER_MAX]


def due_ids(vault: Vault, now: datetime, asked: dict[str, dict]) -> list[str]:
    """The visible concepts in `asked` (asks()) due on `now`'s local day, most overdue first."""
    day = local_day(now)
    catalog = Catalog.load(vault)
    states = planner.current_states(vault, day, catalog)[0]
    hidden = planner.hidden(vault, catalog)
    due = [
        c
        for c, st in states.items()
        if c in catalog.entries
        and c in asked
        and planner.is_due(st, day)
        and audience_of_study([c], hidden) is Audience.CLOUD
    ]
    return sorted(due, key=lambda c: (states[c].next_due or "", c))


def queue(vault: Vault, now: datetime) -> dict:
    """{"cards": [{id, title, question, answer}], "due": how many cards the review has now}."""
    asked, catalog = asks(vault), Catalog.load(vault)
    ids = due_ids(vault, now, asked)
    cards = []
    for cid in ids[:CARDS_MAX]:
        key = plain(str(asked[cid].get("answer_key") or ""), ANSWER_MAX)
        cards.append(
            {
                "id": cid,
                "title": plain(catalog.entries[cid].title) or cid,
                "question": plain(str(asked[cid]["question"]), QUESTION_MAX),
                "answer": key or _page_lines(vault, cid),
            }
        )
    return {"cards": cards, "due": len(ids)}
