"""The app object: its state (token, jobs, locks, route tables) and the handlers that are not in
a route mixin (the Private switch, snapshot and picture export, opening a note). The route
mixins in `keepfold.app.routes` add the rest."""

from __future__ import annotations

import hmac
import html
import re
import secrets
import threading
import time
from operator import attrgetter
from pathlib import Path

from keepfold import i18n, vault_format
from keepfold.app import exports
from keepfold.app.routes._common import (
    _checkout,
)
from keepfold.app.routes.activity import ActivityRoutes
from keepfold.app.routes.chat import ChatRoutes
from keepfold.app.routes.devices import DevicesRoutes
from keepfold.app.routes.egress import EgressRoutes
from keepfold.app.routes.forget import ForgetRoutes
from keepfold.app.routes.home import HomeRoutes
from keepfold.app.routes.imports import ImportsRoutes
from keepfold.app.routes.lang import LangRoutes
from keepfold.app.routes.night import NightRoutes
from keepfold.app.routes.phone import PhoneRoutes
from keepfold.app.routes.playbooks import PlaybooksRoutes
from keepfold.app.routes.receipts import ReceiptsRoutes
from keepfold.app.routes.review import ReviewRoutes
from keepfold.app.routes.routines import RoutinesRoutes
from keepfold.app.routes.setup import SetupRoutes
from keepfold.app.routes.study import StudyRoutes
from keepfold.app.routes.system import SystemRoutes
from keepfold.app.routes.xray import XrayRoutes
from keepfold.secret_rules import log_where

from . import opener
from .jobs import Jobs
from .opener import _open_note, _open_path
from .routing import GET_ROUTES, POST_ROUTES
from .web import PICTURE_MAX, snapshot_name

__all__ = (
    "PRIVATE_S",
    "PIGGYBACK",
    "READ_ONLY",
    "NONCE_TTL_S",
    "NONCE_MAX",
    "App",
)


PRIVATE_S = 30 * 60  # the Private switch relocks after 30 minutes with no private item in use
PIGGYBACK = True  # a fact-harvest pass after each Chat turn (tests turn it off: conftest)
NONCE_TTL_S = 15  # a launch nonce (`?o=`) is good this long
NONCE_MAX = 4  # launch nonces outstanding at once
# the banner on a vault this Keepfold must not change (fixed text, no note text)
READ_ONLY = {
    "too_new": "This notes folder was made by a newer Keepfold. It is read-only here "
    "until you update.",
    "unreadable": "Keepfold can't read this notes folder's format file, so it won't "
    "change your notes. Run keepfold doctor.",
    "safe": vault_format.SAFE_TEXT,
}


def _bind_routes(app: App, table: dict[str, str | None]) -> dict:
    """{path: the bound method `table` names for it}; a path with no name stays None."""
    return {path: None if name is None else attrgetter(name)(app) for path, name in table.items()}


