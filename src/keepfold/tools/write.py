"""keepfold_write: one tool for keepfold_add and keepfold_patch, plus `route`, which
turns a call of the "five" profile's tools into the old tool it stands for. A mixin of
`keepfold.tools.keepfold.Keepfold`.

Over MCP a call never runs keepfold_write itself: the profile middleware (build_server) routes it
to keepfold_add or keepfold_patch with its arguments unchanged, so the gate, the session, the
retry key and the result are those of the old tool. The method below does the same for a call
from Python."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal

from keepfold import forget_ask
from keepfold.tools.host import ToolHost

# the text rules live in keepfold.tools5 (light: the prime hook imports them)
from keepfold.tools5 import OLD_NAME, five_next, five_text  # noqa: F401

if TYPE_CHECKING:  # build_server puts the SDK's names in this module's globals
    from mcp.server.mcpserver import Context

# the "five" profile's tools/list (profiles.TOOLS); every other tool stays callable by name
FIVE = ("keepfold_prime", "keepfold_recall", "keepfold_read", "keepfold_write", "keepfold_log")
CREATE = "create"  # keepfold_write's op for keepfold_add; every other op is keepfold_patch's...
FORGET = "forget"  # ...but this one: keepfold_write itself proposes a forget (keepfold.forget_ask)
CHAT_ID = "chat:"  # keepfold_read(id="chat:<id>") reads a past chat (keepfold_chats read)
# keepfold_recall's `action` in the "five" profile: search is recall itself
RECALL_CHATS = {"chats": "list", "harvest": "harvest"}


def route(name: str, args: dict, five) -> tuple[str, dict]:
    """The (tool, arguments) a call of `name` with `args` runs. keepfold_write always goes to
    keepfold_add (op=create, without op) or keepfold_patch (as sent). When the caller has the
    "five" profile (`five()`, asked only then), recall's action=chats|harvest and read's
    "chat:<id>" go to keepfold_chats, and recall's action=search to recall without it. Any
    other call runs as sent (op=forget stays keepfold_write's own)."""
    if name == "keepfold_write" and args.get("op") != FORGET:
        if args.get("op") == CREATE:
            return "keepfold_add", {k: v for k, v in args.items() if k != "op"}
        return "keepfold_patch", args
    if name == "keepfold_recall" and "action" in args and five():
        rest = {k: v for k, v in args.items() if k != "action"}
        if args["action"] == "search":
            return name, rest
        if (action := RECALL_CHATS.get(args["action"])) is None:
            return name, args  # add_contract refuses the unknown value's `action`
        rest.pop("query", None)  # a chats list has no query
        return "keepfold_chats", {"action": action, **rest}
    if name == "keepfold_read" and str(args.get("id", "")).startswith(CHAT_ID) and five():
        return "keepfold_chats", {**args, "action": "read", "id": args["id"][len(CHAT_ID) :]}
    return name, args


class WriteTools(ToolHost):
    """keepfold_write, the "five" profile's one write tool."""

    def keepfold_write(
        self,
        op: Literal[
            "create",
            "append_to_section",
            "set_field",
            "check_item",
            "revise",
            "retire",
            "reject",
            "set_topics",
            "forget",
        ],
        id: str | None = None,
        ids: list[str] | None = None,
        kind: Literal[
            "domain",
            "area",
            "concept",
            "problem",
            "assessment",
            "application",
            "mistake",
            "resource",
            "note",
            "project",
            "decision",
            "loop",
            "person",
            "track",
            "handoff",
        ]
        | None = None,
        title: str | None = None,
        target: str | None = None,
        text: str | None = None,
        parent: str | None = None,
        areas: list[str] | None = None,
        fields: dict[str, Any] | None = None,
        raw_text: str | None = None,
        force: bool | None = None,
        syllabus: list[dict[str, Any]] | None = None,
        user_confirmed: bool | None = None,
        until: str | None = None,
        supersedes: list[str] | None = None,
        key: str | None = None,
        ctx: Context | None = None,
    ) -> dict[str, Any]:
        # the arguments given (None: not given), so each tool keeps its own defaults
        args = {k: v for k, v in locals().items() if k != "self" and v is not None}
        if op == FORGET:  # a proposal only: the user's own yes removes anything (forget_ask)
            return forget_ask.propose(self, ids, text)
        tool, args = route("keepfold_write", args, lambda: True)
        return getattr(self, tool)(**args)
