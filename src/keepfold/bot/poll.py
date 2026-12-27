"""The bot's loop: one outward long poll at a time (`getUpdates`), no inbound port.

`step` asks Telegram for what was sent, answers the one paired chat and counts, silently, every
message from any other chat. `run` is the app's thread (`app/server/loops.bot`): it does nothing,
and opens no connection, until `bot.enabled` is true, a token is stored and a chat is paired or a
pairing code is live; the switch is read again after each poll, so turning it off stops the
bot within one poll and drops what that poll fetched (Telegram keeps it until it is asked for
again)."""

from __future__ import annotations

import logging

from keepfold.bot import client, commands, state
from keepfold.secret_rules import log_where

log = logging.getLogger(__name__)
WAIT_S = 25  # how long Telegram may hold a poll open
IDLE_S = 5  # the loop's wait while off or not set up
RETRY_S, TOKEN_RETRY_S = 30, 300  # and after a failed poll, and after a refused token
_UNPAIRED = (
    "This chat is not paired. In Keepfold, open Settings, Phone, then send /pair and the code here."
)


def send(token: str, chat: int, text: str) -> None:
    client.call(
        token,
        "sendMessage",
        {"chat_id": chat, "text": text[:4000], "disable_web_page_preview": True},
    )


def _pair(token: str, st: dict, chat: int, text: str) -> None:
    """`/pair <code>` from a chat that is not the paired one: a match binds it, a miss is told."""
    ok = state.try_code(st, text.partition(" ")[2], chat)
    send(
        token,
        chat,
        "Paired. Send /help to see what I can do."
        if ok
        else "That code is wrong or has run out. Get a new one in Keepfold.",
    )


def handle(app, token: str, st: dict, update: dict) -> None:
    """One update. Only a private chat can pair; only the paired chat is answered."""
    msg = update.get("message")
    chat = msg.get("chat") if isinstance(msg, dict) else None
    if not isinstance(chat, dict) or type(chat.get("id")) is not int:
        return
    cid, text = chat["id"], msg.get("text")
    if cid == st.get("chat") and chat.get("type") == "private":
        send(
            token,
            cid,
            commands.reply(app, st, text) if isinstance(text, str) else "I read text only.",
        )
    elif (
        chat.get("type") == "private"
        and isinstance(text, str)
        and text.split(" ")[0] == "/pair"
        and state.live_code(st) is not None  # no live code: silent, like any other stranger
    ):
        _pair(token, st, cid, text)
    else:
        st["ignored"] = int(st.get("ignored") or 0) + 1


def step(app, wait: int = WAIT_S) -> int:
    """One poll; the number of updates handled. Raises BotError."""
    tok = state.token()
    if tok is None:
        raise client.BotError("token")
    st = state.load()
    found = client.call(
        tok,
        "getUpdates",
        {"offset": st.get("offset", 0), "timeout": wait, "allowed_updates": ["message"]},
        wait=wait,
    )
    st, n, sent = (
        state.load(),
        0,
        True,
    )  # again: the owner may have made a pairing code during the poll
    for u in found if isinstance(found, list) and state.enabled() else ():
        if not isinstance(u, dict) or type(u.get("update_id")) is not int:
            continue
        st["offset"] = u["update_id"] + 1
        state.save(st)  # before the answer: a crash loses a message rather than saving it twice
        try:
            handle(app, tok, st, u)
        except client.BotError:  # the answer did not go; the capture or grade it made stays
            sent = False
        n += 1
    state.note(st, sent, "" if sent else "send")
    state.save(st)
    return n


def ready(app) -> bool:
    st = state.load()
    paired = isinstance(st.get("chat"), int) or state.live_code(st) is not None
    return state.enabled() and paired and state.token() is not None and not app.read_only()


def run(app, echo) -> None:
    """The thread: sleep on `app.stop`, poll when `ready`, wait after a failure."""
    while not app.stop.wait(IDLE_S):
        while ready(app) and not app.stop.is_set():
            try:
                step(app, WAIT_S)
            except client.BotError as e:
                st = state.load()
                state.note(st, False, e.reason)
                state.save(st)
                # a refused token is not retried every 30 s
                app.stop.wait(TOKEN_RETRY_S if e.reason == "token" else RETRY_S)
            except Exception as e:  # noqa: BLE001  (the next poll tries again)
                echo(f"keepfold app: the phone bot failed: {log_where(e)}")
                app.stop.wait(RETRY_S)


def forward(text: str) -> bool:
    """Send `text` to the paired chat if the bot is on (a reminder that is due). False when not."""
    st, tok = state.load(), state.token()
    if not (state.enabled() and tok and isinstance(st.get("chat"), int)):
        return False
    try:
        send(tok, st["chat"], text)
    except client.BotError:
        return False
    return True