class App(
    HomeRoutes,
    ReviewRoutes,
    ForgetRoutes,
    XrayRoutes,
    ChatRoutes,
    SetupRoutes,
    ImportsRoutes,
    SystemRoutes,
    NightRoutes,
    ActivityRoutes,
    EgressRoutes,
    PlaybooksRoutes,
    ReceiptsRoutes,
    LangRoutes,
    StudyRoutes,
    RoutinesRoutes,
    DevicesRoutes,
    PhoneRoutes,
):
    """One running Keepfold app: the vault it serves, its token, jobs, locks and route tables.
    The route mixins add the handlers; the ones here are not tied to a page."""

    def __init__(self, root: Path | None):
        self.root = Path(root).resolve() if root else None
        # two keys per launch: the wake token goes to app.json (it finds and wakes this app, no
        # more); the session token stays in this process and opens everything else
        self.wake_token = secrets.token_urlsafe(32)
        self.session_token = secrets.token_urlsafe(32)
        self.nonces: dict[str, float] = {}  # single-use launch nonce -> its expiry (monotonic)
        self.nonce_lock = threading.Lock()
        self.port = 0
        self.jobs = Jobs()
        self.scanned: dict = {}  # source key -> the last scan's counts
        self.uploads: dict[str, Path] = {}  # upload id -> its file under ~/.keepfold/tmp
        self.chatting = threading.Lock()  # one chat answer at a time, beside any job
        self.piggy = threading.Lock()  # one fact-harvest piggyback after a Chat turn at once
        self.echo = print  # `start` sets its own: the background passes' log lines
        from keepfold import askfile

        self.files = askfile.Store()  # files attached in Chat, in memory only
        self.last = time.monotonic()
        self.stop = threading.Event()
        self.finished = False  # `finish` ran
        self.desktop = None  # desktop.Desktop (window and tray) in the desktop app, else None
        self.private_until = 0.0  # the Private switch: ?private=1 applies until this monotonic
        self.private_refused_until = 0.0  # a Chat reply's refused Hello prompt holds till then
        self.update_ready: dict | None = None  # a newer release, prepared by the quiet check
        self.homes = (threading.Lock(), {})  # vault root -> its HomeCache
        # X-ray's dry runs and compares: one read-only Index, one request at a time (_dry_index)
        self.dry, self.dry_index, self.dry_used = threading.Lock(), None, 0.0
        self.warming: threading.Thread | None = None  # `warm_status`'s thread
        self.core = None  # (vault root, tools.keepfold.Keepfold) for the Review's clicks
        self.reviewing = threading.Lock()  # one Review click at a time
        self.memo: dict = {}  # reads kept while their inputs hold (`review_view`); a POST clears it
        self.get = _bind_routes(self, GET_ROUTES)
        self.post = _bind_routes(self, POST_ROUTES)
        self._add_mixin_routes()

    def _add_mixin_routes(self) -> None:
        """Routes a mixin declares in a `GET` or `POST` table ({path: method name}) instead of
        in `routing`; a path that is already routed (there or in another mixin) is a bug."""
        for cls in type(self).__mro__:
            for table, name in ((self.get, "GET"), (self.post, "POST")):
                for path, method in vars(cls).get(name, {}).items():
                    if path in table:
                        raise RuntimeError(f"{name} {path} is routed twice ({cls.__name__})")
                    table[path] = getattr(self, method)

    @property
    def token(self) -> str:
        """The session token under its old in-process name (the window, the tests)."""
        return self.session_token

    def mint_nonce(self) -> str:
        """A single-use launch nonce for one browser navigation (`?o=`): good NONCE_TTL_S
        seconds, at most NONCE_MAX outstanding (the oldest goes first). Never sent in a reply."""
        n = secrets.token_urlsafe(24)
        now = time.monotonic()
        with self.nonce_lock:
            self.nonces = {k: e for k, e in self.nonces.items() if e > now}
            while len(self.nonces) >= NONCE_MAX:
                del self.nonces[next(iter(self.nonces))]
            self.nonces[n] = now + NONCE_TTL_S
        return n

    def take_nonce(self, given: str) -> bool:
        """Whether `given` is a live launch nonce; it is used up either way a match is made."""
        now = time.monotonic()
        with self.nonce_lock:
            hit = None
            for k, e in self.nonces.items():  # no early exit: every nonce is compared
                if hmac.compare_digest(k.encode(), given.encode()) and e > now:
                    hit = k
            self.nonces = {k: e for k, e in self.nonces.items() if e > now and k != hit}
        return hit is not None

    def window_open_browser(self, body: dict) -> dict:
        """A second launch of the browser app: this app opens its own page in the browser. The
        single-use link (`?o=`) is made and opened here and is in no reply. `read`: a page id,
        opened as `#read=<id>`."""
        from . import lifecycle

        url, pid = lifecycle.start_url(self), lifecycle.page_id(body)
        self.open_in_browser(lifecycle.page_link(url, pid) if pid else url)
        return {"opened": True}

    def open_in_browser(self, url: str) -> None:
        """Open `url` (a link of this app, as start_url makes it) in the browser with its `?t=`
        session key swapped for a single-use launch nonce: the key never reaches the browser's
        history, session files or command line."""
        from . import lifecycle

        opener._open(lifecycle.nonce_link(self, url))

    def touch(self) -> None:
        """Note a request: the idle stop counts from the last one."""
        self.last = time.monotonic()

    def need_root(self) -> Path:
        """The vault folder; ValueError while no notes folder is set up."""
        if self.root is None or not (self.root / ".keepfold").is_dir():
            raise ValueError("Set up a notes folder first (Setup, step 1).")
        return self.root

    def read_only(self) -> str:
        """The banner text while the vault refuses writes (too new, unreadable stamp), else ""."""
        from keepfold import vault_format

        return READ_ONLY.get(vault_format.state(self.root).status, "") if self.root else ""

    def banner(self) -> bytes:
        """The read-only notice the pages show, as HTML (empty while the vault is writable)."""
        text = self.read_only()
        return (
            (
                f'<p class="readonly" role="status">{html.escape(i18n.t(text), quote=False)}</p>'
            ).encode()
            if text
            else b""
        )

    def entry(self) -> dict | None:
        """The MCP server entry AI apps get for this vault; None before a vault exists."""
        if self.root is None or not (self.root / ".keepfold").is_dir():
            return None
        from keepfold import clients

        return clients.server_entry(clients.mcp_command(), self.root)

    def _vault(self):
        from keepfold.vault import Vault

        return Vault(self.need_root())

    def kept(self, name: str, build, *extra):
        """`build()`, kept in memory under `name` while its inputs hold: the home's version (the
        listings of events, pages, catalog and inbox), the Keepfold day, the files that Review
        and the packs read besides those (X-ray's calls and settings, the guard baseline, the
        format stamp), and `extra`. Every POST clears it (`memo`). For a read that folds the
        whole log: seconds on a big vault, asked again at every visit. The answer is shared:
        read it, never change it."""
        from keepfold import vault_format, xray
        from keepfold.claims import stat_key
        from keepfold.review import guarded

        root = self.need_root()
        beside = (xray.RING, xray.SETTINGS, guarded.GUARD_FILE, vault_format.STAMP)
        key = (root, self._home().version(), self._today(), *(stat_key(root / f) for f in beside))
        key += extra  # the key is made before the build: a write during it shows next time
        if (hit := self.memo.get(name)) is None or hit[0] != key:
            self.memo[name] = key, build()
        return self.memo[name][1]

    def unlock(self, body: dict) -> dict:
        """The Private switch: Windows asks the user to verify (Windows Hello); private items
        then show until the switch is pressed again, Windows locks or sleeps, Keepfold restarts or
        PRIVATE_S pass with no private item in use (`renew_private`)."""
        from keepfold.app import hello

        ok, why = hello.verify()
        if ok:
            self.private_until = time.monotonic() + PRIVATE_S
            self.private_refused_until = 0.0  # the pass is given: no refusal holds
        return {"unlocked": ok, "message": why}

    def renew_private(self) -> bool:
        """A private item is in use: while the switch is open, push its end PRIVATE_S out.
        True while open."""
        if not self.private_unlocked:
            return False
        self.private_until = time.monotonic() + PRIVATE_S
        return True

    def refuse_private(self) -> None:
        """A Chat reply's Hello prompt was refused: replies stop asking for PRIVATE_S."""
        self.private_refused_until = time.monotonic() + PRIVATE_S

    @staticmethod
    def _today() -> str:
        from datetime import UTC, datetime

        from keepfold.events import local_day

        return local_day(datetime.now(UTC))

    def piggyback(self) -> threading.Thread | None:
        """After a Chat turn ends, a daemon thread waits fact_harvest.PIGGY_WAIT_S and then
        runs fact_harvest.after_chat, unless the app is quitting or a new Chat turn started
        meanwhile. At most one at a time (`piggy`); it never holds `chatting`. The thread, or
        None when one already runs."""
        if not PIGGYBACK or not self.piggy.acquire(blocking=False):
            return None

        def go():
            from keepfold import fact_harvest
            from keepfold.night import health

            try:
                if self.stop.wait(fact_harvest.PIGGY_WAIT_S) or self.chatting.locked():
                    return  # quitting, or the owner asked again: that turn's end tries again
                c = health.step("piggyback", lambda: fact_harvest.after_chat(self), self)
                if c:  # counts only: never a page's text
                    self.echo(
                        "keepfold app: facts from chats after a Chat turn: "
                        + ", ".join(f"{k} {n}" for k, n in sorted(c.items()) if k != "session")
                    )
            except Exception as e:  # noqa: BLE001  (the next turn or chats pass tries again)
                self.echo(f"keepfold app: saving facts after a Chat turn failed: {log_where(e)}")
            finally:
                self.piggy.release()

        t = threading.Thread(target=go, daemon=True, name="fact-piggyback")
        try:
            t.start()
        except RuntimeError:  # no thread to spare: never keep `piggy` held
            self.piggy.release()
            return None
        return t

    def snapshot(self) -> bytes:
        """The self-contained snapshot page (dashboard.snapshot: CSP default-src 'none', no
        private item)."""
        from datetime import UTC, datetime

        from keepfold import dashboard

        return dashboard.snapshot(self._vault(), now=datetime.now(UTC), cache=self._home()).encode()

    def export(self, body: dict) -> dict:
        """Export snapshot. The desktop app asks where to save it (a save dialog) and writes it
        as a job; the browser downloads it from GET /api/vault/snapshot."""
        self.need_root()
        win = self.desktop.win if self.desktop is not None else None
        if win is None:
            return {"download": "/api/vault/snapshot"}
        import webview

        got = win.create_file_dialog(
            webview.FileDialog.SAVE,
            save_filename=snapshot_name(),
            file_types=("Web page (*.html)",),
        )
        if not got:
            return {"cancelled": True}
        dest = Path(got if isinstance(got, str) else got[0])

        def run(job):
            job.say("building the snapshot")
            dest.write_bytes(self.snapshot())  # the owner's chosen file, outside the vault
            return {"ok": True, "path": str(dest)}

        return self.jobs.start("Exporting a snapshot", "vault", run)

    def brain_picture(self, body: dict) -> dict:
        """Save picture: the brain page's PNG (`png`, base64; `day`, the page's day, names it).
        The desktop app asks where to save it (Downloads first) and writes it there; the browser
        app answers `download` and the page saves it itself. Never written anywhere else."""
        import base64
        import binascii

        bad = ValueError("That picture could not be saved.")
        b64 = body.get("png")
        if not isinstance(b64, str) or len(b64) > (PICTURE_MAX + 2) // 3 * 4:
            raise bad
        try:
            png = base64.b64decode(b64, validate=True)
        except binascii.Error, ValueError:
            raise bad from None
        if not png.startswith(b"\x89PNG\r\n\x1a\n") or len(png) > PICTURE_MAX:
            raise bad
        win = self.desktop.win if self.desktop is not None else None
        if win is None:
            return {"download": True}
        day = body.get("day")
        if not (isinstance(day, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", day)):
            day = time.strftime("%Y-%m-%d")
        import webview

        got = win.create_file_dialog(
            webview.FileDialog.SAVE,
            directory=str(exports.downloads()),
            save_filename=f"keepfold-brain-{day}.png",
            file_types=("PNG picture (*.png)",),
        )
        if not got:
            return {"cancelled": True}
        dest = Path(got if isinstance(got, str) else got[0])
        try:
            dest.write_bytes(png)  # the owner's chosen file, outside the vault
        except OSError:  # a read-only folder, a full disk
            raise bad from None
        return {"saved": dest.name}

    def _page_in_vault(self, rel) -> Path:
        """A Markdown page inside the vault, from the path a source of an answer names;
        ValueError for anything else (an absolute path, a dot folder, outside the vault)."""
        root = self.need_root()
        p = (root / rel).resolve() if isinstance(rel, str) and rel else None
        if (
            p is None
            or Path(rel).is_absolute()
            or not p.is_relative_to(root)
            or p.suffix != ".md"
            or not p.is_file()
            or p.relative_to(root).parts[0].startswith(".")
        ):
            raise ValueError("not a page in this notes folder")
        return p

    @staticmethod
    def _vault_target(root: Path, what: str) -> Path:
        """The folder, or for "private" the private browse index (else its folder), to open."""
        if what != "private":
            return root
        from keepfold.vault import PRIVATE_BROWSE_DIR

        p = root / PRIVATE_BROWSE_DIR / "browse-private-index.md"
        if not p.is_file():
            p = p.parent
            if not p.is_dir():
                raise ValueError("There are no private browse pages yet.")
        return p

    def open(self, body: dict) -> dict:
        """Open a page of the vault, the vault, its private browse folder or a plain folder in
        Obsidian or the system's file opener, or the built skill zip's folder."""
        what = body.get("what")
        if what == "page":  # a source of an answer: a Markdown page inside the vault
            return _open_note(self._page_in_vault(body.get("path")))
        if what == "skill_zip":
            p = _checkout() / "dist"
            if not p.is_dir():
                raise ValueError(f"{p} is not there; build it first.")
            _open_path(p)
            return {"ok": True}
        if what == "logs":  # ~/.keepfold/logs: where app.log and crash.log are (no vault needed)
            p = Path.home() / ".keepfold" / "logs"
            if not p.is_dir():
                raise ValueError("There are no logs yet.")
            _open_path(p)
            return {"ok": True}
        root = self.need_root()
        if what in ("vault", "private"):
            return _open_note(self._vault_target(root, what))
        if what != "folder":
            raise ValueError("unknown thing to open")
        _open_path(root)  # the plain folder, in Explorer or Finder
        return {"ok": True}
