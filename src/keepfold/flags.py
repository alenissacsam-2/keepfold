"""Config switches. Each reads `taint.config().get("<top>")` with a literal key
(so doctor's unknown-key scan finds it); a missing, odd-typed or unreadable config gives the
default."""

from keepfold import taint


def _get(section, key: str):
    return section.get(key) if isinstance(section, dict) else None


def night() -> bool:
    """`app.night`: the night pass, off unless set to true."""
    return _get(taint.config().get("app"), "night") is True


def warm_hook() -> bool:
    """`app.warm_hook`: the warm hook, on unless set to false."""
    return _get(taint.config().get("app"), "warm_hook") is not False


def prime_rank() -> str:
    """`prime.rank`: how prime ranks its hits ("words" by default)."""
    v = _get(taint.config().get("prime"), "rank")
    return v if isinstance(v, str) and v else "words"


def mcp_tools() -> str:
    """`mcp.tools`: which MCP tools are offered ("all" by default)."""
    v = _get(taint.config().get("mcp"), "tools")
    return v if isinstance(v, str) and v else "all"


def standing_clients() -> tuple[str, ...]:
    """`mcp.standing_clients`: the AI apps (names as a profile's `match` reads them) whose server
    instructions carry the user's profile, preferences and contract (keepfold.standing_context,
    the W2-8 pilot). Empty, so off, unless `mcp.standing` is true."""
    mcp = taint.config().get("mcp")
    names = _get(mcp, "standing_clients")
    if _get(mcp, "standing") is not True or not isinstance(names, list):
        return ()
    return tuple(n for n in names if isinstance(n, str) and n.strip())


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
