"""The state every tool shares: vault, catalog, index, gates, call wrapper, chat log, rescans."""

from __future__ import annotations

import contextvars
import functools
import gc
import itertools
import threading
import time
from collections.abc import Mapping
from datetime import date, datetime
from pathlib import Path
from typing import Any

from keepfold import (
    access,
    callgate,
    chats,
    lesson_health,
    levels,
    people,
    planner,
    profiles,
    render,
    retrieval,
    seams,
    share,
    spaces,
    taint,
    trust,
    vault_format,
)
from keepfold import session as session_mod
from keepfold.answer_key import key_matches
from keepfold.catalog import Catalog, slugify
from keepfold.events import appended as events_appended
from keepfold.events import live, local_day, norm_answer
from keepfold.index import Index
from keepfold.index_store import IndexStore
from keepfold.log_owed import LogOwed
from keepfold.planner.bisect import Bisect
from keepfold.prime import PRIME_PROMPT
from keepfold.session import session_model
from keepfold.tools.client import MCP_CALL, client_name
from keepfold.tools.framing import served_title
from keepfold.tools.hints import CORE_ONLY_NEXT, ERROR_NEXT, KILLED_NEXT, MORE_NEXT
from keepfold.tools.limits import (
    CHAT_IDLE,
    FILE_LOG_KINDS,
    GIST_CHARS,
    HARVEST_NO_LOG,
    PERSONAL_TOOLS,
    READ_TOOLS,
    ROLES,
    VERDICTS,
)
from keepfold.tools.restart import RESTART_ERROR, _code_changed
from keepfold.vault import Vault, VaultError, invalid

# a tool call within this many seconds of the last vault rescan skips it (~60-100 ms on 6-10k
# pages), unless a file was written through this process since: an outside edit (Obsidian)
# shows at most this late (tests: 0, conftest, as they write pages directly)
RESCAN_S = 1.5

# a gen-2 pass over a 50k vault's heap (index, notes, caches: ~400k objects) pauses a call by
# 150-250 ms, about once a minute of calls. After its GC_FREEZE_CALL-th call (the index is built
# and the first prime has filled its caches) a core whose index holds GC_FREEZE_PAGES pages or
# more freezes the heap: what is alive then leaves the collector's walk. A cycle among those
# objects, dropped later, is never freed; the index and its caches live as long as the server
GC_FREEZE_PAGES = 2000
GC_FREEZE_CALL = 3


_SEEN_AT: dict[tuple[str, str], float] = {}  # (vault, client) -> monotonic time of its SEEN write
SCAN_MARK = 3  # how many leading parts of Keepfold._rescan_mark decide that files are rescanned
# SEEN holds each client's last call, rewritten at most every SEEN_EVERY s
SEEN, SEEN_EVERY = ".keepfold/clients", 60.0
SEEN_NAMES, SEEN_KEYS = 64, 1024  # most client files in SEEN; most keys in _SEEN_AT
_norm_answer = norm_answer  # old name, kept importable

# A merged action keeps the rights of the tool it replaced: session.READS/WRITES and the role
# gate check this permission name (void, split and a quiz batch are writes).
_MERGED = {
    ("keepfold_log", "kind", "void"): "keepfold_void",
    ("keepfold_log", "kind", "spot_check"): "keepfold_void",  # a flip voids a grade
    ("keepfold_find", "kind", "resurface"): "keepfold_resurface",
    # writes the chat log outside the vault, so like prime it opens no session
    ("keepfold_log", "kind", "chat_turn"): "keepfold_prime",
    ("keepfold_write", "op", "forget"): "keepfold_patch",  # a proposal, held for the user's yes
    ("keepfold_reflect", "action", "lint"): "keepfold_lint",
    ("keepfold_reflect", "action", "split"): "keepfold_split",
}


def _action(name: str, kwargs: dict) -> tuple[str, str]:
    """(permission name, label for messages) of a call."""
    for (tool, arg, val), perm in _MERGED.items():
        if name == tool and kwargs.get(arg) == val:
            return perm, f"{name}({arg}={val})"
    if name == "keepfold_grade" and kwargs.get("items") is not None:
        return "keepfold_quiz_result", "keepfold_grade(items=[...])"
    if name == "keepfold_log" and kwargs.get("kind"):
        return name, f"{name}(kind={kwargs['kind']})"
    return name, name


_UIDS = itertools.count(1)
_MISS = object()  # _cached's "no result to replay" marker, since a cached result may be None


