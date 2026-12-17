"""SIEM push and webhooks: each audit record is POSTed, signed, to the endpoints an admin
listed under `webhooks:` in team.yaml, and once a day the chain head ({seq, hash}) goes too, so a
SIEM holds a copy that a rewritten log cannot match (the chain is tamper-evident, not immutable).

    webhooks:
      - name: siem                     # [a-z0-9_-], unique
        url: https://siem.corp.example/hook   # https only, no credentials in it
        secret_env: KEEPFOLD_HOOK_SIEM  # NAME of an env variable; never the secret
        events: [auth., token.create, chain.head]   # optional; "x." is a prefix; default: all

Delivery. `audit._append` (after the record is committed) calls `_enqueue`, which writes one file
per endpoint to `server/webhooks/outbox/` (it survives a restart). The `webhooks.pump` job sends
them, at least once, in order, with capped exponential backoff; after MAX_TRIES an event moves to
`server/webhooks/dead/` and is counted. A down endpoint never touches the audit write or a request:
only the job waits on the network. Every request goes through `egress.fetch`; under zero_egress a
host that is not on the private network fails closed (counted, never sent another way).

Signature: HMAC-SHA256 over `<timestamp>.<body>`, headers `X-Keepfold-Timestamp` (unix seconds),
`X-Keepfold-Signature: v1=<hex>` and `X-Keepfold-Event-Id` (the dedupe key; a retry has the same
one). `verify` is what a receiver runs. The body is the audit record as audit.py stores it (hashed
page ids, no query, no title, no page text); logs here name ids and reasons, never bodies.
shortcut: the counters `delivered` and `blocked` live in memory (the dead-letter count is the files
in dead/), and one pump pass sends up to PASS_MAX events in series; add a stats file or a worker
pool when an admin needs the counts across restarts or one endpoint takes thousands an hour."""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import json
import logging
import os
import re
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from keepfold import atomic
from keepfold_business import audit, egress
from keepfold_business.config import ConfigError

log = logging.getLogger("keepfold_business.server")
MAX_TRIES = 8
BACKOFF_BASE, BACKOFF_CAP = 5.0, 3600.0
PASS_MAX = 50
HEAD_EVENT = "chain.head"
_NAME = re.compile(r"^[a-z0-9][a-z0-9_\-]{0,31}$")
_ENV = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_EVENT = re.compile(r"^[a-z][a-z0-9_.]{0,39}$")
stats = {"delivered": 0, "blocked": 0, "failed": 0}
_pass = threading.Lock()


def _dir(root: Path) -> Path:
    return Path(root) / "server" / "webhooks"


# ---- config ------------------------------------------------------------------------------------


def validate(entries) -> None:
    """Static checks at load (no DNS): https, no credentials in the URL, a unique name, the name
    of an environment variable for the secret, known-shaped event filters."""
    seen: set[str] = set()
    for e in entries:
        _check_entry(e, seen)


def _check_entry(e, seen: set[str]) -> None:
    """Refuse (ConfigError) one webhook block that is malformed; adds its name to `seen`."""
    if not isinstance(e, dict):
        raise ConfigError("team.yaml: a webhook must be a name/url/secret_env block")
    name = e.get("name")
    if not isinstance(name, str) or not _NAME.match(name) or name in seen:
        raise ConfigError("team.yaml: each webhook needs a unique name (a-z, 0-9, _ -)")
    seen.add(name)
    if not _https_without_credentials(e.get("url")):
        raise ConfigError(f"team.yaml: webhook {name}: url must be https with no credentials")
    if not isinstance(e.get("secret_env"), str) or not _ENV.match(e["secret_env"]):
        raise ConfigError(
            f"team.yaml: webhook {name}: secret_env must name an environment "
            "variable (the secret itself is never put in team.yaml)"
        )
    ev = e.get("events", [])
    if not isinstance(ev, list | tuple) or not all(
        isinstance(x, str) and _EVENT.match(x) for x in ev
    ):
        raise ConfigError(f"team.yaml: webhook {name}: events must be a list of audit actions")
    if set(e) - {"name", "url", "secret_env", "events"}:
        raise ConfigError(f"team.yaml: webhook {name}: unknown key")


