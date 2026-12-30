"""System: Status, updates, backup, doctor, git, the app's switches (autostart, notifications,
hotkey), job cancel and Quit.

Pure moves out of `App` (server.py): the methods keep their bodies; `App` inherits this
mixin and its get/post tables still bind `self.<name>`."""

from __future__ import annotations

import contextlib
import json
import os
import sys
import threading
from pathlib import Path

from keepfold import ai_apps, update
from keepfold.app import actions, news, status
from keepfold.app.routes._common import Busy, _bool, _connect_skipped
from keepfold.app.routes.host import AppHost


class SystemRoutes(AppHost):
    POST = {"/api/crashlog": "crashlog_page"}

    def crashlog_page(self, body: dict) -> dict:
        """The window's error boundary reports the error type and file:line (never its message)."""
        from keepfold import crashlog

        return {"ok": crashlog.record_page(body.get("type"), body.get("where"))}

    def status(self, q: dict | None = None) -> dict:
        """The Status board; its slow probes are `status.kept` (`?fresh=1`: asked again). While
        the start-up warm-up still runs, the first read does not wait for it: the probes with no
        kept answer yet are rows that say "Checking", and the page asks again (`status.peeking`)."""
        if (q or {}).get("fresh") == ["1"]:
            status.forget()
        warming = self.warming not in (None, threading.current_thread()) and self.warming.is_alive()
        with status.peeking() if warming else contextlib.nullcontext():
            return self._status_board()  # the warm-up is under way: no waiting, "Checking" rows

    def _status_board(self) -> dict:
        from keepfold import chat_import, egress, taint

        v = status.vault(self.root)
        entry = self.entry() if v["ok"] else None
        ready = v["ok"] and (
            _connect_skipped()
            or any(
                t["connected"]
                for t in status.kept(
                    ("targets", json.dumps(entry, sort_keys=True)), lambda: ai_apps.describe(entry)
                )
            )
        )
        bad = taint.config_error()  # privacy choices fail closed until it is fixed
        return {
            "rows": (
                [
                    {
                        "id": "config",
                        "label": "Settings file",
                        "state": "warn",
                        "value": bad,
                        "detail": taint.CONFIG_FIX,
                        **(
                            {
                                "fix": {
                                    "post": "/api/config/restore",
                                    "label": "Restore the last good copy",
                                }
                            }
                            if taint.restorable()
                            else {}
                        ),
                    }
                ]
                if bad
                else []
            )
            + status.rows(self.root)
            + (self._paused_rows() if v["ok"] else []),
            # pages per kind ("Pages by kind"): counts only, kept like the other slow probes
            "pages": (
                status.kept(("pages", str(self.root)), lambda: status.pages_by_kind(self._vault()))
                if v["ok"]
                else {}
            ),
            "first_run": not v["ok"],
            "vault": v["path"],
            "update": self.update_state(),
            "whats_new": news.card(),
            "chat_import": chat_import.enabled(),
            "issue_url": f"https://github.com/{update.REPO}/issues/new?template=bug_report.yml",
            "connects": egress.summary(),  # keepfold.egress: where Keepfold connects
            "land": "status" if ready else "setup",
        }  # Setup until its key steps are done

    def status_report(self) -> dict:
        """Copy details: the same block as `keepfold doctor --report` (no paths, notes, values)."""
        from keepfold.app import diagnostics

        # kept like the Status probes (the doctor's checks run subprocesses, ~1.5 s): a second
        # Copy details, or the next one after a hover, answers at once; any action drops it
        root = self.root
        return {"text": status.kept(("report", str(root)), lambda: diagnostics.bundle(root))}

    def _paused_rows(self) -> list[dict]:
        """One Status row per paused Review producer, with its Resume; "imports" also
        when the owner undid most of the lines fact_harvest saved (fact_harvest.ledger)."""
        from keepfold import fact_harvest, review
        from keepfold.events import EventLog
        from keepfold.night.ledger import legacy

        try:
            v = self._vault()
            events = list(EventLog(v).iter_events())
            led = review.ledger(events, legacy(v))
            undone = fact_harvest.ledger(v, events)
        except Exception:  # noqa: BLE001  (a Status row must never cost the board)
            return []
        night = {"night_facts", "night_pages"}  # their rejects are undos (review.ledger)
        rows = [
            {
                "id": f"review-{p}",
                "label": "Review",
                "state": "warn",
                "value": f"{review.PRODUCERS[p]} paused",
                "detail": (
                    f"Keepfold stopped adding these after you undid {x['reject']} of the "
                    f"last {x['accept'] + x['reject']}."
                    if p in night
                    else f"You dismissed {x['reject']} of the last {x['accept'] + x['reject']} "
                    "of these cards, so Needs you stopped offering them."
                ),
                "resume": p,
            }
            for p, x in led.items()
            if x["paused"]
        ]
        if undone["paused"] and not led[fact_harvest.PRODUCER]["paused"]:
            n = undone["accept"] + undone["reject"]
            rows.append(
                {
                    "id": f"review-{fact_harvest.PRODUCER}",
                    "label": "Review",
                    "state": "warn",
                    "value": f"{review.PRODUCERS[fact_harvest.PRODUCER]} paused",
                    "detail": f"You undid {undone['reject']} of the last {n} lines Keepfold "
                    "saved from your chats, so it stopped saving them.",
                    "resume": fact_harvest.PRODUCER,
                }
            )
        return rows

    def warm_status(self) -> None:
        """Status and Setup read once in the background at start: a first read waits ~3-4 s
        on the LLM probes (LM Studio's `lms`, refused loopback connects) and first imports;
        Status, Setup and Local model then answer from `status.kept` (refreshed after KEEP_S)."""

        def warm():
            try:  # first: what Chat's first open waits on (the import of `chat` alone is ~0.4 s)
                from keepfold import chat

                self.chat_llm()
                status.embedding()
                if self.entry() is not None:
                    chat.list(self._vault())  # each chat file is read once, then summarised
            except Exception:  # noqa: BLE001  (the page's own read reports a real problem)
                pass
            self.status()
            self.setup()  # Settings opens on Setup until it is done: its probes too

        self.warming = threading.Thread(target=warm, daemon=True, name="keepfold-app-warm-status")
        self.warming.start()

    def warm_routes(self) -> None:
        """The first reads of Copy details, Connect, Local model and Review, asked once in the
        background after `warm_status`'s probes (those answer the Local model page too, so this
        waits for them): each is seconds on a big vault, from subprocess probes (BitLocker,
        `lms`, the GPU), the first imports and the folds, and each one's next read is kept or
        warm. A failure is left to the page's own read; Home has its own (`warm_home`)."""
        if self.warming not in (None, threading.current_thread()):
            self.warming.join()
        steps = [self.llm, self.status_report]
        if self.entry() is not None:
            steps = [self.connect, self.review_view, *steps]
        for step in steps:
            with contextlib.suppress(Exception):  # the page's own read reports a real problem
                step()

    def _rooms(self) -> dict | None:
        """The Notes folder board's room-folders row: whether the vault is in the room folders,
        how many pages wait in old folders, and whether a move can be undone."""
        from keepfold import layout, vault_format

        if self.root is None or not (self.root / ".keepfold").is_dir():
            return None
        if vault_format.layout(self.root) != vault_format.ROOMS_LAYOUT:
            return {"on": False}
        return {
            "on": True,
            "left": layout.leftover(self._vault()),
            "undo": (self.root / layout.JOURNAL).is_file(),
        }

    def rooms_plan(self, body: dict) -> dict:
        """The dry run of the move into room folders, counts only, for the confirm."""
        from keepfold import layout

        v = self._vault()

        def run(job):
            p = layout.run(v)
            return {
                "ok": True,
                "folders": len(p["renames"]),
                "pages": p["pages"],
                "links": p["pages_with_path_links"],
                "clashes": len(p["in_both_folders"]),
                "mb": p["vault_bytes"] // 2**20,
                "free_mb": p["free_bytes"] // 2**20,
            }

        return self.jobs.start("Checking the room folders", "vault", run)

    def rooms_move(self, body: dict) -> dict:
        """Move the notes into room folders (a backup first), or with `undo` back."""
        from keepfold import layout

        v, undo = self._vault(), _bool(body, "undo")

        def run(job):
            job.say("moving your notes back" if undo else "backing up, then moving your notes")
            out = layout.run(v, apply=True, undo=undo)
            return {"ok": True, "undo": undo, "kept": len(out["kept"])}

        return self.jobs.start(
            "Moving back to kind folders" if undo else "Moving to room folders", "vault", run
        )

    def vault(self) -> dict:
        from keepfold.session import git_choice

        g = status.config().get("git")
        # the saved private choice, shown (greyed out) even while git is off
        private = isinstance(g, dict) and g.get("private_browsing") is True
        return {
            **status.vault(self.root),
            "embed": status.embedding(),
            "git": {"enabled": git_choice()[0], "private_browsing": private},
            "rooms": self._rooms(),
        }

    # ---- updates: checked and prepared quietly, applied only on a click ----
    def update_state(self) -> dict:
        from keepfold.app import desktop

        return {
            "current": update.current(),
            "mode": update.mode(),
            "ready": self.update_ready,
            "auto": desktop.update_check(),
            "previous": update.previous(),
        }

    def update_quietly(self) -> None:
        """The background check (UPDATE_FIRST_S after start, then every UPDATE_EVERY_S): a newer
        release is only notified (installer and app: nothing downloads unasked;
        Update now downloads it), or its command noted and shown (dev), once per version. Never
        applied here. Skipped while `egress.allowed("update.py")` says no (`app.update_check`
        off, read each pass); the buttons work either way. Each pass stamps its last run."""
        from keepfold import egress

        if not egress.allowed("update.py", stamp=True):
            return
        info, cur = update.latest(), update.current()
        if info.get("waiting") or not update.newer(info["version"], update.parse_version(cur)):
            return
        version = ".".join(map(str, info["version"]))
        if self.update_ready and self.update_ready["version"] == version:
            return
        ready = {"version": version, "mode": update.mode(), "notes_url": info["notes_url"]}
        if ready["mode"] != "dev":  # only tell; the download waits for Update now
            self._notify_update(version, f"Keepfold {version} is available")
            return
        ready["command"] = update.command(info["tag"])
        self.update_ready = ready
        self._notify_update(version, f"Keepfold {version} is ready: restart to update")

    def _notify_update(self, version: str, text: str) -> None:
        """Once per version, while the updates notification is on."""
        from keepfold.app import desktop

        if (
            self.desktop is not None
            and desktop.notify_settings()["updates"]
            and desktop.load_state().get("update_notified") != version
        ):
            self.desktop.notify(text)
            desktop.save_state("update_notified", version)

    def _check(self, job) -> tuple[dict, dict]:
        job.say("asking GitHub for the latest release")
        info, cur = update.latest(), update.current()
        out = {
            "current": cur,
            "latest": ".".join(map(str, info["version"])),
            "newer": update.newer(info["version"], update.parse_version(cur)),
            "notes_url": info["notes_url"],
            "mode": update.mode(),
            "size": info["exe_size"],
        }
        if info.get("waiting"):  # this computer's file is not attached yet: not offered
            out.update(
                newer=False,
                waiting=True,
                note=f"Keepfold {out['latest']} is out; the file "
                "for this computer is still being prepared. Try again in half an hour.",
            )
        if out["mode"] == "dev":
            out["command"] = update.command(info["tag"])
        actions.sweep_updates(update.dest_dir(info) if out["newer"] else None)
        return info, out

    def news_seen(self, body: dict) -> dict:
        """Got it on the What's new card: this version's news is not shown again."""
        news.record()
        return {"ok": True}

    def update_check(self, body: dict) -> dict:
        return self.jobs.start("Checking for updates", "update", lambda job: self._check(job)[1])

    def update_apply(self, body: dict) -> dict:
        """Download the new installer (unless the quiet check already did), check it, start it
        and quit; it reopens the app. Restart to update and Update now both come here. The Mac
        and Linux app swaps the new version in instead (`_swap`); `close` lists the Keepfold
        programs the user agreed to end (Programs in use)."""
        if (m := update.mode()) == "dev":
            info = update.latest()
            raise ValueError(
                "This copy of Keepfold was not installed with KeepfoldSetup.exe. "
                f"Update it with: {update.command(info['tag'])}"
            )
        close = body.get("close") or []
        if not isinstance(close, list) or any(type(p) is not int for p in close):
            raise ValueError("close must be a list of process ids.")

        def run(job):
            info, out = self._check(job)
            if not out["newer"]:  # the same or a lower version is never installed
                return {**out, "launched": False}
            saved = self._backup_first(job)

            def said(got, total):
                job.say(f"downloaded {got >> 20} of {total >> 20} MB")

            if m == "app":
                return self._swap(job, info, out, said, close)
            ready = self.update_ready
            exe = update.dest_dir(info) / update.EXE  # checked when the quiet check fetched it
            if not (ready and ready["version"] == out["latest"] and exe.is_file()):
                exe = update.download(info, update.dest_dir(info), said, job.cancelled)
            if exe is None:
                return {"cancelled": True}
            job.say("checked; starting the installer")
            update.keep_previous(update.install_dir(), saved)  # to go back (update_back)
            update.launch(exe, os.getpid(), update.install_dir())
            threading.Timer(2, self.stop.set).start()  # the page reads the result first
            return {**out, "launched": True}

        return self.jobs.start("Updating Keepfold", "update", run, cancellable=True)

    def update_back(self, body: dict) -> dict:
        """Go back to the version before the last update (the Windows installer keeps one copy);
        the app quits so that installer can replace its files."""
        r = update.go_back(os.getpid())
        threading.Timer(2, self.stop.set).start()  # the page reads the result first
        return r

    def _backup_first(self, job) -> Path | None:
        """An `update` backup before a new version runs, unless the last backup is under a
        day old. A refusal (no free space) stops the update with its reason. Returns the backup
        that guards this update, None when there is no vault."""
        import time

        from keepfold import backup

        if self.root is None or not (self.root / ".keepfold").is_dir():
            return None
        last = backup.last(self.root)
        if last is not None and time.time() - last.stat().st_mtime < 86400:
            return last
        job.say("backing up your notes folder first")
        return backup.backup(self.root, reason="update")

    def _swap(self, job, info: dict, out: dict, said, close: list[int]) -> dict:
        """Mac/Linux Update now (only on this click): download this computer's file, swap
        it in and quit; the new copy starts once this app has exited."""
        if not update.can_replace():  # a standard Mac user cannot change /Applications
            return {
                **out,
                "launched": False,
                "download_url": out["notes_url"],
                "note": "Keepfold cannot replace itself where it is installed (this account "
                "may not change that folder). Download the new version from the "
                "release page and install it as you installed this one.",
            }
        archive = update.download_asset(info, update.dest_dir(info), said, job.cancelled)
        if archive is None:
            return {"cancelled": True}
        job.say("checked; installing")
        r = update.install(archive, info, close)
        if r.get("busy"):  # Programs in use: the page asks, then sends their pids as `close`
            return {**out, "launched": False, **r}
        threading.Timer(2, self.stop.set).start()  # the page reads the result first
        return {**out, "launched": True}

    def update_check_set(self, body: dict) -> dict:
        """Turn the quiet update check on or off (`app.update_check`)."""
        from keepfold.app import desktop

        if set(body) != {"enabled"}:
            raise ValueError('send {"enabled": true or false}')
        on = _bool(body, "enabled")
        desktop._merge_app(lambda a: {**a, "update_check": on})
        return {"enabled": desktop.update_check()}

    def welcome(self) -> dict:
        """The welcome guide's quick look as the page opens, without Setup's slower probes:
        finished or skipped before, and whether a vault is set up."""
        from keepfold.app import desktop

        return {
            "welcome_done": desktop._app_cfg().get("welcome_done") is True,
            "vault": self.root is not None and (self.root / ".keepfold").is_dir(),
        }

    def welcome_set(self, body: dict) -> dict:
        """The welcome guide was finished or skipped (`app.welcome_done`); it never opens by
        itself again. Like first_run_hidden, only true is accepted."""
        from keepfold.app import desktop

        if body != {"welcome_done": True}:
            raise ValueError("welcome_done can only be true")
        desktop._merge_app(lambda a: {**a, "welcome_done": True})
        return {"welcome_done": True}

    def auto_backup(self) -> bool:
        """The weekly backup (reason `auto`), on the job path, only when `backup.due`
        (backups encrypted, newest zip 7+ days old). Skipped while another job runs, and, with a
        log line, when the vault is busy, the disk full or the backup refused (VaultError); the
        next check (every 6 hours) tries again. True when it started."""
        from keepfold import backup as backup_mod
        from keepfold.secret_rules import log_safe
        from keepfold.vault import VaultError

        root = self.root
        if root is None or self.read_only() or not backup_mod.due(root):
            return False

        def run(job):
            try:
                job.say("weekly backup")
                return {"path": backup_mod.backup(root, reason="auto").name}
            except VaultError as e:
                # busy, vault_locked, disk_full and the free-space refusal: all retried next check
                self.echo(f"keepfold app: weekly backup skipped: {log_safe(e)}")
                return {"skipped": e.code}

        try:
            self.jobs.start("Weekly backup", "vault", run)
        except Busy:
            return False
        return True

    def backup(self, body: dict) -> dict:
        from keepfold import backup as backup_mod
        from keepfold.vault import PRIVATE_BROWSE_DIR

        root = self.need_root()
        # A copy that holds private notes or private browsing
        if backup_mod.private_files(root) or any((root / PRIVATE_BROWSE_DIR).rglob("*.md")):
            self.need_private()
        return self.jobs.start(
            "Backing up your notes folder", "vault", lambda job: actions.backup(job, root)
        )

    def backup_verify(self, body: dict) -> dict:
        """Restore the newest backup into a temp folder and compare it with the notes. Never
        asks for a passphrase (a sealed one is tested in a terminal); read-only, so it also runs
        while the vault refuses writes. Only a finished test leaves the doctor's stamp."""
        from keepfold import backup as backup_mod
        from keepfold.vault import VaultError

        root = self.need_root()

        def run(job):
            found = backup_mod.zips(backup_mod.folder(root), None)
            if not found:
                job.say(msg := "No backup to test yet. Back up notes folder first.")
                return {"ok": False, "no_backup": True, "text": msg}
            try:
                res = backup_mod.verify(root, found[-1])
            except VaultError as e:
                if e.code not in ("sealed_no_key", "sealed_wrong_key"):
                    raise
                job.say(msg := "This backup needs its passphrase. Test it in a terminal:")
                return {
                    "ok": False,
                    "needs_passphrase": True,
                    "command": "keepfold backup verify",
                    "text": msg,
                }
            bad = [f"{k}: {r}" for k in ("missing", "changed") for r in res[k]]
            backup_mod.record_verified(not bad, root)
            if bad:
                lines = [*bad[:5], "Run `keepfold backup verify` for the full list."]
                for line in lines:
                    job.say(line)
                raise ValueError("\n".join(lines))
            lines = ["The newest backup restores and matches your notes."]
            if extra := backup_mod.newer_line(res):
                lines.append(extra)
            for line in lines:
                job.say(line)
            return {
                "ok": True,
                "pages": res["pages"],
                "events": res["events"],
                "text": "\n".join(lines),
            }

        return self.jobs.start("Testing the newest backup", "vault", run)

    def git_settings(self, body: dict) -> dict:
        """Save `git:` (enabled, private_browsing), keeping its other keys, then apply the
        private-browsing choice to the vault's .gitignore (and index) now, not at the next
        browse import."""
        from keepfold import taint
        from keepfold.browse import forget

        new = {
            "enabled": _bool(body, "enabled"),
            "private_browsing": _bool(body, "private_browsing"),
        }
        taint.write_config(
            lambda cfg: {"git": {**(cfg["git"] if isinstance(cfg.get("git"), dict) else {}), **new}}
        )
        if self.entry() is not None:
            forget.sync_private(self._vault())
        return {"ok": True}

    def config_restore(self, body: dict) -> dict:
        """The Status row's click: config.yaml.bak back over an unreadable config.yaml."""
        from keepfold import taint
        from keepfold.vault import VaultError

        try:
            taint.restore_config()
        except VaultError as e:  # its text names files, never a line of them
            raise ValueError(str(e)) from None
        return {"ok": True, "say": "Restored the last good copy of the settings file."}

    def doctor(self, body: dict) -> dict:
        root = self.root
        return self.jobs.start("Running the doctor", "vault", lambda job: actions.doctor(job, root))

    def cancel(self, body: dict) -> dict:
        if self.jobs.cur is not None and self.jobs.cur.running and self.jobs.cur.cancellable:
            self.jobs.cur.cancel()
        return {"ok": True}

    def quit(self, body: dict) -> dict:
        if self.jobs.running():  # "Running jobs are cancelled": a download's process too
            self.jobs.cur.cancel()
        self.stop.set()
        return {"ok": True}

    # ---- the desktop app: window, Start with Windows, notifications ----
    def window_show(self, body: dict) -> dict:
        """A second `keepfold-app` launch brings this app's window up (False: the browser app).
        `read`: a page id; the window opens that page's reader (the shell's search, Enter)."""
        pid = body.get("read")
        if pid is not None and (not isinstance(pid, str) or not pid or len(pid) > 200):
            raise ValueError("Pick a page.")
        if self.desktop is None:
            return {"shown": False}
        if pid is None:
            return {"shown": self.desktop.show()}
        return {"shown": self.desktop.open_page(pid)}

    def window_capture(self, body: dict) -> dict:
        """`keepfold capture` (GNOME's shortcut) shows the quick capture box."""
        return {"shown": self.desktop is not None and self.desktop.capture()}

    def autostart(self) -> dict:
        from keepfold.app import desktop

        return desktop.autostart_state()

    def autostart_set(self, body: dict) -> dict:
        from keepfold.app import desktop

        out = desktop.set_autostart(_bool(body, "enabled"))
        if self.desktop is not None:
            self.desktop.refresh_tray()  # its Start with Windows tick
        return out

    def notify(self) -> dict:
        from keepfold.app import desktop

        # system_off: a Mac denied notifications in System Settings, so none are shown
        return {
            **desktop.notify_settings(),
            "system_off": desktop.load_state().get("notify_denied") is True,
        }

    def notify_set(self, body: dict) -> dict:
        from keepfold.app import desktop

        return desktop.save_notify(body)

    def hotkey(self) -> dict:
        """Quick capture's key: the choice, the choices, and whether another app holds it
        (`taken`). `desktop`: false in the browser app, which has no hotkey, and on a Linux
        desktop other than GNOME, which says so in `note`."""
        from keepfold.app import desktop

        h = self.desktop.hotkey if self.desktop is not None else None
        linux = self.desktop is not None and h is None and sys.platform.startswith("linux")
        return {
            "desktop": h is not None,
            "key": desktop.hotkey_setting(),
            "choices": [{"key": k, "label": desktop.hotkey_label(k)} for k in desktop.HOTKEYS],
            "taken": bool(h and h.taken),
            "note": desktop.HOTKEY_NOTE if linux else None,
        }

    def hotkey_set(self, body: dict) -> dict:
        from keepfold.app import desktop

        desktop.save_hotkey(body)
        if self.desktop is not None:
            self.desktop.change_hotkey()  # registered again now, no restart
        return self.hotkey()

    def capture_hide(self, body: dict) -> dict:
        """The capture box's Esc, a saved line, or the box losing focus."""
        return {"hidden": self.desktop is not None and self.desktop.hide_box()}

    def capture_size(self, body: dict) -> dict:
        """The capture box grows to `h` CSS px (its listed hits) or shrinks back; the top edge
        stays. {sized}: False in the browser app or where the window cannot resize (the page's
        own list then scrolls)."""
        h = body.get("h")
        if not isinstance(h, int) or isinstance(h, bool):
            raise ValueError("h must be a whole number of pixels.")
        return {"sized": self.desktop is not None and self.desktop.size_box(h)}

    def capture_open(self, body: dict) -> dict:
        """The box's Enter on a hit: the box hides, the app's window opens on that page."""
        pid = body.get("id")
        if not isinstance(pid, str) or not pid or len(pid) > 200:
            raise ValueError("Pick a page.")
        if self.desktop is None:
            return {"opened": False}
        self.desktop.hide_box()
        return {"opened": self.desktop.open_page(pid)}