class Engine:
    """What every tool needs: the vault and its catalog and index, the gate and the
    call wrapper around each tool, the chat log and the rescans."""

    def __init__(
        self,
        vault: Vault,
        role: str = "owner",
        build: bool | None = True,
        cwd: str | None = None,
        remote_key: str | None = None,
    ):
        if role not in ROLES:
            raise invalid(f"role must be one of {', '.join(ROLES)}.")
        self.vault = vault
        self.role = role
        self.excluded: str | None = None  # build_server(): an `exclude:` folder; every tool refused
        self.private = False  # build_server(): `keepfold mcp --private` (local models only)
        # set only by the Keepfold app (app/server.py), whose every write is the user's own
        # click (Approve, Dismiss, Still true, Retire); never set from tool input
        self._app_clicks = False
        self.tagged = False  # set by keepfold.tags while it writes a //tag the owner typed
        self.over_mcp = False  # a tool call came over MCP: the client's profile applies
        self._uid = next(_UIDS)  # keeps this core's K memo of the index-bound cascade its own
        self._lesson_memo: tuple | None = None  # _withheld_lessons: (store gen, log token), ids
        self._receipt_memo: tuple | None = None  # _receipt_ids: (store gen), ids
        # `cwd`: the folder of the client this core serves (a brain client's, from its preamble);
        # None is this process's own. The taint markers of the client's chats match against it,
        # and against `remote_key` (a `keepfold remote` client's folder key) when it has one.
        self.sessions = session_mod.SessionManager(vault, cwd=cwd, remote_key=remote_key)
        self.session: session_mod.Session | None = None
        self.log = self.sessions.log
        # build the index off the start-up path so the MCP handshake is not kept
        # waiting; tools wait on _ready (build_server's wrapper, or the index property).
        self._index: Index | None = None
        self._index_error: BaseException | None = None
        self._ready = threading.Event()
        self._start_lock = threading.Lock()
        self._catalog_lock = threading.Lock()
        self._scan_seen = -1  # the store's scan_gen this core's view has settled for
        self._build_later = build is None  # build_server's: see start_index
        # build_server's hooks: its threads run in a copy of `_ctx` (its builder's context,
        # so seams.caller), its tool bodies in a worker thread under `_lock`; `home_reads` False:
        # nothing from this computer's home (keepfold_chats, the live chat log, unlearned chats)
        self._ctx: contextvars.Context | None = None
        self._lock: threading.Lock | None = None
        self.home_reads = True
        # The brain's result cache (keepfold.prefetch.Cache); None outside a brain: every
        # call then computes, as before. `_prime_seen`: the last selection exposed this
        # session (visits served); `_prime_stored`: its result is in the cache now
        self.cache = None
        self._prime_seen = self._prime_stored = False
        self._calls = 0  # tool calls answered: the GC freeze comes after the GC_FREEZE_CALL-th
        if build:  # dry_prime builds its own, read-only index
            threading.Thread(target=self._build_index, name="keepfold-index", daemon=True).start()
        # (tool, key, business mode) -> (first result, whether an event holds the key)
        self._done: dict[tuple[str, str, bool], tuple[dict, bool]] = {}
        self._recalls: list[tuple[float, str, list[str]]] = []  # (monotonic, rid, ids) recent
        self._chat: tuple[str, float] | None = None  # the live chat log: (id, monotonic last)
        self._chat_last: dict[str, str] = {}  # live chat id -> its last user turn logged
        self._chat_served: dict[str, set[str]] = {}  # live chat id -> claim ids served
        self._owed = LogOwed()  # a prime's chat_turn log not yet made (keepfold.log_owed)
        self._reset()

    def _thread_ctx(self) -> contextvars.Context | None:
        """A new thread's context: with build_server's hooks a copy of its builder's, else None
        (threading's default)."""
        return self._ctx.copy() if self._ctx is not None else None

    @functools.cached_property
    def catalog(self) -> Catalog:
        """catalog.yaml, parsed at first use (the index build's, or a tool's): not on the
        `initialize` reply's path, where ~500 entries took ~0.6 s. `_call` reloads it. One
        object per core: cached_property takes no lock, so the index thread and a caller asking
        together each built one and the later store won."""
        with self._catalog_lock:
            if "catalog" not in self.__dict__:  # stored here, before the lock lets the next in
                self.__dict__["catalog"] = Catalog.load(self.vault)
            return self.__dict__["catalog"]

    def _build_index(self) -> None:
        try:
            mark = self._rescan_mark()  # taken before the scan: a write during the build rescans
            store = IndexStore.open(self.vault)
            # a finished big store answers as it is, and the scan thread (`_bg_scan`) brings in
            # outside edits; else scan, unless another client's core scanned just now
            scan = not store.resumable_big() and self._scan_due(store, mark)
            self._index = Index(
                self.vault,
                self.catalog,
                planner.current_states(self.vault, local_day(self._now()), self.catalog)[0],
                withhold=self._index_withheld,
                scan=scan,
            )
            if scan:
                store.scanned = (time.monotonic(), mark[:SCAN_MARK])  # the build just scanned
            self._settled = mark  # what this core's view is settled for
            self._bg_scan(store)
        except BaseException as e:  # re-raised on first use, on the caller's thread
            self._index_error = e
        finally:
            self._ready.set()

    def _withheld(self) -> set[str]:
        """Bare ids of the me/ pages this server may not serve, anywhere (index, prime,
        context, as_me): every private me/ page; for a reader also every me/ page not
        shared with work (share.allowed; a missing `share:` means self). For a client whose
        profile limits its scopes, also the me/ pages outside them and the journal and people
        pages unless it has `personal` (access.scope_page, scope_kind)."""
        out = (
            set()
            if self.role == "owner"
            else ({n.id for n in self.vault.iter_notes("me")} - share.allowed(self.vault, "work"))
        )
        # private me/ pages always; plan v9 item 8: and what the client's profile leaves out
        return out | profiles.withheld(self.vault, self._scopes())

    def _scopes(self) -> frozenset[str] | None:
        """The context scopes the owner's profile (keepfold.profiles) gives this MCP client;
        None is everything. In-process callers (the app's clicks, the CLI) are the owner."""
        if not self.over_mcp or self.app_clicks:
            return None
        return profiles.scopes_for(profiles.load(self.vault), self.sessions.client or "")

    def _allow(self):
        """`prime.core`'s section filter for this client's profile; None for every section."""
        scopes = self._scopes()
        return None if scopes is None else (lambda p, h: access.scope_section(scopes, p, h))

    def _index_withheld(self, index: Index | None = None) -> set[str]:
        """What the Index keeps out (find, recall, read and every prime block): `_withheld`,
        and for a profiled client every me/ page, since prime and context serve only its
        scopes' sections of them, and each playbook whose own `scope:` its profile lacks
        (access.scope_own, the Playbooks block's rule). A core-only client gets no page
        at all (fail closed, profiles.DEFAULT's `unknown`). and, for an MCP client, each
        lesson lesson_health.withheld names. `index`: the one asking."""
        out = self._withheld()
        idx = index or self._index
        if idx is not None:
            out |= self._receipt_ids(idx)  # a view of the log, not a memory: never found or primed
        if self.over_mcp and not self.app_clicks and idx is not None:
            out |= self._withheld_lessons(idx)
            out |= trust.pages(self.vault, self.log.view())  # pages an untrusted app wrote
            out |= self._space_held(idx)
        if (scopes := self._scopes()) is not None:
            out |= {p.stem for p in self.vault.note_paths("me")}
            books = getattr(idx, "playbook_scopes", {})
            out |= {i for i, s in books.items() if not access.scope_own(scopes, s)}
        if self._core_only() and idx is not None:
            idx.save = False  # its empty view must not replace the vault's shared snapshot
            out |= set(idx._ids.values())
        return out

    def _stamp_space(self, name: str, kwargs: dict, out: dict) -> None:
        """A page an app limited to some spaces creates is put in the first of its spaces
        (keepfold.spaces.first), so the app can read back what it wrote. Server-side, as
        `source` is: no tool input sets a `space`. A page adopted as it was is left alone."""
        kind, path = kwargs.get("kind"), out.get("path")
        if not (name == "keepfold_add" and path and kind in self.vault.KIND_DIRS):
            return
        if not out.get("adopted"):
            self._put_in_space(kind, Path(path).stem)

    def _put_in_space(self, kind: str, nid: str) -> None:
        """Put the page just created in the first space of the app limited to some spaces that
        made it; nothing for the owner's clicks or an app no rule names."""
        if self._narrowed() and (space := spaces.first(self.vault, self.sessions.client)):
            self.vault.set_space(kind, nid, space)

    def _narrowed(self) -> bool:
        """Is this MCP client narrowed to some spaces (keepfold.spaces)? Never the owner's own
        clicks, and never an app no rule names."""
        return (
            self.over_mcp
            and not self.app_clicks
            and spaces.narrowed(self.vault, self.sessions.client)
        )

    def _space_held(self, idx: Index | None = None) -> frozenset[str]:
        """The pages outside the spaces this client is narrowed to. `idx`: the index asking,
        else this server's (waited for)."""
        if not self._narrowed():
            return frozenset()
        return spaces.withheld(self.vault, (idx or self.index).space_marks, self.sessions.client)

    def _may_read_page(self, rel: str, own=None) -> bool:
        """May this MCP client get the page at `rel` (`own`: its `space:` field) in its spaces?
        For the readers that do not go through the index: a people page, a raw source."""
        return not self._narrowed() or spaces.may_read(self.vault, self.sessions.client, rel, own)

    def _may_read_person(self, pid: str) -> bool:
        """`_may_read_page` for the people page `people/<slug>`."""
        slug = pid[len(people.PREFIX) :]
        rel = self.vault.path_for("person", slug).relative_to(self.vault.root).as_posix()
        return self._may_read_page(rel, self.vault.read("person", slug).fields.get("space"))

    def _withheld_lessons(self, idx: Index) -> frozenset[str]:
        """The playbooks lesson_health.withheld names (hurt outweighs helped, evidence
        forgotten or undone: the rule prime.playbooks serves by), kept out of find, recall, read
        and every prime block for an MCP client; the app's Review (app_clicks) still sees them to
        Keep or Retire. Nothing is deleted: the owner's page stays, and a Keep or an undo brings
        it back. Memoized on the store's gen (a page changed) and the log's token (an event
        added or forgotten), so an unchanged vault and log cost a dict lookup, not a fold."""
        books = idx.playbook_scopes  # every playbook id the store holds, hidden ones too
        if not books:
            return frozenset()
        view = self.log.view()
        key = (id(idx._store), idx._store.gen, view.token)  # gen restarts with a new store
        if self._lesson_memo is not None and self._lesson_memo[0] == key:
            return self._lesson_memo[1]
        got = frozenset(
            lesson_health.withheld(
                self.vault, view.events, "", set(books), lesson_health.cached(view)
            )
        )
        self._lesson_memo = (key, got)
        return got

    def _receipt_ids(self, idx: Index) -> frozenset[str]:
        """The session receipts the store holds (`session_model.is_receipt_id`): "Session s_..." and
        the pages the session changed, which add nothing to the pages they list. Memoized on the
        store's gen, so an unchanged vault costs a compare. The pages stay on disk, in the log."""
        key = (id(idx._store), idx._store.gen)
        if self._receipt_memo is None or self._receipt_memo[0] != key:
            rows = idx._store.rows() if idx._ok() else {}  # no Path maps (cold1m)
            ids = frozenset(i for i in rows if session_model.is_receipt_id(i))
            self._receipt_memo = (key, ids)
        return self._receipt_memo[1]

    def _core_only(self) -> bool:
        """This client's profile holds no scope but `core` (an app no profile names)."""
        scopes = self._scopes()
        return scopes is not None and scopes <= {"core"}

    def start_index(self) -> None:
        """build_server's core (build=None): start the index build once, at the first message
        after `initialize` or the first wait for the index. Started with the server, the build
        shared the GIL with the handshake and slowed the `initialize` reply by about a third."""
        with self._start_lock:
            if self._build_later:
                self._build_later = False
                threading.Thread(
                    target=self._build_index,
                    name="keepfold-index",
                    daemon=True,
                    context=self._thread_ctx(),
                ).start()

    @property
    def index(self) -> Index:
        self.start_index()
        self._ready.wait()
        if self._index is None:
            raise self._index_error or RuntimeError("the index build failed")
        return self._index

    @property
    def app_clicks(self) -> bool:
        return self._app_clicks

    @app_clicks.setter
    def app_clicks(self, on: bool) -> None:
        self._app_clicks = on
        self.sessions.receipts = not on  # the owner's own click is no chat: no session receipt

    def _reset(self) -> None:
        self.pending: set[str] = set()  # ask ids of this session not graded yet
        self.bisect: Bisect | None = None  # `study.bisect`: the failed item being narrowed
        self.bisect_seen: tuple[str, dict, str] | None = None  # the last grade it ran for
        self.taught: dict[str, str] = {}  # concept -> title, taught and not re-tested
        self.new_mistakes: list[str] = []
        self.touched: set[str] = set()  # pages a `touch` log named in this session
        self.asked_confidence = False  # a batch without confidence was nudged once
        self.proposed: list[str] = []  # this session's about-me proposals, as inbox text

    # ---- plumbing -------------------------------------------------------------

    def _call(self, name: str, fn, kwargs: dict) -> dict:
        token = MCP_CALL.set(kwargs.get("ctx") is not None)
        try:
            with callgate.running(), retrieval.as_role(self.role):  # the background loops rest
                out = self._call_in(name, fn, kwargs)
                self._stamp_space(name, kwargs, out)
        finally:
            MCP_CALL.reset(token)
        self._calls += 1
        index = self._index  # None on a server that refuses every tool
        if (
            self._calls == GC_FREEZE_CALL
            and index is not None
            and len(index._notes) >= GC_FREEZE_PAGES
        ):
            gc.collect()
            gc.freeze()
        return out

    def _call_in(self, name: str, fn, kwargs: dict) -> dict:
        ctx = kwargs.pop("ctx", None)
        self._note_caller(name, ctx)
        if _code_changed():  # run no tool on mixed old and new modules
            return dict(RESTART_ERROR)
        perm, label = _action(name, kwargs)
        if refused := self._refusal(name, kwargs, perm, label):
            return refused
        key = kwargs.get("key")
        # a result kept from before the vault was marked for a team must not skip the read gate
        done = (perm, key, seams.business_mode(self.vault.root))
        if (cached := self._cached(done, key)) is not _MISS:
            return cached
        try:
            if name != "keepfold_start":
                self._bind_session(perm, label)
            self.catalog = Catalog.load(self.vault)
            marked = self._is_keyed_write(name, kwargs, key)
            if marked and key is not None and (replay := self._keyed(key, label)) is not None:
                return replay
            out = fn(**kwargs)
            if marked and key is not None and "error" not in out:  # the key outlives a restart
                self._record_keyed(label, out, key)
            self._expose_and_lease(name, kwargs)
        except VaultError as e:
            return self._vault_error(e)
        except ImportError, AttributeError, NameError:
            if _code_changed(fresh=True):  # the code changed inside the 5 s scan window
                return dict(RESTART_ERROR)
            raise
        out = self._notices(name, out)
        self._remember(done, key, out)
        return out

    def _cached(self, done: tuple, key: str | None):
        """This process's result for the same call and key, or _MISS when it must run again."""
        if key is not None and done in self._done:
            out, logged = self._done[done]
            if not logged or self._logged(key):  # verdict #17: `keepfold undo` removed it
                return out
        return _MISS

    def _remember(self, done: tuple, key: str | None, out: dict) -> None:
        """Keeps a keyed call's result for a repeat in this process."""
        if key is not None:
            self._done[done] = (out, self._logged(key))

    def _note_caller(self, name: str, ctx) -> None:
        """Records the caller: whether it came over MCP, a log call, and the client's name."""
        self.over_mcp = self.over_mcp or ctx is not None
        if name == "keepfold_log":
            self._owed.logged()
        if client := client_name(ctx):  # the app's own name is never one a client can take
            self.sessions.client = f"mcp:{client}" if client == levels.APP_CLIENT else client
        if self.sessions.client:
            self._seen(self.sessions.client)

    def _refusal(self, name: str, kwargs: dict, perm: str, label: str) -> dict | None:
        """The first refusal for this call (roles, harvest, trust), or None to run it."""
        return (
            self._gate(name, kwargs)
            or self._private_person_gate(name, kwargs)
            or self._harvest_gate(name, kwargs, label)
            or self._untrusted_gate(perm)
        )

    def _bind_session(self, perm: str, label: str) -> None:
        """Attaches the call to its session; a closed or new ambient session resets the state."""
        s = self.sessions.require(perm.removeprefix("keepfold_"), label)
        if s is not self.session:  # closed, or a new ambient session opened
            self._reset()
        self.session = s

    @property
    def live_session(self) -> session_mod.Session:
        """The session this call runs in: `_bind_session` set it before any tool body runs."""
        if self.session is None:  # never: the call wrapper binds first
            raise RuntimeError("no session is bound to this call")
        return self.session

    @staticmethod
    def _is_keyed_write(name: str, kwargs: dict, key: str | None) -> bool:
        """A file-writing call sent with a `key`: a repeat of that key returns the first result."""
        return key is not None and (
            name in ("keepfold_patch", "keepfold_add")
            or (name == "keepfold_log" and kwargs.get("kind") in FILE_LOG_KINDS)
        )

    def _record_keyed(self, label: str, out: dict, key: str) -> None:
        """Logs `key` with the written id or path, so a replay after a restart finds it."""
        self._append(
            "change",
            {
                "payload": {
                    "note": "keyed",
                    "tool": label,
                    **{k: out[k] for k in ("id", "path") if isinstance(out.get(k), str)},
                }
            },
            key,
        )

    def _expose_and_lease(self, name: str, kwargs: dict) -> None:
        """A capture brings external text in, so its session is exposed; every call leases it."""
        if (name, kwargs.get("kind")) == ("keepfold_log", "capture") or (
            name == "keepfold_add" and kwargs.get("raw_text")
        ):
            self.sessions.expose()
        self.sessions.lease()  # #53: another process's close leaves this session's files

    def _vault_error(self, e: VaultError) -> dict:
        """The result of a failed vault call: its code and message, hints, and the next step."""
        out = {"error": e.code, "message": str(e)}
        if e.code == "unknown_concept":  # where a new concept can go (dogfood r4 #10)
            out["message"] += " " + self.catalog.area_hint()
        if e.did_you_mean:
            out["did_you_mean"] = list(e.did_you_mean)
        out["next"] = ERROR_NEXT.get(e.code, "Fix the call as the message says and retry.")
        return out

    def _notices(self, name: str, out: dict) -> dict:
        """Puts the too-new vault notice first, then the owed-log reminder, on a dict result."""
        if (
            isinstance(out, dict)
            and (st := vault_format.state(self.vault.root)).status == "too_new"
        ):  # the too-new notice goes before any notice of the tool's own
            out["notice"] = " ".join(
                filter(None, (st.detail, ERROR_NEXT["vault_too_new"], out.get("notice")))
            )
        if isinstance(out, dict):
            out = self._owed.remind(name, out)
        return out

    def _logged(self, key: str) -> bool:
        """Does an event hold `key`, or the first of a quiz batch's `<key>:1`, `<key>:2`…?"""
        return self.log.has_key(key) or self.log.has_key(f"{key}:1")

    def _keyed(self, key: str, label: str) -> dict | None:
        """The result of a file-writing call whose `key` an earlier process already logged
        (its `keyed` change event), else None. Checked under the vault lock; two processes
        sending the same key at the same moment can still both write (retries come in turn)."""
        with self.vault.lock():
            ev = self.log._key_map().get(key)
        p = ev.get("payload") if ev and ev.get("kind") == "change" else None
        if not isinstance(p, dict) or p.get("note") != "keyed" or p.get("tool") != label:
            return None
        said = "Already done (same key): nothing was written again."
        if label.startswith("keepfold_log"):
            out = {"recorded": 0, "display_line": said}
        elif label == "keepfold_patch":
            out = {"changed": False, "summary": said}
        else:
            out = {}
        return {
            **out,
            **{k: p[k] for k in ("id", "path") if k in p},
            "duplicate": True,
            "next": self._next(MORE_NEXT),
        }

    def _untrusted_gate(self, perm: str) -> dict | None:
        """The refusal of a write from an app the owner stopped trusting (keepfold.trust); reads
        and the app's own clicks go through."""
        blocked = (
            self.over_mcp
            and not self.app_clicks
            and perm.removeprefix("keepfold_") in session_mod.WRITES
            and trust.blocked(self.vault, self.sessions.client)
        )
        return trust.refusal(self.sessions.client) if blocked else None

    def _gate(self, name: str, kwargs: dict) -> dict | None:
        """Roles and the kill switch: a refusal result, or None to run the tool."""
        perm, what = _action(name, kwargs)
        if self.excluded:  # an excluded folder gets nothing personal, reads included
            return {
                "error": "role_refused",
                "message": f"Keepfold is off here: the folder "
                f"{self.excluded} is excluded in ~/.keepfold/config.yaml, so {what} is "
                "refused.",
                "next": "Excluded folder: do not call Keepfold tools here; the "
                "user lifts it with `keepfold exclude remove <path>`.",
            }
        if name == "keepfold_chats" and not self.home_reads:
            return {
                "error": "role_refused",
                "message": "This Keepfold server does not read "
                "past chats from this computer, so keepfold_chats is refused.",
                "next": "Do not retry; past chats are read from the user's own Keepfold.",
            }
        if share.killed(self.vault) and (self.role != "owner" or name == "keepfold_as_me"):
            return {
                "error": "killed",
                "message": "The kill switch is on: Keepfold does not act "
                "as the user"
                + (" and this server's role is off" if self.role != "owner" else "")
                + ".",
                "next": KILLED_NEXT,
            }
        if (
            name in PERSONAL_TOOLS
            or (name == "keepfold_read" and str(kwargs.get("id", "")).startswith(people.PREFIX))
        ) and not access.scope_kind(
            self._scopes(), "journal"
        ):  # plan v9 item 8: personal pages, whole chats
            return {
                "error": "role_refused",
                "message": f"The user's profile for this app "
                f"does not share personal pages with it, so {what} is refused.",
                "next": "Do not retry; the user can change it in the Keepfold app under "
                "Connect AI apps → Agent profiles.",
            }
        if self.role == "owner":
            return None
        # the reflect pack is the owner's self-review (claims, portrait, inbox about-me lines,
        # split proposals it writes), so no share tier can scope it: owner only
        # other projects' transcripts and people pages are the owner's alone, in every role
        if (
            perm in READ_TOOLS
            and perm != "keepfold_reflect"
            and name != "keepfold_chats"
            and not (
                name == "keepfold_read" and str(kwargs.get("id", "")).startswith(people.PREFIX)
            )
        ):
            return None
        return {
            "error": "role_refused",
            "message": f"This Keepfold server runs in the "
            f"{self.role} role, which may not use {what}.",
            "next": f"Role {self.role}: do not retry; ask the user to do this in their own "
            "Keepfold chat.",
        }

    def _private_person_gate(self, name: str, kwargs: dict) -> dict | None:
        """No AI app gets a private people page, whatever its profile scopes: read and as_me
        (audience) answer as for a page that does not exist. The app's clicks, the CLI and
        `keepfold mcp --private` (local models) are not AI apps here. Find, recall, context and
        prime never hold one (the index leaves private pages out); patch only writes what the
        app sends and returns no page text."""
        if not self.over_mcp or self.app_clicks or self.private:
            return None
        arg = {"keepfold_read": "id", "keepfold_as_me": "audience"}.get(name)
        pid = kwargs.get(arg) if arg else None
        if not people.is_private_page(self.vault, pid):
            return None
        msg = {  # the very words each tool uses for a page that is not there
            "keepfold_read": f"No people page '{pid}'.",
            "keepfold_as_me": f"No people page '{pid}'; add it with "
            "keepfold_add(kind='person') or use a tag such as professor.",
        }[name]
        return self._vault_error(VaultError("unknown_id", msg))

    def _harvest_gate(self, name: str, kwargs: dict, label: str) -> dict | None:
        """While a harvest has served chats (sessions.harvesting): no learning evidence, since
        an old chat tested nothing today, and no people pages. A refusal writes nothing."""
        if self.sessions.harvesting and (
            name in ("keepfold_ask", "keepfold_grade")
            or (name == "keepfold_log" and kwargs.get("kind") in HARVEST_NO_LOG)
            or (name == "keepfold_add" and kwargs.get("kind") == "person")
            or (name == "keepfold_patch" and str(kwargs.get("id", "")).startswith(people.PREFIX))
        ):
            return {
                "error": "harvesting",
                "message": f"{label} is refused while harvesting imported chats.",
                "next": ERROR_NEXT["harvesting"],
            }
        return None

    def _access(self, kind: str, task=None, audience=None) -> dict:
        """Access log: one server-written `access` event per act-as-me read (`kind`
        as_me); never accepted as tool input."""
        s = self.session
        pl = {
            "kind": "access",
            "access": kind,
            "task": render.plain(task or "", 120),
            "audience": render.plain(audience or "", 80),
        }
        return self.log.append(
            session=s.id if s else "cli",
            kind="log",
            source="tutor",
            mode=s.mode if s else None,
            fields={"payload": pl},
            grader={"client": self.sessions.client or "unknown", "model": s.model if s else None},
            now=self._now(),
        )

    def _now(self) -> datetime:
        return self.sessions._now()

    def _seen(self, client: str) -> None:
        """The last time each client called, for `keepfold doctor`: one file per client under
        SEEN (the client's name; its mtime is the call), rewritten at most once a minute."""
        now, key = time.monotonic(), (str(self.vault.root), client)
        if now - _SEEN_AT.get(key, -SEEN_EVERY) < SEEN_EVERY:  # any core of this process
            return
        if len(_SEEN_AT) > SEEN_KEYS:  # a self-reported name must not grow this without bound
            _SEEN_AT.clear()
        _SEEN_AT[key] = now
        path = self.vault.root / SEEN / f"{slugify(client)[:60] or 'x'}.txt"
        try:
            if (
                not path.exists()
                and path.parent.is_dir()
                and sum(1 for _ in path.parent.iterdir()) >= SEEN_NAMES
            ):
                return  # a new name past the cap writes nothing; names already there keep updating
            self.vault.write_text(path, render.plain(client, 100) + "\n")
        except OSError, VaultError:  # a busy vault only delays the mark
            _SEEN_AT.pop(key, None)

    def _chat_log(self, user: str, gist: str = "", chat=None, new: bool = False) -> str | None:
        """Log one user turn (and `gist`, the answer before it) in this chat's live log
        (chats.log_live, outside the vault; chat_import makes the page). Only the owner's Claude
        apps that keep no transcript Keepfold reads (not Claude Code). The chat is `chat` when it
        names a live log, else this server's current one unless `new` or idle CHAT_IDLE, else a
        new one (the Chat tab runs one server for every chat, so a full prime starts each).
        Returns the chat id, or None when nothing is logged."""
        client = (self.sessions.client or "").lower()
        if (
            self.role != "owner"
            or not self.home_reads
            or "claude" not in client
            or "claude-code" in client
        ):
            return None
        now = time.monotonic()
        if (
            isinstance(chat, str)
            and chats.LIVE_ID.fullmatch(chat)
            and (chats.export_root() / chats.LIVE / f"{chat}.jsonl").is_file()
        ):
            cid = chat
        elif self._chat and not new and now - self._chat[1] < CHAT_IDLE:
            cid = self._chat[0]
        else:
            from ulid import ULID  # lazy, as in events: its import is slow

            cid = str(ULID.from_datetime(self._now()))
        user = user.strip()[:PRIME_PROMPT]
        if self._chat_last.get(cid) != user:  # a retried call logs nothing twice
            gist = " ".join(gist.split())[:GIST_CHARS]
            chats.log_live(cid, [("assistant", gist), ("user", user)], self._now(), self.vault)
        self._chat, self._chat_last[cid] = (cid, now), user
        return cid

    def _append(
        self,
        kind: str,
        fields: dict,
        key: str | None = None,
        predicted_p: float | None = None,
        source: str = "tutor",
    ) -> dict:
        s = self.live_session
        return self.log.append(
            session=s.id,
            kind=kind,
            source=source,
            mode=s.mode,
            fields=fields,
            key=key,
            predicted_p=predicted_p,
            grader=self._grader(),
            now=self._now(),
        )

    def _grader(self) -> dict:
        return {"client": self.sessions.client or "unknown", "model": self.live_session.model}

    def _next(self, default: str) -> str:
        if self._core_only():
            return f"{CORE_ONLY_NEXT} {default}"
        if self.pending:
            return f"{len(self.pending)} asked but not graded — grade them before moving on."
        if self.taught:
            return f"Re-test {next(iter(self.taught.values()))} before new material."
        if self.session is not None and self.session.mode == "ambient":
            return default.replace(MORE_NEXT, "Continue.")  # it closes by itself (INSTRUCTIONS)
        return default

    def _title(self, cid: str) -> str:
        e = self.catalog.entries.get(cid)
        return e.title if e else cid

    def _shown(self, cid: str) -> str:
        """`_title` for a line a tool serves: `render.esc`, framed if it reads as an order."""
        t = self._title(cid)
        return served_title(cid, t, shown=render.esc(t))

    def _hidden(self) -> set[str]:
        """This client's scoped view (the access gate, viewer "mcp"): the ids it may not see.
        Private subjects and what sits under them, private mistakes and mistakes about them
        (planner.hidden), the me/ pages this role withholds and the pages outside its spaces."""
        return planner.hidden(self.vault, self.catalog) | self._withheld() | self._space_held()

    def _sees(self, id: str, hide: set[str] | None = None) -> bool:
        """May this MCP client see the study item `id` (a concept, area, domain or mistake)?
        `hide`: `_hidden()`, when the caller already has it."""
        hide = self._hidden() if hide is None else hide
        return access.may_see("mcp", access.audience_of_study([id], hide), "study")

    def _concept(self, name: str, hide: set[str] | None = None) -> str:
        """The concept id `name` names; one this client may not see fails exactly like an
        unknown name (no existence oracle, no title echo)."""
        return self.catalog.resolve(name, skip=self._hidden() if hide is None else hide)

    def _problem(self, id: str) -> str:
        self.vault.read("problem", id)  # unknown_id with a hint
        return f"problem:{id}"

    def _ask_event(self, item_id: str) -> dict:
        evs = live(self.log.iter_events())
        for ev in evs:
            # an ask on a concept this client may not see is answered as if it never existed
            if (
                ev["id"] == item_id
                and ev.get("kind") == "ask"
                and self._sees(str(ev.get("object", "")).partition(":")[2])
            ):
                if any(g.get("kind") == "grade" and g.get("ref") == item_id for g in evs):
                    raise invalid("That item is already graded; void it first to regrade.")
                return ev
        raise VaultError(  # a private concept's ask reads the same: no existence oracle
            "ask_first",
            f"No live ask '{item_id}'. Ask the question first (keepfold_ask), then grade it "
            "with the item_id it returns; or pass concept and question.",
        )

    def _fold(self, events: list[dict]) -> dict:
        return levels.fold(events, local_day(self._now()), self._pc, self._exam)[0]

    def _phase_paths(self) -> dict:
        """Track id -> (path, phase number) for the plan lists (planner.phase_paths)."""
        return planner.phase_paths(
            self.vault, self.catalog, date.fromisoformat(local_day(self._now()))
        )

    def _events(self) -> list[dict]:
        self._pc = levels.problem_concepts(self.vault)
        self._exam = planner.exam_concepts(self.vault, self.catalog, local_day(self._now()))
        return list(self.log.iter_events())

    @staticmethod
    def _state(states: Mapping[str, Any], cid: str) -> str:
        st = states.get(cid)
        return st.state if st else "not_started"

    def _line(self, cid: str, state: str) -> str:
        return f"{levels.GLYPH[state]} {self._shown(cid)}: {levels.LABEL[state]}"

    def _item_fields(
        self, *, concept, question, item_type=None, problem=None, also=None, hide=None
    ) -> dict:
        hide = self._hidden() if hide is None else hide
        fields = {"object": f"concept:{self._concept(concept, hide)}", "question": question}
        if item_type is not None:
            fields["item_type"] = item_type
        if problem:
            fields["problem"] = self._problem(problem)
        if also:
            fields["also"] = [f"concept:{self._concept(c, hide)}" for c in also]
        return fields

    def _graded(
        self, fields: dict, answer: str, verdict: str | None, answer_key: str | None
    ) -> bool:
        """Server grading: a normalised answer_key match counts as correct
        (a differing model verdict is kept as model_verdict); a mismatch never overrides the
        model's verdict. True when the model passed an answer its key does not match: the fold
        counts it partial until the owner's click keeps it, so the reply must say so."""
        matched = answer_key is not None and key_matches(answer_key, answer)
        if matched:
            if verdict is not None and verdict != "correct":
                fields["model_verdict"] = verdict
            verdict = "correct"
        if verdict not in VERDICTS:
            raise invalid(
                "verdict (correct, partial or wrong) is required for an item without an answer_key."
            )
        fields["verdict"] = verdict
        return verdict == "correct" and answer_key is not None and not matched

    # ---- helpers two or more tool groups share ----------------------------

    def _raw(self, rel: str) -> str:
        # `me/<page>.md` is a page of the vault's layout (1-me/ in the rooms one)
        p = self.vault.path_for("me", rel[3:-3]) if rel.startswith("me/") else self.vault.root / rel
        return p.read_bytes().decode("utf-8") if p.is_file() else ""

    def _rescan_mark(self) -> tuple:
        """What makes a rescan due at once: a page written through this process, another
        client or a changed profile (what `withhold` keeps out); only outside edits of pages
        wait for RESCAN_S."""
        try:
            prof = (self.vault.root / profiles.PATH).stat().st_mtime_ns
        except OSError:
            prof = None
        return (
            self.vault.changes(),
            prof,
            taint.local_model_only(),
            self.over_mcp,
            self.app_clicks,
            self.sessions.client,
        )

    def _refresh_index(self, scan: bool = True) -> None:
        """Bring this core's view level with the store. `scan` False (a prefetched answer):
        no stat scan of the page files, though one is due; the next call that scans finds what an
        outside editor changed."""
        self.index.catalog = self.catalog
        self.index.day = local_day(self._now())
        # Kept while nothing this process wrote moved and RESCAN_S has not passed
        self.index.states = planner.current_states(
            self.vault,
            self.index.day,
            self.catalog,
            keep=((self.vault.changes(), events_appended()), RESCAN_S),
        )[0]
        mark = self._rescan_mark()
        store = self.index._store
        if self._bg_scan(store):  # a thread scans for outside edits: a call never does
            if getattr(self, "_settled", None) != mark or self._scan_seen != store.scan_gen:
                self.index.refresh(scan=False)  # own writes, other processes, what the view hides
            self._scan_seen = store.scan_gen
        elif scan and self._scan_due(store, mark):
            self.index.refresh()
            store.scanned = (time.monotonic(), mark[:SCAN_MARK])
        elif getattr(self, "_settled", None) != mark:  # no scan, but what this core's view
            self.index.refresh(scan=False)  # hides (its client, role, the profile) has changed
        self._settled = mark

    def _bg_scan(self, store: IndexStore) -> bool:
        """A store of IndexStore.BG_SCAN_PAGES open pages or more is scanned for outside
        edits by a thread of its own (one per store, every RESCAN_S or ten times the last scan's
        time at least), never by a tool call, so an outside edit shows after the next scan, not
        within RESCAN_S. Starts the thread; True while it runs. A smaller store keeps the scan
        on the call (`_scan_due`)."""
        if store.scanning() or store.big():
            store.catalog = self.catalog  # what the thread's reads of hidden pages use
            store.start_scanner(RESCAN_S, self._thread_ctx())  # a no-op while it runs
        return store.scanning()

    @staticmethod
    def _scan_due(store: IndexStore, mark: tuple) -> bool:
        """Is a stat scan of the page files due? Not when the shared store was scanned less than
        RESCAN_S ago, by this core or another client's, under the same first SCAN_MARK parts of
        `_rescan_mark` (a write through this process, the profile file, the local-model flag).
        The rest of the mark is the view's own: a client, a role or a profile changes what the
        view hides, not what is on disk."""
        last = store.scanned
        return not (
            last is not None
            and last[1] == mark[:SCAN_MARK]
            and time.monotonic() - last[0] < RESCAN_S
        )

    def _quiet(self) -> dict[str, float]:
        """Recall weights of harvested chats and their folded copies (harvest.quiet)."""
        from keepfold import harvest

        return harvest.cached_quiet(self.log.view())

    def _raw_path(self, rel: str):
        """A path under raw/, refused if it resolves anywhere else."""
        p = self.vault._contained(self.vault.root / rel)
        if not rel.startswith("raw/") or not p.is_relative_to(self.vault.root / "raw"):
            raise VaultError("invalid_id", "The path must stay inside raw/.")
        return p
