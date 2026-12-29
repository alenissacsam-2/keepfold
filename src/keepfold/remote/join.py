"""`keepfold remote join` and `leave`, without the terminal: probe the server over ssh, check it
fits this computer, point the AI apps at `keepfold remote mcp` (with backups), record what changed
so `leave` can undo exactly that. The CLI (cli/remote.py) shows plans and asks; nothing here
prompts. The undo is this module's own: it restores the backups `ai_apps` left, or takes only
Keepfold's entries out of a file that changed since."""

from __future__ import annotations

import hashlib
import json
import shutil
from datetime import datetime
from pathlib import Path

from keepfold.remote import CLIENT_PROTOCOLS, config, remote_json_path, state_dir, transport
from keepfold.remote.config import Remote

PROBE_S = 20  # wall clock of each probe
NO_VAULT = "the server has no Keepfold vault yet; on the server run `keepfold setup --yes`"
NO_JSON = "the server's answer is not one JSON object"


class JoinError(Exception):
    """A join step failed; the message is one plain sentence for a person (exit 1)."""


def record_path() -> Path:
    """~/.keepfold/remote-join.json: the app files join changed (no secret, owner-only anyway)."""
    return remote_json_path().with_name("remote-join.json")


def _ask(cfg: Remote, tokens: list[str]) -> dict:
    """Run `tokens` on the server and return its one JSON object; JoinError otherwise."""
    res = transport.run(cfg, tokens, None, PROBE_S)
    cls = transport.classify(res.code, res.stderr_tail, res.stdout[:200])
    if res.code == 3 and cls != "protocol":  # `status` found no vault
        raise JoinError(NO_VAULT)
    if cls != "ok":
        raise JoinError(
            transport.message(cls, cfg, code=res.code, tail=res.stderr_tail, seconds=PROBE_S)
        )
    try:
        data = json.loads(res.stdout.decode("utf-8"))
    except ValueError:
        raise JoinError(transport.message("noise", cfg)) from None
    if not isinstance(data, dict):
        raise JoinError(NO_JSON)
    return data


def probe_version(cfg: Remote) -> dict:
    """The server's `keepfold version --json`."""
    return _ask(cfg, [cfg.keepfold_path, "version", "--json"])


def probe_status(cfg: Remote) -> dict:
    """The server's `keepfold status --json` (for its vault when `cfg.vault` is set)."""
    vault = ["--vault", cfg.vault] if cfg.vault else []
    data = _ask(cfg, [cfg.keepfold_path, "status", "--json", *vault])
    if not isinstance(data.get("vault"), dict) or not data["vault"].get("exists"):
        raise JoinError(NO_VAULT)
    return data


def compatible(local_version: str, info: dict) -> str | None:
    """Why this computer and the server (`info`: its `version --json`) cannot work together, or
    None. The protocol must be one this client speaks; 0.x versions must match in major and
    minor, later ones in major; patch differences pass."""
    from keepfold.mcp_proxy import _vkey

    if info.get("remote_protocol") not in CLIENT_PROTOCOLS:
        return transport.MESSAGES["protocol"]
    theirs = str(info.get("version", ""))
    a, b = _vkey(local_version), _vkey(theirs)
    width = 2 if (a[:1] or (0,)) == (0,) else 1
    if not b or a[:width] != b[:width]:
        return (
            f"this computer runs {local_version} and the server {theirs or 'an unknown version'}; "
            "update the older one with `uv tool upgrade keepfold`."
        )
    return None


def _sha(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def point_apps(want: dict, override) -> tuple[list[dict], list[dict]]:
    """Apply `override` (the `remote mcp` entry) to the apps in `want` ({id: True}) and return
    (apply rows, the records of the files that changed: app, file, backup, sha after). `backup`
    is "" for a file the change created (leave deletes it)."""
    from keepfold import ai_apps

    chosen = [t for t in ai_apps.targets() if t.id in want]
    before = {(t.id, f): _sha(f) for t in chosen for f in ai_apps._app_files(t)}
    start = datetime.now().strftime(ai_apps._STAMP)
    rows = ai_apps.apply_all(want, override)
    records = []
    for (app_id, f), old in before.items():
        new = _sha(f)
        if new is None or new == old:
            continue
        bak = ai_apps.first_backup_since(f, start)
        keep = bak is not None and bak.suffix == ".bak"
        records.append(
            {"app": app_id, "file": str(f), "backup": str(bak) if keep else "", "sha": new}
        )
    return rows, records


def record(host: str, files: list[dict]) -> None:
    """Save what join changed, for `leave`."""
    from keepfold import atomic, ownerfile

    text = json.dumps({"host": host, "files": files}, indent=2) + "\n"
    atomic.replace(record_path(), text, prepare=ownerfile.secure)
    ownerfile.secure(record_path())


def _undo_one(item: dict, notes: list[str]) -> bool:
    """Undo one recorded file: restore its backup, delete a file join created, or (when it
    changed since) take only Keepfold's entries out. False when it could not be done."""
    from keepfold import ai_apps, atomic

    f, bak = Path(item["file"]), item["backup"]
    now = _sha(f)
    if now is None:
        notes.append(f"{f} is already gone")
        return True
    if now == item["sha"] and (not bak or Path(bak).is_file()):
        if bak:
            atomic.replace(f, Path(bak).read_bytes())
        else:
            f.unlink()
        notes.append(f"{'restored' if bak else 'removed '} {f}")
        return True
    notes.append(f"warning: {f} changed after the join; only Keepfold's entries were taken out")
    app = ai_apps.by_id().get(item["app"])
    rows = app.remove() if app else []
    return bool(app) and all(r["change"] != "error" for r in rows)


def leave() -> tuple[list[str], bool]:
    """Undo the join: the apps' files from the record, the shared ssh connection, then
    remote.json, the record and the state folder. (lines to print, ok)."""
    notes, ok = [], True
    try:
        cfg = config.load()
    except config.RemoteConfigError:
        cfg = None
    try:
        recorded = json.loads(record_path().read_text(encoding="utf-8"))["files"]
    except OSError, ValueError, KeyError, TypeError:
        recorded = None
        notes.append(
            "warning: the apps were not touched (no record of the join): connect them again "
            "(Setup, Connect AI apps)"
        )
    for item in recorded or []:
        try:
            ok &= _undo_one(item, notes)
        except (OSError, KeyError, TypeError, ValueError) as e:
            notes.append(f"warning: could not undo a recorded file ({type(e).__name__})")
            ok = False
    if cfg:
        transport.close_master(cfg)
    remote_json_path().unlink(missing_ok=True)
    record_path().unlink(missing_ok=True)
    shutil.rmtree(state_dir(), ignore_errors=True)
    return notes, ok
