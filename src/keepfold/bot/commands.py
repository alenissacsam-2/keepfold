"""What the bot says back to the one paired chat. `reply(app, st, text)` is the whole surface:
`/due`, `/review`, `/ask <question>`, `/stop`, `/help`, and plain text, which is a capture (or, in
the middle of a review, the answer to the question). Everything goes through the running app's own
routes (`app.capture`, `app.capture_recall`, `app.study_review`, `app.study_review_grade`), so the
refusals, the redaction, the private-page filter and the server-stamped grade are the app's, not
copied here. Replies are plain text (the client sets no parse mode); note text in them has already
been through `render.plain`."""

from __future__ import annotations

import re
import time
from datetime import UTC, datetime

from keepfold import claims, loops
from keepfold.render import plain
from keepfold.vault import Vault

REVIEW_CARDS = 3
IDLE_S = 15 * 60  # a review untouched this long is over; a later message is a note, not an answer
# a //fact: //pref: //forget: line, or a bare URL, is a note even in the middle of a review
NOT_AN_ANSWER = re.compile(
    r"^\s*//(?:fact|pref|forget):|\A\s*https?://\S+\s*\Z", re.IGNORECASE | re.MULTILINE
)
SHOWN = 5  # lines of /due and /ask
HELP = (
    "Send a note and I save it. /due shows what is due. /review asks three questions. "
    "/ask <question> searches your notes. /stop ends a review."
)
RATE = "How did it go? Send 1 for Again, 2 for Hard, 3 for Good or 4 for Easy."


def _due(app, st: dict, arg: str) -> str:
    queue = app.study_review()
    today = datetime.now(UTC).astimezone().date()
    rows = [
        r
        for r in loops.loops(Vault(app.need_root()), "open")
        if (d := loops.parse_day(r["due"])) and d <= today
    ]
    out = []
    if queue["due"]:
        names = ", ".join(c["title"] for c in queue["cards"][:SHOWN])
        out.append(f"{queue['due']} to review: {names}.")
    for r in rows[:SHOWN]:
        title = plain(r["title"], 80)
        out.append(f"Due: {'a loop' if claims.unsafe(title) or not title else title}")
    return "\n".join(out) or "Nothing is due today."


def _card(app, cid: str) -> dict | None:
    return next((c for c in app.study_review()["cards"] if c["id"] == cid), None)


def _ask_next(app, st: dict) -> str:
    """The next question of the review, or its end."""
    s = st["session"]
    while s["i"] < len(s["ids"]):
        if card := _card(app, s["ids"][s["i"]]):
            s["phase"] = "ask"
            head = f"Question {s['i'] + 1} of {len(s['ids'])} ({card['title']}):"
            return f"{head}\n{card['question']}\n\nThink of your answer, then send anything."
        s["i"] += 1  # not due any more (answered elsewhere meanwhile)
    st.pop("session")
    return f"Review done: {s['graded']} graded."


def _review(app, st: dict, arg: str) -> str:
    cards = app.study_review()["cards"][:REVIEW_CARDS]
    if not cards:
        return "Nothing is due to review."
    st["session"] = {
        "ids": [c["id"] for c in cards],
        "i": 0,
        "phase": "ask",
        "graded": 0,
        "at": time.time(),
    }
    return _ask_next(app, st)


def _answer(app, st: dict, text: str) -> str:
    """The message in the middle of a review: any text reveals the answer, then 1 to 4 grades it."""
    s = st["session"]
    s["at"] = time.time()
    cid = s["ids"][s["i"]]
    if s["phase"] == "ask":
        card = _card(app, cid)
        if card is None:
            s["i"] += 1
            return _ask_next(app, st)
        s["phase"] = "rate"
        return f"{card['answer'] or 'No answer is saved for this one.'}\n\n{RATE}"
    if text.strip() not in {"1", "2", "3", "4"}:
        return RATE
    if _card(app, cid) is not None:  # one answered elsewhere meanwhile is not graded twice
        try:
            app.study_review_grade({"id": cid, "rating": int(text)})
            s["graded"] += 1
        except ValueError:  # the app's own refusal: the card is skipped
            pass
    s["i"] += 1
    return _ask_next(app, st)


def _stop(app, st: dict, arg: str) -> str:
    st.pop("session", None)
    return "Review stopped."


def _ask(app, st: dict, arg: str) -> str:
    """Titles and one-line excerpts of up to 5 notes. capture_recall never ranks a private or
    hidden note, and the browsing record is not in the note index at all."""
    if not arg:
        return "Send /ask and a question."
    hits = app.capture_recall({"q": arg})["hits"][:SHOWN]
    return (
        "\n".join(f"{h['title']}: {h['excerpt']}" for h in hits) or "Nothing found in your notes."
    )


def _capture(app, st: dict, text: str) -> str:
    try:
        return f"Saved. {app.capture({'text': text})['said']}"
    except ValueError as e:  # a secret, a <private> part, too long: nothing was written
        return f"Not saved. {e}"


COMMANDS = {
    "/due": _due,
    "/review": _review,
    "/stop": _stop,
    "/ask": _ask,
    "/find": _ask,  # the name the changelog promised; same search
    "/start": lambda app, st, arg: HELP,
    "/help": lambda app, st, arg: HELP,
}


def reply(app, st: dict, text: str) -> str:
    """The answer to one text from the paired chat; `st` (bot.json's dict) is changed in place."""
    cmd, _, arg = text.strip().partition(" ")
    if cmd.startswith("/") and not cmd.startswith("//"):  # //fact: is a note, not a command
        fn = COMMANDS.get(cmd.partition("@")[0].lower())  # /due@my_bot in a group-style name
        return fn(app, st, arg.strip()) if fn else HELP
    s = st.get("session")
    if s and time.time() - s.get("at", 0) > IDLE_S:
        st.pop("session")
        return f"The review ended (idle).\n{_capture(app, st, text)}"
    if s and not NOT_AN_ANSWER.search(text.strip()):
        return _answer(app, st, text)
    return _capture(app, st, text)
