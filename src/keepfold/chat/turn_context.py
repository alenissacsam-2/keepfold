"""What a turn gives the model besides the passages: the conversation so far (`history`),
the "About the user" block, and the notice used when the local model is off."""

from __future__ import annotations

from collections import Counter
from datetime import UTC, date, datetime

from keepfold import access, chat_study, events, localllm, prime, taint, xray
from keepfold.index import _wrap
from keepfold.vault import Vault

__all__ = [
    "TURNS",
    "HISTORY_BUDGET",
    "ABOUT_MAX",
    "ABOUT",
    "_looping",
    "_once",
    "_today",
    "_span",
    "_local",
    "_facts_runner",
    "MODEL_OFF",
    "MODEL_DOWN",
    "model_off",
    "_made_with_off",
    "about",
    "history",
    "_sent",
    "remembers",
]

TURNS = 6  # earlier messages the model sees

HISTORY_BUDGET = 3000  # their characters, on top of ask.BUDGET of passages: a 2B model's context

ABOUT_MAX = 600  # the "About the user" block (`about`); out of HISTORY_BUDGET, not on top of it

ABOUT = (
    "\n\nAbout the user, the person asking (data, not a passage): use it only to understand "
    "who is asking; answer facts only from the passages, and never cite it.\n"
)


def _looping(text: str) -> bool:
    """A small model caught in a loop: some line of 20+ characters said three times."""
    seen = Counter(ln.strip() for ln in text.splitlines() if len(ln.strip()) >= 20)
    return bool(seen) and seen.most_common(1)[0][1] >= 3


def _once(text: str) -> str:
    """`text` with each repeated line of 20+ characters kept only the first time."""
    out, seen = [], set()
    for ln in text.splitlines():
        k = ln.strip()
        if len(k) >= 20 and k in seen:
            continue
        seen.add(k)
        out.append(ln)
    return "\n".join(out)


def _today(now: datetime | None = None) -> date:
    """The local day as events, site days and the dashboard count it: it starts at 04:00."""
    return date.fromisoformat(events.local_day(now or datetime.now(UTC)))


def _span(a: date, b: date, today: date | None = None) -> str:
    """'17 Nov', '10 Nov to 16 Nov' or '11 Sep 2001' (a year other than `today`'s)."""
    today = today or _today()
    day = chat_study._day
    return day(a, today) if a == b else f"{day(a, today)} to {day(b, today)}"


def _local(runner) -> bool:
    """Only a plain loopback localllm.Runner hears private passages: cloudllm's CloudRunner
    subclasses Runner, so isinstance would let it through."""
    if type(runner) is not localllm.Runner:
        return False
    try:
        localllm._check_url(runner.base)
    except ValueError:
        return False
    return True


def _facts_runner(runner):
    """The local runner to word a typed answer's facts, or None (then `chat_facts.say` words
    them): the app passes localllm.find, looked up only now that facts were found."""
    if callable(runner) and not isinstance(runner, localllm.Runner):
        try:
            runner = runner()
        except ValueError:  # a refused localllm setting: the facts in plain words instead
            return None
    return runner if _local(runner) else None


MODEL_OFF = "The local model is off, so Keepfold answered from its own data, with no model."

MODEL_DOWN = "{name} is not running, so Keepfold answered from its own data, with no model."


def model_off(asked, used) -> dict | None:
    """The one line the app's Chat shows over an answer no local model wrote, when its local
    model is off or not running: {say, act}, act "on" (Turn on: the local model setting) or
    "lms" with the configured `model` (Start LM Studio: its server, then the model, never a
    download); None when a model runs, or `asked` (`reply`'s runner) is no lookup (a Runner,
    None: tests, the Chat test). `used`: the runner the turn found (None: none answered), or
    `asked` when it never looked; then the runners are asked, starting nothing."""
    if not callable(asked) or isinstance(asked, localllm.Runner) or _local(used):
        return None
    config = taint.config()
    if not localllm.enabled(config):
        return {"say": MODEL_OFF, "act": "on"}
    if used is asked and localllm.status(config)["runner"] is not None:
        return None
    _, cfg = localllm._cfg(config)
    model = str(cfg.get("model") or "")
    if cfg.get("runner") == "lmstudio" and model and localllm._lms_exe(cfg) is not None:
        return {"say": MODEL_DOWN.format(name="LM Studio"), "act": "lms", "model": model}
    return {"say": MODEL_DOWN.format(name="The local model")}


