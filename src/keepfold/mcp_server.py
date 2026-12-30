"""MCP server: builds and runs the MCP server around the `Keepfold` tool core (docs/tools.md).

One server per process: `keepfold mcp --vault PATH` serves it over stdio. Reads need no session;
the first write with none opens an ambient one.
Every tool returns a dict with a `next` line; a VaultError becomes {"error", "message", ...}.
"""

from __future__ import annotations

import contextvars
import functools
import logging
import sys
import threading
from importlib.metadata import version as _version
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, get_args

import anyio

if TYPE_CHECKING:  # the SDK takes ~1.6 s to import, so build_server imports it: the
    # prime hook's //tags use Keepfold without it
    from mcp.server.mcpserver import MCPServer

    from keepfold.remote.label import RemoteArgs

from keepfold import (
    crashlog,
    events,
    idmask,
    mcp_resources,
    prefetch,
    profiles,
    render,
    seams,
    taint,
    tombstone,
    tools5,
    vault_format,
)
from keepfold import session as session_mod
from keepfold.catalog import sync as catalog_sync
from keepfold.mcp_adapter import (
    add_compact_text,
    add_contract,
    add_instructions,
    add_middleware,
    add_params,
    add_profile,
    inject_sdk_names,
    input_schemas,
    tools_changed,
)
from keepfold.mcp_resources import _add_resources
from keepfold.mcp_text import (
    CORE_INSTRUCTIONS_MAX,
    DESCRIPTIONS,
    EXCLUDED_INSTRUCTIONS,
    FIVE_DESCRIPTIONS,
    INSTRUCTIONS,
    READ_ONLY_TOOLS,
    _core_rules,
    _shape,
    _study_open,
)
from keepfold.mcp_web_tools import BROWSE_SEARCH_DESC, CLIP_DESC, _browse_search, _clip
from keepfold.tools.client import client_name
from keepfold.tools.hints import ERROR_NEXT
from keepfold.tools.keepfold import Keepfold
from keepfold.tools.limits import ROLES
from keepfold.tools.study import StartMode
from keepfold.vault import Vault, VaultError

READY_WAIT = 120  # seconds a tool call waits for the start-up index build
WARM_EMBEDDER = True  # load the embedding model after the handshake (tests: off, conftest)


# the tool groups live in keepfold.tools; they import the names above from this module
from keepfold.tools.write import route  # noqa: E402


class ServerHooks(Protocol):
    """What a team server (the business package's TeamHooks) adds to build_server's tools.
    `kwargs` are the tool's arguments as the SDK passes them:
    `ctx` (the SDK Context) and the `params` ones included."""

    home_reads: bool  # False: refuse keepfold_chats, no live chat log, 0 unlearned chats

    def before(self, name: str, kwargs: dict) -> dict | None:
        """A result to return instead of running the tool, or None to run it."""

    def after(self, name: str, kwargs: dict, out: dict) -> dict:
        """The result to return, from the tool's own `out`."""

    def params(self, name: str) -> dict[str, tuple[object, object, str]]:
        """Extra arguments of tool `name`, {argument: (type, default, help)}, in tools/list."""

    def instructions(self, client: str) -> str:
        """Text added to the server instructions for MCP client `client` ("" for none)."""


async def _serial(core: Keepfold, fn):
    """`fn()` on the event loop as before, or with build_server's hooks in a worker thread (the
    request's context goes along) under the core's lock, so its calls never overlap."""
    if core._lock is None:
        return fn()

    def locked():
        with core._lock:
            return fn()

    return await anyio.to_thread.run_sync(locked)


