"""The app's background threads: the idle watch, the live import, the chat import, the routines
and the quiet update check.

Each loop sleeps on `app.stop`, so Quit wakes it at once. Every step runs through
`night.health.step`, which records its result for Status; a step that fails is echoed as one
line with the safe cause (`log_where`: the error's type and place, never its message, which
could quote a note) and tried again at the next pass. No loop writes while the vault refuses
writes (`app.read_only()`).
"""

from __future__ import annotations

import time

from keepfold import ai_apps, update
from keepfold.secret_rules import log_where as _log_where

__all__ = (
    "IDLE_S",
    "UPDATE_FIRST_S",
    "UPDATE_EVERY_S",
    "WATCH_S",
    "watch",
    "forget_due",
    "auto",
    "tidy",
    "chats",
    "routines",
    "bot",
    "updates",
)

IDLE_S = 30 * 60
UPDATE_FIRST_S, UPDATE_EVERY_S = 60, 6 * 3600  # the quiet update check: a minute in, then 6 h
WATCH_S = 5  # seconds between idle checks


def _attempt(echo, failure: str, step) -> None:
    """Run `step()`; if it raises, echo `failure` with `{why}` filled by the safe cause."""
    try:
        step()
    except Exception as e:  # noqa: BLE001  (the next pass tries again)
        echo(failure.format(why=_log_where(e)))


def _step(echo, failure: str, name: str, fn, app, **kwargs) -> None:
    """Run `fn` as the night-health step `name` for `app`, echoing `failure` if it raises."""

    def run() -> None:
        from keepfold.night import health

        health.step(name, fn, app, **kwargs)

    _attempt(echo, failure, run)


def watch(app, srv, idle: bool, echo) -> None:
    """The idle stop (with `idle`, 30 minutes with no request and no job) and the dry index's
    drop; ends by shutting the server down unless `finish` already ran."""
    while not app.stop.wait(WATCH_S):
        if idle and time.monotonic() - app.last > IDLE_S and not app.jobs.running():
            echo("keepfold app: 30 minutes idle; stopping.")
            break
        app.drop_dry()
    app.stop.set()
    if not app.finished:  # after `finish`, shutdown() waits forever on a server never served
        srv.shutdown()


def forget_due(app, echo) -> None:
    """Apply a //forget's sweep, queued by a hook or the app."""
    if app.read_only():  # no background pass writes a vault that refuses writes
        return
    _step(
        echo,
        "keepfold app: forgetting a //forget line failed: {why}",
        "forget",
        app.forget_due,
        app,
    )


def _rollups(app) -> None:
    """The rollup pages after the import; a stamp check when nothing changed."""
    if app.root is None or not (app.root / ".keepfold").is_dir() or app.jobs.running():
        return
    from keepfold import rollups
    from keepfold.night import health

    health.step("rollups", lambda: rollups.run(app._vault()), app)


def _auto_pass(app, echo) -> None:
    """One live-import pass: the browsing import, the watched folders, forgets, rollup pages."""
    from keepfold import browse_serve

    retry = f"; retried in {browse_serve.AUTO_EVERY_S // 60} minutes"
    _step(
        echo, "keepfold app: live import failed: {why}" + retry, "live_import", app.auto_import, app
    )
    # the watched folders' new and changed files; stats only when none
    _step(
        echo,
        "keepfold app: watched folders failed: {why}",
        "watched_folders",
        app.watch_auto,
        app,
    )
    forget_due(app, echo)
    _attempt(echo, "keepfold app: rollup pages failed: {why}", lambda: _rollups(app))


def auto(app, echo) -> None:
    """The live import: first after a minute, then every 10."""
    from keepfold import browse_serve

    wait = browse_serve.AUTO_FIRST_S
    forget_due(app, echo)  # once at start, then with each pass
    while not app.stop.wait(wait):
        wait = browse_serve.AUTO_EVERY_S
        if app.read_only():
            continue
        _auto_pass(app, echo)


def tidy(app, echo) -> None:
    """The about-me sweep, at start and with each chat-import pass."""
    if app.read_only():
        return
    _step(
        echo,
        "keepfold app: tidying the about-me lines failed: {why}",
        "tidy",
        app.tidy_about_me,
        app,
    )


def _facts_from_chats(app) -> None:
    """Facts the owner stated in those chats, saved as about-me guesses."""
    from keepfold import fact_harvest
    from keepfold.night import health

    health.step("fact_harvest", lambda: fact_harvest.auto(app), app)


def _refresh_rules_block(app) -> None:
    """The Keepfold block in agents' rules files follows the core."""
    from keepfold.night import health

    health.step("rules_refresh", lambda: ai_apps.refresh_rules(app.entry()), app)


def _chat_pass(app, echo) -> None:
    """One chat-import pass: tidy, the safety net, facts, the import, the rules refresh and the
    night passes."""
    from keepfold import chat_import
    from keepfold.night import passes

    tidy(app, echo)
    # the safety net reads the pages the last import wrote; first, since the import
    # below starts a job and the net waits while any job runs
    retry = f"; retried in {chat_import.EVERY_S // 60} minutes"
    _step(
        echo,
        "keepfold app: the chat safety net failed: {why}" + retry,
        "safety_net",
        app.safety_net_auto,
        app,
    )
    _attempt(
        echo, "keepfold app: saving facts from chats failed: {why}", lambda: _facts_from_chats(app)
    )
    _step(
        echo,
        "keepfold app: automatic chat import check failed: {why}",
        "chat_import",
        app.chat_import_auto,
        app,
    )
    _attempt(
        echo,
        "keepfold app: rules block refresh failed: {why}",
        lambda: _refresh_rules_block(app),
    )
    passes.run_new(app)  # the night passes, while app.night is on (none yet)


def chats(app, echo) -> None:
    """The chat import: the first pass a minute after start, then every 5 minutes."""
    from keepfold import chat_import

    wait = chat_import.FIRST_S
    tidy(app, echo)
    while not app.stop.wait(wait):
        wait = chat_import.EVERY_S
        if app.read_only():  # imports, harvest, rules refresh: all write
            continue
        _chat_pass(app, echo)


def routines(app, echo) -> None:
    """The owner's routines (keepfold.routines): a tick every POLL_S seconds, each action
    through night.health. Other parts add actions with `routines.register_action`."""
    from keepfold import routines as rt

    while not app.stop.wait(rt.POLL_S):
        if app.root is None or not (app.root / ".keepfold").is_dir() or app.read_only():
            continue
        _attempt(echo, "keepfold app: routines failed: {why}", lambda: rt.tick(app))


def bot(app, echo) -> None:
    """The phone bot (keepfold.bot): polls Telegram outward only while `bot.enabled` is true."""
    from keepfold.bot import poll

    poll.run(app, echo)


def updates(app, echo) -> None:
    """The quiet update check: a minute after start, then every 6 hours, with the weekly
    encrypted backup on the same pass."""
    wait = UPDATE_FIRST_S
    while not app.stop.wait(wait):
        wait = UPDATE_EVERY_S
        _step(
            echo,
            "keepfold app: the update check failed: {why}",
            "updates",
            app.update_quietly,
            app,
            quiet=(update.UpdateError,),
        )
        _step(
            echo,
            "keepfold app: the weekly backup failed: {why}",
            "auto_backup",
            app.auto_backup,
            app,
        )