def _https_without_credentials(url) -> bool:
    """Is `url` an https URL with a host and no user name or password in it?"""
    try:
        parts = urlsplit(url) if isinstance(url, str) else None
        return bool(
            parts
            and parts.scheme == "https"
            and parts.hostname
            and not (parts.username or parts.password)
        )
    except ValueError:
        return False


def _wants(ep: dict, action: str) -> bool:
    ev = ep.get("events") or []
    return not ev or any(action.startswith(x) if x.endswith(".") else action == x for x in ev)


# ---- signing -----------------------------------------------------------------------------------


def sign(secret: str, timestamp: int | str, body: bytes) -> str:
    """The `v1=<hex>` HMAC-SHA256 signature of `<timestamp>.<body>` under `secret`."""
    mac = hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256)
    return "v1=" + mac.hexdigest()


def verify(
    secret: str, headers: dict, body: bytes, tolerance_s: int = 300, now: float | None = None
) -> bool:
    """A receiver's check: the signature matches (constant-time) and the timestamp is within
    `tolerance_s` of now. Header names are matched without regard to case."""
    h = {k.lower(): v for k, v in headers.items()}
    ts, sig = h.get("x-keepfold-timestamp", ""), h.get("x-keepfold-signature", "")
    try:
        stale = abs((time.time() if now is None else now) - int(ts)) > tolerance_s
    except TypeError, ValueError:
        return False
    return not stale and hmac.compare_digest(sign(secret, ts, body), str(sig))


# ---- outbox ------------------------------------------------------------------------------------


def _payload(etype: str, event_id: str, rec: dict) -> str:
    return audit._canon(
        {"id": event_id, "type": etype, "seq": rec["seq"], "hash": rec["hash"], "record": rec}
    )


def _put(root: Path, ep: dict, etype: str, event_id: str, rec: dict) -> None:
    out = _dir(root) / "outbox"
    out.mkdir(parents=True, exist_ok=True)
    tag = hashlib.sha256(event_id.encode()).hexdigest()[:8]
    item = {
        "id": event_id,
        "ep": ep["name"],
        "type": etype,
        "body": _payload(etype, event_id, rec),
        "tries": 0,
        "next_at": 0.0,
    }
    atomic.replace(out / f"{rec['seq']:012d}-{ep['name']}-{tag}.json", json.dumps(item))


def _enqueue(root: Path, eps: tuple[dict, ...], recs: list[dict]) -> None:
    for rec in recs:
        for ep in eps:
            if _wants(ep, rec["action"]):
                _put(root, ep, rec["action"], rec["hash"], rec)


def _dead(root: Path, f: Path, why: str) -> None:
    d = _dir(root) / "dead"
    d.mkdir(parents=True, exist_ok=True)
    item = json.loads(f.read_text("utf-8"))
    atomic.replace(d / f.name, json.dumps({**item, "reason": why}))
    f.unlink()


def counts(root: Path) -> dict:
    """pending and dead-lettered events (from disk) and this process's delivered/blocked/failed."""
    n = lambda sub: len(list((_dir(root) / sub).glob("*.json")))  # noqa: E731
    return {"pending": n("outbox"), "dead": n("dead"), **stats}


def _head(root: Path, eps: tuple[dict, ...]) -> None:
    """Once a day (UTC, from the audit clock) queue a chain.head event of head.json."""
    day = audit._now().astimezone(audit.UTC).strftime("%Y-%m-%d")
    mark = _dir(root) / "head-sent.json"
    if audit._read_json(mark).get("day") == day:
        return
    head = audit._read_json(audit._dir(root) / "head.json")
    if "seq" not in head:
        return
    rec = {"seq": head["seq"], "hash": head["hash"], "action": HEAD_EVENT, "day": day}
    for ep in eps:
        if _wants(ep, HEAD_EVENT):
            _put(root, ep, HEAD_EVENT, f"{HEAD_EVENT}:{day}", rec)  # same id if a crash repeats it
    _dir(root).mkdir(parents=True, exist_ok=True)
    atomic.replace(mark, json.dumps({"day": day}))


# ---- delivery ----------------------------------------------------------------------------------


def _send(ep: dict, item: dict, zero_egress: bool) -> None:
    secret = os.environ.get(ep["secret_env"], "")
    if not secret:
        raise egress.EgressError("no_secret")
    body, ts = item["body"].encode(), int(time.time())
    egress.fetch(
        ep["url"],
        body=body,
        expect_json=False,
        zero_egress=zero_egress,
        headers={
            "Content-Type": "application/json",
            "X-Keepfold-Event-Id": item["id"],
            "X-Keepfold-Timestamp": str(ts),
            "X-Keepfold-Signature": sign(secret, ts, body),
        },
    )


