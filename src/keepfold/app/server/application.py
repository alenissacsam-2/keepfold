"""The app object: its state (token, jobs, locks, route tables) and the handlers that are not in
a route mixin (the Private switch, snapshot and picture export, opening a note). The route
mixins in `keepfold.app.routes` add the rest."""

from __future__ import annotations

import html
import re
import secrets
import threading
import time
from pathlib import Path

from keepfold import i18n, vault_format
from keepfold.app import exports
from keepfold.app.routes._common import (
    _checkout,
)
from keepfold.app.routes.chat import ChatRoutes
from keepfold.app.routes.egress import EgressRoutes
from keepfold.app.routes.home import HomeRoutes
from keepfold.app.routes.imports import ImportsRoutes
from keepfold.app.routes.lang import LangRoutes
from keepfold.app.routes.night import NightRoutes
from keepfold.app.routes.playbooks import PlaybooksRoutes
from keepfold.app.routes.receipts import ReceiptsRoutes
from keepfold.app.routes.review import ReviewRoutes
from keepfold.app.routes.setup import SetupRoutes
from keepfold.app.routes.system import SystemRoutes
from keepfold.app.routes.xray import XrayRoutes

from .jobs import Jobs
from .opener import _open_note, _open_path
from .web import PICTURE, PICTURE_MAX, UPLOAD, snapshot_name

__all__ = (
    "PRIVATE_S",
    "PIGGYBACK",
    "READ_ONLY",
    "App",
)


PRIVATE_S = 10 * 60  # the Private switch relocks by itself after 10 minutes
PIGGYBACK = True  # C8: a fact-harvest pass after each Chat turn (tests turn it off: conftest)
# D7 §2.6: the banner on a vault this Keepfold must not change (fixed text, no note text)
READ_ONLY = {
    "too_new": "This notes folder was made by a newer Keepfold. It is read-only here "
    "until you update.",
    "unreadable": "Keepfold can't read this notes folder's format file, so it won't "
    "change your notes. Run keepfold doctor.",
    "safe": vault_format.SAFE_TEXT,
}


# ---- the app ---------------------------------------------------------------------------------


