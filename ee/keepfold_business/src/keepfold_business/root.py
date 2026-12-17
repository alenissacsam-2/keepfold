"""The team root as a thing on disk: `init` (folders, team id, evaluation start, bootstrap link),
the service unit text, and `doctor` (what `serve` would refuse on). `serve` itself is server.py."""

from __future__ import annotations

import hashlib
import json
import platform
import secrets
import shutil
import socket
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import typer
from ulid import ULID

from keepfold import doctor as core_doctor
from keepfold import fde
from keepfold_business import config as cfgmod
from keepfold_business import tls

DIRS = ("server", "server/audit", "server/tls", "server/logs", "server/exports", "users", "spaces")
EVAL_DAYS = 30  # the evaluation length; license.py owns the rules
BOOTSTRAP_HOURS = 72


def db_path(root: Path) -> Path:
    """`server/team.db` of the team root."""
    return Path(root) / "server" / "team.db"


def _db(root: Path) -> sqlite3.Connection:
    """`server/team.db` with the settings table. shortcut: `init` runs before store.py has made
    the rest of the schema, so the table is made here too; both must keep this shape and use
    CREATE TABLE IF NOT EXISTS."""
    con = sqlite3.connect(db_path(root))
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA secure_delete=ON")
    con.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    return con


def setting(root: Path, key: str) -> str | None:
    """The value of settings row `key`, or None."""
    with _db(root) as con:
        row = con.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row[0] if row else None


def set_setting(root: Path, key: str, value: str, *, replace: bool = True) -> None:
    """Write settings row `key`; with `replace` False an existing row stays."""
    verb = "INSERT OR REPLACE" if replace else "INSERT OR IGNORE"
    with _db(root) as con:  # `with` commits
        con.execute(f"{verb} INTO settings (key, value) VALUES (?, ?)", (key, value))


def audit(root: Path, action: str, **meta) -> None:
    """One audit record by the server itself; without the audit module the server log (written by
    the caller) is the only trace. Its closed action list must hold `server.start` (meta
    `unencrypted_disk`) and `server.stop`."""
    try:
        from keepfold_business import audit as chain
    except ModuleNotFoundError as e:
        if e.name != "keepfold_business.audit":
            raise
        return
    chain.record(root, action, actor="system", via="cli", meta=meta or None)


def base_url(cfg: cfgmod.TeamConfig) -> str:
    """The https address of the team server, without the port when it is 443."""
    port = "" if cfg.port == 443 else f":{cfg.port}"
    return f"https://{cfg.hosts[0]}{port}"


