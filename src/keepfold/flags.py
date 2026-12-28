"""Config switches. Each reads `taint.config().get("<top>")` with a literal key
(so doctor's unknown-key scan finds it); a missing, odd-typed or unreadable config gives the
default."""

from keepfold import taint


def _get(section, key: str):
    return section.get(key) if isinstance(section, dict) else None


def night() -> bool:
    """`app.night`: the night passes. On for the student and personal editions unless set to
    false, so chats get read and filed without anyone turning it on; the business edition runs them
    only when set to true. An unreadable config keeps them off (its privacy choices fail closed)."""
    if taint.config_error():
        return False
    v = _get(taint.config().get("app"), "night")
    return v if isinstance(v, bool) else edition() != "business"


def rules_lessons() -> bool:
    """`rules.lessons`: the owner's confirmed lessons go into every connected app's rules block.
    Off unless set to true (the block goes to cloud apps' files, so it is the owner's choice)."""
    return _get(taint.config().get("rules"), "lessons") is True


def research_log() -> bool:
    """`research.log`: the retrieval and cited rows under .keepfold/research (docs/RESEARCH.md).
    On unless set to false; an unreadable config turns them off (its privacy choices fail
    closed)."""
    if taint.config_error():
        return False
    return _get(taint.config().get("research"), "log") is not False


def warm_hook() -> bool:
    """`app.warm_hook`: the warm hook, on unless set to false."""
    return _get(taint.config().get("app"), "warm_hook") is not False


def prime_rank() -> str:
    """`prime.rank`: how prime ranks its hits ("words" by default)."""
    v = _get(taint.config().get("prime"), "rank")
    return v if isinstance(v, str) and v else "words"


def ask_gate() -> bool:
    """`prime.ask_gate`: a prime asks about a test only when the answer can change the plan
    (planner.evsi). Off unless set to true: the replay of prime-time asks that would justify
    it as the default has not been run."""
    return _get(taint.config().get("prime"), "ask_gate") is True


def study_bisect() -> bool:
    """`study.bisect`: a failed item that rests on several concepts is followed by short probes
    on halves of that set, to name the weak one (planner.bisect). Off unless set to true."""
    return _get(taint.config().get("study"), "bisect") is True


def llm_grammar() -> bool:
    """`llm.grammar`: Chat's local answer is constrained to {answer, cites} (a json_schema the
    runner compiles to a grammar) and shown as the answer with its [n] marks, so a cited number is
    always one of the passages read. Off unless set to true: the 2B and the 4B pass the accuracy and
    misattribution bars (docs/benchmarks/localllm.md), the 4B's latency does not, and the answer
    arrives whole, not word by word."""
    return _get(taint.config().get("llm"), "grammar") is True


def mcp_tools() -> str:
    """`mcp.tools`: which MCP tools are offered. Unset: "student" for the student edition (ten
    tools, all listed from the first tools/list, a short list leaves less room for misuse),
    "all" for the others; a set value always wins."""
    v = _get(taint.config().get("mcp"), "tools")
    return v if isinstance(v, str) and v else "student" if edition() == "student" else "all"


EDITIONS = ("student", "personal", "business")


def edition() -> str:
    """`edition`: which Keepfold the person uses. Unset or odd reads as "student", so an app
    that never asked keeps today's behaviour. It picks Home, the screens and the MCP tools
    offered; it never changes a note or an event."""
    v = taint.config().get("edition")
    return v if v in EDITIONS else "student"


def set_edition(value) -> str:
    """Store the edition in config.yaml (the app's own click only); ValueError for another."""
    if value not in EDITIONS:
        raise ValueError(f"edition must be one of {', '.join(EDITIONS)}.")
    taint.write_config({"edition": value})
    return value