def build_server(
    vault: Vault,
    role: str = "owner",
    excluded: str | None = None,
    *,
    private: bool = False,
    hooks: ServerHooks | None = None,
    call_lock: threading.Lock | None = None,
    cwd: str | None = None,
    remote: RemoteArgs | None = None,
) -> MCPServer:
    """Build the server with one core. The index build and the owner's start-up work (the
    format stamp, then the orphan sweep and catalog sync: `_start_work`) run on threads once
    `initialize` is answered; a reader writes nothing at start-up.
    `excluded`: the `exclude:` folder it runs in; a reader that refuses every tool.
    `private` (`keepfold mcp --private`, local models only) adds `keepfold_browse_search`.
    `hooks` (a team server's ServerHooks): its threads run in this call's context (seams.caller),
    each tool call runs in a worker thread under one lock per core, between `hooks.before` and
    `hooks.after`. None: exactly the personal server.
    `call_lock` (the brain's; `hooks` is None, so the personal server's tools and
    behaviour stay as they are): every tool call of this core runs in a worker thread under that
    one lock, shared by every client of the process, and its threads carry this call's context
    (the client's preamble, keepfold.brain_mcp).
    `cwd` (the brain's): the client's folder, which its chats' taint markers are matched against;
    None is this process's own folder.
    `remote` (`keepfold mcp --remote-*`: a client on another computer): its folder key, which its
    chats' taint markers are matched by as well. It only adds exposure, never removes it."""
    if excluded:
        role = "reader"
    from mcp.server import mcpserver as sdk

    inject_sdk_names(Keepfold)
    core = _make_core(
        vault,
        role,
        excluded,
        private=private,
        hooks=hooks,
        call_lock=call_lock,
        cwd=cwd,
        remote=remote,
    )
    server = sdk.MCPServer(
        "keepfold",
        version=_version("keepfold"),
        extensions=[] if excluded else [_recall_card_app()],
        instructions=EXCLUDED_INSTRUCTIONS if excluded else INSTRUCTIONS,
    )
    server.keepfold = core  # serve() closes its open session when the client goes
    _add_core_tools(server, core, vault, hooks=hooks, private=private, excluded=excluded)
    if private and not excluded:  # `--private`; the switch is checked per call (mcp_web_tools)
        _add_browse_search_tool(server, vault)
    if _clip_allowed(vault, role, excluded, hooks):
        _add_clip_tool(server, core)
    _slim_schemas(server)
    _add_prompt(server)
    core.warming = None
    core.stamping = None
    add_compact_text(server)
    add_middleware(server, _index_after_handshake(core))
    if not excluded:
        add_middleware(server, _start_threads_after_handshake(core, vault, role))
        if role == "owner":
            add_middleware(server, _core_rules_in_prime(core, private))
            add_instructions(server, _core_instructions(core, private))  # outside add_profile
        _add_resources(server, core, private, _serial)
    if hooks is not None:
        add_instructions(server, hooks.instructions)
    add_profile(
        server,
        lambda client: profiles.tools(vault, client, _team_default(hooks)),
        _profile_shape(core, hooks),
        lambda pick, name, args: route(name, args, lambda: pick() in profiles.FIVE_LIKE),
    )
    add_contract(server)  # an unknown argument is refused, never dropped
    return server


def _make_core(
    vault: Vault,
    role: str,
    excluded: str | None,
    *,
    private: bool,
    hooks: ServerHooks | None,
    call_lock: threading.Lock | None,
    cwd: str | None = None,
    remote: RemoteArgs | None = None,
) -> Keepfold:
    """The one `Keepfold` core of a server, set up for its hooks or the brain's shared lock."""
    key = None
    if remote is not None and remote.label:  # a `keepfold remote` client: its folder key
        from keepfold.remote.label import split

        key = split(remote.label)[0]
    core = Keepfold(
        vault, role, build=None, cwd=cwd, remote_key=key
    )  # the index waits for the handshake
    core.excluded = excluded
    core.private = private
    if hooks is not None:
        core._ctx, core._lock = contextvars.copy_context(), threading.Lock()
        core.home_reads = hooks.home_reads
    elif call_lock is not None:
        core._ctx, core._lock = contextvars.copy_context(), call_lock
        core.cache = prefetch.CACHE  # the brain's selections, prefetched or kept
    return core


