"""The audit chain: an append-only, hash-chained log of what the team server did, in
`<root>/server/audit/`. server/ is server state, not a vault, so this file writes its own files
(see DIRECT_WRITES below, which the write scan in `tests/test_writes.py` allows this file for).

    YYYY-MM.jsonl   one canonical JSON record per line, `prev` = the hash of the line before it
    head.json       {seq, hash} of the last record: a cut-off tail shows up against it
    trimmed.json    what retention removed (whole old segments), so verify still passes
    key             32 random bytes (0600): the HMAC key behind `hid`

A record holds the action, who (`actor`), how (`via`), the space, hashed page ids, the result and
a small `meta`. It never holds a query, a title or any note text: page ids are only ever stored as
`hid` (HMAC-SHA256 of `space/page-id`, 16 hex characters), and a `meta` string that is long or has
whitespace in it is replaced by a redaction marker.

Reads (`mcp.read`, `web.read`, `share.open`) are group-committed: buffered, then written in one
batch by the
`audit.flush` job every 200 ms (or by the next record call after 200 ms). Every other action is
written and fsynced before `record` returns, together with whatever reads were waiting before it.
shortcut: a crash can lose up to 200 ms of buffered reads, never a security record. A line torn
by a crash (the last line of the newest segment: no newline, or not a record) is repaired by the
next write: its bytes move to `torn-<stamp>.jsonl`, the segment is cut back to the last complete
line, and an `audit.repair` record says how many bytes and which file. Damage anywhere before the
last line is not repaired: `verify` names it."""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import sys
import threading
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

from keepfold import atomic

# The functions in this file that write directly; tests/test_writes.py allows this file for them:
DIRECT_WRITES = (
    "_key",
    "_repair",
    "_append",
    "_write_json",
    "export",
    "trim",
    "_filelock",
    "copy_to",
)

GENESIS = "0" * 64
BATCH_SECONDS = 0.2
META_MAX = 2048
BATCHED = frozenset({"mcp.read", "web.read", "share.open"})
ACTIONS = frozenset(
    BATCHED
    | {
        "server.start",
        "server.stop",
        "license.install",
        "license.remove",
        "license.check",
        "license.state",
        "auth.signin",
        "auth.fail",
        "auth.lockout",
        "auth.signout",
        "auth.bootstrap",
        "auth.invite",
        "auth.enroll",
        "token.create",
        "token.revoke",
        "kill.on",
        "kill.off",
        "oauth.register",
        "oauth.approve",
        "oauth.deny",
        "oauth.grant",
        "oauth.refresh",
        "oauth.reuse",
        "oauth.fail",
        "user.create",
        "user.update",
        "user.role",
        "user.disable",
        "user.enable",
        "user.delete",
        "space.create",
        "space.update",
        "space.delete",
        "grant.add",
        "grant.remove",
        "policy.set",
        "group.create",
        "group.delete",
        "group.member.add",
        "group.member.remove",
        "group.map",
        "group.sync",
        "scim.token.issue",
        "scim.token.revoke",
        "scim.user.create",
        "scim.user.update",
        "scim.user.deprovision",
        "scim.user.reactivate",
        "scim.group.create",
        "scim.group.update",
        "scim.group.delete",
        "mcp.write",
        "queue.propose",
        "queue.approve",
        "queue.reject",
        "forget.page",
        "forget.due",
        "forget.user",
        "hold.set",
        "hold.clear",
        "retention.pass",
        "retention.trim",
        "audit.repair",
        "export.space",
        "export.personal",
        "audit.export",
        "backup.create",
        "backup.shred",
        "restore.create",
        "share.create",
        "share.revoke",
        "connector.add",
        "connector.update",
        "connector.remove",
        "connector.credential",
        "connector.sync",
        "connector.map",
        "connector.forget",
        "import.dryrun",
        "import.run",
        "import.undo",
        "import.claim",
        "import.unclaimed.drop",
        "import.unclaimed.expire",
        "import.confirm",
        "import.confirm.undo",
        "import.fetch",
    }
)
_NAME = re.compile(r"^[\w.@+:/\-]{1,80}$")
_BINARY = getattr(os, "O_BINARY", 0)
_SPACE = re.compile(r"^[A-Za-z0-9][\w\-]{0,63}$")
_KEY = re.compile(r"^[a-z][a-z0-9_]{0,39}$")


