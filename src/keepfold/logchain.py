"""Tamper evidence for the event log: checkpoints and the check against them.

An event line is never changed. A checkpoint covers one event file
(`events/YYYY/MM/<session>.jsonl`) up to a line count and is one line of
`.keepfold/log-checkpoints.jsonl`:

    {"v", "file", "from", "n", "size", "chain", "ts", "kid", "note"?, "dig", "sig"}

`dig` holds 16 hex characters of SHA-256 per line from `from` to `n` (they name the first line
that differs). `chain` runs over the full SHA-256 of every line (`sha256(chain + line hash)`, from
32 zero bytes), so it is what makes an edit impossible to hide; `size` is the byte count covered,
so the next checkpoint hashes only what was appended since. `sig` is this device's Ed25519
signature over `LABEL + canonical(the record without dig and sig)`; `kid` and `sig` are null when
no device key is enrolled, and such a checkpoint only catches accidental changes. The appending
path of the log is not touched: checkpoints come from `keepfold verify log --checkpoint`, the night
pass and the end of an MCP session. A legitimate rewrite of an event file (a forget, an undo) calls
`rewritten`, which replaces that file's checkpoints with one signed one carrying a note.
Every write goes through `Vault.write_text`.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

from cryptography.exceptions import InvalidSignature

from keepfold import devicekeys
from keepfold.vault import Vault

SIDECAR = ".keepfold/log-checkpoints.jsonl"
LABEL = b"keepfold log-checkpoint v1\0"
ZERO = "0" * 64
DIG = 8  # bytes of each line's hash kept in `dig` (16 hex characters)
BODY = ("v", "file", "from", "n", "size", "chain", "ts", "kid", "note")  # what `sig` covers
_HEX64 = re.compile(r"[0-9a-f]{64}")
_HEX = re.compile(r"[0-9a-f]*")
TAMPER = ("tampered", "deleted")  # a rewrite may explain these, never a bad signature


@dataclass
class Problem:
    kind: str  # tampered, deleted, bad_signature or damaged
    text: str
    line: int | None = None
    event_id: str | None = None


@dataclass
class FileReport:
    file: str
    lines: int = 0
    covered: int = 0
    new: int = 0
    problems: list[Problem] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


@dataclass
class Report:
    files: list[FileReport]
    damaged_rows: int
    signing: bool  # this computer has a device key enrolled in the vault

    @property
    def bad_files(self) -> list[FileReport]:
        return [f for f in self.files if f.problems]

    @property
    def ok(self) -> bool:
        return not self.bad_files and not self.damaged_rows

    def to_json(self) -> dict:
        return {
            "ok": self.ok,
            "signing": self.signing,
            "damaged_rows": self.damaged_rows,
            "files": [asdict(f) for f in self.files],
        }


# ---- reading ----------------------------------------------------------------------------------


def _events_dir(vault: Vault) -> Path:
    return vault.root / "events"


def _rel(vault: Vault, path: Path) -> str:
    return Path(path).relative_to(_events_dir(vault)).as_posix()


def _event_files(vault: Vault) -> list[Path]:
    return sorted(_events_dir(vault).glob("*/*/*.jsonl"))


def _complete(data: bytes) -> list[bytes]:
    """The lines that end in a newline; what follows the last one is a torn line or nothing."""
    lines = data.split(b"\n")
    lines.pop()
    return lines


def _line_hashes(lines: list[bytes]) -> list[bytes]:
    return [sha256(line).digest() for line in lines]


def _chain(start: str, hashes: list[bytes]) -> str:
    h = bytes.fromhex(start)
    for line_hash in hashes:
        h = sha256(h + line_hash).digest()
    return h.hex()


def _dig(hashes: list[bytes]) -> str:
    return b"".join(h[:DIG] for h in hashes).hex()


def _rows(vault: Vault) -> list[tuple[str, dict | None]]:
    """The sidecar's lines as written, each with its record (None when it does not parse)."""
    try:
        text = (vault.root / SIDECAR).read_bytes().decode("utf-8", "replace")
    except OSError:
        return []
    rows = []
    for raw in text.splitlines():
        try:
            rec = json.loads(raw)
        except ValueError:
            rec = None
        rows.append(
            (raw, rec if isinstance(rec, dict) and isinstance(rec.get("file"), str) else None)
        )
    return rows


def _epochs(rows: list[tuple[str, dict | None]]) -> dict[str, list[dict]]:
    """Each file's records in order; a record that starts at line 0 replaces what came before."""
    out: dict[str, list[dict]] = {}
    for _, rec in rows:
        if rec is None:
            continue
        if rec.get("from") == 0:
            out[rec["file"]] = []
        out.setdefault(rec["file"], []).append(rec)
    return out