def _recall_card_app():
    """MCP Apps: the recall card, one read-only ui:// page (assets/recall_card.html)."""
    from mcp.server.apps import Apps

    apps = Apps()
    apps.add_html_resource(
        mcp_resources.CARD_URI,
        mcp_resources.CARD_FILE.read_text(encoding="utf-8"),
        name="recall-card",
        title="What Keepfold found",
        description="The pages a recall served.",
    )
    return apps


def _add_core_tools(
    server: MCPServer,
    core: Keepfold,
    vault: Vault,
    *,
    hooks: ServerHooks | None,
    private: bool,
    excluded: str | None,
) -> None:
    """Register every `DESCRIPTIONS` tool (and the "five" profile's keepfold_write) in order."""
    from mcp.types import ToolAnnotations

    seen_edition = [profiles.edition_now()]  # the edition the client's tool list was built for
    # keepfold_write is listed under the "five" profile only (_shape); a call to it is routed
    for name, desc in {
        **DESCRIPTIONS,
        "keepfold_write": FIVE_DESCRIPTIONS["keepfold_write"],
    }.items():
        fn = getattr(core, name)
        extra = hooks.params(name) if hooks is not None else {}
        tool = _make_tool(
            core, vault, name, fn, extra=extra, hooks=hooks, private=private, seen=seen_edition
        )
        functools.update_wrapper(tool, fn)  # MCPServer reads the signature from __wrapped__
        if extra:
            add_params(tool, fn, extra)
        server.add_tool(
            tool,
            name=name,
            description=desc,
            annotations=ToolAnnotations(
                read_only_hint=name in READ_ONLY_TOOLS, open_world_hint=False
            ),
            meta=mcp_resources.CARD_META if name == "keepfold_recall" and not excluded else None,
        )


def _make_tool(core, vault, name, fn, *, extra, hooks, private, seen):
    """The async function the SDK serves as tool `name`: it runs on the event-loop thread, one
    call at a time (the index is sqlite), and wraps the core's method `fn`."""

    async def tool(**kwargs):
        ctx = kwargs.get("ctx")  # _call pops it
        if refused := await _refusal(core, ctx, seen if hooks is None else None):
            return refused
        client = client_name(ctx)
        was = _study_open(core)
        kwargs, left_out = _leave_out_forgotten(vault, name, kwargs)
        with events.as_actor("agent"):  # every event this call writes says an app wrote it
            out = await _run_core_call(core, name, fn, kwargs, extra=extra, hooks=hooks)
        if left_out and isinstance(out, dict) and isinstance(out.get("next"), str):
            out = {**out, "next": f"{out['next']} {LEFT_OUT}"}
        study = _study_open(core)
        out = await _five_profile_result(
            core, vault, ctx, client, out, was=was, study=study, default=_team_default(hooks)
        )
        if not private and (hide := idmask.active()):  # --private: local models only
            out = idmask.mask_obj(out, hide)  # a copy: _call keeps `out` for retries
        return out

    return tool


AI_WRITES = (
    "keepfold_add",
    "keepfold_patch",
    "keepfold_log",
    "keepfold_end",
    "keepfold_write",
    "keepfold_grade",
    "keepfold_ask",
)
STRUCTURE = ("id", "kind", "op", "key", "target", "mode", "chat", "ctx")  # never text to redact
LEFT_OUT = "A forgotten phrase was left out."


def _leave_out_forgotten(vault, name: str, kwargs: dict) -> tuple[dict, bool]:
    """An AI app's write never brings a forgotten phrase back: its text is redacted by the
    ledger as the importers do. The owner's own writes (CLI, the app, the hook) skip this server."""
    if name not in AI_WRITES:
        return kwargs, False
    return tombstone.leave_out(vault, kwargs, STRUCTURE)


