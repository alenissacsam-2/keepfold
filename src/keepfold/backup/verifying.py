"""Does the newest backup really unpack to what the vault holds? Restore a backup into a temp
folder, compare it with the live vault, and record the result."""

from __future__ import annotations

import shutil
import tempfile
from datetime import datetime
from pathlib import Path

from keepfold import taint
from keepfold.vault import Vault

from . import restoring

__all__ = (
    "_kept",
    "_unrestamp",
    "record_verified",
    "newer_line",
    "_compare_restored",
    "_compare_kept",
    "verify",
)


def _kept(root: Path) -> dict[str, Path]:
    """Pages (*.md) and event logs (events/**/*.jsonl) of `root`, by relative posix path."""
    out = {}
    for p in root.rglob("*"):
        rel = p.relative_to(root)
        if rel.parts[0] in (".git", ".keepfold") or not p.is_file():
            continue
        if p.suffix == ".md" or (rel.parts[0] == "events" and p.suffix == ".jsonl"):
            out[rel.as_posix()] = p
    return out


def _unrestamp(data: bytes) -> bytes:
    """A restored log without the format event `restore` appended (it names `restored_from`)."""
    lines = data.splitlines(keepends=True)
    if lines and b'"restored_from"' in lines[-1] and b'"format"' in lines[-1]:
        lines.pop()
    return b"".join(lines)


def record_verified(ok: bool) -> None:
    """Stamp when a backup was last restored and compared (the doctor's restore test)."""
    taint.write_config(
        lambda cfg: {
            "backup": {
                **(cfg.get("backup") or {}),
                "verified": {"at": datetime.now().date().isoformat(), "ok": ok},
            }
        }
    )


def newer_line(res: dict) -> str | None:
    """The `verify` line for edits made after the backup (expected), None when there are none."""
    n = res["newer"]
    return (
        (
            f"{len(n)} file(s) changed since the backup (expected): "
            + ", ".join(n[:5])
            + (" ..." if len(n) > 5 else "")
        )
        if n
        else None
    )


def _compare_restored(res: dict, rel: str, p: Path, live: dict[str, Path], when: float) -> None:
    """Add one restored file `rel` to the `verify` result `res`: the format event `restore`
    appended to a log does not count, and a log that only grew is a newer edit."""
    data = p.read_bytes()
    is_log = rel.endswith(".jsonl")
    if is_log:
        data = _unrestamp(data)
        res["events"] += data.count(b"\n")
    if rel not in live:
        res["extra"].append(rel)
        return
    cur = live[rel].read_bytes()
    if cur == data:
        return
    fresh = live[rel].stat().st_mtime > when
    grew = is_log and cur.startswith(data)  # logs only grow
    res["newer" if fresh or grew else "changed"].append(rel)


def _compare_kept(got: dict[str, Path], live: dict[str, Path], when: float) -> dict:
    """The `verify` result of comparing the restored files `got` with the live ones: `newer` holds
    the differences that come from edits made after the backup's time `when`."""
    res: dict = {
        "when": when,
        "missing": [],
        "extra": [],
        "changed": [],
        "newer": [],
        "pages": sum(k.endswith(".md") for k in got),
        "events": 0,
    }
    for rel, p in got.items():
        _compare_restored(res, rel, p, live, when)
    for rel, p in live.items():
        if rel not in got:
            res["newer" if p.stat().st_mtime > when else "missing"].append(rel)
    return res


def verify(
    root: Path, zp: Path, *, passphrase: str | None = None, recovery_key: str | None = None
) -> dict:
    """Restore backup `zp` into a fresh temp folder and compare it with the live vault `root`:
    {"when": zip time, "pages", "events" (counts in the backup), "missing" (live, not in the
    backup), "extra" (in the backup, deleted from the vault since: expected), "changed", "newer"
    (differences from edits made after the backup's time: expected, not failures)}. The temp
    folder, and the ledger record restore writes for its new vault id, are always deleted. Raises
    VaultError when the backup cannot be opened."""
    from keepfold import tombstone

    root, zp = Path(root).resolve(), Path(zp)
    when = zp.stat().st_mtime
    tmp, temp_id = Path(tempfile.mkdtemp(prefix="keepfold-verify-")), None
    try:
        dest = restoring.restore(
            zp, tmp / "restored", passphrase=passphrase, recovery_key=recovery_key
        )
        temp_id = tombstone._vault_id(Vault(dest))
        return _compare_kept(_kept(dest), _kept(root), when)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        if temp_id and (m := tombstone.mirror_file(temp_id)) is not None:
            m.unlink(missing_ok=True)  # the temp copy's ledger record would outlive it