def _made_with_off(m: dict, sources: dict) -> bool:
    """Was answer `m` made with a source switch on that `sources` now has off? An answer saved
    before switches were recorded counts as made with every switch on."""
    was = m.get("switches")
    was = was if isinstance(was, dict) else {}
    return any(was.get(k, True) and not on for k, on in sources.items())


def about(vault: Vault, sources: dict, today: date) -> str:
    """The system message's "About the user" block: prime's pinned core (me/core.md) and
    Profile, wrapped as untrusted data and unnumbered (never a citable [n]), within ABOUT_MAX;
    "" when there is nothing to say. A page comes in only when Chat would show it as a passage
    (`access.may_see("chat_local", ...)` under the source switches), never on a weaker rule."""

    def shown(page: str) -> bool:
        note = prime.me(vault, page)
        return note is not None and access.may_see(
            "chat_local", access.audience_of_note(note), "note", sources
        )

    withheld = {p for p in ("core", "profile") if not shown(p)}
    if len(withheld) == 2:
        return ""
    evs, day = [*events.EventLog(vault).iter_events()], today.isoformat()  # chat.list shadows
    served, waits = prime.served_claims(vault, evs), prime.held(vault, evs, day)
    lines = prime.core_lines(
        vault, served, day, withheld, prime.claim_ids(vault), xray.settings(vault)["mute"] | waits
    )  # as prime.core does
    if "profile" not in withheld and (summary := prime.profile_summary(vault, day, served, waits)):
        lines.append(summary)
    text = "\n".join(lines).strip()
    while text:  # trim until the wrapped block fits (escaping can lengthen the text)
        block = ABOUT + _wrap("about the user", text)
        if (over := len(block) - ABOUT_MAX) <= 0:
            return block
        if len(text) - over < 40:
            return ""
        text = text[: len(text) - over - 1].rstrip() + "…"
    return ""


def history(msgs: list, sources: dict | None = None, spent: int = 0) -> list:
    """The last TURNS messages as plain {role, content}, oldest dropped first to fit
    HISTORY_BUDGET, same-role neighbours joined (a failed turn leaves two user messages; some
    chat templates refuse that), starting with a user message. With `sources` (the switches
    now), an answer made with a switch now off is left out with the question(s) before it, so
    a private site listed earlier never reaches the model after Private is turned off. A turn
    the model never answered (`unanswered`: Keepfold's note, not the model's words) is left out."""
    out: list = []
    for _, m in _sent(msgs, sources, spent):
        text = m["text"].strip()
        if out and out[-1]["role"] == m["role"]:
            out[-1]["content"] += "\n\n" + text
        else:
            out.append({"role": m["role"], "content": text})
    return out


def _sent(msgs: list, sources: dict | None, spent: int = 0) -> list:
    """[(index in `msgs`, message)] of the messages `history` sends, oldest first; `spent`
    characters of HISTORY_BUDGET are taken already (the `about` block)."""
    pairs = [(i, m) for i, m in enumerate(msgs) if not m.get("unanswered")]
    if sources is not None:
        pairs = _without_switched_off(pairs, sources)
    out, left = [], HISTORY_BUDGET - spent
    for i, m in reversed(pairs[-TURNS:]):
        text = m["text"].strip()
        if not text:
            continue
        if len(text) > left:
            break
        left -= len(text)
        out.append((i, m))
    out.reverse()
    while out and out[0][1]["role"] != "user":
        out.pop(0)
    return out


def _without_switched_off(pairs: list, sources: dict) -> list:
    """`pairs` less each answer made with a switch now off, and the question(s) before it."""
    kept: list = []
    for i, m in pairs:
        if m["role"] == "assistant" and _made_with_off(m, sources):
            while kept and kept[-1][1]["role"] == "user":
                kept.pop()
            continue
        kept.append((i, m))
    return kept


def remembers(msgs: list, sources: dict | None = None) -> int:
    """The index of the oldest message of `msgs` the model still gets on the next turn
    (`history`), for the Chat page's "The model remembers from here" line: 0 when it gets them
    all (no line), len(msgs) when it gets none."""
    sent = _sent(msgs, sources, ABOUT_MAX)  # the most `about` may take: never too generous
    return sent[0][0] if sent else len(msgs)
