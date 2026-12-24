"""What the bot remembers on this PC (~/.keepfold/bot.json, never the vault): the one paired chat
id, the next update to ask for, how many messages from other chats were ignored, the pairing code
while one is live, the review in progress and how the last poll went. The token is not here: it is
in the credential store (`credstore`, name `TOKEN`)."""

from __future__ import annotations

import hmac
import json
import re
import secrets
import time
from datetime import UTC, datetime
from pathlib import Path

from keepfold import atomic, credstore, egress
from keepfold.vault import VaultError

TOKEN = "telegram-bot-token"
FILE = "bot.json"
CODE_S, CODE_TRIES = 10 * 60, 5  # a pairing code lives 10 minutes and takes 5 wrong tries
_TOKEN_SHAPE = re.compile(r"\d{5,15}:[A-Za-z0-9_-]{30,60}")  # BotFather's: <bot id>:<secret>


def _path() -> Path:
    return Path.home() / ".keepfold" / FILE


def load() -> dict:
    try:
        d = json.loads(_path().read_text("utf-8"))
    except OSError, ValueError:
        return {}
    return d if isinstance(d, dict) else {}


def save(st: dict) -> None:
    _path().parent.mkdir(parents=True, exist_ok=True)
    atomic.replace(_path(), json.dumps(st, indent=1) + "\n", fsync=False)


def enabled() -> bool:
    """Is the bot switched on (`bot.enabled`), and not shut off by Local model only?"""
    return egress.allowed("bot/client.py")


def set_enabled(on: bool) -> None:
    from keepfold import taint

    taint.write_config(lambda c: {"bot": {**(c.get("bot") or {}), "enabled": bool(on)}})


def token() -> str | None:
    raw = credstore.get(TOKEN)
    return raw.decode("ascii", "replace") if raw else None


def set_token(text: str) -> None:
    text = text.strip()
    if not _TOKEN_SHAPE.fullmatch(text):
        raise VaultError(
            "invalid_argument",
            "That is not a bot token. BotFather sends one like 123456:ABC-def...",
        )
    credstore.put(TOKEN, text.encode("ascii"))


def new_code() -> str:
    """A fresh 6-digit pairing code (the one before it stops working), good for CODE_S seconds."""
    code = f"{secrets.randbelow(10**6):06d}"
    save({**load(), "code": {"value": code, "until": time.time() + CODE_S, "tries": 0}})
    return code


def live_code(st: dict) -> dict | None:
    c = st.get("code")
    ok = (
        isinstance(c, dict) and isinstance(c.get("until"), int | float) and c["until"] > time.time()
    )
    return c if ok and c.get("tries", 0) < CODE_TRIES else None


def try_code(st: dict, said: str, chat: int) -> bool:
    """Does `said` match the live code? A match binds `chat` and spends the code; a miss counts."""
    c = live_code(st)
    if c is None:
        return False
    if hmac.compare_digest(str(c["value"]), said.strip()):
        st.update(chat=chat, ignored=0)
        st.pop("code", None)
        st.pop("session", None)
        return True
    c["tries"] = c.get("tries", 0) + 1
    return False


def note(st: dict, ok: bool, why: str = "") -> None:
    st["last"] = {"ok": ok, "at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), "why": why}


def view() -> dict:
    """What Settings > Phone and `keepfold bot status` show. Never the token, never the chat id."""
    st = load()
    c = live_code(st)
    return {
        "on": enabled(),
        "token": token() is not None,
        "paired": isinstance(st.get("chat"), int),
        "code": c["value"] if c else None,
        "code_left": int(c["until"] - time.time()) if c else 0,
        "ignored": int(st.get("ignored") or 0),
        "last": st.get("last"),
        "store": credstore.backend(),
    }


def forget() -> None:
    """Off, the token out of the credential store, the chat unbound: as if never set up."""
    set_enabled(False)
    credstore.delete(TOKEN)
    _path().unlink(missing_ok=True)