class App(
    HomeRoutes,
    ReviewRoutes,
    XrayRoutes,
    ChatRoutes,
    SetupRoutes,
    ImportsRoutes,
    SystemRoutes,
    NightRoutes,
    EgressRoutes,
    PlaybooksRoutes,
    ReceiptsRoutes,
    LangRoutes,
):
    def __init__(self, root: Path | None):
        self.root = Path(root).resolve() if root else None
        self.token = secrets.token_urlsafe(32)
        self.port = 0
        self.jobs = Jobs()
        self.scanned: dict = {}  # source key -> the last scan's counts
        self.uploads: dict[str, Path] = {}  # upload id -> its file under ~/.keepfold/tmp
        self.chatting = threading.Lock()  # one chat answer at a time, beside any job
        self.piggy = threading.Lock()  # C8: one fact-harvest piggyback after a Chat turn at once
        self.echo = print  # `start` sets its own: the background passes' log lines
        from keepfold import askfile

        self.files = askfile.Store()  # C1: files attached in Chat, in memory only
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
        self.get = {
            "/api/status": self.status,
            "/api/status/report": self.status_report,
            "/api/connect": self.connect,
            "/api/connect/running": self.connect_running,
            "/api/app/autostart": self.autostart,
            "/api/app/notify": self.notify,
            "/api/app/hotkey": self.hotkey,
            "/api/app/welcome": self.welcome,
            "/api/home": self.home,
            "/api/home/version": self.home_version,
            "/api/home/delta": self.home_delta,
            "/api/home/site": self.home_site,
            "/api/home/check": self.cold_check,
            "/api/import/pickup": self.pickup,
            "/api/vault/snapshot": None,
            "/api/llm": self.llm,
            "/api/browse": self.browse,
            "/api/vault": self.vault,
            "/api/setup": self.setup,
            "/api/chat": self.chat_state,
            "/api/chat/list": self.chat_list,
            "/api/chat/get": self.chat_get,
            "/api/chat/passage": self.chat_passage,
            "/api/chat/pages": self.chat_pages,
            "/api/chat/settings": self.chat_settings_get,
            "/api/update": self.update_state,
            "/api/job": self.jobs.view,
            "/api/review": self.review,
            "/api/xray": self.xray,
            "/api/tonight": self.tonight,
            "/api/browse/private-chats": self.private_chats,
        }
        self.post = {
            "/api/connect/plan": self.connect_plan,
            "/api/connect/apply": self.connect_apply,
            "/api/connect/undo": self.connect_undo,
            "/api/connect/restart": self.connect_restart,
            "/api/app/move": self.app_move,
            "/api/app/uninstall": self.app_uninstall,
            "/api/connect/path": self.connect_path,
            "/api/connect/copied": self.pack_copied,
            "/api/profiles": self.profiles_set,
            "/api/llm/settings": self.llm_settings,
            "/api/llm/load": self.llm_load,
            "/api/llm/test": self.llm_test,
            "/api/llm/pull": self.llm_pull,
            "/api/llm/size": self.llm_size,
            "/api/browse/settings": self.browse_settings,
            "/api/browse/cloud": self.cloud,
            "/api/privacy": self.privacy,
            "/api/browse/auto": self.auto_settings,
            "/api/chat": None,  # do_POST streams it
            "/api/chat/delete": self.chat_delete,
            "/api/chat/settings": self.chat_settings,
            "/api/chat/eval": self.chat_eval,
            "/api/chat/attach": self.chat_attach,
            "/api/chat/file/remove": self.chat_file_remove,
            "/api/chat/file/save": self.chat_file_save,
            "/api/browse/login": self.login,
            "/api/browse/process": self.process,
            "/api/browse/selftest": self.selftest,
            "/api/browse/scan": self.scan,
            "/api/browse/import": self.history_import,
            "/api/vault/export": self.export,
            "/api/vault/backup": self.backup,
            "/api/backup/verify": self.backup_verify,
            PICTURE: self.brain_picture,
            "/api/home/unlock": self.unlock,
            "/api/home/lock": self.lock,
            "/api/home/check/answer": self.cold_answer,
            "/api/home/date": self.home_date,
            "/api/home/settle": self.home_settle,
            "/api/home/layout": self.home_layout,
            "/api/home/fact": self.home_fact,
            "/api/vault/doctor": self.doctor,
            "/api/vault/git": self.git_settings,
            "/api/config/restore": self.config_restore,
            "/api/open": self.open,
            "/api/setup/vault": self.setup_vault,
            "/api/setup/embed": self.setup_embed,
            "/api/setup/intent": self.setup_intent,
            "/api/setup/voice": self.setup_voice,
            "/api/setup/index": self.setup_index,
            "/api/setup/install": self.setup_install,
            "/api/setup/git": self.setup_git,
            "/api/setup/pull": self.setup_pull,
            "/api/setup/test": self.setup_test,
            "/api/setup/start": self.setup_start,
            "/api/setup/model": self.setup_model,
            UPLOAD: None,  # do_POST streams it
            "/api/import/preview": self.import_preview,
            "/api/import/run": self.import_run,
            "/api/import/pickup/add": self.pickup_add,
            "/api/import/pickup/dismiss": self.pickup_dismiss,
            "/api/import/pickup/later": self.pickup_later,
            "/api/import/watch/add": self.watch_add,
            "/api/import/watch/remove": self.watch_remove,
            "/api/job/cancel": self.cancel,
            "/api/quit": self.quit,
            "/api/setup/skip": self.setup_skip,
            "/api/update/check": self.update_check,
            "/api/update/apply": self.update_apply,
            "/api/update/back": self.update_back,
            "/api/whats_new/seen": self.news_seen,
            "/api/window/show": self.window_show,
            "/api/window/capture": self.window_capture,
            "/api/app/autostart": self.autostart_set,
            "/api/app/notify": self.notify_set,
            "/api/app/chat-import": self.chat_import_set,
            "/api/app/welcome": self.welcome_set,
            "/api/app/hotkey": self.hotkey_set,
            "/api/app/update-check": self.update_check_set,
            "/api/capture/hide": self.capture_hide,
            "/api/capture/size": self.capture_size,
            "/api/capture/recall": self.capture_recall,
            "/api/capture/open": self.capture_open,
            "/api/review/approve": self.review_approve,
            "/api/review/dismiss": self.review_dismiss,
            "/api/review/still": self.review_still,
            "/api/review/retire": self.review_retire,
            "/api/review/conflict": self.review_conflict,
            "/api/review/rule/approve": self.review_rule_approve,
            "/api/review/rule/approve-all": self.review_rule_approve_all,
            "/api/review/resume": self.review_resume,
            "/api/review/rule/dismiss": self.review_rule_dismiss,
            "/api/review/decision/approve": self.review_decision_approve,
            "/api/review/decision/dismiss": self.review_decision_dismiss,
            "/api/review/forget/dismiss": self.review_forget_dismiss,
            "/api/review/import/dismiss": self.review_import_dismiss,
            "/api/review/unsafe/keep": self.review_unsafe_keep,
            "/api/review/outside/keep": self.review_outside_keep,
            "/api/review/outside/remove": self.review_outside_remove,
            "/api/review/crowded/keep": self.review_crowded_keep,
            "/api/review/playbook/keep": self.review_playbook_keep,
            "/api/review/lesson/keep": self.review_lesson_keep,
            "/api/review/lesson/retire": self.review_lesson_retire,
            "/api/review/promote/pin": self.review_promote_pin,
            "/api/review/promote/later": self.review_promote_later,
            "/api/xray/pin": self.xray_pin,
            "/api/xray/mute": self.xray_mute,
            "/api/xray/dryrun": self.xray_dryrun,
            "/api/xray/trace": self.xray_trace,
            "/api/xray/compare": self.xray_compare,
            "/api/xray/ack": self.xray_ack,
            "/api/tonight/undo": self.tonight_undo,
            "/api/capture": self.capture,
        }
        # a route mixin may declare `GET` / `POST` ({path: method name}) instead of editing the
        # tables above; a path that is already routed (there or in another mixin) is a bug
        for cls in type(self).__mro__:
            for table, name in ((self.get, "GET"), (self.post, "POST")):
                for path, method in vars(cls).get(name, {}).items():
                    if path in table:
                        raise RuntimeError(f"{name} {path} is routed twice ({cls.__name__})")
                    table[path] = getattr(self, method)

    def touch(self) -> None:
        self.last = time.monotonic()

    def need_root(self) -> Path:
        if self.root is None or not (self.root / ".keepfold").is_dir():
            raise ValueError("Set up a notes folder first (Setup, step 1).")
        return self.root

    def read_only(self) -> str:
        """The banner text while the vault refuses writes (too new, unreadable stamp), else ""."""
        from keepfold import vault_format

        return READ_ONLY.get(vault_format.state(self.root).status, "") if self.root else ""

    def banner(self) -> bytes:
        text = self.read_only()
        return (
            (
                f'<p class="readonly" role="status">{html.escape(i18n.t(text), quote=False)}</p>'
            ).encode()
            if text
            else b""
        )

    def entry(self) -> dict | None:
        if self.root is None or not (self.root / ".keepfold").is_dir():
            return None
        from keepfold import clients

        return clients.server_entry(clients.mcp_command(), self.root)

    def _vault(self):
        from keepfold.vault import Vault

        return Vault(self.need_root())

    def unlock(self, body: dict) -> dict:
        """The Private switch: Windows asks the user to verify (Windows Hello); private items
        then show for PRIVATE_S, until the switch is pressed again or the window minimised."""
        from keepfold.app import hello

        ok, why = hello.verify()
        if ok:
            self.private_until = time.monotonic() + PRIVATE_S
        return {"unlocked": ok, "message": why}

    def refuse_private(self) -> None:
        """A Chat reply's Hello prompt was refused: replies stop asking for PRIVATE_S."""
        self.private_refused_until = time.monotonic() + PRIVATE_S

    @staticmethod
    def _today() -> str:
        from datetime import UTC, datetime

        from keepfold.events import local_day

        return local_day(datetime.now(UTC))

    def piggyback(self) -> threading.Thread | None:
        """C8: after a Chat turn ends, a daemon thread waits fact_harvest.PIGGY_WAIT_S and then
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
                self.echo(
                    f"keepfold app: saving facts after a Chat turn failed ({type(e).__name__})"
                )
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

    def open(self, body: dict) -> dict:
        what = body.get("what")
        if what == "page":  # a source of an answer: a Markdown page inside the vault
            root, rel = self.need_root(), body.get("path")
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
            return _open_note(p)
        if what == "skill_zip":
            p = _checkout() / "dist"
            if not p.is_dir():
                raise ValueError(f"{p} is not there; build it first.")
            _open_path(p)
            return {"ok": True}
        root = self.need_root()
        if what in ("vault", "private"):
            from keepfold.vault import PRIVATE_BROWSE_DIR

            p = root / PRIVATE_BROWSE_DIR / "browse-private-index.md" if what == "private" else root
            if what == "private" and not p.is_file():
                p = p.parent
                if not p.is_dir():
                    raise ValueError("There are no private browse pages yet.")
            return _open_note(p)
        if what == "folder":  # the plain folder, in Explorer or Finder
            _open_path(root)
        else:
            raise ValueError("unknown thing to open")
        return {"ok": True}
