"""Settings > Phone: the Telegram bot (keepfold.bot) as JSON routes.

GET /api/phone is the bot's state (never the token or the chat id); POST /api/phone/token stores a
token BotFather made in the credential store; POST /api/phone/code makes a 6-digit pairing code;
POST /api/phone/set switches the bot on or off; POST /api/phone/forget removes the token and the
pairing. Off is the default, and while it is off nothing is sent to Telegram."""

from __future__ import annotations

from keepfold.app.routes._common import _bool
from keepfold.app.routes.host import AppHost
from keepfold.vault import VaultError


class PhoneRoutes(AppHost):
    GET = {"/api/phone": "phone_view"}
    POST = {
        "/api/phone/token": "phone_token",
        "/api/phone/code": "phone_code",
        "/api/phone/set": "phone_set",
        "/api/phone/forget": "phone_forget",
    }

    def phone_view(self) -> dict:
        from keepfold.bot import state

        return state.view()

    def phone_token(self, body: dict) -> dict:
        """{"token": BotFather's text}: kept in the credential store, never answered back."""
        from keepfold.bot import state

        token = body.get("token")
        if not isinstance(token, str):
            raise ValueError("token must be text")
        try:
            state.set_token(token)
        except VaultError as e:  # a wrong shape, or a store that refused: the person's to read
            raise ValueError(str(e)) from None
        return state.view()

    def phone_code(self, body: dict | None = None) -> dict:
        """A fresh pairing code (the last one stops working). Needs a token first."""
        from keepfold.bot import state

        if state.token() is None:
            raise ValueError("Add the bot's token first.")
        state.new_code()
        return state.view()

    def phone_set(self, body: dict) -> dict:
        """{"on": true or false}: the bot's switch (`bot.enabled`)."""
        from keepfold.bot import state

        on = _bool(body, "on")
        if on and state.token() is None:
            raise ValueError("Add the bot's token first.")
        state.set_enabled(on)
        return state.view()

    def phone_forget(self, body: dict | None = None) -> dict:
        from keepfold.bot import state

        state.forget()
        return state.view()