def pump(root: Path, cfg, now: float | None = None) -> int:
    """One pass: queue the daily head if due, then send what is due. Returns how many were sent."""
    eps = {e["name"]: e for e in cfg.webhooks}
    if not eps or not _pass.acquire(blocking=False):
        return 0
    sent, tried, skip = 0, 0, set()
    try:
        _head(root, tuple(eps.values()))
        now = time.time() if now is None else now
        for f in sorted((_dir(root) / "outbox").glob("*.json")):
            if tried >= PASS_MAX:
                break
            result = _pump_one(root, f, eps, skip, now=now, zero_egress=cfg.zero_egress)
            tried += result is not None
            sent += result == "sent"
    finally:
        _pass.release()
    return sent


def _pump_one(
    root: Path, f: Path, eps: dict, skip: set[str], *, now: float, zero_egress: bool
) -> str | None:
    """Send the outbox file `f` if it is due. None: not tried (held, unreadable, its endpoint is
    gone, or backing off); else "sent" or "failed". A failed endpoint is added to `skip`."""
    # {seq}-{ep}-{tag}.json: a held endpoint's files are skipped unread, so a down
    # endpoint with a long queue cannot starve a healthy one
    name = f.stem.partition("-")[2].rpartition("-")[0]  # "" for a stray name: read below
    if name in skip:
        return None
    try:
        item = json.loads(f.read_text("utf-8"))
    except OSError, ValueError:
        with contextlib.suppress(OSError):
            f.rename(f.with_suffix(".bad"))
        return None
    ep = eps.get(item["ep"])
    if ep is None:
        _dead(root, f, "endpoint_gone")
        return None
    if item["next_at"] > now:  # in order: a backing-off event holds its endpoint
        skip.add(item["ep"])
        return None
    try:
        _send(ep, item, zero_egress)
    except (egress.EgressError, OSError) as e:
        _failed(root, f, item, e, ep=ep, now=now)
        skip.add(item["ep"])
        return "failed"
    f.unlink()
    stats["delivered"] += 1
    return "sent"


def _failed(root: Path, f: Path, item: dict, e: Exception, *, ep: dict, now: float) -> None:
    """Count a failed send, log its reason, and either back the event off or, after MAX_TRIES,
    move it to dead/."""
    why = str(e) or type(e).__name__
    blocked = why in ("zero_egress", "link_local", "https_only")
    stats["blocked" if blocked else "failed"] += 1
    item["tries"] += 1
    log.info(
        "webhook %s event %s failed: %s (try %d)", ep["name"], item["id"][:16], why, item["tries"]
    )
    if item["tries"] >= MAX_TRIES:
        atomic.replace(f, json.dumps(item))
        _dead(root, f, why)
    else:
        item["next_at"] = now + min(BACKOFF_CAP, BACKOFF_BASE * 2 ** item["tries"])
        atomic.replace(f, json.dumps(item))


# ---- server ------------------------------------------------------------------------------------


def team_parts(root: Path, cfg) -> tuple[list, list]:
    """No routes; the pump job (every 2 s). Refuses to start with zero_egress on and a webhook
    host outside the private network (the OIDC rule), and hooks the audit chain."""
    from keepfold_business.server import Job

    if not cfg.webhooks:
        audit.LISTENERS.pop(str(root), None)
        return [], []
    if cfg.zero_egress:
        for e in cfg.webhooks:
            if not egress._private(e["url"]):
                raise ConfigError(
                    f"webhook {e['name']}: zero_egress is on and the host is outside "
                    "the private network"
                )
    eps = tuple(cfg.webhooks)
    for e in eps:
        if not os.environ.get(e["secret_env"]):  # the name only, never a value
            log.warning(
                "webhook %s: environment variable %s is empty or unset; deliveries will "
                "fail until it is set",
                e["name"],
                e["secret_env"],
            )
    audit.LISTENERS[str(root)] = lambda recs: _enqueue(root, eps, recs)
    return [], [Job("webhooks.pump", lambda: pump(root, cfg), every=2.0, on_start=False)]
