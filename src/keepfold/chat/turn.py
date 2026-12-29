"""One chat turn end to end: `reply` runs the route, retrieve, prompt, stream and finish
stages over one shared state object.

The stages live in `route_stage`, `retrieve_stage`, `model_stage` and `finish_stage`; `reply`
fills the inputs of the shared object `t` (a SimpleNamespace) and each stage adds what the next
one reads. Every module name tests patch is looked up when a stage runs.

The events `reply` sends through `emit`:

    {"t": "start", id, model}, {"t": "saved", saved: [{say, events}]} after it when the message held
    //pref, //fact or //forget lines (`tag_turn`; a message of only those is answered by code),
    {"t": "step", "s"} as it searches and as the model starts reading
    (the app shows each with a live count), {"t": "think"} while a reasoning model only thinks,
    {"t": "facts", facts} before any words of a typed data answer (`chat_facts`: count, first, last,
    timeline, about, compare, gaps; the model then only words them (a compare also reads each side's
    top page), or `chat_facts.say` does with no model; saved on the answer as `facts`), {"t": "tok",
    "s"} per piece, {"t": "src", sources: [{n, path, title, kind, at, len}] (the passages cited;
    `passage` shows one), searched (the same without n, when none is cited), coverage: {read,
    matched, more (true when a search was full: "matched" is a floor), also (names `relatives`
    added, when any)} when passages were searched (how many the model read of how many the search
    found; saved on the answer too), unquoted (quoted spans no cited passage holds, `ask.unquoted`;
    saved too) when any, certainty (`certainty`: exact, grounded, thin or none; saved too) unless
    stopped, horizon {first, last, months} ("YYYY-MM": `horizon`, what the search could read; saved
    as {first, last}) on an answer from the passage search, conflicts [{old, new}: {path, title,
    day}] when two pages it cited (read, when none cited) hold a recorded pair (`_conflicts`; saved
    too)}; {"t": "text", "s"} replaces the words so far (a loop cut, leaked tokens dropped, a
    retry). A model that says nothing is asked once more; still nothing, the answer is SAID_NOTHING
    with the passages it read as a result list (saved with `unanswered`). A past date range
    (the question's or a follow-up's) that holds no page the search could read is answered at
    once by Keepfold (`_nothing`), with no search model or runner. Then {"t": "done", id, model,
    seconds, stopped, remembers (`remembers` of the chat now)}; or {"t": "err", code
    (not_set_up, no_local_model, no_answer), message}.

Inputs beyond the question:

`files` (askfile): files attached in the app. Then every question searches them (no data
answer): their matching chunks lead (at most askfile.LEAD) and the vault's passages fill the
rest (none without the search model). A file is read only by a local runner: with none (or a
refused setting) the answer is the askfile.SHOWN best passages under askfile.NO_MODEL (with
askfile.LOCAL_ONLY first, once, when `askfile.cloud_set` finds a cloud-named localllm model,
which localllm refuses so there is no runner), saved as their labels only,
never the file's text.

`pages`: ids picked with "#", read as `picked_pages` reads them (an id Chat may not read now is
dropped unread); they lead the passages as a file's do and, like a file, mean no data answer and
no need of the search model.
"""

from __future__ import annotations

import time
from datetime import date
from types import SimpleNamespace

from keepfold.vault import Vault

from . import (
    chat_settings,
    evidence,
    finish_stage,
    model_stage,
    retrieve_stage,
    route_stage,
    storage,
    tag_turn,
    turn_context,
)

__all__ = ["reply"]


def reply(
    vault: Vault,
    convo_id: str | None,
    text: str,
    runner,
    emit,
    cancel,
    settings: dict | None = None,
    today: date | None = None,
    files: list | None = None,
    pages: list | None = None,
    tag_save=None,
) -> str:
    """One turn of chat `convo_id` (None: a new chat). Saves the question, retrieves, streams
    the answer through `emit` (the events are listed in the module docstring) and saves it.
    A set `cancel` stops the stream; the partial answer is saved with `stopped: true`. Returns
    the chat id. `runner` is a local `localllm.Runner` or None; never a cloud one.
    """
    if not isinstance(text, str) or not text.strip() or len(text) > storage.MAX_TEXT:
        raise ValueError(f"Type a message (up to {storage.MAX_TEXT:,} characters).")
    s = settings or chat_settings.get_settings()
    read = evidence.picked_pages(vault, pages, s["sources"]) if pages else []
    convo_id = convo_id or storage.new()
    msgs = storage.load(vault, convo_id)  # validates the id
    t0, today = time.monotonic(), today or turn_context._today()
    t = SimpleNamespace(
        vault=vault,
        id=convo_id,
        text=text,
        runner=runner,
        arg=runner,
        emit=emit,
        cancel=cancel,
        s=s,
        today=today,
        files=files,
        read=read,
        msgs=msgs,
    )
    # //pref, //fact and //forget lines are saved first, as the prime hook does (`tag_turn`)
    t.saved = tag_turn.save(text, tag_save) if tag_save else []
    if t.saved and tag_turn.only(text):
        return tag_turn.answer(t)
    if not route_stage._route_stage(t):
        return convo_id
    t.model = t.runner.model if t.passages and t.runner is not None else "Keepfold"
    msgs.append({"role": "user", "text": text.strip(), "ts": storage._now()})
    storage._save(vault, convo_id, msgs, s["history"])
    emit({"t": "start", "id": convo_id, "model": t.model})
    if t.saved:
        emit({"t": "saved", "saved": t.saved})
    retrieve_stage._retrieve(t)
    model_stage._prompt(t)
    model_stage._stream(t)
    finish_stage._finish(t, t0)
    return convo_id
