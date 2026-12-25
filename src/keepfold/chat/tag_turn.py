"""//pref, //fact and //forget lines typed in Chat (B3-027), saved as the prime hook saves them.

`save` hands each tag to the app's `tag_save` (the quick-capture path: `tags.apply` in the shared
core, so the same refusals and the same Review card for a forget that may be pasted). What it
saved is `saved` on the turn: [{say, events}], the event ids being what a "Saved in this chat"
Undo reverses (`receipts.find` + `undo.undo_receipt`, never a file deleted). A message of tag
lines only is answered by code with no model; any other message goes on to the model as usual."""

from __future__ import annotations

from keepfold import tags

from . import storage, turn_context

__all__ = ["answer", "only", "save"]


def _found(text: str) -> list[tuple[str, str]]:
    return [(t, x) for t, x in tags.find(text) if t != "off"]


def only(text: str) -> bool:
    """Is the message nothing but tag lines (so no question for a model)?"""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    return bool(_found(text)) and all(tags.TAG.match(ln) for ln in lines)


def save(text: str, tag_save) -> list[dict]:
    """[{say, events}] per tag of `text`; `tag_save(tag, text, held)` -> {say, events}."""
    held = tags.pasted_forgets(text)
    return [tag_save(t, x, x in held) for t, x in _found(text)]


def answer(t) -> str:
    """Finish turn `t` (a tag-only message) with no model: the question and the reply are saved,
    then `start`, `saved`, the words and `done` go out. Returns the chat id."""
    reply = "\n".join(s["say"] for s in t.saved)
    now = storage._now()
    t.msgs.append({"role": "user", "text": t.text.strip(), "ts": now})
    t.msgs.append(
        {"role": "assistant", "text": reply, "ts": now, "saved": t.saved, "model": "Keepfold"}
    )
    storage._save(t.vault, t.id, t.msgs, t.s["history"])
    t.emit({"t": "start", "id": t.id, "model": "Keepfold"})
    t.emit({"t": "saved", "saved": t.saved})
    t.emit({"t": "text", "s": reply})
    t.emit(
        {
            "t": "done",
            "id": t.id,
            "model": "Keepfold",
            "seconds": 0,
            "stopped": False,
            "remembers": turn_context.remembers(t.msgs, t.s["sources"]),
        }
    )
    return t.id
