"""Routines: the owner's timed rules, run by the app (app/server/loops.py's `routines` loop).

A rule is `{id, trigger, action, on, quiet?, template?}`, kept in `.keepfold/routines.json`
(written through the vault; with no file the edition's DEFAULTS apply). Only the owner sets a
rule, in the app or with `keepfold routines`: an AI app cannot (no MCP tool, and the server text
says so).

Triggers: `daily HH:MM`, `weekly <mon..sun> HH:MM`, `every <N>h` or `every <N>m`, `quiet <N>m`
(no AI app has called Keepfold for N minutes, from the client marks the MCP server writes, one a
minute) and `before <assessment id> <N>d`. `quiet` on a rule (minutes) holds a slot until then.

Actions are a closed list of Keepfold's own work, no shell and no model: ACTIONS, plus what
another part registers with `register_action` (`sync`, `bot`). An action is `fn(app, rule)`: it
returns a dict of int counts (or None) and raises when it failed. `app` is the running app, or
the namespace `headless_app` builds (no desktop, no `watch_auto`: those actions skip).

A slot fires once: its id is SHA-256(rule id, slot start), kept in `.keepfold/routines-state.json`
before the action runs, so a restart or a retry never fires it twice. Only the newest slot per
rule fires (one catch-up after the app was off), and never one that began before the rule was
first seen. A failed action frees its slot, doubles its rule's wait (BACKOFF_S up to
BACKOFF_MAX_S) and shows on Status (night.health: a `routine_<action>` row, named at its first run).
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import types
from datetime import UTC, datetime, timedelta

from keepfold.i18n import t, tn
from keepfold.vault import Vault

PATH, STATE = ".keepfold/routines.json", ".keepfold/routines-state.json"
POLL_S = 30  # the app loop's wait between ticks
BACKOFF_S, BACKOFF_MAX_S = 300, 6 * 3600
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
ACTIONS = ("notify", "week", "night", "import", "backup", "check", "remind")
TEMPLATES = ("review", "deadline")  # `notify`'s fixed texts: no note text ever reaches one
# delivers the reminders a chat set on loops (`remind_at`); `load` adds it to a file saved before
# it existed (not for business), once: SEEDED in the file's `seeded` list says it was offered
SEEDED = "reminders"
REMINDERS = {"id": "reminders", "trigger": "every 1m", "action": "remind"}
DEFAULTS = (
    {"id": "weekly-review", "trigger": "weekly sun 18:00", "action": "week"},
    {"id": "night", "trigger": "daily 02:00", "action": "night", "quiet": 30},
    {"id": "backup", "trigger": "daily 21:00", "action": "backup"},
    {"id": "heartbeat", "trigger": "daily 18:00", "action": "check"},
    REMINDERS,
)
_HM = r"([01]\d|2[0-3]):([0-5]\d)"
_TRIGGERS = {
    "daily": re.compile(rf"daily {_HM}", re.IGNORECASE),
    "weekly": re.compile(rf"weekly ({'|'.join(DAYS)}) {_HM}", re.IGNORECASE),
    "every": re.compile(r"every ([1-9]\d{0,2})([hm])", re.IGNORECASE),
    "quiet": re.compile(r"quiet ([1-9]\d{0,3})m", re.IGNORECASE),
    "before": re.compile(r"before ([A-Za-z0-9_.-]{1,64}) ([1-9]\d{0,2})d", re.IGNORECASE),
}
_ID = re.compile(r"[A-Za-z0-9_-]{1,40}")
_hooks: dict[str, object] = {}  # name -> fn(app, rule), from register_action
# the Status row of each action, named when it first runs (not in health.PASSES at start: that
# list is the steps the app wraps, and a routine's row means nothing before its rule fires)
LABELS = {
    "notify": "Routine: reminder",
    "week": "Routine: weekly review",
    "night": "Routine: night passes",
    "import": "Routine: watched folders",
    "backup": "Routine: backup",
    "check": "Routine: heartbeat",
    "remind": "Routine: reminders",
}
_tick_lock = threading.Lock()  # two ticks never overlap


def register_action(name: str, fn, label: str) -> None:
    """Add an action another part owns (`sync`, `bot`): `fn(app, rule)` returns a dict of int
    counts or None and raises on failure. `name` is a night-ledger token not yet taken; `label`
    is its Status row. The hook is the only way the list grows: no rule can name a new one."""
    from keepfold.night.ledger import TOKEN

    if not TOKEN.fullmatch(name) or name in ACTIONS or name in _hooks:
        raise ValueError(f"routine action {name!r} is taken or not a token")
    _hooks[name] = fn
    LABELS[name] = label


def actions() -> tuple[str, ...]:
    return (*ACTIONS, *_hooks)


def parse_trigger(text) -> tuple[str, tuple]:
    """(kind, its parts) for a trigger text; ValueError says what is wrong."""
    for kind, rx in _TRIGGERS.items():
        if isinstance(text, str) and (m := rx.fullmatch(text.strip())):
            return kind, m.groups()
    raise ValueError(
        "a trigger is `daily HH:MM`, `weekly <mon..sun> HH:MM`, `every <N>h` or `every <N>m`, "
        "`quiet <N>m` or `before <assessment> <N>d`"
    )


def _norm(raw) -> dict:
    """A rule as stored, checked: an `error` key says why it never fires."""
    if not isinstance(raw, dict):
        return {"id": "?", "trigger": "", "action": "", "on": False, "error": "not a rule"}
    r = {
        "id": raw.get("id"),
        "trigger": raw.get("trigger"),
        "action": raw.get("action"),
        "on": raw.get("on", True),
    }
    for k in ("quiet", "template"):
        if k in raw:
            r[k] = raw[k]
    r["error"] = _problem(r)
    return {k: v for k, v in r.items() if k != "error" or v}


def _problem(r: dict) -> str | None:
    """Why a rule never fires, or None."""
    try:
        parse_trigger(r["trigger"])
        bad_trigger = None
    except ValueError as e:
        bad_trigger = str(e)
    q = r.get("quiet")
    checks = (
        (
            not isinstance(r["id"], str) or not _ID.fullmatch(r["id"]),
            "the id is letters, digits, - and _ (40 at most)",
        ),
        (type(r["on"]) is not bool, "`on` is true or false"),
        (bad_trigger is not None, bad_trigger),
        (r["action"] not in actions(), f"the action is one of {', '.join(actions())}"),
        (
            "quiet" in r and (type(q) is not int or not 1 <= q <= 1440),
            "`quiet` is minutes, 1 to 1440",
        ),
        (
            "template" in r and (r["action"] != "notify" or r["template"] not in TEMPLATES),
            f"`template` is for notify: one of {', '.join(TEMPLATES)}",
        ),
    )
    return next((why for bad, why in checks if bad), None)


def _read(vault: Vault, rel: str) -> dict:
    try:
        d = json.loads((vault.root / rel).read_text("utf-8"))
    except OSError, ValueError:
        return {}
    return d if isinstance(d, dict) else {}


def load(vault: Vault, persist: bool = False) -> list[dict]:
    """The rules, each checked (a bad one carries `error` and never fires; a repeated id too).
    A file saved before `reminders` existed gets that rule added, once: `save` records it in
    the file's `seeded` list, so a rule the owner removes never comes back. `persist` writes
    the migrated file at once (the app's tick); a read for `routines test` writes nothing."""
    from keepfold import flags

    data = _read(vault, PATH)
    items, business = data.get("rules"), flags.edition() == "business"
    migrate = False
    if not isinstance(items, list):  # no file (or no list): the edition's defaults
        items = [] if business else DEFAULTS
    elif not business and SEEDED not in (data.get("seeded") or ()):
        migrate = True
        if not any(isinstance(i, dict) and i.get("action") == "remind" for i in items):
            items = [*items, REMINDERS]
    seen, out = set(), []
    for item in items:
        r = _norm(item)
        if r["id"] in seen and "error" not in r:
            r["error"] = "this id is used twice"
        seen.add(r["id"])
        out.append(r)
    if migrate and persist:
        save(vault, out)
    return out


def save(vault: Vault, rules: list[dict]) -> None:
    """Write the rules (`error` dropped) through the vault. Every caller loaded first, so a
    list with no `reminders` rule is the owner's removal: `seeded` records that it was offered."""
    clean = [{k: v for k, v in r.items() if k != "error"} for r in rules]
    seeded = sorted({*(_read(vault, PATH).get("seeded") or ()), SEEDED})
    vault.write_text(
        vault.root / PATH, json.dumps({"rules": clean, "seeded": seeded}, indent=1) + "\n"
    )


def state(vault: Vault) -> dict[str, dict]:
    """rule id -> {since, fid, ran, ok, fails, retry}: what the ticks remember."""
    s = _read(vault, STATE).get("rules")
    return {k: v for k, v in s.items() if isinstance(v, dict)} if isinstance(s, dict) else {}


def _save_state(vault: Vault, st: dict) -> None:
    vault.write_text(vault.root / STATE, json.dumps({"rules": st}, indent=1) + "\n")


def last_call(vault: Vault) -> float | None:
    """When an AI app last called Keepfold (epoch s, from the server's client marks), or None."""
    from keepfold.doctor.apps import last_calls

    return max(last_calls(vault.root).values(), default=None)


def _quiet_for(vault: Vault, now: datetime, minutes: int) -> bool:
    last = last_call(vault)
    return last is None or now.timestamp() - last >= minutes * 60


def _clock(kind: str, parts: tuple, now: datetime) -> datetime:
    """The start of the newest daily or weekly slot at or before `now`."""
    h, m = int(parts[-2]), int(parts[-1])
    s = now.replace(hour=h, minute=m, second=0, microsecond=0)
    if kind == "daily":
        return s if s <= now else s - timedelta(days=1)
    s -= timedelta(days=(now.weekday() - DAYS.index(parts[0].lower())) % 7)
    return s if s <= now else s - timedelta(days=7)


def _before_slot(vault: Vault, kind: str, parts: tuple, now: datetime, since: datetime):
    """`before <assessment> <N>d`: the assessment's day, once, from N days ahead on."""
    from keepfold import planner

    aid, n = parts[0], int(parts[1])
    return next(
        (
            f"{aid}@{a['date']}"
            for a in planner._upcoming(vault, now.date())
            if a["id"] == aid and a["days"] <= n
        ),
        None,
    )


def _quiet_slot(vault: Vault, kind: str, parts: tuple, now: datetime, since: datetime):
    """`quiet <N>m`: the last call's time, once its silence has lasted N minutes."""
    last = last_call(vault)
    silent = last is not None and now.timestamp() - last >= int(parts[0]) * 60
    return str(int(last)) if silent and last > since.timestamp() else None


def _every_slot(vault: Vault, kind: str, parts: tuple, now: datetime, since: datetime):
    """`every <N>h` or `every <N>m`: slots are N-hour or N-minute steps of the epoch, so a restart
    keeps them."""
    step = int(parts[0]) * (3600 if parts[1].lower() == "h" else 60)
    start = int(now.timestamp()) // step * step
    return str(start) if start > since.timestamp() else None


def _clock_slot(vault: Vault, kind: str, parts: tuple, now: datetime, since: datetime):
    """`daily` and `weekly`: the newest slot, if it began after the rule was first seen."""
    start = _clock(kind, parts, now)
    return start.isoformat() if start > since else None


_SLOTS = {
    "daily": _clock_slot,
    "weekly": _clock_slot,
    "every": _every_slot,
    "quiet": _quiet_slot,
    "before": _before_slot,
}


def _slot(vault: Vault, r: dict, now: datetime, since: datetime) -> str | None:
    """The slot key of the rule's newest slot if it is due to fire (after `since`, its quiet
    gate open), else None."""
    kind, parts = parse_trigger(r["trigger"])
    slot = _SLOTS[kind](vault, kind, parts, now, since)
    gate = r.get("quiet") if kind in ("daily", "weekly", "every") else None
    return slot if slot and (not gate or _quiet_for(vault, now, gate)) else None


def fire_id(rule_id: str, slot: str) -> str:
    return hashlib.sha256(f"{rule_id}\0{slot}".encode()).hexdigest()


def due(vault: Vault, now: datetime, rules: list[dict], st: dict) -> list[tuple[dict, str]]:
    """(rule, fire id) for each rule that would fire at `now`. Reads only: a rule not seen yet
    counts as seen now, so it waits for its next slot."""
    out, stamp = [], now.timestamp()
    for r in rules:
        s = st.get(r["id"], {})
        if "error" in r or not r["on"] or s.get("retry", 0) > stamp:
            continue
        try:
            since = datetime.fromisoformat(s["since"])
        except KeyError, ValueError:  # not seen yet, or a damaged stamp: wait for the next slot
            since = now
        if (slot := _slot(vault, r, now, since)) and s.get("fid") != fire_id(r["id"], slot):
            out.append((r, fire_id(r["id"], slot)))
    return out


def dry_run(vault: Vault, now: datetime | None = None) -> list[dict]:
    """`keepfold routines test`: each rule as it would act at `now`, nothing run, nothing
    written."""
    now, rules = now or datetime.now(), load(vault)
    st = state(vault)
    firing = {r["id"] for r, _ in due(vault, now, rules, st)}
    return [{**r, "fires": r["id"] in firing, "last": st.get(r["id"], {})} for r in rules]


def headless_app(root):
    """What an action reads of the app when there is none (the CLI's `routines run`)."""
    from keepfold.night import tick

    return types.SimpleNamespace(**vars(tick._app(root)), desktop=None)


def run_action(app, rule: dict, now: datetime | None = None):
    """One rule's action through night.health (so Status shows it); raises when it failed. `now`
    (local, naive) reaches the action as `rule["now"]`, for the ones that read the clock."""
    from keepfold.night import health

    name, fn = rule["action"], _hooks.get(rule["action"]) or _BUILTIN[rule["action"]]
    health.PASSES.setdefault(f"routine_{name}", LABELS.get(name, name))
    given = {**rule, "now": now} if now else rule
    return health.step(f"routine_{name}", lambda: fn(app, given), app)


def tick(app, now: datetime | None = None) -> list[str]:
    """Fire what is due at `now` (local, naive; default the clock): claim each slot, run its
    action, keep the result. Returns the ids of the rules that fired. A failure is echoed as the
    safe cause and goes into backoff; the other rules still run."""
    from keepfold.secret_rules import log_where

    now = now or datetime.now()
    if not _tick_lock.acquire(blocking=False):
        return []
    fired = []
    try:
        vault = Vault(app.root)
        rules, st = load(vault, persist=True), state(vault)
        ids = {r["id"] for r in rules}
        st = {k: v for k, v in st.items() if k in ids}  # a removed rule's memory goes
        stamped = [i for i in ids if i not in st]
        for rid in stamped:
            st[rid] = {"since": now.isoformat()}
        for r, fid in due(vault, now, rules, st):
            if app.stop.is_set():
                break
            s = st[r["id"]]
            s["fid"] = fid  # claimed first: a crash or a retry never fires the slot twice
            _save_state(vault, st)
            try:
                run_action(app, r, now)
            except Exception as e:  # noqa: BLE001  (backoff, then the next tick tries again)
                s["fails"] = s.get("fails", 0) + 1
                s.update(ok=False, fid=None)
                s["retry"] = now.timestamp() + min(BACKOFF_S * 2 ** (s["fails"] - 1), BACKOFF_MAX_S)
                app.echo(f"keepfold app: routine {r['id']} failed: {log_where(e)}")
            else:
                s.update(ok=True, fails=0, retry=0)
                fired.append(r["id"])
            s["ran"] = now.isoformat()
            _save_state(vault, st)
        if stamped:  # first sight of a rule: its `since`
            _save_state(vault, st)
    finally:
        _tick_lock.release()
    return fired


# ---- the actions ---------------------------------------------------------------------------


def _send(app, text: str) -> None:
    """A desktop notification, else the app's log line (the browser app has no desktop)."""
    d = getattr(app, "desktop", None)
    (d.notify if d else app.echo)(text)


def _notify(app, rule: dict) -> dict:
    if rule.get("template") == "deadline":
        _send(app, t("A deadline is near. Open Keepfold to see it."))
    else:
        _send(app, t("Time for your review."))
    return {"sent": 1}


def _week(app, rule: dict) -> dict:
    """The week's numbers (`keepfold week`'s planner.week_summary), counts only."""
    from keepfold import planner
    from keepfold.catalog import Catalog

    v = Vault(app.root)
    w = planner.week_summary(v, Catalog.load(v), now=datetime.now(UTC))
    _send(
        app,
        t(
            "This week: {sessions} sessions, {correct} of {grades} answers right.",
            sessions=w["sessions"],
            correct=w["correct"],
            grades=w["grades"],
        ),
    )
    return {"sessions": w["sessions"], "grades": w["grades"], "correct": w["correct"]}


def _night(app, rule: dict) -> dict:
    from keepfold.night import passes

    passes.run_new(app)  # its own guards: night on, a writable vault, no job, one tick at a time
    return {"ran": 1}


def _import(app, rule: dict) -> dict:
    """The watched folders, once. Only the running app has them (`watch_auto`)."""
    found = app.watch_auto() if hasattr(app, "watch_auto") else None
    return {"skipped": 1} if found is None else {"folders": len(found)}


def _backup(app, rule: dict) -> dict:
    """A sealed backup, when `keepfold backup setup` ran and no job runs."""
    from keepfold import backup

    if not backup.encrypted() or app.read_only() or app.jobs.running():
        return {"skipped": 1}
    backup.backup(app.root, reason="auto")
    return {"backups": 1}


def _check(app, rule: dict) -> dict:
    """The heartbeat: reviews due, open loops due and tests within 3 days, counted with no model
    and no private page; a notification only when something is."""
    from datetime import date

    from keepfold import loops, planner
    from keepfold.catalog import Catalog
    from keepfold.events import local_day

    v, day = Vault(app.root), local_day(datetime.now(UTC))
    cat = Catalog.load(v)
    states, _ = planner.current_states(v, day, cat)
    hide = planner.hidden(v, cat)
    n = sum(1 for c, st in states.items() if c not in hide and planner.is_due(st, day))
    today = date.fromisoformat(day)
    n += sum(1 for r in loops.loops(v, "open") if (d := loops.parse_day(r["due"])) and d <= today)
    n += sum(1 for a in planner._upcoming(v, today) if a["days"] <= 3)
    if n:
        _send(
            app,
            tn(
                n,
                "{n} thing is due. Open Keepfold to see it.",
                "{n} things are due. Open Keepfold to see them.",
            ),
        )
    return {"due": n}


def _remind(app, rule: dict) -> dict:
    """The reminders a chat set on loops (`remind_at`) that are due now. Its text is the loop's
    own title, cut and cleaned of links; a title that fails `claims.unsafe` gives a plain line."""
    from keepfold import claims, loops
    from keepfold.bot import poll

    def send(row: dict) -> None:
        title = " ".join(re.sub(r"\[\[|\]\]|https?://\S+", "", row["title"]).split())[:80]
        text = (
            t("A reminder is due. Open Keepfold to see it.")
            if claims.unsafe(title) or not title
            else t("Reminder: {title}", title=title)
        )
        _send(app, text)
        poll.forward(text)  # the paired phone too, when the bot is on

    return {"sent": loops.send_reminders(Vault(app.root), rule.get("now") or datetime.now(), send)}


_BUILTIN = {
    "notify": _notify,
    "week": _week,
    "night": _night,
    "import": _import,
    "backup": _backup,
    "check": _check,
    "remind": _remind,
}


def _sync(app, rule: dict) -> dict:
    """One sync round and its transports (keepfold.sync.transports) when `keepfold sync setup`
    ran. A problem with a device's bundles or a transport fails the action, so Status shows it
    and the rule backs off."""
    from keepfold.sync import relay, transports

    if relay.configured() is None:
        return {"skipped": 1}
    r = transports.sync_all(Vault(app.root))
    if r.problems:
        raise RuntimeError("; ".join(r.problems))
    return {"sent": r.round.sent, "applied": r.round.applied, "conflicts": r.round.conflicts}


register_action("sync", _sync, "Routine: sync")
