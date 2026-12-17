"""TeamHooks: what the team server adds to each member's core MCP server, through the core's
`build_server(..., hooks=...)` seam.

One TeamHooks belongs to one (token, instance) server, so it knows one Principal. Around every
tool call:
- `before` re-reads the token row, the kill switch and the View (a revoke or a grant change applies
  to this very call), answers `keepfold_read("@space/id")` from `federate.read` alone, and diverts
  shared-space writes (`keepfold_add(space=…)`, `keepfold_patch(id="@space/…")`, `keepfold_write`
  with either) to the steward queue (queue.py). A space the caller may not write and a
  missing one get the same refusal, so a write is no read oracle.
- `after` adds the readable spaces' hits to find, recall, context and prime, ids as
  `@<space>/<page-id>`, each passage wrapped in `<untrusted_note>` by federate. Connector items
  (`@conn/<cid>/<iid>`, space `conn-<cid>`) ride the same calls: find and recall get them
  from federate, `keepfold_read` of such a ref goes to `federate.read`, and context and prime carry
  them only for a connector with `in_prime`.
- a tool the admin turned off for the caller's app (policy.tools_off, by the token's OAuth
  client_id) is refused with `app_policy` and audited, and left out of tools/list; an unreadable
  policy refuses.
- every call writes one audit record (hashed page ids, never a query or text).
Federated reads run as `Caller(principal, fresh View)`, so the core gate under them answers to the
View of this call, not the one the server was built with. `home_reads` is False: the core refuses
keepfold_chats and reads no live chat log."""

from __future__ import annotations

import importlib
import logging
import re
from pathlib import Path

import anyio

from keepfold import seams
from keepfold.index import MAX_HITS, STATE_KINDS
from keepfold.mcp_text import READ_ONLY_TOOLS
from keepfold.tools.hints import ERROR_NEXT
from keepfold.vault import VaultError
from keepfold_business import audit, federate, policy, spaces, tokens
from keepfold_business.policy import Caller, Denied, Principal, View

log = logging.getLogger("keepfold_business.server")

WRITE_TOOLS = ("keepfold_add", "keepfold_write")  # the tools that take `space`
READS = READ_ONLY_TOOLS | {"keepfold_prime"}  # audited as mcp.read; every other tool as mcp.write
NO_SHARED_FIND = frozenset(STATE_KINDS) | {"timeline", "resurface"}  # personal-only listings
CONTEXT_CAP = 1200
DENIED = {
    "error": "denied",
    "message": "This token is no longer allowed on the team server.",
    "next": "Do not retry; ask the team admin for a new token.",
}
APP_OFF = {
    "error": "app_policy",
    "message": "The team admin turned this tool off for this app.",
    "next": "Do not retry; use another tool, or ask the team admin.",
}
NO_SPACE = {
    "error": "not_allowed",
    "message": "You cannot write to that space.",
    "next": "Call again without space to save it to your own Keepfold.",
}
NO_QUEUE = {
    "error": "not_available",
    "message": "Shared writes are not available on this server yet.",
    "next": "Save it to your own Keepfold instead (no space).",
}
INSTRUCTIONS = (
    "Team server: ids written @<space>/<page-id> are pages of a shared space of the "
    "user's firm; bare ids are the user's own. A write with space=<id> (or to an "
    "@ id) waits for that space's steward."
)


def _error(code: str, message: str) -> dict:
    """A refusal shaped as the core's `_call` shapes a VaultError."""
    return {
        "error": code,
        "message": message,
        "next": ERROR_NEXT.get(code, "Fix the call as the message says and retry."),
    }


ECHO_KEYS = ("message", "next", "notice", "searched")  # the lines where the core quotes input
ASKED = "(as asked)"
TOPIC_LINE = re.compile(r"^## Topic: .*$", re.MULTILINE)


