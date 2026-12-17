"""`keepfold business join` and `leave`: a member's computer joins a team.

`connect` takes the join code (the raw `kft_…` token the team web page shows once; there is no
other format), fetches the TLS certificates the server presents, and pins the one whose SHA-256
fingerprint the person confirmed: typed from the admin's Settings page (`fingerprint`), or shown
and answered y/N (`ask`). Nothing is trusted silently: with neither, it refuses. It then checks the
token against the server, writes `~/.keepfold/team.json` `{url, token, ca}` owner-only, and points
each installed AI app's Keepfold entry at `keepfold business bridge` and its hook at `keepfold
business hook` through core `ai_apps.py` (which backs every file up first); with the Claude
Code plugin on, nothing is written for Claude Code: the plugin's own `keepfold mcp` and `keepfold
prime-hook` hand over to the team once team.json exists (core `taint.to_team`). What it changed is
kept in `~/.keepfold/team-join.json` (no secret in it), so `leave` can put each file back from its
backup, and delete team.json. The code is read from stdin by the CLI, never from an argument."""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import re
import socket
import ssl
import subprocess
import sys
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from keepfold import atomic
from keepfold import egress as core
from keepfold._proc import NO_WINDOW

TEAM_FILE = (".keepfold", "team.json")  # what the bridge and the hook read
RECORD_FILE = (".keepfold", "team-join.json")  # what `connect` changed, for `leave`
CODE_RE = re.compile(r"kft_[\w-]{8,200}")


class JoinError(Exception):
    """Joining or leaving a team cannot go on; the text is shown to the person."""


def _file(parts) -> Path:
    return Path.home().joinpath(*parts)


def normalize(fp: str) -> str:
    """A SHA-256 fingerprint as 64 lower-case hex characters, from `AB:CD:…` or plain hex."""
    h = str(fp).replace(":", "").replace(" ", "").lower()
    if not re.fullmatch(r"[0-9a-f]{64}", h):
        raise JoinError("A fingerprint is 64 hex characters (the SHA-256), with or without colons.")
    return h


def show(h: str) -> str:
    """`AB:CD:…`, as the admin's Settings page shows it."""
    h = h.upper()
    return ":".join(h[i : i + 2] for i in range(0, 64, 2))


def sha(der: bytes) -> str:
    """The SHA-256 of a DER certificate, as lower-case hex."""
    return hashlib.sha256(der).hexdigest()