async def _run_core_call(core, name, fn, kwargs, *, extra, hooks):
    """Run the core's `fn` as the server's mode asks: on the event loop, serialised for the
    brain's shared lock, or in a worker thread between `hooks.before` and `hooks.after`."""
    if hooks is None and core._lock is None:
        return core._call(name, fn, kwargs)
    if hooks is None:  # the brain's: one call at a time across its clients
        return await _serial(core, lambda: core._call(name, fn, kwargs))

    def body():
        if (got := hooks.before(name, dict(kwargs))) is not None:
            return got
        out = core._call(name, fn, {k: v for k, v in kwargs.items() if k not in extra})
        return hooks.after(name, dict(kwargs), out)

    return await _serial(core, body)


def _team_default(hooks: ServerHooks | None) -> str | None:
    """A team server lists "all" unless a profile says otherwise: the home config's `mcp.tools`
    (the student edition's default) is one person's choice, and a team server reads no home
    folder."""
    return None if hooks is None else "all"


async def _five_profile_result(core, vault, ctx, client, out, *, was, study, default):
    """Under "five" and "student", Keepfold's lines naming a tool it does not list name the five
    call (tools5.result). "five": a study session opened or closed (`was` != `study`) changes the
    list, announced with list_changed. "student": the study tools are always listed, so nothing
    is announced and the lines keep their ask and grade calls."""
    if was != study or isinstance(out, dict) and tools5.needs(str(out), study):
        profile = profiles.tools(vault, client or core.sessions.client or "", default)
        if profile in profiles.FIVE_LIKE:
            student = profile == "student"
            if isinstance(out, dict):
                out = tools5.result(out, study or student)  # a copy: _call keeps `out` for retries
            if was != study and not student:
                await tools_changed(ctx)
    return out


def _add_browse_search_tool(server: MCPServer, vault: Vault) -> None:
    """`keepfold_browse_search`, added only by the local-models server."""
    from mcp.types import ToolAnnotations

    server.add_tool(
        _browse_search(vault),
        name="keepfold_browse_search",
        description=BROWSE_SEARCH_DESC,
        annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False),
    )


def _clip_allowed(vault: Vault, role: str, excluded: str | None, hooks: ServerHooks | None) -> bool:
    """web.agent_fetch is on, owner only (not a reader, an excluded folder, a team server or a
    business vault). egress.allowed is webfetch.agent_fetch_on without importing webfetch
    (0.5 s) into every server start."""
    from keepfold import egress

    return (
        role == "owner"
        and not excluded
        and hooks is None
        and egress.allowed("webfetch.py")
        and not seams.business_mode(vault.root)
    )


def _add_clip_tool(server: MCPServer, core: Keepfold) -> None:
    """`keepfold_clip`, the one tool that may fetch a page for the agent."""
    from mcp.types import ToolAnnotations

    server.add_tool(
        _clip(core, _until_ready),
        name="keepfold_clip",
        description=CLIP_DESC,
        annotations=ToolAnnotations(read_only_hint=False, open_world_hint=True),
    )


def _slim_schemas(server: MCPServer) -> None:
    """Drop the schema fields the model need not read: titles, null unions, null defaults."""
    for tool in server._tool_manager.list_tools():  # the output schema's title is a tool name echo
        (tool.output_schema or {}).pop("title", None)
    for schema in input_schemas(server).values():  # shrink the schema the model reads
        schema.pop("title", None)
        for prop in schema.get("properties", {}).values():
            prop.pop("title", None)
            any_of = prop.get("anyOf") or []
            if len(any_of) == 2 and {"type": "null"} in any_of:  # optional: not in required
                prop.pop("anyOf")
                prop.update(next(s for s in any_of if s != {"type": "null"}))
            if prop.get("default") is None:
                prop.pop("default", None)


