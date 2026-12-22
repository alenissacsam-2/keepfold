"""How often an app logs after a prime (the X-ray's per-app ACK rate).

A prime that returned a chat id owes a log (keepfold.log_owed). It is acked when a `chat_turn`
joined that chat (its live log then holds a user turn besides the prime's own) or the app logged
`taught` before its next prime: a `taught` log names no chat, so the window to the app's next
prime stands in for it. Primes with no chat id owe nothing and are not counted.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from itertools import zip_longest

from keepfold import chats
from keepfold.vault import Vault

PRIME = "keepfold_prime"
END = "\uffff"  # sorts after every x-ray stamp: the last prime's window never closes


def fold(
    rows: Iterable[dict], taught: list[str], turns: Callable[[str], int] = chats.user_turns
) -> dict | None:
    """{primes, acked} over one app's x-ray `rows` and the stamps of its `taught` logs; None when
    it has no prime that owes a log. `turns(chat)`: the user turns in a chat's live log."""
    primes = sorted(
        (r for r in rows if r.get("tool") == PRIME and isinstance(r.get("chat"), str)),
        key=lambda r: str(r.get("ts")),
    )
    if not primes:
        return None
    acked = 0
    for r, after in zip_longest(primes, primes[1:]):
        end = str(after.get("ts")) if after else END
        acked += turns(r["chat"]) >= 2 or any(str(r.get("ts")) <= t < end for t in taught)
    return {"primes": len(primes), "acked": acked}


def of_app(vault: Vault, rows: list[dict]) -> dict | None:
    """`fold` for the app whose x-ray rows are `rows`: its `taught` logs read from the event log
    (their `grader.client` is the row's `client`)."""
    if not any(r.get("tool") == PRIME and r.get("chat") for r in rows):
        return None  # most apps: no event read at all
    from keepfold.events import EventLog

    client = rows[0].get("client")
    taught = sorted(
        e["ts"]
        for e in EventLog(vault).view().events
        if e.get("kind") == "taught" and (e.get("grader") or {}).get("client") == client
    )
    return fold(rows, taught)