def _save(vault: Vault, rows: list[tuple[str, dict | None]]) -> None:
    vault.write_text(vault.root / SIDECAR, "".join(raw + "\n" for raw, _ in rows))


# ---- writing ----------------------------------------------------------------------------------


def _record(
    rel: str, start: tuple[int, int, str], lines: list[bytes], signer, note: str | None
) -> tuple[str, dict]:
    """One checkpoint over `lines`, which follow the state `start` = (line count, bytes, chain)."""
    count, size, chain = start
    hashes = _line_hashes(lines)
    body = {
        "v": 1,
        "file": rel,
        "from": count,
        "n": count + len(lines),
        "size": size + sum(len(line) + 1 for line in lines),
        "chain": _chain(chain, hashes),
        "ts": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "kid": signer[1] if signer else None,
    }
    if note:
        body["note"] = note
    sig = signer[0].sign(LABEL + devicekeys.canonical(body)).hex() if signer else None
    rec = {**body, "dig": _dig(hashes), "sig": sig}
    return json.dumps(rec, separators=(",", ":")), rec


def _appended(path: Path, last: dict | None) -> list[bytes] | None:
    """The whole lines added to `path` since checkpoint `last`; None when there is nothing to
    cover or the file no longer continues from it (verify reports that, a checkpoint will not
    cover what it cannot place)."""
    size = last["size"] if last else 0
    try:
        if path.stat().st_size <= size:
            return None
        with open(path, "rb") as f:
            if size and (f.seek(size - 1), f.read(1))[1] != b"\n":
                return None
            lines = _complete(f.read())
    except OSError:
        return None
    return lines or None


def checkpoint(vault: Vault) -> int:
    """Cover the lines added to every event file since its last checkpoint; the number of
    checkpoints written. Signed when this device holds an enrolled key, else unsigned. Under the
    vault lock, so no append lands halfway."""
    signer = devicekeys.signer(vault)
    with vault.lock():
        rows = _rows(vault)
        last = {rel: recs[-1] for rel, recs in _epochs(rows).items()}
        added = []
        for path in _event_files(vault):
            rel = _rel(vault, path)
            prev = last.get(rel)
            lines = _appended(path, prev)
            if lines is None:
                continue
            start = (prev["n"], prev["size"], prev["chain"]) if prev else (0, 0, ZERO)
            raw, rec = _record(rel, start, lines, signer, None)
            added.append((raw, rec))
        if added:
            _save(vault, rows + added)
    return len(added)


def rewritten(vault: Vault, paths: list[Path], why: str) -> int:
    """Event files that a Keepfold command legitimately rewrote or removed (`why` names it:
    "forget", "undo"). A file with checkpoints that no longer match gets one signed checkpoint
    from line 0 with a note, so `verify` shows a note, not tampering. Files that still match, or
    never had a checkpoint, are left alone. The number of files re-checkpointed."""
    signer = devicekeys.signer(vault)
    note = f"rewritten by {why} on {datetime.now(UTC).date().isoformat()}"
    with vault.lock():
        rows = _rows(vault)
        epochs = _epochs(rows)
        redo = [
            rel
            for rel in dict.fromkeys(_rel(vault, p) for p in paths)
            if rel in epochs and _explainable(vault, rel, epochs[rel])
        ]
        if not redo:
            return 0
        rows = [(raw, rec) for raw, rec in rows if rec is None or rec["file"] not in redo]
        for rel in redo:
            path = _events_dir(vault) / rel
            lines = _complete(path.read_bytes()) if path.is_file() else []
            rows.append(_record(rel, (0, 0, ZERO), lines, signer, note))
        _save(vault, rows)
    return len(redo)


def _explainable(vault: Vault, rel: str, records: list[dict]) -> bool:
    """Whether the file differs from its checkpoints in content (a bad signature is not for a
    rewrite to explain away)."""
    rep = _check_file(vault, rel, records, {})
    return any(p.kind in TAMPER for p in rep.problems)


# ---- checking ---------------------------------------------------------------------------------


def _shaped(rec: dict) -> bool:
    """Whether the record has the fields and lengths a checkpoint has (a hand-edited sidecar
    may not)."""
    try:
        n, start, dig, chain = rec["n"], rec["from"], rec["dig"], rec["chain"]
        return (
            isinstance(n, int)
            and isinstance(start, int)
            and isinstance(rec["size"], int)
            and 0 <= start <= n
            and isinstance(chain, str)
            and _HEX64.fullmatch(chain) is not None
            and isinstance(dig, str)
            and _HEX.fullmatch(dig) is not None
            and len(dig) == 2 * DIG * (n - start)
        )
    except KeyError:
        return False


