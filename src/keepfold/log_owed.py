"""The save reminder for an app that never logs its turns.

A prime that returns a `chat` id leaves a `chat_turn` log owed. Until any `keepfold_log` comes,
the next recall, read, find or context result ends with one more line asking for it, at most
REMIND_MAX times per chat. `delta.nudge` rides only on log results, so an app that never logs
never saw a reminder before this.

The state lives on one `Keepfold` core: one MCP server process serves one connected app, so the
core is that app's. A brain shares one core between its apps, which is how it shares `_chat` too.
"""

from __future__ import annotations

from keepfold.tools.hints import LOG_OWED

REMIND_MAX = 2  # reminders per chat
READ_TOOLS = ("keepfold_recall", "keepfold_read", "keepfold_find", "keepfold_context")


class LogOwed:
    """Whether a chat_turn log is owed, and how often each chat was reminded."""

    def __init__(self) -> None:
        self.chat: str | None = None  # the primed chat that has logged nothing since
        self._sent: dict[str, int] = {}  # chat id -> reminders given

    def primed(self, chat: str | None) -> None:
        """A prime returned `chat` (None: no log is owed, e.g. an app Keepfold reads the
        transcript of, or a chat turned off)."""
        self.chat = chat

    def logged(self) -> None:
        """A `keepfold_log` call came: the app does log."""
        self.chat = None

    def remind(self, tool: str, out: dict) -> dict:
        """`out` of `tool`, with the reminder at the end of its `next` while one is due."""
        chat = self.chat
        if (
            chat is None
            or tool not in READ_TOOLS
            or "error" in out
            or self._sent.get(chat, 0) >= REMIND_MAX
        ):
            return out
        self._sent[chat] = self._sent.get(chat, 0) + 1
        line = LOG_OWED.format(chat=chat)
        return {**out, "next": f"{out['next']} {line}" if out.get("next") else line}