def chain(host: str, port: int, timeout: float = 5.0) -> list[bytes]:
    """The certificates (DER) the server presents, its own first, without trusting any: the
    caller compares a fingerprint before it pins one. TLS 1.3 only, as the server is."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    try:  # a raw socket, because urllib cannot give an unverified chain; the address is still
        # checked (not link-local or metadata, as core's pin) and connected to as checked
        for addr in core.check(host, port, public_only=False):
            try:
                s = socket.create_connection((addr, port), timeout=timeout)
                break
            except OSError as e:
                last = e
        else:
            raise last
        with s, ctx.wrap_socket(s, server_hostname=host) as t:
            return list(t.get_unverified_chain() or [t.getpeercert(binary_form=True)])
    except OSError as e:
        raise JoinError(
            f"Cannot reach {host}:{port} over TLS 1.3 ({type(e).__name__}); check the address."
        ) from None


def _private(path: Path, text: str) -> str | None:
    """Write `path` (temp file, then os.replace) readable by this account only: mode 0600; on
    Windows only this account, SYSTEM and Administrators (icacls, inheritance off). A warning
    when the permissions could not be set, else None."""
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic.replace(path, text)
    if sys.platform != "win32":
        os.chmod(path, 0o600)
        return None
    from keepfold import doctor

    try:
        me = doctor._my_sid()
        if not me:
            return f"Could not tell who owns {path.name}; its permissions are the default."
        icacls = doctor._system32("icacls.exe")
        for args in (
            ["/grant:r", *(f"*{s}:F" for s in (me, doctor._SYSTEM, doctor._ADMINS))],
            ["/inheritance:r"],
        ):
            r = subprocess.run(
                [icacls, str(path), *args, "/Q"],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=60,
                stdin=subprocess.DEVNULL,
                creationflags=NO_WINDOW,
            )
            if r.returncode:
                return f"Could not make {path.name} owner-only: {(r.stdout + r.stderr).strip()}"
    except (OSError, subprocess.SubprocessError) as e:
        return f"Could not make {path.name} owner-only: {e}"
    return None


def _sha_file(p: Path) -> str | None:
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None


def connect(
    url: str,
    code: str,
    apps: list[str] | None = None,
    fingerprint: str | None = None,
    ask: Callable[[str], bool] | None = None,
) -> dict:
    """Join the team at `url` with the join `code`. `fingerprint`: the CA fingerprint the person
    typed; else `ask(shown fingerprint) -> bool` must say yes; with neither, nothing is trusted.
    `apps`: AI app ids to point at the team (default: every one installed). Returns {url,
    fingerprint, rows (what changed in each app), warnings}. Raises JoinError."""
    u = _team_url(url)
    code = _join_code(code)
    base = f"https://{u.netloc}"
    ders = chain(u.hostname, u.port or 443)
    pick = _pinned_certificate(ders, fingerprint, ask)
    ca = ssl.DER_cert_to_PEM_cert(pick)
    _check_token(base, code, ca)
    warnings = [
        w
        for w in [
            _private(
                _file(TEAM_FILE),
                json.dumps({"url": base, "token": code, "ca": ca}, indent=2) + "\n",
            )
        ]
        if w
    ]
    rows, chosen, warning = _point_apps(base, apps)
    if warning:
        warnings.append(warning)
    return {
        "url": base,
        "fingerprint": show(sha(pick)),
        "rows": rows,
        "warnings": warnings,
        "notes": _notes(chosen),
    }


def _team_url(url: str):
    """The team address, split; JoinError unless it is a plain https URL with a host."""
    u = urlsplit(str(url).strip())
    if u.scheme != "https" or not u.hostname or u.username or u.password:
        raise JoinError("The team address starts with https://.")
    return u


def _join_code(code: str) -> str:
    code = str(code).strip()
    if not CODE_RE.fullmatch(code):
        raise JoinError(
            "That is not a join code: it starts with kft_ (the team page shows it once "
            "when a token is created)."
        )
    return code


def _pinned_certificate(
    ders: list[bytes], fingerprint: str | None, ask: Callable[[str], bool] | None
) -> bytes:
    """The certificate (DER) to pin: the one the typed `fingerprint` names, else the CA the person
    confirms through `ask`. JoinError when neither is given, or it does not match."""
    if fingerprint is not None:
        want = normalize(fingerprint)
        pick = next((d for d in ders if sha(d) == want), None)
        if pick is None:
            raise JoinError(
                f"The server's fingerprint is {show(sha(ders[-1]))}, not the one you "
                "gave. Nothing was changed; ask the team admin which one is right."
            )
        return pick
    if ask is None:
        raise JoinError("Give the server's fingerprint (from the team admin's Settings page).")
    pick = ders[-1]  # the CA when the server sends one, else its own certificate
    if not ask(show(sha(pick))):
        raise JoinError("Not trusted; nothing was changed.")
    return pick


def _check_token(base: str, code: str, ca: str) -> None:
    """Ask the server whether it accepts the join code, over the pinned certificate."""
    from keepfold_business import hook

    try:
        status, _ = hook.post(base, code, ca, f"{hook.HOOK_PATH}?client=claude-code", "{}", 8.0)
    except (OSError, http.client.HTTPException) as e:
        raise JoinError(
            f"The server did not answer the token check ({type(e).__name__})."
        ) from None
    if status in (401, 403):
        raise JoinError("The server did not accept that join code (revoked, expired or mistyped).")
    if status != 200:
        raise JoinError(f"The server answered {status} to the token check.")


def _point_apps(base: str, apps: list[str] | None) -> tuple[list, list, str | None]:
    """Point each chosen AI app at the team and record what changed, for `leave`: (the rows, the
    apps chosen, a warning when the record could not be made owner-only)."""
    from keepfold import ai_apps, clients

    override = ai_apps.Override(clients.mcp_command(), ["business", "bridge"], "business hook")
    chosen = [t for t in ai_apps.targets() if apps is None or t.id in apps]
    files = {f: _sha_file(f) for t in chosen for f in ai_apps._app_files(t)}
    start = datetime.now().strftime(ai_apps._STAMP)
    rows = ai_apps.apply_all({t.id: True for t in chosen}, override)
    old = _earlier_record()
    _add_changed_files(old, chosen, files, start)
    warning = _private(
        _file(RECORD_FILE), json.dumps({"url": base, "files": list(old.values())}, indent=2)
    )
    return rows, chosen, warning or None


def _earlier_record() -> dict[str, dict]:
    """The files an earlier join changed, by path: a second join keeps the first one's backups,
    which hold the personal setup."""
    try:
        return {r["file"]: r for r in json.loads(_file(RECORD_FILE).read_text("utf-8"))["files"]}
    except OSError, ValueError, KeyError, TypeError:
        return {}


def _add_changed_files(old: dict, chosen: list, before: dict, start: str) -> None:
    """Add to `old` each file of the chosen apps that the join changed (its hash now differs from
    `before`), with the backup the join made of it."""
    from keepfold import ai_apps

    for t in chosen:
        for f in ai_apps._app_files(t):
            if (now := _sha_file(f)) != before[f] and now is not None:
                first = {
                    "app": t.id,
                    "file": str(f),
                    "backup": str(ai_apps.first_backup_since(f, start) or "")
                    if before[f] is not None
                    else "",
                }
                old[str(f)] = {**old.get(str(f), first), "sha": now}


def _notes(chosen: list) -> list[str]:
    """What the join output adds: the Claude Code plugin now serves the team (no entry or hook was
    written for it), and a personal vault already here stays on disk, untouched."""
    from keepfold import doctor, taint

    notes = []
    if any(t.id == "claude-code" for t in chosen) and doctor.plugin_enabled():
        notes.append(
            "Claude Code: its Keepfold plugin now serves the team, so no other Keepfold "
            "entry was written for it."
        )
    v = taint.config().get("vault")
    if isinstance(v, str) and v and Path(v).expanduser().is_dir():
        notes.append(
            f"Your AI apps now use your personal space on the team. Your local notes in "
            f"{v} stay on disk as they are; `keepfold business leave` points the apps "
            "back at them."
        )
    return notes


def leave() -> dict:
    """Undo `connect`: each file it changed goes back to the backup it made (the file as it was
    before the join), a file the join created goes, and team.json is deleted. A file changed since
    is not overwritten: Keepfold's entries are taken out of it instead. Returns {rows, warnings}."""
    rec_path, team = _file(RECORD_FILE), _file(TEAM_FILE)
    try:
        rec = json.loads(rec_path.read_text("utf-8")) if rec_path.is_file() else None
    except OSError, ValueError:
        rec = None
    rows, warnings, removed = [], [], set()
    for r in (rec or {}).get("files", []):
        f, app = Path(r["file"]), r["app"]
        now = _sha_file(f)
        try:
            undone, warning = _undo_file(r, f, app, now, removed)
        except (OSError, ValueError, KeyError) as e:
            warnings.append(f"{f}: {e}")
            continue
        rows += undone
        if warning:
            warnings.append(warning)
    if rec is None:
        warnings.append(
            "No record of the apps' changes was found, so they were not touched: "
            "connect them again in the app (Setup, Connect AI apps)."
        )
    for p in (team, rec_path):
        try:
            p.unlink(missing_ok=True)
        except OSError as e:
            warnings.append(f"{p.name} could not be deleted: {e}")
    return {"rows": rows, "warnings": warnings}


