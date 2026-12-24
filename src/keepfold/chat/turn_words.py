"""The wording and limits of a chat turn: what Chat says when it cannot answer, and how many
passages it lists or reads.

Constants only, read by every stage of `reply`. `_EMPTY` lists the openings of a data answer
that found nothing, so `certainty` can tell an empty answer from a full one.
"""

from __future__ import annotations

from keepfold import ask, chat_study

from . import site_lists

__all__ = [
    "NO_ANSWER",
    "SEARCHED",
    "RESULTS",
    "NO_SEARCH_MODEL",
    "PARTIAL",
    "SAID_NOTHING",
    "CITE",
    "SYSTEM",
    "_EMPTY",
]

NO_ANSWER = "I don't know from your archive."

SEARCHED = 5  # pages listed as "searched, not cited" when the answer cites none

# with no local model the search results are the answer, as many as keepfold_recall lists; a
# model reads only the "passages" setting (5 by default: a 2B model's context)
RESULTS = 10

# the app's Chat only: semantic.NOT_SET_UP names a CLI command (fine for agents, not here)
NO_SEARCH_MODEL = (
    "Search by meaning is off: download the search model in Setup to find notes by meaning."
)

# under a split question's other half, answered from its best page with no model
PARTIAL_WORDS = (
    "Found by words only: the search model and a local model would answer this part in full "
    "(Setup)."
)
PARTIAL_MODEL = "A local model would answer this part in full (Setup)."
PARTIAL = {NO_SEARCH_MODEL: PARTIAL_WORDS, ask.NO_MODEL: PARTIAL_MODEL}


SAID_NOTHING = (
    "{model} gave no answer, twice. The passages it read are shown below; open one to "
    "read it, or ask again in other words."
)

# worded with i18n.t where they are said (the Python i18n check reads this tuple)
I18N_KEYS = (NO_ANSWER, SAID_NOTHING, NO_SEARCH_MODEL, PARTIAL_WORDS, PARTIAL_MODEL)

CITE = "\n\n(Answer from the passages above and cite each one you use as [n].)"  # 2B models forget

SYSTEM = ask.SYSTEM + (
    " Earlier messages are the conversation so far: use them to understand a "
    "follow-up question, but answer only from the passages in the latest "
    "message. Answer in the language of the user's question. Today is {today}."
)

# a data answer that found nothing: site_list, digest and `_nothing`, the study answers
_EMPTY = (
    "No sites are stored",
    "Browsing is switched off",
    "Keepfold has nothing",
    site_lists.NOTES_OFF,
    "No videos",
    "No liked songs",
    "Notes are switched off",
    chat_study.NO_STUDY,
    chat_study.NO_PATH,
    "No concepts yet",
)
