"""The model pass: ask a loaded local model for facts, then check each one.

The model reads only the user's own turns, wrapped as untrusted data. Whatever it says goes through
`checks.check`; a reply that is not the asked JSON gives no facts."""

from __future__ import annotations

from keepfold import localllm
from keepfold.index import _wrap

from .checks import _norm, check, planted
from .consts import MODEL_CHARS, PER_CHAT, SYSTEM

__all__ = ("ask_model",)


def ask_model(runner, turns: list[str]) -> list[tuple[str, str, bool]] | None:
    """At most PER_CHAT checked (page, fact, review) triples (`review`: the quote's turn reads
    like a promotion, `planted`); [] on a malformed reply, None when the runner gave no answer
    (the chat stays pending)."""
    text = "\n\n".join(turns)[:MODEL_CHARS]
    raw = runner.chat(SYSTEM, _wrap("chat", text), max_tokens=400)
    if not isinstance(raw, str):
        return None
    obj = localllm._first_json(raw)
    items = obj.get("facts") if isinstance(obj, dict) else None
    if not isinstance(items, list):
        return []
    out: list[tuple[str, str, bool]] = []
    for x in items[:PER_CHAT]:
        if (got := check(x, turns)) and _norm(got[1]) not in {_norm(f) for _, f, _ in out}:
            out.append((*got, planted(x["quote"], turns)))
    return out