def _add_prompt(server: MCPServer) -> None:
    """The `keepfold` prompt: a one-line start for a Keepfold session."""

    @server.prompt(name="keepfold", description="Start a Keepfold session.")
    def keepfold(mode: str = "home", topic: str | None = None) -> str:
        mode = mode if mode in get_args(StartMode) else "home"  # prompt args are free text
        focus = f' and topic "{render.plain(topic)}"' if topic else ""
        return (
            f'Call keepfold_start with mode "{mode}"{focus}, then follow the /keepfold skill '
            "protocol: show every `display` verbatim and obey the teaching contract."
        )


def _start_threads_after_handshake(core: Keepfold, vault: Vault, role: str):
    """The middleware that loads the embedding model before the first prime needs it, and runs
    the owner's start-up work, once the first message other than `initialize` is handled
    (`notifications/initialized`, or a newer client's first request). Started at build time, the
    fastembed import slowed the `initialize` round trip by 2.5-4 s (scripts/bench_index.py)."""

    async def warm(ctx, call_next):
        out = await call_next(ctx)
        if WARM_EMBEDDER and core.warming is None and ctx.method != "initialize":
            core.warming = threading.Thread(
                target=_warm_embedder,
                args=(core.vault.root,),
                name="keepfold-embedder",
                daemon=True,
                context=core._thread_ctx(),
            )
            core.warming.start()
            threading.Thread(
                target=_warm_prime,
                args=(core.vault,),
                name="keepfold-prime-warm",
                daemon=True,
                context=core._thread_ctx(),
            ).start()
        # the owner's start-up work, off the handshake's path
        if role == "owner" and core.stamping is None and ctx.method != "initialize":
            core.stamping = threading.Thread(
                target=_start_work,
                args=(vault,),
                daemon=True,
                name="keepfold-start-work",
                context=core._thread_ctx(),
            )
            core.stamping.start()
        return out

    return warm


def _core_rules_in_prime(core: Keepfold, private: bool):
    """The middleware that puts the owner's pinned core in keepfold_prime's description, for
    apps with no rules file (Claude Desktop, Gemini) whose model skips keepfold_prime; every
    client reads tools/list.
    shortcut: clients see a changed core at their next tools/list, upgrade with list_changed
    if owners notice"""

    async def core_rules(ctx, call_next):
        _parse_catalog_for_app(core, ctx)
        out = await call_next(ctx)
        if ctx.method == "tools/list" and isinstance(out, dict):  # the wire dict, built per call
            _add_rules_to_prime(core, private, ctx, out)
        return out

    return core_rules


def _parse_catalog_for_app(core: Keepfold, ctx) -> None:
    """The rules need the catalog (packs.rule_block): an app that gets them parses it at its
    first message, before the start-up threads share the GIL (left to the index build, the parse
    ran among them and held up that app's first tools/list). Claude Code gets none: its start
    skips the parse (Keepfold.catalog)."""
    info = (
        ctx.params.get("clientInfo")
        if ctx.method == "initialize" and isinstance(ctx.params, dict)
        else None
    )
    name = str(info.get("name") or "") if isinstance(info, dict) else client_name(ctx)
    if "claudecode" not in profiles.norm(name or core.sessions.client or ""):
        try:
            _ = core.catalog
        except Exception as e:  # noqa: BLE001  (never fail the message: a call reports it)
            crashlog.record("mcp_server", e)


def _add_rules_to_prime(core: Keepfold, private: bool, ctx, out: dict) -> None:
    """Append the core rules to keepfold_prime's description in the tools/list reply `out`."""
    client = client_name(ctx)
    try:
        add = _core_rules(
            core, client or core.sessions.client or "", () if private else idmask.active()
        )
    except Exception:  # a broken vault leaves the list as it was; never fail tools/list
        logging.getLogger(__name__).exception("core rules for tools/list failed")
        add = ""
    for t in out.get("tools", []) if add else ():
        if t.get("name") == "keepfold_prime":
            t["description"] = f"{t.get('description', '')}\n\n{add}"


