"""The ask gate: ask a question in the chat only when its answer can change what the planner does.

The expected value of sample information of one yes/no question: today the planner acts on its
record, and a wrong record costs `stake` (planned refreshes ranked wrongly); a perfect answer
removes that loss. Acting on the likelier side loses `stake * min(p, 1 - p)` on average, so that
is what asking can win back (`value`). A question is worth the interruption only when that beats
`ASK_COST`. A test that tests no known concept has stake 0: its date or result moves nothing the
planner does, so a prime does not ask about it.

shortcut: `p` is 0.5 (no basis for a better prior; the answers asked so far are not counted),
so only the stake gates; learn `p` from past answers when the replay of prime-time asks says
it matters.
"""

from keepfold.planner.assessments import _weights

P_WRONG = 0.5  # the record is as likely wrong as right: nothing says which way it leans
ASK_COST = 0.25  # one interruption, in concepts' worth of ranking: one concept at P_WRONG beats it


def value(p: float, stake: float) -> float:
    """What a perfect answer wins back: the expected loss of acting on the likelier side."""
    return stake * min(p, 1 - p)


def worth_asking(stake: float, p: float = P_WRONG, cost: float = ASK_COST) -> bool:
    """Whether the answer is worth more than the interruption."""
    return value(p, stake) > cost


def stake(catalog, tests) -> int:
    """How many known concepts a test's date or result re-ranks: those its `tests` map names."""
    return len(_weights(catalog, tests))
