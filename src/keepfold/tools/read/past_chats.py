"""keepfold_chats: list, read and harvest the AI chats the user has had elsewhere.
Mixin of `ReadTools`."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal

from keepfold import (
    chats,
    tombstone,
)
from keepfold.index import _wrap
from keepfold.tools.framing import served_title
from keepfold.tools.hints import HARVEST_NEXT
from keepfold.tools.host import ToolHost
from keepfold.vault import VaultError, invalid

if TYPE_CHECKING:  # build_server puts the SDK's names in this module's globals
    from mcp.server.mcpserver import Context


# keepfold.spaces: past chats are in no space, so an app limited to some spaces gets none
NOT_IN_SPACE = {
    "error": "not_in_space",
    "message": "Past chats belong to no space, so this app, which the user limited to some "
    "spaces, does not get them.",
    "next": "Do not retry; the user can change this in the Keepfold app under Connect AI apps, "
    "Advanced.",
}


def _serve_bundle_titles(bundle: dict) -> None:
    """Hub and concept titles and the path are note text: serve them wrapped, cut short."""
    for h in bundle["hubs"]:
        h["title"], h["path"] = (
            served_title(h["id"], h["title"], 80),
            served_title(h["id"], h["path"], 200),
        )
        for c in h["concepts"]:
            c["title"] = served_title(c["id"], c["title"], 80)


class ChatTools(ToolHost):
    """keepfold_chats and the harvest bundle."""

    def keepfold_chats(
        self,
        action: Literal["list", "read", "harvest"] = "list",
        id: str | None = None,
        since: str | None = None,
        limit: int = 20,
        part: int = 1,
        unlearned: bool = False,
        who: Literal["all", "user"] = "all",
        ctx: Context | None = None,
    ) -> dict[str, Any]:
        """The user's chats with other AI apps: `list` the ones not yet saved, `read` one part
        of one, or `harvest` the next bundle of imported chats."""
        if self._narrowed():
            return dict(NOT_IN_SPACE)
        if action == "harvest":
            return self._harvest(id)
        if action == "list":
            return self._list_chats(since, limit, unlearned)
        if not id:
            raise invalid("read needs id from keepfold_chats list.")
        return self._read_chat(id, part, who)

    def _list_chats(self, since: str | None, limit: int, unlearned: bool) -> dict[str, Any]:
        """The past chats, newest first, with a first line that is note text (wrapped)."""
        saved = {c for _, c in chats.saved_ids(self.log.iter_events())}
        found = [
            {
                **c,
                "first_user_line": served_title(
                    c["id"], c["first_user_line"], shown=c["first_user_line"]
                ),
            }
            for c in chats.list_chats(saved, since, limit, self._learned(), unlearned)
        ]
        return {
            "chats": found,
            "next": "Pick a chat not yet saved and read it with action=read."
            if found
            else "No past chats found.",
        }

    def _read_chat(self, id: str, part: int, who: str) -> dict[str, Any]:
        """Part `part` of chat `id`. `who="user"`: only the user's typed turns."""
        parts = chats.read_parts(id, who)
        tomb = tombstone.read(self.vault)  # a forgotten chat is not served, nor its phrases
        if tomb.chat(chats.source_of(chats.path_for(id)), id):
            raise VaultError("unknown_id", f"No chat '{id}'; use an id from keepfold_chats list.")
        parts = [tomb.redact(p, chat=True) for p in parts]
        if not 1 <= part <= len(parts):
            raise invalid(f"part must be from 1 to {len(parts)}.")
        more = f"Read part {part + 1} of {len(parts)} next. " if part < len(parts) else ""
        if who != "user":  # the user's own typed turns are not outside text; assistant turns
            self.sessions.expose()  # carry tool output and web pages, so they expose the session
        return {
            "id": id,
            "part": part,
            "parts": len(parts),
            "text": _wrap(f"chat:{id}", parts[part - 1]),
            "next": more
            + (
                "Propose what this shows about the user as about-me lines "
                "(keepfold_patch, never user_confirmed); then "
                'keepfold_log(kind="chat_learned", …)'
                if who == "user"
                else "Harvest durable items with "
                "keepfold_add/keepfold_patch/keepfold_log; "
                "propose personal traits for confirmation; then "
                'keepfold_log(kind="chat_saved", …)'
            ),
        }

    def _harvest(self, within: str | None) -> dict[str, Any]:
        """The next bundle of imported chats (harvest.bundle). It never exposes: the text is
        the user's own typed turns. Its ids arm the harvest guards (sessions.served)."""
        from keepfold import harvest, semantic, topics

        embed = semantic.embedder_at(self.vault.root)  # never downloads
        if embed is None:
            raise invalid(semantic.NOT_SET_UP)
        self._refresh_index()
        t = topics.tree(self.index)
        if within is not None and within not in t.parent:
            raise invalid("id must be a topic hub or area id, or left out for the queue's head.")
        done, skipped, _ = harvest.fold(self.log.iter_events())
        b = harvest.bundle(
            self.index,
            t,
            topics.head_stack(self.index, embed),
            done,
            skipped,
            within,
            self._now().isoformat(),
        )
        if b is None:
            return {
                "bundle": None,
                "next": "Nothing is left to harvest"
                + (" under this hub." if within else "; tell the user, then keepfold_end."),
            }
        if self.sessions.current is None:  # a read opens no session; the guards need one
            self.session = self.sessions.start("history")
            self._reset()
        if not self.sessions.harvesting:  # a new harvest: earlier proposals are not its
            self.proposed.clear()
        self.sessions.serve(i for c in b["chats"] for i in (c["id"], *c["dupes"]))
        _serve_bundle_titles(b)
        return {
            **b,
            "budget": {"about_me": self._about_me_budget()},
            "next": HARVEST_NEXT,
        }
