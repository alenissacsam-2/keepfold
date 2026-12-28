"""The desktop app's notifications: the once-a-day notes (reviews due, exams, the morning
letter), a finished job, and the Mac and Linux senders."""

from __future__ import annotations

import contextlib
import os
import threading
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from keepfold.i18n import t, tn

from . import os_hooks
from .settings import DESKTOP_ID, load_state, notify_settings, save_state

__all__ = (
    "LETTER_HOURS",
    "EXAM_DAYS",
    "FIRST_S",
    "EVERY_S",
    "KEEP_DAYS",
    "_letter_note",
    "daily_notes",
    "Notifier",
    "_NOTE_LOCK",
    "_MAC",
    "_GAPP",
    "_notify_mac",
    "_notify_linux",
)


LETTER_HOURS = (6, 12)  # after 06:00, while the letter's Morning card shows
EXAM_DAYS = (3, 1)
FIRST_S, EVERY_S = 60, 30 * 60  # the first daily check after start, then every 30 minutes
KEEP_DAYS = 40  # a sent notification's key is remembered this long


def _letter_note(lt: dict) -> str | None:
    """`night.letter.note` in the app's language (the same counts, worded at send time)."""
    say = {
        "filed": lambda n: tn(n, "{count} chat filed", "{count} chats filed", count=f"{n:,}"),
        "found": lambda n: tn(
            n, "{count} thing found about you", "{count} things found about you", count=f"{n:,}"
        ),
        "stale": lambda n: tn(
            n, "{count} fact may be out of date", "{count} facts may be out of date", count=f"{n:,}"
        ),
        "pages": lambda n: tn(
            n, "{count} new page waiting", "{count} new pages waiting", count=f"{n:,}"
        ),
    }
    parts = []
    for ln in lt.get("lines") or ():
        if ln["id"] in say:
            parts.append(say[ln["id"]](ln["n"]))
            if ln.get("k"):
                parts.append(t("{count} to confirm", count=f"{ln['k']:,}"))
    return ", ".join(parts) or None


def _review_notes(vault, day: str) -> list[tuple[str, str]]:
    """One note counting the reviews due today (non-private concepts only), or none."""
    from keepfold import planner
    from keepfold.catalog import Catalog
    from keepfold.planner import holdout

    cat = Catalog.load(vault)
    states, _ = planner.current_states(vault, day, cat)
    hide = planner.hidden(vault, cat) | holdout.held(states)
    n = sum(1 for c, st in states.items() if c not in hide and planner.is_due(st, day))
    if not n:
        return []
    return [(f"reviews:{day}", tn(n, "{n} review due today", "{n} reviews due today"))]


def _exam_notes(vault, day: str) -> list[tuple[str, str]]:
    """A note for each non-private assessment in 3 days or tomorrow."""
    from keepfold import planner

    out = []
    for a in planner._upcoming(vault, date.fromisoformat(day)):
        if not a["private"] and a["days"] in EXAM_DAYS:
            name = (a["company"] or a["id"])[:60]
            text = (
                t("{name} test tomorrow", name=name)
                if a["days"] == 1
                else t("{name} test in {days} days", name=name, days=a["days"])
            )
            out.append((f"exam:{a['id']}:{a['date']}:{a['days']}", text))
    return out


def _letter_notes(vault, now: datetime, day: str) -> list[tuple[str, str]]:
    """The morning letter's counts, once a letter; a full screen waits."""
    from keepfold.browse import titles
    from keepfold.night import letter

    if not titles.full_screen() and (text := _letter_note(letter.build(vault, now))):
        return [(f"letter:{day}", text)]
    return []


def daily_notes(root: Path, now: datetime) -> list[tuple[str, str]]:
    """Today's (key, text) notes: reviews due and exams in 3 days or tomorrow, counted and named
    from non-private concepts and assessments only; the morning letter's counts (opt-in).
    Each key is sent once (`Notifier.daily`)."""
    from keepfold.events import local_day
    from keepfold.vault import Vault

    on, vault, day = notify_settings(), Vault(root), local_day(now)
    out = []
    if on["reviews"]:
        out += _review_notes(vault, day)
    if on["exams"]:
        out += _exam_notes(vault, day)
    if on["letter"] and LETTER_HOURS[0] <= now.astimezone().hour < LETTER_HOURS[1]:
        out += _letter_notes(vault, now, day)
    return out


