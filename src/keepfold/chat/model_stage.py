"""The third and fourth stages of a chat turn: what the model is asked, and its streamed answer.

`_prompt` turns the shared turn object `t` (see `turn.reply`) into the model's `messages`, or
into the answer itself when no model reads (a file's passages shown as found, the search
results, `NO_ANSWER`). `_stream` runs the messages through the local runner into `parts`:
a loop cut to each line once, leaked tokens dropped, asked once more when the model says nothing.
"""

from __future__ import annotations

import re

from keepfold import ask, askfile, chat_facts, i18n, localllm
from keepfold.index import _wrap

from . import evidence, turn_context, turn_words

__all__ = ["_prompt", "_stream"]


def _prompt(t) -> None:
    """Turn `t`'s `messages` for the model (facts to word, or the passages), or its answer
    when no model reads: a file's passages shown as found (saved as `kept`: their labels
    only), or NO_ANSWER."""
    t.messages = t.kept = None
    if t.listed is not None:
        return
    if t.fq is not None:
        if t.word:
            t.messages = _facts_messages(t)
    elif t.files and t.runner is None:
        _show_file_passages(t)
    elif t.shown is not None:  # no local model: the search results, by code
        _show_results(t)
    elif not t.found and not t.front_text:
        said = i18n.t(turn_words.NO_ANSWER)
        t.parts.append(said)
        t.emit({"t": "tok", "s": said})
    else:
        _model_messages(t)


def _today_name(t) -> str:
    return f"{t.today:%A}, {t.today.isoformat()}"


def _facts_messages(t) -> list[dict]:
    """The facts for the model to word in a sentence or two."""
    return [
        {"role": "system", "content": chat_facts.SYSTEM.format(today=_today_name(t))},
        {"role": "user", "content": chat_facts.prompt(t.facts, t.found, t.text, t.today)},
    ]


def _show_file_passages(t) -> None:
    """No local model for an attached file: its best passages, shown as found. The saved chat
    names them (`kept`), never their text."""
    files, found = t.files, t.found
    said_once = askfile.cloud_set() and not all(f.told for f in files)
    for f in files if said_once else []:
        f.told = True
    head = [i18n.t(askfile.LOCAL_ONLY)] * said_once + [i18n.t(askfile.NO_MODEL)]
    shown = [
        f"**{p['title']}** [{n}]\n{evidence._inert(p['text'])}" for n, p in enumerate(found, 1)
    ]
    t.parts.append("\n\n".join(head + (shown or [i18n.t(askfile.NO_MATCH)])))
    t.emit({"t": "tok", "s": t.parts[0]})
    labels = ["\n".join(f"- {p['title']} [{n}]" for n, p in enumerate(found, 1))] if found else []
    t.kept = "\n\n".join(head + (labels or [i18n.t(askfile.NO_MATCH)]))


def _show_results(t) -> None:
    """No local model: the search results as the answer (a refused setting: `shown` says why)."""
    t.off = None if t.shown else turn_context.model_off(t.arg, t.runner)
    t.parts.append(
        ask.results(t.found, t.text, t.today, t.shown, t.s["sources"], t.off is None, i18n.t)
    )
    t.emit({"t": "tok", "s": t.parts[0]})


def _model_messages(t) -> None:
    """The system line, the earlier turns and the question with its passages for the model."""
    found, today, s = t.found, t.today, t.s
    t.emit(
        {
            "t": "step",
            "s": f"Reading {len(found)} page{'s' * (len(found) != 1)} with {t.runner.model}",
        }
    )
    me = turn_context.about(t.vault, s["sources"], today)
    # a routed half's answer goes first, as data the model words with the passages
    head = (
        _wrap("facts", "Facts computed by Keepfold:\n" + t.front_text) + "\n\n"
        if t.front_text
        else ""
    )
    # a range over before today asks what held then
    then = (
        (t.got[0].isoformat(), t.got[1].isoformat())
        if t.got and not t.searches and t.got[1] < today
        else None
    )
    t.messages = [
        {"role": "system", "content": turn_words.SYSTEM.format(today=_today_name(t)) + me},
        *turn_context.history(t.msgs[:-1], s["sources"], len(me)),
        {
            "role": "user",
            "content": head
            + ask.prompt(found, t.asked, between=then, today=today)
            + turn_words.CITE,
        },
    ]


def _stream(t) -> None:
    """Streams turn `t`'s `messages` through its runner into `parts`: a loop cut to each line
    once, leaked tokens dropped, and asked once more when the model says nothing (or only
    [n])."""
    if not t.messages:
        return
    thought: list = []

    def thinking():
        if not thought and not t.parts:
            thought.append(1)
            t.emit({"t": "think"})

    for attempt in range(2):  # a small model now and then says nothing: ask once more
        if attempt:
            _forget_attempt(t)
        _stream_once(t, thinking)
        said = _clean_parts(t)
        # an answer of only [n] ("[3]") is no answer either
        if re.search(r"\w", ask._CITE.sub("", said)) or (
            t.cancel is not None and t.cancel.is_set()
        ):
            break


def _forget_attempt(t) -> None:
    """Before asking again: drop what only whitespace or leaked tokens made."""
    if t.parts:
        t.parts.clear()
        t.emit({"t": "text", "s": ""})
    t.emit({"t": "step", "s": f"{t.runner.model} said nothing; asking once more"})


def _stream_once(t, thinking) -> None:
    """One streamed attempt; a loop is cut to each line once; an error ends it quietly."""
    parts = t.parts
    try:
        for piece in t.runner.stream(
            t.messages,
            temperature=t.s["temperature"],
            max_tokens=t.max_tokens,
            cancel=t.cancel,
            on_thinking=thinking,
            cite_n=len(t.found),
        ):
            parts.append(piece)
            t.emit({"t": "tok", "s": piece})
            if "\n" in piece and turn_context._looping("".join(parts)):  # each line once
                parts[:] = [turn_context._once("".join(parts))]
                t.emit({"t": "text", "s": parts[0]})
                break
    except OSError, ValueError:  # no answer, a timeout, a refused url
        pass


def _clean_parts(t) -> str:
    """The answer so far with a leaked </think> and the like dropped (sent as a text event
    when that changed it)."""
    said_raw = "".join(t.parts)
    if (said := localllm._clean(said_raw)) != said_raw.strip():
        t.parts[:] = [said]
        t.emit({"t": "text", "s": said})
    return said
