"""The numbers, words and tables the Review reads: card caps, ages, thresholds, the producer
names and the Keepfold words of a disagreement flag. Constants only; the other modules of this
package read them as `limits.NAME`, so a test that patches `review.NAME` reaches them."""

from __future__ import annotations

from keepfold import claims
from keepfold.events import PLAYBOOK_TAG  # the one definition; events must not import review

__all__ = (
    "STALE_DAYS",
    "STALE_PER_MONTH",
    "GOAL_ASK",
    "QUOTED_DAYS",
    "PAGES",
    "SHOWN",
    "INTERVIEW_BELOW",
    "COS",
    "JACCARD",
    "MARGIN",
    "RULE",
    "SHOWN_PAIRS",
    "INFERRED",
    "TIDY_MAX",
    "TODAY_MAX",
    "GOAL",
    "CONTRA",
    "TODAY_CARDS",
    "SIGHTINGS",
    "SINGLE_DAYS",
    "PRODUCERS",
    "CONTRA_BY",
    "CONTRA_ORIGIN",
    "PAUSE_AFTER",
    "NIGHT",
    "UNDO_RUN",
    "REJECT_OVER",
    "REJECT_SHARE",
    "KEEP_DAYS",
    "LEGACY_DISMISS",
    "PRIMES",
    "WINDOW",
    "CROWD_MIN",
    "UNUSED_DAYS",
    "SPARE_CARDS",
    "PLAYBOOK_TAG",
    "REINFORCE",
    "PROMOTE",
    "PROMOTE_PROOFS",
    "PROMOTE_APPS",
    "PROMOTE_TOP",
    "PROMOTE_SERVED",
    "PROMOTE_QUIET",
)


STALE_DAYS = {"preferences": 180, "personality": 180, "profile": 365, "goals": 30}
STALE_PER_MONTH = 3
GOAL_ASK = "Still your goal?"  # The card on a stale me/goals `## Now` line
QUOTED_DAYS = 30  # tools.limits.GUESS_DAYS; a quoted guess this old asks Still true?
# the pages a proposal may wait for: tools.limits.CONFIRM_PAGES and, while harvesting, every
# claim page; the order is the guess for an old line with no `me/<page>` tag
PAGES = (*claims.PAGES, "portrait", "teaching-contract")
SHOWN = 300  # characters of a line shown
INTERVIEW_BELOW = 12  # the about-you interview card shows only while the brain has fewer live lines
COS = 0.72  # cosine (warm embedder) from which two lines say about the same thing
JACCARD = 0.6  # the same for word overlap, when the embedder is not loaded
# `collision`'s cosine guess must beat the page's next line by this much: lifecycle bench (5
# Dec), real updates led by 0.11 or more, a wrong top line ("Ippo yoga…" / "Ippo notes…") by 0.06
MARGIN = 0.1
# the version of `collision`'s rule, recorded with each guess it makes (change.update_of.rule):
# prime.held trusts a guess of this version as recorded; one with none is checked again
RULE = 2
SHOWN_PAIRS = 3  # conflict pairs shown at a time
INFERRED = ("agent", "exposed")  # The tiers of a line a chat inferred (claims.tiers)
TIDY_MAX = 200  # Automatic retires in one sweep
TODAY_MAX = 5  # Today's 5, cards a day
GOAL = "goal"  # The Still your goal? card's kind in Today's 5
CONTRA = "contra"  # The Lines that may disagree card's kind (night.nli.ASK_ID)
TODAY_CARDS = ("pending", "conflict", "rule", GOAL, CONTRA)  # the kinds of card Today's 5 offers
SIGHTINGS = 2  # chats that must propose the same line before it is offered in Today's 5
SINGLE_DAYS = 14  # a line fewer chats proposed leaves the view this many days after its stamp
# RR-10: what makes Review cards, as the Status line names them
PRODUCERS = {
    "chats": "Lines chats suggest",
    "imports": "Lines from imported chats",
    "corrections": "Corrections you repeat",
    "decisions": "Decisions in your commits",
    "forget": "//forget cards",
    "night_facts": "Facts from your chats",
    "night_pages": "Decisions and projects from your chats",  # The night's
    "night_filing": "Topics for your unsorted chats",  # night.cards
    "syllabus": "Topics and dates from your syllabus",  # night.proposals
    "commitments": "Deadlines and promises from your chats",  # night.commitments
    "night_tidy": "Tidy-ups for your notes and courses",  # night.tidy
    "concept_names": "Concepts an AI app only mentioned",  # night.proposals
    "night_contra": "Lines that may disagree",
}  # night.nli
# The Keepfold words of a flag's `by` tag, and of a side's origin (night.nli.pending)
CONTRA_BY = {
    "rule:polarity": "one says no",
    "rule:number": "different numbers",
    "rule:date": "different dates",
    "nli": "meaning check",
}
CONTRA_ORIGIN = {
    "you": "you wrote",
    "chat": "you said in chat",
    "AI": "an AI wrote",
    "web": "from the web",
}
PAUSE_AFTER = 20  # decided cards before a producer whose rejects exceed its accepts pauses
NIGHT = ("night_facts", "night_pages")  # The night's producers (night.extract, proposals)
# The pause for them: UNDO_RUN rejects in a row, or over REJECT_SHARE of the last
# REJECT_OVER decided; a guess kept KEEP_DAYS without an Undo counts as accepted
UNDO_RUN, REJECT_OVER, REJECT_SHARE, KEEP_DAYS = 5, 10, 0.4, 3
LEGACY_DISMISS = ("corrections", "decisions", "forget")  # a dismiss change's id: its producer
PRIMES = ("keepfold_prime", "prime-hook")  # the X-ray rows that offer the Preferences lines
WINDOW = 40  # The latest primes a crowded line is judged over
CROWD_MIN = 5  # primes that must have offered a line before it counts as crowded out
UNUSED_DAYS = 60  # A playbook's file this old and served by no X-ray call; Keep's quiet days
SPARE_CARDS = ("crowded", "unhealthy", "unused")  # the card stamps that spend the monthly cap
REINFORCE = "reinforce"  # A change's note when a new line repeated a live one
PROMOTE = "promote_core"  # The "Pin it to Core?" card's stamp and its Not now's id
PROMOTE_PROOFS, PROMOTE_APPS = 4, 2  # sessions and AI apps a line came back in, to be offered
PROMOTE_TOP, PROMOTE_SERVED = 5, 10  # or: primes that served it in their top 5 preferences
PROMOTE_QUIET = 183  # days Not now keeps a line from being offered again