def unecho(name: str, kwargs: dict, out):
    """`out` without the caller's own input quoted back (a reply that repeats the
    query would make every leak probe find what it sent). The arguments' text, whole and word by
    word, is replaced in an error result, in the lines where the core quotes input (ECHO_KEYS)
    and in keepfold_context's `## Topic:` line; page text and ids are left as they are."""
    if not isinstance(out, dict):
        return out
    said = [
        v.strip()
        for k, v in kwargs.items()
        if k != "ctx" and isinstance(v, str) and len(v.strip()) >= 3
    ]
    if not said:
        return out
    words = re.compile(
        "|".join(
            sorted(
                {re.escape(w) for v in said for w in [v, *re.findall(r"\w{5,}", v)]},
                key=len,
                reverse=True,
            )
        ),
        re.IGNORECASE,
    )

    def scrub(x):
        if isinstance(x, str):
            return words.sub(ASKED, x)
        if isinstance(x, dict):
            return {k: scrub(v) for k, v in x.items()}
        if isinstance(x, list):
            return [scrub(v) for v in x]
        return x

    if "error" in out:
        return scrub(out)
    out = {k: scrub(v) if k in ECHO_KEYS else v for k, v in out.items()}
    if name == "keepfold_context" and isinstance(out.get("context"), str):
        out["context"] = TOPIC_LINE.sub(f"## Topic: {ASKED}", out["context"])
    return out


FIND_KEYS = ("id", "kind", "state", "glyph", "space", "origin", "updated", "url")
RECALL_KEYS = (
    "id",
    "kind",
    "score",
    "match",
    "via",
    "space",
    "at",
    "passage",
    "origin",
    "updated",
    "url",
)  # what a shared hit carries into find and recall


def _with_hits(out: dict, hits: list[dict], keys: tuple[str, ...]) -> tuple[dict, int]:
    """`out` with the shared `hits` (only their `keys`) and their texts added, and the count."""
    if not hits:
        return out, 0
    return {
        **out,
        "hits": [*out.get("hits", []), *({k: h[k] for k in keys if k in h} for h in hits)],
        "spaces": "\n".join(h["text"] for h in hits),
    }, len(hits)


def _missing(ref: str) -> dict:
    e = federate._missing(ref)  # the one answer for missing and forbidden, as reads give it
    return _error(e.code, str(e))