def _signature(rec: dict, keys: dict) -> Problem | str | None:
    """None when the signature checks out, a note (str) when it cannot be checked, a Problem when
    it fails."""
    if rec.get("sig") is None or rec.get("kid") is None:
        return "unsigned: this computer had no device key when the checkpoint was made"
    key = keys.get(rec["kid"])
    if key is None:
        return (
            f"made by device {rec['kid']}, which this vault does not list: "
            "its signature was not checked"
        )
    body = {k: rec[k] for k in BODY if k in rec}
    try:
        key.verify(bytes.fromhex(rec["sig"]), LABEL + devicekeys.canonical(body))
    except InvalidSignature, ValueError, TypeError:
        return Problem(
            "bad_signature",
            f"the checkpoint at line {rec['n']} was not signed by device {rec['kid']}",
        )
    return None


def _event_id(line: bytes) -> str | None:
    try:
        ev = json.loads(line)
    except ValueError:
        return None
    eid = ev.get("id") if isinstance(ev, dict) else None
    return eid if isinstance(eid, str) else None


def _first_difference(rec: dict, hashes: list[bytes]) -> int:
    """The 0-based number of the first line under `rec` whose digest differs from the
    checkpoint's, or the count of lines present (at most `n`) when all of them match."""
    start, want = rec["from"], rec["dig"]
    for i, line_hash in enumerate(hashes[start : rec["n"]], start=start):
        at = (i - start) * 2 * DIG
        if line_hash[:DIG].hex() != want[at : at + 2 * DIG]:
            return i
    return min(len(hashes), rec["n"])


def _problem(rec: dict, lines: list[bytes], hashes: list[bytes], prev: str) -> Problem | None:
    """What is wrong with the file against checkpoint `rec` (whose chain starts at `prev`), or
    None."""
    n = rec["n"]
    at = _first_difference(rec, hashes)
    if len(lines) < n:
        return Problem(
            "deleted",
            f"line {at + 1} was removed or changed: the file has {len(lines)} lines and a "
            f"checkpoint covers {n}",
            at + 1,
        )
    if at < n:
        return Problem("tampered", f"line {at + 1} was changed", at + 1, _event_id(lines[at]))
    if _chain(prev, hashes[rec["from"] : n]) != rec["chain"]:
        return Problem("tampered", "the lines were changed (which one cannot be told)")
    return None


def _first_failure(records: list[dict], lines: list[bytes], gone: bool) -> Problem | None:
    """The first record, in order, that the file does not match (or that does not follow the
    one before)."""
    if not records:
        return None
    hashes = _line_hashes(lines)
    chain, at = ZERO, 0
    for rec in records:
        if not _shaped(rec) or rec["from"] != at:
            return Problem("damaged", "a checkpoint record is missing or damaged")
        if bad := _problem(rec, lines, hashes, chain):
            return Problem("deleted", "the file is gone", 1) if gone else bad
        chain, at = rec["chain"], rec["n"]
    return None


def _check_file(vault: Vault, rel: str, records: list[dict], keys: dict) -> FileReport:
    """One event file against its checkpoints, then their signatures."""
    path = _events_dir(vault) / rel
    gone = not path.is_file()
    lines = [] if gone else _complete(path.read_bytes())
    covered = records[-1]["n"] if records and _shaped(records[-1]) else 0
    rep = FileReport(rel, len(lines), covered, max(0, len(lines) - covered))
    if records and records[0].get("note"):
        rep.notes.append(records[0]["note"])
    if bad := _first_failure(records, lines, gone):
        rep.problems.append(bad)
    for rec in records:
        got = _signature(rec, keys) if _shaped(rec) else None
        if isinstance(got, Problem):
            rep.problems.append(got)
        elif got and got not in rep.notes:
            rep.notes.append(got)
    return rep


def verify(vault: Vault) -> Report:
    """Every event file against its checkpoints. Read-only; never makes a key."""
    rows = _rows(vault)
    epochs = _epochs(rows)
    keys = devicekeys.sign_keys(vault)
    present = {_rel(vault, p) for p in _event_files(vault)}
    files = [
        _check_file(vault, rel, epochs.get(rel, []), keys) for rel in sorted(present | set(epochs))
    ]
    return Report(
        files,
        sum(1 for _, rec in rows if rec is None),
        devicekeys.signer(vault) is not None,
    )


def checkpoint_quietly(vault: Vault) -> None:
    """`checkpoint` for a place that must not fail on it (the end of an MCP session)."""
    import logging

    try:
        checkpoint(vault)
    except Exception:  # noqa: BLE001  (the next night pass or `verify log --checkpoint` retries)
        logging.getLogger(__name__).exception("log checkpoint failed")