def _undo_file(
    r: dict, f: Path, app: str, now: str | None, removed: set[str]
) -> tuple[list[dict], str | None]:
    """Undo the join for one recorded file (`now` is its hash): (the rows, a warning). `removed`
    holds the apps whose Keepfold entries were already taken out."""
    from keepfold import ai_apps

    if now is None:
        return [], None  # already gone
    bak = Path(r["backup"]) if r["backup"] else None
    if now == r["sha"] and bak is None:  # the join made it
        ai_apps.backup(f)
        f.unlink()
        return [{"app": app, "file": str(f), "change": "removed"}], None
    if now == r["sha"] and bak.is_file():
        ai_apps.backup(f)  # a leave can itself be undone
        atomic.replace(f, bak.read_bytes())
        return [{"app": app, "file": str(f), "change": "restored"}], None
    if app in removed:  # changed since (or its backup is gone): only Keepfold's go
        return [], None
    removed.add(app)
    t = ai_apps.by_id()[app]  # Claude Code's plugin is never uninstalled here
    rows = [
        {"app": app, **x}
        for x in (t.remove_team() if hasattr(t, "remove_team") else t.remove())
        if x["change"] != "none"
    ]
    warning = (
        f"{f.name} changed since you joined, so Keepfold took its own "
        "entries out instead of restoring the old file."
    )
    return rows, warning


def _say(res: dict) -> None:
    import typer

    for r in res.get("rows", []):
        name = Path(r["file"]).name if r.get("file") else ""
        typer.echo(
            f"  {r.get('label') or r.get('app', '')}: {r.get('change')} {name} "
            f"{r.get('detail', '')}".rstrip()
        )
    for w in res.get("warnings", []):
        typer.echo(f"warning: {w}", err=True)


def cli_join(url: str, fingerprint: str | None) -> int:
    """The CLI's `join`: the code from stdin (a prompt without echo on a terminal, one line when
    piped), the fingerprint asked y/N unless `--fingerprint` gave it."""
    import typer

    code = (
        typer.prompt("Join code", hide_input=True) if sys.stdin.isatty() else sys.stdin.readline()
    )

    def ask(fp: str) -> bool:
        return typer.confirm(
            f"The server's fingerprint (SHA-256) is\n  {fp}\nDoes it match the "
            "one on your team admin's Settings page?",
            default=False,
        )

    try:
        res = connect(url, code, None, fingerprint, ask)
    except JoinError as e:
        typer.echo(f"keepfold business join: {e}", err=True)
        return 1
    typer.echo(f"Joined {res['url']} (server fingerprint {res['fingerprint']}).")
    _say(res)
    for n in res["notes"]:
        typer.echo(n)
    return 0


def cli_leave() -> int:
    """Run `keepfold business leave`; the exit code."""
    import typer

    res = leave()
    typer.echo("Left the team.")
    _say(res)
    return 0
