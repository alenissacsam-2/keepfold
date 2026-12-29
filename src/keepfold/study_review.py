"""The Study page's in-app review (no chat): the due concepts that have a past question to ask.

A card's question is the latest `ask` event on the concept (its own words, never made up); a
concept with no past ask has no card. The answer is that ask's `answer_key`, else the first lines
of the concept page. Everything shown is plain text (links, images and markup stripped), and a
private concept never gets a card. Reads only; the grade itself goes through keepfold_grade (the
app's `study_review_grade`).

A previous-year paper's questions (pyq.py: asks keyed `pyq:`) are each a card of their own, id
`pyq:<ask event id>`, while ungraded: oldest first, due or not, so a whole paper can be worked
through. Once graded, a question is an ordinary ask of its concept."""

from __future__ import annotations

from datetime import datetime

from keepfold import planner
from keepfold.access import Audience, audience_of_study
from keepfold.catalog import Catalog
from keepfold.events import EventLog, live, local_day
from keepfold.inline_cards import Card, parse
from keepfold.render import plain
from keepfold.vault import Vault, VaultError

CARDS_MAX = 20  # a 5-minute review: the most overdue first
QUESTION_MAX = 400
ANSWER_MAX = 400
ANSWER_LINES = 3  # the page's first lines, when the ask holds no answer key
PYQ_ID = "pyq:"  # the key prefix of an imported paper's ask (pyq.py) and the id prefix of its card

# Again, Hard, Good, Easy -> (verdict, confidence, the words recorded as the answer): Again is a
# miss with no claim of sureness; the other three are right at confidence 2, 3 and 4
RATINGS = {
    1: ("wrong", None, "Again"),
    2: ("correct", 2, "Hard"),
    3: ("correct", 3, "Good"),
    4: ("correct", 4, "Easy"),
}


def _concept_events(vault: Vault) -> tuple[list[dict], dict[tuple[str, str], str]]:
    """The live ask and grade events on concepts (oldest first) as (concept, event), and
    (concept, question) -> when it was last graded."""
    rows, graded = [], {}
    for e in live(EventLog(vault).iter_events()):
        kind, _, cid = str(e.get("object", "")).partition(":")
        if kind == "concept" and e.get("kind") in ("ask", "grade"):
            rows.append({**e, "concept": cid})
            if e["kind"] == "grade":
                graded[cid, str(e.get("question") or "")] = str(e.get("ts") or "")
    return rows, graded


def _waiting_pyq(e: dict, graded: dict) -> bool:
    return (
        e["kind"] == "ask"
        and str(e.get("key") or "").startswith(PYQ_ID)
        and (e["concept"], str(e.get("question") or "")) not in graded
    )


def asks(vault: Vault) -> dict[str, dict]:
    """Concept id -> what the review asks on it: the page's inline card (inline_cards) graded
    longest ago, else the latest ask that has a question. {"question", "answer_key", ...}.
    A paper's question not yet graded is its own card (`pyq_cards`), not the concept's."""
    out: dict[str, dict] = {}
    rows, graded = _concept_events(vault)
    for e in rows:  # oldest first, so the last one wins
        if (
            e["kind"] == "ask"
            and plain(str(e.get("question") or ""))
            and not _waiting_pyq(e, graded)
        ):
            out[e["concept"]] = e
    for cid, card in _inline(vault, graded).items():
        out[cid] = {"question": card.question, "answer_key": card.answer, "card": card.id}
    return out


def pyq_cards(vault: Vault) -> list[dict]:
    """The ungraded paper questions of visible concepts, oldest first: the ask events, with
    `concept`."""
    rows, graded = _concept_events(vault)
    catalog = Catalog.load(vault)
    hidden = planner.hidden(vault, catalog)
    return [
        e
        for e in rows
        if _waiting_pyq(e, graded)
        and plain(str(e.get("question") or ""))
        and e["concept"] in catalog.entries
        and audience_of_study([e["concept"]], hidden) is Audience.CLOUD
    ]


def _inline(vault: Vault, graded: dict[tuple[str, str], str]) -> dict[str, Card]:
    """Concept id -> its inline card graded longest ago (never graded first, then page order)."""
    out: dict[str, Card] = {}
    for cid, entry in Catalog.load(vault).entries.items():
        try:  # the raw check first: most pages have no card, and a full read parses YAML
            if entry.kind != "concept" or "::" not in vault.path_for("concept", cid).read_text(
                "utf-8"
            ):
                continue
            cards = parse(cid, vault.read("concept", cid).body)
        except OSError, UnicodeDecodeError, VaultError:
            continue
        if cards:
            out[cid] = min(cards, key=lambda c: graded.get((cid, c.question), ""))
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


def grade_kwargs(vault: Vault, cid: str, rating: int, now: datetime) -> dict | None:
    """The `keepfold_grade` arguments for one self-rated card (`cid` as `queue` lists it, a
    concept or `pyq:<ask id>`), or None when the review would not offer it now (unknown, private,
    not due, never asked). Only the owner's rating decides the verdict; the question is the ask's
    own, never the caller's. The server stamps the rest."""
    if rating not in RATINGS:
        raise ValueError("rating must be 1 (Again), 2 (Hard), 3 (Good) or 4 (Easy).")
    asked = asks(vault)
    if cid.startswith(PYQ_ID):  # a paper's question: its own card
        item = next((e for e in pyq_cards(vault) if PYQ_ID + e["id"] == cid), None)
        if item is None:
            return None
        cid, asked = item["concept"], {item["concept"]: item}
    elif cid not in due_ids(vault, now, asked):
        return None
    verdict, confidence, said = RATINGS[rating]
    return {
        "concept": cid,
        "question": str(asked[cid]["question"]),
        "item_type": str(asked[cid].get("item_type") or "recall"),
        "learner_answer": said,
        "verdict": verdict,
        **({"confidence": confidence} if confidence else {}),
    }


def queue(vault: Vault, now: datetime) -> dict:
    """{"cards": [{id, title, question, answer}], "due": how many cards the review has now}."""
    asked, catalog = asks(vault), Catalog.load(vault)
    ids = due_ids(vault, now, asked)
    paper = pyq_cards(vault)
    cards = [
        {
            "id": PYQ_ID + e["id"],
            "title": plain(catalog.entries[e["concept"]].title) or e["concept"],
            "question": plain(str(e["question"]), QUESTION_MAX),
            "answer": plain(str(e.get("answer_key") or ""), ANSWER_MAX)
            or _page_lines(vault, e["concept"]),
        }
        for e in paper[:CARDS_MAX]
    ]
    for cid in ids[: CARDS_MAX - len(cards)]:
        key = plain(str(asked[cid].get("answer_key") or ""), ANSWER_MAX)
        cards.append(
            {
                "id": cid,
                "title": plain(catalog.entries[cid].title) or cid,
                "question": plain(str(asked[cid]["question"]), QUESTION_MAX),
                "answer": key or _page_lines(vault, cid),
                **({"card": asked[cid]["card"]} if "card" in asked[cid] else {}),
            }
        )
    return {"cards": cards, "due": len(ids) + len(paper)}