class TeamHooks:
    """The seam the core MCP server calls around each tool call, for one token's server."""

    home_reads = False
    VIA = "mcp"  # the audit records' `via` (rest.py's subclass says "rest")

    def __init__(self, root: Path, store, principal: Principal, view: View, indexes):
        self.root, self.store, self.principal = Path(root), store, principal
        self.view, self.idx = view, indexes
        self.app, self.off = None, frozenset()  # `refresh` sets both at the start of every call

    # ---- who, now ----------------------------------------------------------------------------

    def caller(self) -> Caller:
        """The caller (this token's principal and its current View) for the core gate."""
        return Caller(self.principal, self.view)

    def refresh(self) -> View:
        """The token row, the kill switch and the View, read now; Denied when any refuses."""
        p = self.principal
        if tokens.killed(self.store):
            raise Denied("killed")
        if not any(t["id"] == p.token_id for t in self.store.tokens_list(p.user_id, live=True)):
            raise Denied("auth")
        self.view = policy.view_for(self.root, p)
        # an unreadable policy raises here, so the caller refuses (before) or hides all (tools_list)
        self.app, self.off = policy.tools_off(self.store, p)
        return self.view

    # ---- the ServerHooks seam ----------------------------------------------------------------

    def before(self, name: str, kwargs: dict) -> dict | None:
        """Before a tool call: a refusal, the shared answer to a shared read or write, or None."""
        try:
            self.refresh()
        except Exception as e:  # noqa: BLE001  (Denied, or team.db unreadable: fail closed)
            self._audit(name, {"error": "denied"}, code=getattr(e, "code", "policy"))
            return dict(DENIED)
        if name in self.off:
            self._audit(name, APP_OFF, app=self.app)
            return dict(APP_OFF)
        ref = str(kwargs.get("id") or "")
        out = None
        if name == "keepfold_read" and ref.startswith("@"):
            out = self._read(ref, kwargs)
        elif name in WRITE_TOOLS and kwargs.get("space") is not None:
            out = self._propose(name, kwargs, str(kwargs["space"]), ref=None)
        elif name in ("keepfold_patch", "keepfold_write") and ref.startswith("@"):
            found = spaces.parse_ref(ref)
            out = self._propose(name, kwargs, found[0] if found else None, ref=ref)
        return None if out is None else unecho(name, kwargs, out)

    def after(self, name: str, kwargs: dict, out: dict) -> dict:
        """After a tool call: add the readable spaces' results to `out` and audit the call."""
        n = 0
        one = name == "keepfold_find" and kwargs.get("space") is not None  # drops personal hits
        if (
            isinstance(out, dict)
            and "error" not in out
            and (self.view.read or one or federate.has_conns(self.root))
        ):
            try:
                with seams.acting_as(self.caller()):
                    out, n = self._merge(name, kwargs, out)
            except Exception as e:  # noqa: BLE001  (the personal answer stands; type only)
                log.error("shared results for %s failed: %s", name, type(e).__name__)
        self._audit(name, out, shared=n)
        return unecho(name, kwargs, out)

    def params(self, name: str) -> dict[str, tuple[object, object, str]]:
        """The extra `space` parameter this server adds to a tool."""
        if name == "keepfold_find":
            return {
                "space": (
                    str | None,
                    None,
                    "Search one readable shared space (or 'personal') instead of all of them.",
                )
            }
        return {"space": (str | None, None, self.space_help())} if name in WRITE_TOOLS else {}

    def instructions(self, client: str) -> str:
        """The server instructions the team server gives every client."""
        return INSTRUCTIONS

    async def tools_list(self, ctx, call_next):
        """Server middleware (mcp_mount adds it): `space`'s description in each tools/list names
        the spaces the caller may write now, and the tools turned off for the caller's app are
        left out (all of them when the policy cannot be read: fail closed)."""
        out = await call_next(ctx)
        if ctx.method == "tools/list" and isinstance(out, dict):
            try:
                await anyio.to_thread.run_sync(self.refresh)
            except Exception:  # noqa: BLE001  (the last View stands; the next call refuses)
                out = {**out, "tools": []}
            else:
                out = {
                    **out,
                    "tools": [t for t in out.get("tools", []) if t.get("name") not in self.off],
                }
            for t in out.get("tools", []):
                prop = (t.get("inputSchema") or {}).get("properties", {}).get("space")
                if t.get("name") in WRITE_TOOLS and isinstance(prop, dict):
                    prop["description"] = self.space_help()
        return out

    def space_help(self) -> str:
        """The text of the `space` parameter: the spaces the caller may write now."""
        mine = ", ".join(sorted(self.view.write)) or "none"
        return (
            "A shared space to save into instead of the user's own Keepfold; a steward "
            f"approves it first. Writable spaces: {mine}."
        )

    # ---- the parts -------------------------------------------------------------------------------

    def _read(self, ref: str, kwargs: dict) -> dict:
        try:
            with seams.acting_as(self.caller()):
                out = federate.read(
                    self.view,
                    self.idx,
                    ref,
                    sections=kwargs.get("sections"),
                    at=kwargs.get("at"),
                    window=kwargs.get("window"),
                )
        except VaultError as e:
            out = _error(e.code, str(e))
        if "error" in out:
            sid, pid = None, None
        elif found := federate.conn_ref(out["id"]):  # audited as space conn-<cid>, iid hashed
            sid, pid = out["space"], found[1]
        else:
            sid, pid = out["space"], out["id"].partition("/")[2]
        self._audit("keepfold_read", out, space=sid, ids=(pid,) if pid else ())
        return out

    def _propose(self, name: str, kwargs: dict, sid: str | None, ref: str | None) -> dict:
        """A shared write, to the steward queue. Not writable and not there answer alike."""
        if sid is None or sid not in self.view.write:
            out = _missing(ref) if ref is not None else dict(NO_SPACE)
            self._audit(name, out)
            return out
        try:
            queue = importlib.import_module("keepfold_business.queue")
        except ModuleNotFoundError as e:
            if e.name != "keepfold_business.queue":
                raise
            self._audit(name, NO_QUEUE, space=sid)
            return dict(NO_QUEUE)
        args = {k: v for k, v in kwargs.items() if k not in ("ctx", "space")}
        stamp = f"{self.principal.user_id}/{self.principal.label}"  # grader.client: the server's
        try:
            with seams.acting_as(self.caller()):
                out = queue.propose(self.root, self.view, sid, name, args, stamp)
        except VaultError as e:
            out = _error(e.code, str(e))
        self._audit(name, out, space=sid)
        return out

    def _merge(self, name: str, kw: dict, out: dict) -> tuple[dict, int]:
        """`out` with the readable spaces' part added, and how many shared hits that was."""
        if name == "keepfold_find":
            return self._merge_find(kw, out)
        if name == "keepfold_recall":
            return self._merge_recall(kw, out)
        if name in ("keepfold_context", "keepfold_prime"):
            return self._merge_context(name, kw, out)
        return out, 0

    def _merge_find(self, kw: dict, out: dict) -> tuple[dict, int]:
        """keepfold_find: add the shared hits; with `space` set, the personal answer stands (for
        'personal') or is dropped."""
        q, kind = str(kw.get("query") or ""), kw.get("kind")
        space = kw.get("space")
        if space is not None:
            if space == "personal":
                return out, 0
            out = {k: x for k, x in out.items() if k != "visits"} | {"hits": [], "text": ""}
        if not q.strip() or kind in NO_SHARED_FIND:
            return out, 0
        hits = federate.find(
            self.view,
            self.idx,
            q,
            kind,
            kw.get("limit") or MAX_HITS,
            personal=False,
            since=kw.get("since"),
            until=kw.get("until"),
            source=kw.get("source"),
            where=kw.get("where"),
            only=None if space is None else str(space),
        )
        return _with_hits(out, hits, FIND_KEYS)

    def _merge_recall(self, kw: dict, out: dict) -> tuple[dict, int]:
        """keepfold_recall: add the shared passages (not for a check or a chat search)."""
        q = str(kw.get("query") or "")
        if not q.strip() or kw.get("check") or kw.get("chats"):
            return out, 0
        hits = federate.recall(self.view, self.idx, q, kw.get("limit") or 8, personal=False)
        return _with_hits(out, hits, RECALL_KEYS)

    def _merge_context(self, name: str, kw: dict, out: dict) -> tuple[dict, int]:
        """keepfold_context and keepfold_prime: append the shared block to `context`."""
        q = str(kw.get("topic" if name == "keepfold_context" else "prompt") or "")
        block = ""
        if q.strip():
            if name == "keepfold_context":
                block = federate.context_block(self.view, self.idx, q, CONTEXT_CAP)
            else:
                block = federate.prime_block(self.view, self.idx, q)
        if not block:
            return out, 0
        return {**out, "context": "\n\n".join(filter(None, (out.get("context"), block)))}, 1

    def _audit(
        self,
        name: str,
        out,
        *,
        space: str | None = None,
        ids=(),
        shared: int = 0,
        code: str | None = None,
        app: str | None = None,
    ) -> None:
        """One record per tool call: the tool, ok or error, hashed ids of a shared page read; the
        app too when its policy refused the call."""
        err = out.get("error") if isinstance(out, dict) else None
        meta = {
            "tool": name,
            **({"shared": shared} if shared else {}),
            **({"app": policy.app_tag(app)} if app else {}),
            **({"error": str(code or err)[:40]} if err else {}),
        }
        try:
            audit.record(
                self.root,
                "mcp.read" if name in READS else "mcp.write",
                actor=self.principal.user_id,
                via=self.VIA,
                space=space,
                ids=ids,
                result="error" if err else "ok",
                meta=meta,
            )
        except Exception as e:  # noqa: BLE001  (never fail the call; the type only)
            log.error("audit record failed: %s", type(e).__name__)