class Notifier:
    """Notifications through `send(text)` (the tray): the daily notes and each job's end."""

    def __init__(self, app, send):
        self.app, self.send = app, send

    def daily(self, now: datetime | None = None) -> None:
        """Send today's notes that were not sent yet, and remember their keys for KEEP_DAYS."""
        from keepfold.events import local_day

        if self.app.entry() is None:  # no vault yet
            return
        now = now or datetime.now(UTC)
        day = local_day(now)
        sent = load_state().get("notified")
        sent = sent if isinstance(sent, dict) else {}
        new = [(k, text) for k, text in daily_notes(self.app.root, now) if k not in sent]
        for _, text in new:
            self.send(text)
        if new:
            keep = (date.fromisoformat(day) - timedelta(KEEP_DAYS)).isoformat()
            save_state(
                "notified",
                {
                    **{k: v for k, v in sent.items() if isinstance(v, str) and v >= keep},
                    **{k: day for k, _ in new},
                },
            )

    def loop(self, echo=print) -> None:
        """The daily check: first after FIRST_S, then every EVERY_S, until the app stops."""
        wait = FIRST_S
        while not self.app.stop.wait(wait):
            wait = EVERY_S
            try:
                self.daily()
            except Exception as e:  # noqa: BLE001  (the type only: a message could quote a page)
                echo(f"Keepfold app: the notification check failed ({type(e).__name__})")

    def job_ended(self, job) -> None:
        """ "<job> finished" or "<job> failed"; a cancelled job, or a background one whose result
        is `quiet` (it found nothing to do), says nothing. Job names are the app's own words,
        never a page's title."""
        quiet = isinstance(job.result, dict) and job.result.get("quiet") is True
        if job.cancelled.is_set() or quiet or not notify_settings()["jobs"]:
            return
        failed = job.error is not None or (
            isinstance(job.result, dict) and job.result.get("ok") is False
        )
        name = t(job.name)
        self.send(t("{job} failed", job=name) if failed else t("{job} finished", job=name))


_NOTE_LOCK = threading.Lock()
_MAC = {"granted": None, "pending": None}  # this run's one authorization ask, and what waits on it
_GAPP: list = []  # Linux: the one registered Gio.Application


def _notify_mac(text: str) -> None:
    """UNUserNotificationCenter, under the bundle's own name. The first notification asks for
    authorization (the OS prompts once; later runs just get the answer); while it is asked,
    notifications wait; denied drops them and is noted (`system_off` on the app API).
    osascript, whose notification belongs to Script Editor, only when the framework is missing
    or there is no bundle (a source run)."""
    from keepfold.app import launch

    try:
        un = os_hooks._unc()
        center = un.UNUserNotificationCenter.currentNotificationCenter()
    except Exception:  # noqa: BLE001  (no pyobjc framework, or no bundle: no center)
        with contextlib.suppress(OSError):
            launch._run_alert(
                [
                    "osascript",
                    "-e",
                    f'display notification {launch._quote_applescript(text)} with title "Keepfold"',
                ]
            )
        return

    def post():
        c = un.UNMutableNotificationContent.alloc().init()
        c.setTitle_("Keepfold")
        c.setBody_(text)
        center.addNotificationRequest_withCompletionHandler_(
            un.UNNotificationRequest.requestWithIdentifier_content_trigger_(
                os.urandom(8).hex(), c, None
            ),
            None,
        )

    def answered(granted, _error):
        with _NOTE_LOCK:
            _MAC["granted"], waiting, _MAC["pending"] = bool(granted), _MAC["pending"], None
        save_state("notify_denied", not granted)
        for p in waiting if granted else ():
            p()

    with _NOTE_LOCK:
        if _MAC["granted"] is not None:
            if _MAC["granted"]:
                post()
            return
        ask = _MAC["pending"] is None
        if ask:
            _MAC["pending"] = []
        _MAC["pending"].append(post)
    if ask:
        center.requestAuthorizationWithOptions_completionHandler_(
            un.UNAuthorizationOptionAlert | un.UNAuthorizationOptionSound, answered
        )


def _notify_linux(text: str) -> None:
    """Gio.Notification through a Gio.Application whose id is the .desktop id, so the shell
    shows Keepfold's name and icon; notify-send without gi or a session bus."""
    from keepfold.app import launch

    try:
        gio = os_hooks._gio()
        with _NOTE_LOCK:
            if not _GAPP:
                a = gio.Application.new(DESKTOP_ID, gio.ApplicationFlags.NON_UNIQUE)
                a.register(None)
                _GAPP.append(a)
        n = gio.Notification.new("Keepfold")
        n.set_body(text)
        _GAPP[0].send_notification(None, n)
    except Exception:  # noqa: BLE001  (no gi, no session bus)
        # no notify-send either: dropped
        with contextlib.suppress(OSError):
            launch._run_alert(["notify-send", "--app-name=Keepfold", "Keepfold", text])