class AuditError(ValueError):
    """An audit record or the chain was refused; the text never holds a value."""


def _dir(root: Path) -> Path:
    return Path(root) / "server" / "audit"


def _canon(obj: dict) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _now() -> datetime:  # tests move the clock
    return datetime.now(UTC)


def _stamp() -> str:
    now = _now().astimezone(UTC)
    return now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z"


# ---- the HMAC key and hid ------------------------------------------------------------------------

_keys: dict[str, bytes] = {}


def _key(root: Path) -> bytes:
    d = _dir(root)
    cached = _keys.get(str(d))
    if cached:
        return cached
    d.mkdir(parents=True, exist_ok=True)
    path = d / "key"
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        data = path.read_bytes()
    else:
        data = secrets.token_bytes(32)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
    if len(data) != 32:
        raise AuditError("the audit key is damaged")
    _keys[str(d)] = data
    return data


def hid(root: Path, space: str | None, page_id: str) -> str:
    """The audit's only name for a page: 16 hex characters of HMAC-SHA256(key, "space/page-id")."""
    msg = f"{space or '_'}/{page_id}".encode()
    return hmac.new(_key(root), msg, hashlib.sha256).hexdigest()[:16]


# ---- locks ---------------------------------------------------------------------------------------

LISTENERS: dict[str, object] = {}  # str(root) -> fn(records), set by webhooks.team_parts
_wlock = threading.RLock()  # in this process; _filelock covers the other processes (the CLI)
_plock = threading.Lock()
_pending: dict[str, list[dict]] = {}
_oldest: dict[str, float] = {}


