"""G03: the bug-report bundle. `bundle(root)` is `status.report` plus the reason behind each
check that is not fine, counts (never titles or text), free disk space, the time zone, recent
crash records and masked log tails. Shown to the user before they copy it; written nowhere,
never uploaded. Every section survives a missing vault, a missing logs folder and an unreadable
file; the whole text passes `status.redact` once more at the end."""

from __future__ import annotations

import re
import shutil
import time
from pathlib import Path

from keepfold import crashlog, i18n, secret_rules
from keepfold.app import status

TAIL = 40
LOGS = ("app.log", "receiver.log", "crash.log")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


def _gb(p: Path | None) -> str:
    try:
        while p is not None and not p.exists() and p != p.parent:
            p = p.parent
        return f"{shutil.disk_usage(p).free / 1e9:.1f} GB free"
    except OSError, TypeError:
        return "unknown"


def _events(root: Path) -> int:
    n = 0
    for f in (root / "events").rglob("*.jsonl"):
        try:
            with f.open("rb") as h:
                n += sum(1 for line in h if line.strip())
        except OSError:
            pass
    return n


def _line(s: str, root: Path | None) -> str:
    return status.redact(EMAIL.sub("<email>", secret_rules.mask(s)), root)


def _reasons(root: Path | None) -> list[str]:
    out = []
    try:
        for r in status.rows(root):
            if r["state"] not in ("ok", "off"):
                out.append(f"- {r['label']}: {r.get('detail') or 'no reason given'}")
    except Exception:  # noqa: BLE001  (a section never raises)
        out.append("(could not read the Status rows)")
    return out or ["(none)"]


def _checks(root: Path | None) -> list[str]:
    try:
        from keepfold.cli import _doctor_results

        out = [
            f"- {s} {name}: {detail}" for s, name, detail, _ in _doctor_results(root) if s != "PASS"
        ]
    except Exception:  # noqa: BLE001
        return ["(could not run the checks)"]
    return out or ["(none)"]


def _counts(root: Path | None) -> list[str]:
    if root is None or not (root / ".keepfold").is_dir():
        return ["Notes folder: not set up"]
    out = []
    try:
        from keepfold import vault_format

        out.append(f"Vault format: {vault_format.state(root).vault_format}")
    except Exception:  # noqa: BLE001
        out.append("Vault format: unknown")
    for label, fn in (("Pages", lambda: status.notes(root)), ("Events", lambda: _events(root))):
        try:
            out.append(f"{label}: {fn()}")
        except Exception:  # noqa: BLE001
            out.append(f"{label}: unknown")
    return out


def _tail(name: str, root: Path | None) -> list[str]:
    p = Path.home() / ".keepfold" / "logs" / name
    try:
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()[-TAIL:]
    except FileNotFoundError:
        return [f"{name}: (not found)"]
    except OSError:
        return [f"{name}: (could not be read)"]
    return [f"{name} (last {len(lines)} lines):", *(_line(x, root) for x in lines)]


def bundle(root: Path | None, logs: bool = True) -> str:
    """The text for a bug report, in English whatever the UI language (G19 S2: Status rows are
    translated, the maintainers read English). `logs` False leaves the log tails out."""
    with i18n.english():
        return _bundle(root, logs)


def _bundle(root: Path | None, logs: bool) -> str:
    out = [
        status.report(root),
        "",
        "Why a check is not fine:",
        *_reasons(root),
        "",
        "Doctor checks that fail or warn:",
        *_checks(root),
        "",
        "Vault:",
        *_counts(root),
    ]
    tz = time.localtime()
    off = -(time.altzone if tz.tm_isdst > 0 else time.timezone)
    out += [
        f"Time zone: {time.tzname[tz.tm_isdst > 0]} (UTC{'+' if off >= 0 else '-'}"
        f"{abs(off) // 3600:02d}:{abs(off) // 60 % 60:02d})",
        "",
        "Free disk space:",
        f"- Notes folder drive: {_gb(root)}",
        f"- Keepfold folder drive: {_gb(Path.home() / '.keepfold')}",
        "",
        "Recent crash records (last 7 days):",
    ]
    try:
        out += [f"- {w} {t}" for w, t in crashlog.recent()] or ["(none)"]
    except Exception:  # noqa: BLE001
        out.append("(could not read crash.log)")
    if logs:
        for name in LOGS:
            out += ["", *_tail(name, root)]
    return status.redact("\n".join(out), root)