def _core_instructions(core: Keepfold, private: bool):
    """The same core in the server instructions too (same profile, private, held and agent-line
    rules and ID masking), whole lines within CORE_INSTRUCTIONS_MAX, for clients that defer
    tool definitions (tool search) and never read prime's description."""

    def core_instructions(client: str) -> str:
        try:
            return _core_rules(
                core,
                client or core.sessions.client or "",
                () if private else idmask.active(),
                CORE_INSTRUCTIONS_MAX,
            )
        except Exception:  # a broken vault keeps the plain instructions; never fail the handshake
            logging.getLogger(__name__).exception("core rules for instructions failed")
            return ""

    return core_instructions


def _index_after_handshake(core: Keepfold):
    """The middleware that starts the index build once the handshake is answered
    (Keepfold.start_index)."""

    async def index_after_handshake(ctx, call_next):
        if ctx.method != "initialize":
            core.start_index()
        return await call_next(ctx)

    return index_after_handshake


def _profile_shape(core: Keepfold, hooks: ServerHooks | None):
    """The `shape` function `add_profile` applies to a tools/list, inside core_rules, so its
    rules land on the "five" prime description too."""

    def shape(profile: str, out: dict) -> None:
        _shape(
            profile, out, _study_open(core), hooks is None and profiles.edition_now() == "student"
        )
        # no study tools listed in Personal and Business (a team server reads no
        # home folder, so only the local server asks)
        # (the student set names its own tools: it lists them in any edition)
        if (
            hooks is None
            and profile != "student"
            and "tools" in out
            and (off := profiles.unlisted())
        ):
            out["tools"] = [t for t in out["tools"] if t.get("name") not in off]

    return shape


async def _refusal(core: Keepfold, ctx, seen: list | None) -> dict | None:
    """The reply that ends a call before it runs (the vault still indexing), else None. On the
    way, the local server sends tools/list_changed once when the edition changed since the last
    call (switched in About you). `seen` is None on a team server, which reads no home folder.
    A hidden study tool called by name still runs: Keepfold's own hints name keepfold_ask and
    keepfold_grade in every edition."""
    if not await _until_ready(core):
        return {
            "error": "vault_locked",
            "message": "Keepfold is still indexing the vault; try again in a minute.",
            "next": ERROR_NEXT["vault_locked"],
        }
    if seen is not None and (edition := profiles.edition_now()) != seen[0]:
        seen[0] = edition
        await tools_changed(ctx)
    return None


async def _until_ready(core: Keepfold) -> bool:
    """Wait up to READY_WAIT for the start-up index build; False when it is still running.
    Polled on the event loop, not waited in a worker thread: when stdin closes, the SDK
    cancels a call waiting here at once, while an AnyIO worker thread (not a daemon) stuck
    in `_ready.wait` kept `keepfold mcp` alive for up to READY_WAIT."""
    core.start_index()
    end = anyio.current_time() + READY_WAIT
    while not core._ready.is_set():
        if anyio.current_time() >= end:
            return False
        await anyio.sleep(0.05)
    return True


def _warm_embedder(root: Path | None = None) -> None:
    """Load the embedding model of the vault at `root` (the one served) and its visit vectors
    off the first tool call's path (semantic.warm_up). load_embedder never downloads and returns
    None when the model is not set up; its lock makes a racing call wait for this load instead
    of starting a second one."""
    from keepfold import semantic  # numpy and fastembed: imported here, off the start-up path

    try:
        semantic.warm_up(root)
    except Exception:  # a broken model shows on the first recall; never crash the server
        logging.getLogger(__name__).exception("embedder warm-up failed")