@contextlib.contextmanager
def _filelock(root: Path) -> Iterator[None]:
    d = _dir(root)
    d.mkdir(parents=True, exist_ok=True)
    with _wlock, open(d / "lock", "a+b") as f:
        f.seek(0, os.SEEK_END)
        if f.tell() == 0:  # msvcrt locks a byte range, so the file needs a byte
            f.write(b"0")
            f.flush()
        f.seek(0)
        if sys.platform == "win32":
            import msvcrt

            msvcrt.locking(f.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(f, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(f, fcntl.LOCK_UN)


# ---- reading the chain ---------------------------------------------------------------------------


def _segments(root: Path) -> list[Path]:
    d = _dir(root)
    return sorted(d.glob("????-??.jsonl")) if d.is_dir() else []


def _read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text("utf-8"))
    except OSError, ValueError:
        return {}


def _trims(root: Path) -> list[dict]:
    return _read_json(_dir(root) / "trimmed.json").get("trims", [])


def _last_line(path: Path) -> str:
    with open(path, "rb") as f:
        f.seek(0, os.SEEK_END)
        size = f.tell()
        f.seek(max(0, size - 65536))
        lines = [ln for ln in f.read().split(b"\n") if ln.strip()]
    return lines[-1].decode("utf-8", "replace") if lines else ""


def _tail(root: Path) -> tuple[int, str]:
    """(seq, hash) of the last record: the end of the newest segment, else the last trim."""
    segs = [g for g in _segments(root) if g.stat().st_size]  # a repair can leave one empty
    if segs:
        line = _last_line(segs[-1])
        try:
            rec = json.loads(line)
            return int(rec["seq"]), str(rec["hash"])
        except ValueError, KeyError, TypeError:
            raise AuditError(
                f"the audit log's last line in {segs[-1].name} is damaged; "
                "run `keepfold business audit verify`"
            ) from None
    trims = _trims(root)
    if trims:
        t = max(trims, key=lambda x: x["last_seq"])
        return t["last_seq"], t["last_hash"]
    return -1, GENESIS


def _iter(root: Path, segs: list[Path] | None = None) -> Iterator[tuple[Path, int, str]]:
    """(segment, line number, raw line) for every non-empty line, oldest first."""
    for seg in _segments(root) if segs is None else segs:
        with open(seg, encoding="utf-8", newline="") as f:
            for n, line in enumerate(f, 1):
                if line.strip():
                    yield seg, n, line.rstrip("\n")


# ---- writing -------------------------------------------------------------------------------------


def _repair(root: Path) -> dict | None:
    """Self-repair of a crash-torn last line of the newest segment (caller holds _filelock): move
    its bytes to server/audit/torn-<stamp>.jsonl (0600), cut the segment back to the last complete
    line, fsync both. Returns the meta for the `audit.repair` record, or None if none was torn."""
    segs = _segments(root)
    if not segs:
        return None
    seg = segs[-1]
    size = seg.stat().st_size
    base = max(0, size - (1 << 20))
    with open(seg, "rb") as f:
        f.seek(base)
        data = f.read()
    if not data.strip():
        return None
    nl = data.endswith(b"\n")
    body = data[:-1] if nl else data
    cut = body.rfind(b"\n") + 1  # start of the last line, in `data`
    if cut == 0 and base > 0:
        return None  # the last line is longer than the window: leave it to verify
    last = body[cut:]
    if nl:
        try:
            rec = json.loads(last)
            if isinstance(rec, dict) and "seq" in rec and "hash" in rec:
                return None  # a complete, parseable line
        except ValueError:
            pass
    torn = data[cut:]
    stamp = _now().astimezone(UTC).strftime("%Y%m%dT%H%M%S%f")
    name = f"torn-{stamp}.jsonl"
    fd = os.open(_dir(root) / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _BINARY, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(torn)
        f.flush()
        os.fsync(f.fileno())
    with open(seg, "r+b") as f:
        f.truncate(base + cut)
        f.flush()
        os.fsync(f.fileno())
    return {"bytes": len(torn), "file": name}


def _write_json(path: Path, obj: dict) -> None:
    atomic.replace(path, _canon(obj))


def _append(root: Path, rows: list[dict]) -> None:
    """Chain `rows` after the current tail and append them (O_APPEND), fsync, then move head.json.
    The caller holds _filelock."""
    if torn := _repair(root):
        rows = [
            {
                "ts": _stamp(),
                "action": "audit.repair",
                "actor": "system",
                "via": "system",
                "space": None,
                "ids": [],
                "result": "ok",
                "meta": torn,
            },
            *rows,
        ]
    seq, prev = _tail(root)
    fds: dict[str, int] = {}
    done: list[dict] = []
    try:
        for row in rows:
            seq += 1
            body = {**row, "seq": seq, "prev": prev}
            prev = hashlib.sha256(_canon(body).encode()).hexdigest()
            done.append({**body, "hash": prev})
            line = (_canon(done[-1]) + "\n").encode()
            name = f"{row['ts'][:7]}.jsonl"
            if name not in fds:
                fds[name] = os.open(
                    _dir(root) / name, os.O_WRONLY | os.O_APPEND | os.O_CREAT | _BINARY, 0o600
                )
            os.write(fds[name], line)
        for fd in fds.values():
            os.fsync(fd)
    finally:
        for fd in fds.values():
            os.close(fd)
    _write_json(_dir(root) / "head.json", {"seq": seq, "hash": prev})
    if fn := LISTENERS.get(str(root)):  # webhooks: queue what was committed; never fail the write
        with contextlib.suppress(Exception):
            fn(done)


def _take(root: Path) -> list[dict]:
    k = str(_dir(root))
    with _plock:
        _oldest.pop(k, None)
        return _pending.pop(k, [])


def flush(root: Path) -> int:
    """Write the buffered reads now. Returns how many."""
    with _filelock(root):
        rows = _take(root)
        if rows:
            _append(root, rows)
    return len(rows)


def _clean_meta(meta: dict | None) -> dict:
    out = {}
    for k, v in (meta or {}).items():
        if not _KEY.fullmatch(k):
            raise AuditError(f"bad meta key {k!r}")
        if (
            v is None
            or isinstance(v, bool | int | float)
            or isinstance(v, str)
            and len(v) <= 64
            and not any(c.isspace() for c in v)
        ):
            out[k] = v
        else:  # note text must not get in by accident: a sentence has whitespace, a page is long
            out[k] = f"<redacted:{len(str(v))}>"
    if len(_canon(out)) > META_MAX:
        raise AuditError("meta is too large")
    return out


def record(
    root: Path,
    action: str,
    *,
    actor: str,
    via: str,
    space: str | None = None,
    ids=(),
    result: str = "ok",
    meta: dict | None = None,
) -> None:
    """One audit record. `ids` are page ids (never pre-hashed text); they are stored as `hid`s."""
    if action not in ACTIONS:
        raise AuditError(f"unknown audit action {action!r}")
    for what, v in (("actor", actor), ("via", via), ("result", result)):
        if not isinstance(v, str) or not _NAME.fullmatch(v):
            raise AuditError(f"bad audit {what}")
    if space is not None and not _SPACE.fullmatch(space):
        raise AuditError("bad audit space")
    row = {
        "ts": _stamp(),
        "action": action,
        "actor": actor,
        "via": via,
        "space": space,
        "ids": [hid(root, space, i) for i in ids],
        "result": result,
        "meta": _clean_meta(meta),
    }
    k = str(_dir(root))
    if action in BATCHED:
        with _plock:
            _pending.setdefault(k, []).append(row)
            due = time.monotonic() - _oldest.setdefault(k, time.monotonic()) >= BATCH_SECONDS
        if due:
            flush(root)
        return
    with _filelock(root):  # the reads that came before go first, in the same fsync
        _append(root, _take(root) + [row])


# ---- verify --------------------------------------------------------------------------------------


def _fail(seg, line, seq, why, **more) -> dict:
    return {
        "ok": False,
        "error": {"segment": getattr(seg, "name", seg), "line": line, "seq": seq, "why": why},
        **more,
    }


def _edited(rec: dict, raw: str, body: dict) -> str | None:
    """Why a line was edited (not the canonical text, or not its own hash), or None."""
    if raw != _canon(rec):
        return "the line was edited (not canonical)"
    if hashlib.sha256(_canon(body).encode()).hexdigest() != rec["hash"]:
        return "the record does not match its hash (edited)"
    return None


class _ChainWalk:
    """The state of `verify` while it reads the records in order: what the next record's `seq` and
    `prev` must be, the trim the first record follows, and the trims the chain itself records."""

    def __init__(self, trims: list[dict]):
        self.trims = trims
        self.trim_marks: dict[
            int, str
        ] = {}  # through_seq -> through_hash, as recorded in the chain
        self.expect_seq: int | None = None
        self.start: dict | None = None  # the trim the first record on disk follows, if any
        self.prev = GENESIS
        self.n = 0
        self.last = None

    def step(self, seg, line_no: int, raw: str) -> dict | None:
        """Check one line and move on; the failure `_fail` makes, or None when the line is good."""
        try:
            rec = json.loads(raw)
            seq, got_hash, _prev = rec["seq"], rec["hash"], rec["prev"]  # all three, or no record
            body = {k: v for k, v in rec.items() if k != "hash"}
        except ValueError, KeyError, TypeError:
            return _fail(seg, line_no, None, "not a valid record")
        if why := self._flaw(seg, rec, raw, body):
            return _fail(seg, line_no, seq, why)
        if rec["action"] == "retention.trim" and "through_seq" in (rec["meta"] or {}):
            self.trim_marks[rec["meta"]["through_seq"]] = rec["meta"].get("through_hash")
        self.expect_seq, self.prev, self.last, self.n = seq + 1, got_hash, rec, self.n + 1
        return None

    def _flaw(self, seg, rec: dict, raw: str, body: dict) -> str | None:
        """Why this record breaks the chain (a sentence for the failure), or None."""
        if why := _edited(rec, raw, body):
            return why
        if self.expect_seq is None and (why := self._anchor(rec)):  # the first record on disk
            return why
        if rec["seq"] != self.expect_seq:
            return f"expected record {self.expect_seq}: a line was deleted or moved"
        if rec["prev"] != self.prev:
            return "prev does not match the line before: lines were deleted, swapped or inserted"
        if seg.name == f"{rec['ts'][:7]}.jsonl":
            return None
        return "the record is in the wrong month's segment"

    def _anchor(self, rec: dict) -> str | None:
        """Start the walk at the first record on disk: from record 0, or from a recorded trim. The
        reason it cannot start there, or None."""
        seq, got_prev = rec["seq"], rec["prev"]
        if seq != 0:
            anchor = next(
                (t for t in self.trims if t["last_seq"] == seq - 1 and t["last_hash"] == got_prev),
                None,
            )
            if anchor is None:
                return "the chain starts mid-way, no recorded trim"
            self.start = anchor
        self.expect_seq, self.prev = seq, got_prev
        return None

    def finish(self, segs: list[Path], head: dict | None) -> dict:
        """The answer of `verify` once every line passed: the end-of-chain checks."""
        start = self.start
        if start and self.trim_marks.get(start["last_seq"]) != start["last_hash"]:
            # the trim the chain starts after must also be recorded inside the chain
            return _fail(
                segs[0],
                1,
                start["last_seq"] + 1,
                "trimmed.json names a trim the chain does not record",
            )
        last = self.last
        if head:
            top = last["seq"] if last else max((t["last_seq"] for t in self.trims), default=-1)
            if head.get("seq", -1) > top:
                return _fail(
                    segs[-1] if segs else "-",
                    self.n,
                    top,
                    f"the end of the log was cut off (head.json says record {head['seq']})",
                )
        elif self.n:
            return _fail("head.json", 0, None, "head.json is missing")
        return {
            "ok": True,
            "records": self.n,
            "segments": len(segs),
            "error": None,
            "head": last["seq"] if last else None,
            "trimmed": sum(t["records"] for t in self.trims),
        }


def verify(root: Path) -> dict:
    """Walk the whole chain. {"ok": True, "records", "segments", "head", "trimmed"} or
    {"ok": False, "error": {"segment", "line", "seq", "why"}} naming the first bad line."""
    flush(root)
    segs, trims = _segments(root), _trims(root)
    head = _read_json(_dir(root) / "head.json")
    walk = _ChainWalk(trims)
    for seg, line_no, raw in _iter(root):
        if failure := walk.step(seg, line_no, raw):
            return failure
    return walk.finish(segs, head)


# ---- reading for admins --------------------------------------------------------------------------


def _all(root: Path) -> Iterator[dict]:
    flush(root)
    for _seg, _n, raw in _iter(root):
        with contextlib.suppress(ValueError):
            yield json.loads(raw)


def _match(rec: dict, f: dict) -> bool:
    a = f.get("action")
    if a and not (rec["action"].startswith(a) if a.endswith(".") else rec["action"] == a):
        return False
    for k in ("actor", "space", "result", "via"):
        if f.get(k) and rec.get(k) != f[k]:
            return False
    if f.get("hid") and f["hid"] not in rec["ids"]:
        return False
    if f.get("since") and rec["ts"] < f["since"]:
        return False
    return not (f.get("until") and rec["ts"] > f["until"] + "￿")


def rows(root: Path, filters: dict | None, offset: int = 0, limit: int = 100) -> list[dict]:
    """Records matching `filters` (action, actor, space, result, via, hid, since, until), newest
    first. shortcut: a full scan per call; add an index when a log passes a million records."""
    f = filters or {}
    hits = [r for r in _all(root) if _match(r, f)]
    hits.reverse()
    return hits[max(0, offset) : max(0, offset) + max(0, limit)]


def export(
    root: Path,
    out: Path,
    since: str | None = None,
    until: str | None = None,
    *,
    actor: str = "system",
    via: str = "cli",
) -> int:
    """Write the records between `since` and `until` (ISO dates or timestamps, inclusive) to `out`
    as JSON lines, the chain fields included so the copy can be checked. Records an `audit.export`
    after the file exists (it is not in its own export). Returns the count."""
    keep = [_canon(r) for r in _all(root) if _match(r, {"since": since, "until": until})]
    atomic.replace(Path(out), "".join(k + "\n" for k in keep))
    record(root, "audit.export", actor=actor, via=via, meta={"records": len(keep)})
    return len(keep)


def trim(root: Path, before: str, *, actor: str = "system", via: str = "cli") -> list[str]:
    """Retention: remove whole segments older than month `before` ("YYYY-MM"), never the newest
    one. The trim is written to trimmed.json and into the chain (`retention.trim`, with the hash
    the chain now starts after) before any file goes, so verify passes and a crash loses nothing."""
    if not re.fullmatch(r"\d{4}-\d{2}", before):
        raise AuditError("before must be YYYY-MM")
    flush(root)
    with _filelock(root):
        old = [s for s in _segments(root)[:-1] if s.stem < before]
        if not old:
            return []
        entries, seq0 = [], None
        for seg in old:
            recs = [json.loads(r) for _s, _n, r in _iter(root, [seg])]
            entries.append(
                {
                    "segment": seg.name,
                    "first_seq": recs[0]["seq"],
                    "records": len(recs),
                    "last_seq": recs[-1]["seq"],
                    "last_hash": recs[-1]["hash"],
                }
            )
            seq0 = seq0 if seq0 is not None else recs[0]["seq"]
        _write_json(_dir(root) / "trimmed.json", {"trims": _trims(root) + entries})
        last = entries[-1]
        meta = {
            "segments": len(old),
            "records": sum(e["records"] for e in entries),
            "through_seq": last["last_seq"],
            "through_hash": last["last_hash"],
        }
        _append(
            root,
            [
                {
                    "ts": _stamp(),
                    "action": "retention.trim",
                    "actor": actor,
                    "via": via,
                    "space": None,
                    "ids": [],
                    "result": "ok",
                    "meta": meta,
                }
            ],
        )
        for seg in old:
            seg.unlink()
    return [s.name for s in old]


def copy_to(root: Path, dest: Path) -> None:
    """Copy server/audit/ into `dest` (a new folder) for a backup: the buffered reads are written
    first and the chain lock is held while copying, so the copy is one whole chain (a record is
    in it together with head.json, never half). The lock file is left out."""
    flush(root)
    with _filelock(root):
        shutil.copytree(_dir(root), dest, ignore=shutil.ignore_patterns("lock"))


# ---- server and CLI ------------------------------------------------------------------------------


def team_parts(root: Path, cfg) -> tuple[list, list]:
    """No routes; the job that writes buffered reads every 200 ms."""
    from keepfold_business.server import Job

    return [], [Job("audit.flush", lambda: flush(root), every=BATCH_SECONDS, on_start=False)]


def cli_audit(args: list[str]) -> int | None:
    """`keepfold business audit verify|list|export|trim ROOT ...`; the CLI passes the rest on."""
    import argparse

    import typer

    try:
        a = _audit_parser().parse_args(args)
    except argparse.ArgumentError, SystemExit:
        typer.echo(
            "usage: keepfold business audit verify|list|trim ROOT [...] | export ROOT OUT", err=True
        )
        return 2
    if not a.cmd:
        typer.echo("usage: keepfold business audit verify|list|export|trim ROOT ...", err=True)
        return 2
    root = a.root.resolve()
    if not (root / "server").is_dir():
        typer.echo(f"{root} is not a team root.", err=True)
        return 2
    return _run_audit(a, root, typer)


def _audit_parser():
    """The arguments of `keepfold business audit`."""
    import argparse

    p = argparse.ArgumentParser(prog="keepfold business audit", exit_on_error=False)
    sub = p.add_subparsers(dest="cmd")
    for name in ("verify", "list", "export", "trim"):
        s = sub.add_parser(name)
        s.add_argument("root", type=Path)
        if name == "export":
            s.add_argument("out", type=Path)
        if name in ("list", "export"):
            s.add_argument("--since")
            s.add_argument("--until")
        if name == "list":
            for f in ("action", "actor", "space", "result"):
                s.add_argument(f"--{f}")
            s.add_argument("--limit", type=int, default=50)
            s.add_argument("--offset", type=int, default=0)
        if name == "trim":
            s.add_argument("--before", required=True, help="YYYY-MM")
    return p


def _run_audit(a, root: Path, typer) -> int:
    """Run the parsed audit command `a` on the team root; returns the exit code."""
    if a.cmd == "verify":
        r = verify(root)
        if r["ok"]:
            typer.echo(f"OK: {r['records']} records in {r['segments']} segment(s)")
            return 0
        e = r["error"]
        typer.echo(
            f"BROKEN: {e['segment']} line {e['line']} (record {e['seq']}): {e['why']}", err=True
        )
        return 1
    if a.cmd == "export":
        typer.echo(f"{export(root, a.out, a.since, a.until)} records written to {a.out}")
        return 0
    if a.cmd == "trim":
        typer.echo("removed: " + (", ".join(trim(root, a.before)) or "nothing"))
        return 0
    f = {k: getattr(a, k) for k in ("action", "actor", "space", "result", "since", "until")}
    for r in rows(root, f, a.offset, a.limit):
        typer.echo(
            f"{r['ts']}  {r['action']:<16} {r['actor']:<30} {r['space'] or '-':<12} {r['result']}"
        )
    return 0