def init_root(root: Path, hosts: list[str] | None = None, port: int = cfgmod.DEFAULT_PORT) -> int:
    """Make (or re-open) a team root. Safe to repeat: the team id and evaluation start stay; each
    run prints a fresh single-use bootstrap link (the old one stops working)."""
    root = Path(root).resolve()
    for d in DIRS:
        (root / d).mkdir(parents=True, exist_ok=True)
    if not cfgmod.path(root).exists():
        names = [h for h in (hosts or []) if h] or [socket.gethostname(), "localhost", "127.0.0.1"]
        cfgmod.save(root, cfgmod.TeamConfig(hosts=tuple(names), port=port))
    cfg = cfgmod.load(root)
    set_setting(root, "team_id", f"t-{str(ULID()).lower()}", replace=False)
    set_setting(root, "eval_started", datetime.now(UTC).strftime("%Y-%m-%d"), replace=False)
    code = secrets.token_urlsafe(24)
    set_setting(root, "bootstrap_hash", hashlib.sha256(code.encode()).hexdigest())
    expires = (datetime.now(UTC) + timedelta(hours=BOOTSTRAP_HOURS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    set_setting(root, "bootstrap_expires", expires)
    from keepfold_business import spaces  # lazy: spaces imports the core's cli

    spaces.mark_team_root(root)  # a Vault(team_root) must not read members' vaults
    material = tls.ensure(root, cfg)
    if warn := core_doctor.lock_down(root / "server"):
        typer.echo(f"warning: {warn}", err=True)
    typer.echo(f"Team root:      {root}")
    typer.echo(f"Team id:        {setting(root, 'team_id')}")
    typer.echo(
        f"Evaluation:     {EVAL_DAYS} days from {setting(root, 'eval_started')}, "
        "up to 5 users, until a license key is installed"
    )
    if material.ca:
        typer.echo(f"CA fingerprint: {tls.fingerprint(material.ca)}")
    typer.echo(f"Start it:       keepfold business serve {root}")
    typer.echo(f"Set up the first admin (once, within {BOOTSTRAP_HOURS} hours):")
    typer.echo(f"  {base_url(cfg)}/auth/bootstrap#{code}")
    return 0


def disks(
    root: Path, cfg: cfgmod.TeamConfig, runner: Callable = fde.run, system: str | None = None
) -> list[str]:
    """Why each volume that must be encrypted is not (empty: all good). The team root's volume and
    the backup folder's; unknown counts as off."""
    targets = [("team root", Path(root))] + (
        [("backup folder", Path(cfg.backup_dir))] if cfg.backup_dir else []
    )
    return [p for what, path in targets if (p := disk_problem(what, path, runner, system))]


def disk_problem(
    what: str, path: Path, runner: Callable = fde.run, system: str | None = None
) -> str | None:
    """Why the volume holding `path` is not known to be encrypted, or None when it is."""
    s = fde.status(path, runner=runner, system=system)
    if s.on:
        return None
    return f"The {what} is not on an encrypted disk ({s.state}): {s.detail}. {fde.how_to(system)}"


def service_unit(root: Path) -> str:
    """The text of a unit that runs `serve` at boot on this OS; nothing is installed."""
    root = Path(root).resolve()
    exe = shutil.which("keepfold") or "keepfold"
    system = platform.system()
    if system == "Linux":
        return (
            f"# /etc/systemd/system/keepfold-business.service\n"
            "[Unit]\nDescription=Keepfold Business team server\n"
            "After=network-online.target\n\n"
            f"[Service]\nExecStart={exe} business serve {root}\nRestart=on-failure\n"
            f"User=keepfold\nUMask=0077\nNoNewPrivileges=true\nProtectHome=true\n\n"
            f"[Install]\nWantedBy=multi-user.target\n"
        )
    if system == "Darwin":
        return (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<plist version="1.0"><dict>\n'
            "<key>Label</key><string>com.keepfold.business</string>\n"
            f"<key>ProgramArguments</key><array><string>{exe}</string><string>business"
            f"</string><string>serve</string><string>{root}</string></array>\n"
            "<key>RunAtLoad</key><true/><key>KeepAlive</key><true/>\n</dict></plist>\n"
        )
    return (
        f'schtasks /Create /TN "Keepfold Business" /SC ONSTART /RU SYSTEM /RL HIGHEST '
        f'/TR "\\"{exe}\\" business serve \\"{root}\\"" /F\n'
    )


Row = tuple[str, str, str, str]


def _disk_rows(
    root: Path, cfg: cfgmod.TeamConfig, runner: Callable, system: str | None
) -> list[Row]:
    """One FAIL row per volume that is not known to be encrypted, else one PASS row."""
    problems = disks(root, cfg, runner, system)
    if not problems:
        return [("PASS", "Disk encryption", "the team root and backup folder are encrypted", "")]
    return [
        (
            "FAIL",
            "Disk encryption",
            p,
            "Or start with --accept-unencrypted-disk (audited, shown as a banner).",
        )
        for p in problems
    ]


def _tls_row(root: Path, cfg: cfgmod.TeamConfig) -> Row:
    """PASS with the CA fingerprint when the server's TLS material is in order, else FAIL."""
    try:
        m = tls.ensure(root, cfg) if (root / "server").is_dir() else None
        return (
            "PASS",
            "TLS",
            "TLS 1.3 only" + (f"; CA fingerprint {tls.fingerprint(m.ca)}" if m and m.ca else ""),
            "",
        )
    except (OSError, ValueError, cfgmod.ConfigError) as e:
        return ("FAIL", "TLS", f"{type(e).__name__}", "Check team.yaml's tls settings.")


def doctor_rows(root: Path, runner: Callable = fde.run, system: str | None = None) -> list[Row]:
    """(status, name, detail, fix) rows for a team root, like the core doctor's."""
    root = Path(root).resolve()
    try:
        cfg = cfgmod.load(root)
    except cfgmod.ConfigError as e:
        return [("FAIL", "team.yaml", str(e), "Fix team.yaml or run `keepfold business init`.")]
    rows: list[Row] = [("PASS", "team.yaml", f"{', '.join(cfg.hosts)} on port {cfg.port}", "")]
    if not (root / "server").is_dir():
        rows.append(
            (
                "FAIL",
                "Team root",
                f"{root} has no server/ folder",
                f"Run `keepfold business init {root}`.",
            )
        )
    rows += _disk_rows(root, cfg, runner, system)
    rows.append(_tls_row(root, cfg))
    rows.append(
        (
            "PASS" if cfg.zero_egress else "WARN",
            "Zero egress",
            "on: no connection outside the private network"
            if cfg.zero_egress
            else "off: the server may reach the internet",
            "",
        )
    )
    rows.append(_last_fetch(root))
    return rows + _connectors(root) + _exceptions(root, cfg)


def _connectors(root: Path) -> list[Row]:
    """A space with a reserved id (`conn`, `conn-…`: connector refs use them) fails, and the sync
    job stays off; each connector shows its scopes (a stale one hides its items) and last error
    word. Nothing is made: no team.db yet means no rows."""
    from keepfold_business.store import Store, db_path, reserved_space

    if not db_path(root).is_file():
        return []
    try:
        st = Store(root)
        bad = [s["id"] for s in st.spaces_list() if reserved_space(s["id"])]
        cons = st.connectors_list()
    except sqlite3.Error as e:
        return [("WARN", "Connectors", f"team.db cannot be read ({type(e).__name__})", "")]
    rows: list[Row] = (
        [
            (
                "FAIL",
                "Reserved space ids",
                f"{', '.join(bad)}: connector refs use `conn` and `conn-…`, so connectors stay off",
                "Delete or recreate the space under another id.",
            )
        ]
        if bad
        else []
    )
    return rows + [_connector_row(root, c) for c in cons]


def _connector_row(root: Path, c: dict) -> Row:
    """The doctor row of one connector: its item and scope counts and its last sync error word."""
    from keepfold_business import conn
    from keepfold_business.conn_store import ConnStore

    name = f"Connector {c['id']}"
    rd = ConnStore.reader(root, c["id"], c["kind"])
    if rd is None:
        return ("PASS", name, "not synced yet" if c["enabled"] else "turned off", "")
    try:
        n, err = rd.counts(conn.settings(c["config"]).stale_after), rd.get_cursor("sync:err")
    except (sqlite3.Error, ValueError) as e:  # one bad store or config: a row, not a crash
        return (
            "WARN",
            name,
            f"cannot be read ({type(e).__name__})",
            "The next sync sets a damaged store aside and fills a new one.",
        )
    finally:
        rd.close()
    return (
        "WARN" if n["stale"] or err else "PASS",
        name,
        f"{n['items']} items; scopes: {n['ok']} fresh, {n['stale']} stale (hidden), "
        f"{n['unknown']} waiting for their access list"
        + (f"; last sync error: {err}" if err else "")
        + ("" if c["enabled"] else "; turned off"),
        "",
    )


def _exceptions(root: Path, cfg) -> list[Row]:
    """Every connector team.yaml lists as a zero-egress exception, by host. A listing that names
    no connector fails: a typo must not look like a safe setting."""
    from keepfold_business import conn_sync
    from keepfold_business.store import Store, db_path

    if not cfg.zero_egress or not cfg.zero_egress_except_connectors:
        return []
    try:
        cons = Store(root).connectors_list() if db_path(root).is_file() else []
    except sqlite3.Error:
        return []  # `_connectors` already said so
    named, unknown = conn_sync.egress_exceptions(cfg, cons)
    return [
        (
            "WARN",
            "Zero egress exception",
            f"zero egress on, except: {host} (connector {cid})",
            "Remove it from zero_egress_except_connectors in team.yaml to refuse it.",
        )
        for cid, host in named
    ] + [
        (
            "FAIL",
            "Zero egress exception",
            f"team.yaml lists {cid}, which is not a connector",
            "Fix zero_egress_except_connectors in team.yaml.",
        )
        for cid in unknown
    ]


def _last_fetch(root: Path) -> Row:
    """The last `import fetch`: tool, host, date, item count; none yet before the first."""
    try:
        s = json.loads((root / "server" / "imports" / "last-fetch.json").read_text("utf-8"))
        return (
            "PASS",
            "Last import fetch",
            f"{s['tool']} ({s['host']}) on {s['date']}: {int(s['items'])} items",
            "",
        )
    except FileNotFoundError:
        return ("PASS", "Last import fetch", "none yet", "")
    except OSError, ValueError, KeyError, TypeError:
        return ("WARN", "Last import fetch", "server/imports/last-fetch.json cannot be read", "")


def doctor(root: Path) -> int:
    """Print the doctor rows of a team root; 1 when any row failed."""
    rows = doctor_rows(root)
    for status, name, detail, fix in rows:
        typer.echo(f"{status:<4}  {name}: {detail}")
        if fix:
            typer.echo(f"      fix: {fix}")
    return 1 if any(r[0] == "FAIL" for r in rows) else 0