# what the first keepfold_prime imports inside its functions (numpy, the model code, harvest ...)
_PRIME_IMPORTS = (
    "keepfold.semantic",
    "keepfold.harvest",
    "keepfold.topics",
    "keepfold.access",
    "keepfold.planner",
    "keepfold.prime_specs",
    "keepfold.prime.matching",
    "keepfold.query",
    "keepfold.browse.items",  # its numpy import is the slowest of them
    "keepfold.ai_apps",  # the toolkit block
    "keepfold.planner.evsi",
    "keepfold.semantic.familiarity",
)


def _warm_prime(vault: Vault) -> None:
    """Pay what the first keepfold_prime of a chat would (1.3 s, then 50 ms) before the user's
    first message: its lazy imports, the date and implicit-value rules (227 regexes compiled on
    first use), the language packs' markers and the first read of the event log. A thread beside
    `_warm_embedder`'s; a prime that comes sooner just waits on the same import and cache locks."""
    import importlib

    try:
        for name in _PRIME_IMPORTS:
            importlib.import_module(name)
        from keepfold import dates, implicit, langpack
        from keepfold.events import EventLog

        dates._pack()
        langpack.engaged(["what", "do", "i", "know"])  # the Latin packs' marker tables
        implicit.values("on 3 May 2026 at 4pm I paid Rs 250 for 2 books")
        EventLog(vault).view()
    except Exception:  # a failed warm-up costs the first prime its old time, nothing more
        logging.getLogger(__name__).exception("prime warm-up failed")


def _stamp(vault: Vault) -> None:
    """The format migrations (keepfold.migrations.ensure: a backup, the steps, the stamp) off
    the first message's path; a source checkout only writes the stamp, so a dev run never
    upgrades a real vault. A too_new, unreadable or busy vault is left as it is, and a step
    that fails is recorded (the next server start tries again)."""
    from keepfold import migrate, migrations

    try:
        if not migrate.source_checkout():
            # its own Vault: the server's tool calls then get vault_upgrading at once instead
            # of waiting on the server Vault's thread lock for vault_locked
            migrations.ensure(Vault(vault.root), say=logging.getLogger(__name__).info)
        elif vault_format.writable(vault.root):
            vault_format.write_stamp(vault)
    except Exception as e:  # noqa: BLE001  (never crash the server over the stamp)
        logging.getLogger(__name__).warning("format stamp skipped: %s", e)


class _Health:
    """What night.health.step reads of an app: the vault's root and whether it may write."""

    def __init__(self, root: Path):
        self.root = root

    def read_only(self) -> bool:
        return not vault_format.writable(self.root)


def _start_work(vault: Vault) -> None:
    """The owner's start-up work, on a thread after `initialize`: the format stamp, then,
    only on a `current` vault no migration holds (pending steps leave it writable, as for
    tool calls), the orphan sweep and the catalog sync (notes made or edited in Obsidian; a
    stat scan when nothing changed). It runs while the app runs too: the app does neither. A
    failure is recorded by type name in night.health (Status) and never reaches the client."""
    from keepfold.night import health

    if vault_format.AUTO_STAMP:
        _stamp(vault)
    try:
        st = vault_format.state(vault.root)
        if st.status != "current" or "migrating" in st.stamp:
            return
    except Exception as e:  # noqa: BLE001  (the next start tries again)
        logging.getLogger(__name__).warning("start-up work skipped: %s", type(e).__name__)
        return
    # its own Vault, as _stamp's: the sweep commits only what it wrote, not a tool call's files
    v, app = Vault(vault.root), _Health(vault.root)
    for name, fn in (
        ("sweep", lambda: session_mod.sweep(v)),
        ("catalog_sync", lambda: catalog_sync(v, if_changed=True)),
    ):
        try:
            health.step(name, fn, app)
        except Exception as e:  # noqa: BLE001  (step recorded it; a busy lock is another sweeper)
            logging.getLogger(__name__).warning("start-up %s skipped: %s", name, type(e).__name__)


