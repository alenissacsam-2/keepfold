"""keepfold_write (TOOLS5, D-10): one tool for keepfold_add and keepfold_patch, plus `route`, which
turns a call of the "five" profile's tools into the old tool it stands for. A mixin of
`keepfold.mcp_server.Keepfold`.

Over MCP a call never runs keepfold_write itself: the profile middleware (build_server) routes it
to keepfold_add or keepfold_patch with its arguments unchanged, so the gate, the session, the
retry key and the result are those of the old tool. The method below does the same for a call
from Python."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:  # build_server puts the SDK's names in this module's globals
    from mcp.server.mcpserver import Context

# the "five" profile's tools/list (profiles.TOOLS); every other tool stays callable by name
FIVE = ("keepfold_prime", "keepfold_recall", "keepfold_read", "keepfold_write", "keepfold_log")
CREATE = "create"  # keepfold_write's op for keepfold_add; every other op is keepfold_patch's
CHAT_ID = "chat:"  # keepfold_read(id="chat:<id>") reads a past chat (keepfold_chats read)
# keepfold_recall's `action` in the "five" profile: search is recall itself
RECALL_CHATS = {"chats": "list", "harvest": "harvest"}


# Text naming an old tool, rewritten for the "five" profile (in order): the skill's five variant
# (scripts/build_skills.py) and the `next` lines tools return under "five" (build_server).
# Each old call becomes the five call route() turns back into it. The study tools (start, end,
# ask, grade), find, context, reflect and as_me have no five equivalent in the skill and stay.
FIVE_TEXT = [
    (re.compile(r"\bkeepfold_add\("), 'keepfold_write(op="create", '),
    (re.compile(r"\bkeepfold_(add|patch)\b"), "keepfold_write"),
    (re.compile(r"\bkeepfold_chats\(action=([\"']?)read\1, id\b"), 'keepfold_read(id="chat:<id>"'),
    (re.compile(r"\bkeepfold_chats\(action=([\"']?)list\1"), r"keepfold_recall(action=\1chats\1"),
    (re.compile(r"\bkeepfold_chats\(action="), "keepfold_recall(action="),  # harvest
    (re.compile(r"\bkeepfold_chats\("), 'keepfold_recall(action="chats", '),
    (re.compile(r"\bkeepfold_chats\b"), 'keepfold_recall(action="chats")'),
]
# `next` lines only: a pointer to the tool "five" lists in place of a read tool it does not
NEXT_TEXT = [
    (re.compile(r"\bkeepfold_context\(topic="), "keepfold_recall(query="),
    (re.compile(r"\bkeepfold_(find|context)\b"), "keepfold_recall"),
    (re.compile(r"\bkeepfold_as_me\b"), "keepfold_recall(query=<the draft>, check=true)"),
    (re.compile(r"\bread it with action=read\b"), 'read it with keepfold_read(id="chat:<id>")'),
]
OLD_NAME = re.compile(r"\bkeepfold_(add|patch|chats|find|context|as_me)\b|action=read\b")


def five_text(text: str, rules=FIVE_TEXT) -> str:
    """`text` with each old tool call that "five" does not list rewritten as its five call."""
    for pat, new in rules:
        text = pat.sub(new, text)
    return text


def five_next(text: str) -> str:
    """A tool's `next` line for a client of the "five" profile."""
    return five_text(text, FIVE_TEXT + NEXT_TEXT)


def route(name: str, args: dict, five) -> tuple[str, dict]:
    """The (tool, arguments) a call of `name` with `args` runs. keepfold_write always goes to
    keepfold_add (op=create, without op) or keepfold_patch (as sent). When the caller has the
    "five" profile (`five()`, asked only then), recall's action=chats|harvest and read's
    "chat:<id>" go to keepfold_chats, and recall's action=search to recall without it. Any
    other call runs as sent."""
    if name == "keepfold_write":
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
        return "keepfold_chats", {**args, "action": "read", "id": args["id"][len(CHAT_ID):]}
    return name, args


class WriteTools:
    """keepfold_write, the "five" profile's one write tool."""

    def keepfold_write(self, op: Literal["create", "append_to_section", "set_field",
                                         "check_item", "revise", "retire", "reject",
                                         "set_topics"],
                       id: str | None = None,
                       kind: Literal["domain", "area", "concept", "problem", "assessment",
                                     "application", "mistake", "resource", "note", "project",
                                     "decision", "loop", "person"] | None = None,
                       title: str | None = None, target: str | None = None,
                       text: str | None = None, parent: str | None = None,
                       areas: list[str] | None = None, fields: dict[str, Any] | None = None,
                       raw_text: str | None = None, force: bool | None = None,
                       user_confirmed: bool | None = None, until: str | None = None,
                       supersedes: list[str] | None = None, key: str | None = None,
                       ctx: Context | None = None) -> dict[str, Any]:
        # the arguments given (None: not given), so each tool keeps its own defaults
        args = {k: v for k, v in locals().items() if k != "self" and v is not None}
        tool, args = route("keepfold_write", args, lambda: True)
        return getattr(self, tool)(**args)