def main(
    vault: Path | None,
    role: str = "owner",
    private: bool = False,
    remote: RemoteArgs | None = None,
) -> None:
    """`keepfold mcp`: the CLI command runs it, and so does the console script without importing
    the CLI (keepfold.entry.main). `vault`: --vault or KEEPFOLD_VAULT, else config.yaml's; with
    neither on a joined computer, `keepfold business bridge` serves the team instead.
    By default (KEEPFOLD_NO_BRAIN=1 or KEEPFOLD_BRAIN=0 opts out) the proxy tries the
    vault's brain first and falls back to `main_inproc`
    (all of the rest) when it cannot or must not use it. `remote`: `--remote-*`, a client on
    another computer (see keepfold.remote)."""
    from keepfold import mcp_proxy  # stdlib only

    if mcp_proxy.wanted(private):
        if code := mcp_proxy.main(vault, role, private, remote):
            raise SystemExit(code)
        return
    main_inproc(vault, role, private, remote)


def main_inproc(
    vault: Path | None,
    role: str = "owner",
    private: bool = False,
    remote: RemoteArgs | None = None,
) -> None:
    """`main` without the brain: this process serves the vault, as `main` did before the brain."""
    from keepfold.vault import vault_dir

    if vault is None and taint.joined_team():  # the plugin's `keepfold mcp` serves the team
        code = taint.to_team(["bridge"])
        if code is None:  # never the local vault instead: that splits the memory in two
            raise VaultError(
                "not_set_up",
                "This computer joined a Keepfold team (~/.keepfold/"
                "team.json), but the Keepfold Teams package that serves it is "
                "not installed: install it, or serve a local vault with `keepfold "
                "mcp --vault <path>`.",
            )
        if code:
            raise SystemExit(code)
        return
    if role not in ROLES:
        raise VaultError("invalid_argument", f"--role must be one of {', '.join(ROLES)}.")
    if private:
        from keepfold.browse.privacy import load_settings

        if not load_settings().private_mcp:
            raise VaultError(
                "invalid_argument",
                "--private is off: it serves your private "
                "browsing, so turn on 'Local AI access (LM Studio only)' in "
                "`keepfold app` (browse.private_mcp: true) first.",
            )
    from keepfold import brain_mcp

    if folder := brain_mcp.excluded_folder(remote, *taint.session_dirs()):
        print(f"keepfold: {folder} is excluded; refusing every tool.", file=sys.stderr)
    # a call with no remote is the call as before the flag existed
    extra = {} if remote is None else {"remote": remote}
    serve(Vault(vault_dir(vault)), role, folder, private=private, **extra)


def serve(
    vault: Vault,
    role: str = "owner",
    excluded: str | None = None,
    *,
    private: bool = False,
    remote: RemoteArgs | None = None,
) -> None:
    """`excluded`: the `exclude:` folder this server runs in; it then refuses every tool."""
    server = build_server(vault, role, excluded, private=private, remote=remote)
    if role == "owner" and not excluded:  # a forget synced in is applied, in the background
        from keepfold import forget
        from keepfold.night import tick

        forget.sweep_synced(vault, wait=False)
        server.keepfold.sessions.after_close = tick.queue  # a closed session starts a night tick
    try:
        server.run("stdio")
    except Exception as e:  # nobody sees this process's stderr
        crashlog.record("mcp_server", e)
        raise
    finally:  # stdin closed: the client session ended, so close (and commit) ours now
        server.keepfold.sessions.after_close = None  # the process ends: no tick to cut off
        if server.keepfold.sessions.current is not None:
            try:
                server.keepfold.sessions.close(summary="auto-closed: client disconnected")
            except Exception:
                logging.getLogger(__name__).exception("closing the session on exit failed")
        from keepfold import logwriter

        logwriter.at_exit()  # the X-ray and recall-log rows still queued (atexit would too)
        if role == "owner" and not excluded:
            from keepfold import logchain

            logchain.checkpoint_quietly(vault)  # only the lines added since the last one
