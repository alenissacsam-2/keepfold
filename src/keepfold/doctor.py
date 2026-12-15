"""Environment checks for `keepfold doctor` (SPEC §7): each returns (status, name, detail, fix)."""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

from keepfold import claims, crashlog, share
from keepfold._proc import NO_WINDOW
from keepfold.app import targets
from keepfold.clients import claude_desktop_config_paths
from keepfold.contract import MAX_CHARS as CONTRACT_MAX_CHARS
from keepfold.events import EventLog
from keepfold.session import _git, git_choice, git_exe
from keepfold.vault import CHAT_ARCHIVE, PRIVATE_BROWSE_DIR, Vault, VaultError


def connects() -> list[str]:
    """The "Where Keepfold connects" section: a heading, then one line per destination off this
    PC (keepfold.egress)."""
    from keepfold import egress

    return ["Where Keepfold connects:", *(f"  {s}" for s in egress.summary())]


def check_python() -> tuple[str, str, str, str]:
    name = "Python and FTS5"
    ver = ".".join(map(str, sys.version_info[:3]))
    if sys.version_info < (3, 14):  # noqa: UP036 (the check is the point)
        return "FAIL", name, f"Python {ver}", "Run keepfold through `uv run` (Python 3.14+)."
    try:
        sqlite3.connect(":memory:").execute("CREATE VIRTUAL TABLE t USING fts5(x)")
    except sqlite3.Error as e:
        return "FAIL", name, f"sqlite3 has no FTS5: {e}", "Use the uv-managed Python 3.14."
    return "PASS", name, f"Python {ver}, sqlite {sqlite3.sqlite_version} with FTS5", ""


def check_onedrive(root: Path) -> tuple[str, str, str, str]:
    """WARN when the vault sits in a synced folder (sync_copies.sync_service: OneDrive,
    Dropbox, Google Drive, iCloud, Syncthing and others) or holds online-only placeholders:
    sync breaks the lock, silently copies private pages off the machine, and a page or event
    not downloaded cannot be read. Placeholders are checked on Windows only; elsewhere the
    detail says "not checked"."""
    from keepfold import sync_copies

    name = "Vault outside cloud sync"
    root = Path(root).resolve()
    synced = sync_copies.sync_service(root)
    off = sync_copies.offline(root)
    if off:
        return (
            "WARN",
            name,
            f"{root}: online-only pages or event files: {off}",
            "Right-click the vault folder in File Explorer and choose Always keep on this "
            "device: Keepfold reads a page or event only once the sync app has downloaded "
            "it" + (f". Better, move the vault out of {synced}." if synced else "."),
        )
    if synced:
        return (
            "WARN",
            name,
            f"{root} is inside {synced}",
            f"Move the vault out of {synced}; sync can break the lock and atomic writes, "
            "and silently copies private pages and voice samples to the cloud.",
        )
    return (
        "PASS",
        name,
        str(root) if off is not None else f"{root} (online-only files: not checked on this system)",
        "",
    )


# ---- D6 fix 4: a vault folder only its owner opens ----------------------------------------------

ACL_NAME = "Vault folder permissions"
ACL_FIX = "Run `keepfold doctor --fix-permissions`"
_SYSTEM, _ADMINS = "S-1-5-18", "S-1-5-32-544"
_ACE = re.compile(r"\((\w*);[^;]*;[^;]*;[^;]*;[^;]*;([^;)]+)")  # SDDL: (type;flags;...;sid)


def _system32(exe: str) -> str:
    """A Windows tool by its full path, never one a folder on PATH shadows."""
    return str(Path(os.environ.get("SystemRoot") or r"C:\Windows", "System32", exe))


def _my_sid() -> str | None:
    """This Windows account's SID (a local, Microsoft or Entra account), or None."""
    try:
        r = subprocess.run(
            [_system32("whoami.exe"), "/user", "/fo", "csv", "/nh"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=15,
            stdin=subprocess.DEVNULL,
            creationflags=NO_WINDOW,
        )
    except OSError, subprocess.SubprocessError:
        return None
    m = re.search(r'"(S-1-(?:5-21|12-1)(?:-\d+)+)"\s*$', r.stdout)
    return m.group(1) if m else None


def _sddl(path: Path) -> str:
    """`path`'s owner and DACL in SDDL ("O:<sid>D:<flags>(ace)..."), else ""."""
    import ctypes
    from ctypes import wintypes

    adv, k32 = ctypes.WinDLL("advapi32"), ctypes.WinDLL("kernel32")
    get, conv = adv.GetNamedSecurityInfoW, adv.ConvertSecurityDescriptorToStringSecurityDescriptorW
    get.argtypes = [
        wintypes.LPCWSTR,
        ctypes.c_int,
        wintypes.DWORD,
        *[ctypes.c_void_p] * 4,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    get.restype = wintypes.DWORD
    conv.argtypes = [
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.c_void_p,
    ]
    k32.LocalFree.argtypes = [ctypes.c_void_p]
    sd, text = ctypes.c_void_p(), ctypes.c_void_p()
    # SE_FILE_OBJECT 1; OWNER_ (1) | DACL_SECURITY_INFORMATION (4); SDDL_REVISION_1 1
    if get(str(path), 1, 5, None, None, None, None, ctypes.byref(sd)):
        return ""
    try:
        if not conv(sd, 1, 5, ctypes.byref(text), None):
            return ""
        return ctypes.wstring_at(text.value)
    finally:
        k32.LocalFree(sd)
        if text.value:
            k32.LocalFree(text)


def _volume(path: Path) -> tuple[str, int, str] | None:
    """(the volume's root, its drive type, its file system) for `path` on Windows, else None."""
    import ctypes

    k32 = ctypes.WinDLL("kernel32")
    root, fs = ctypes.create_unicode_buffer(1024), ctypes.create_unicode_buffer(64)
    if not k32.GetVolumePathNameW(str(path), root, 1024):
        return None
    kind = k32.GetDriveTypeW(root.value)
    if not k32.GetVolumeInformationW(root.value, None, 0, None, None, None, fs, 64):
        fs.value = ""
    return root.value, kind, fs.value


def _as_me(me: str | None) -> set[str]:
    """The names this account takes in SDDL: its SID, and "LA" when it is the built-in
    Administrator (RID 500), which Windows writes by that alias (GitHub's Windows runners)."""
    return {me, "LA"} if me and me.endswith("-500") else {me} if me else set()


def _others(sddl: str, me: str | None) -> list[str]:
    """The accounts besides `me`, SYSTEM, Administrators and OWNER RIGHTS that the DACL allows."""
    aces = sddl.partition("D:")[2].partition("(")[2]
    allowed = {sid for kind, sid in _ACE.findall("(" + aces) if kind.endswith("A")}
    return sorted(allowed - _as_me(me) - {"SY", _SYSTEM, "BA", _ADMINS, "OW", "S-1-3-4"})


def _owner_only(sddl: str, me: str | None) -> bool:
    """The DACL keeps no inherited entry (P) and allows only `me`, SYSTEM, Administrators and
    OWNER RIGHTS (the owner, as Python's `os.mkdir(mode=0o700)` grants it)."""
    flags, _, aces = sddl.partition("D:")[2].partition("(")
    allowed = {sid for kind, sid in _ACE.findall("(" + aces) if kind.endswith("A")}
    return "P" in flags and bool(allowed & _as_me(me)) and not _others(sddl, me)


def _acl_plan(root: Path) -> tuple[str | None, str | None]:
    """(why the folder's permissions stay as they are, else None; this account's Windows SID).
    Owner-only permissions could lock the owner out of a synced folder, a network drive, a
    drive other than the home folder's (a reinstalled Windows makes a new account, and an
    external drive moves to other PCs), a drive without NTFS permissions (FAT, exFAT) or a
    folder another account owns (or an owner no account here matches)."""
    from keepfold import sync_copies

    if svc := sync_copies.sync_service(root):
        return f"it is inside {svc}", None
    if sys.platform != "win32":
        return (None if root.stat().st_uid == os.getuid() else "another account owns it"), None
    me = _my_sid()
    vol, home = _volume(root), _volume(Path.home())
    if str(root).startswith("\\\\") or vol is None or vol[1] == 4:  # DRIVE_REMOTE
        return "it is on a network drive", me
    if home is None or vol[0].casefold() != home[0].casefold():
        return "it is on another drive than your home folder", me
    if vol[2] != "NTFS":
        return f"its drive uses {vol[2] or 'a file system'} without NTFS permissions", me
    owner = re.match(r"O:([A-Z]{2}|S-[\d-]+)", _sddl(root))
    if not me or not owner or owner.group(1) not in (*_as_me(me), "BA", _ADMINS):
        return "your Windows account does not own it", me
    return None, me


def lock_down(root: Path) -> str | None:
    """Owner-only permissions for the vault folder `root` (D6 fix 4): on Windows only you,
    SYSTEM and Administrators (icacls, inheritance off), elsewhere mode 0o700. None when done,
    else a warning saying why the permissions stayed as they were (`_acl_plan`)."""
    root = Path(root).resolve()
    why, me = _acl_plan(root)
    if why:
        return f"Left the permissions of {root} as they are: {why}."
    try:
        if sys.platform != "win32":
            os.chmod(root, 0o700)
            return None
        icacls = _system32("icacls.exe")
        # your own entry first, inheritance off second: never a moment without your access
        for args in (
            ["/grant:r", *(f"*{s}:(OI)(CI)F" for s in (me, _SYSTEM, _ADMINS))],
            ["/inheritance:r"],
        ):
            r = subprocess.run(
                [icacls, str(root), *args, "/Q"],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=600,
                stdin=subprocess.DEVNULL,
                creationflags=NO_WINDOW,
            )
            if r.returncode:
                return (
                    f"Could not change the permissions of {root}: {(r.stdout + r.stderr).strip()}"
                )
    except (OSError, subprocess.SubprocessError) as e:
        return f"Could not change the permissions of {root}: {e}"
    if not _owner_only(sddl := _sddl(root), me):
        who = f" ({', '.join(o)})" if (o := _others(sddl, me)) else ""
        return (
            f"Other accounts still have their own entries on {root}{who}; remove them in "
            "the folder's Properties > Security."
        )
    return None


def check_vault_acl(root: Path) -> tuple[str, str, str, str]:
    """PASS when only the owner (Windows: and SYSTEM and Administrators) can open the vault
    folder; else WARN offering `keepfold doctor --fix-permissions`, or saying why Keepfold
    leaves it (`_acl_plan`). Doctor never changes it by itself."""
    root = Path(root).resolve()
    why, me = _acl_plan(root)
    if sys.platform == "win32":
        ok, who = bool(me) and _owner_only(_sddl(root), me), "only you, SYSTEM and Administrators"
    else:
        ok, who = not root.stat().st_mode & 0o077, "only you"
    if ok:
        return "PASS", ACL_NAME, f"{root}: {who} can open it", ""
    detail = f"{root}: other accounts on this computer can open it"
    if why:
        return "WARN", ACL_NAME, f"{detail}; Keepfold leaves it as it is: {why}", ""
    return "WARN", ACL_NAME, detail, f"{ACL_FIX}; then {who} can open it."


def check_home_acl() -> tuple[str, str, str, str]:
    """G22: WARN when `~/.keepfold` (config, logs, chat copies, backups) is open to other accounts
    on POSIX. On Windows the profile folder's ACL is already private to you, so it is a PASS."""
    name, home = "Keepfold home folder permissions", Path.home() / ".keepfold"
    if not home.exists():
        return "PASS", name, f"{home}: not made yet", ""
    if sys.platform == "win32":
        return "PASS", name, f"{home}: your Windows profile is private", ""
    if home.stat().st_mode & 0o077:
        return (
            "WARN",
            name,
            f"{home}: other accounts on this computer can open it",
            "Run `chmod 700 ~/.keepfold`",
        )
    return "PASS", name, f"{home}: only you can open it", ""


def _newest_event(root: Path) -> dict | None:
    """The event with the newest `ts`, read from the tail of each log file in the newest month
    folder (a future-dated event sits in a future month folder). shortcut: 64 KB tails, so a
    newest line longer than that is skipped; fine for a warning."""
    months = sorted(p for y in (Path(root) / "events").glob("*") for p in y.glob("*") if p.is_dir())
    best = None
    for f in months[-1].glob("*.jsonl") if months else ():
        with f.open("rb") as fh:
            size = f.stat().st_size
            fh.seek(max(0, size - 65536))
            lines = fh.read().splitlines()
        for line in lines[1:] if size > 65536 else lines:  # the first of a tail may be cut
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if (
                isinstance(e, dict)
                and isinstance(e.get("ts"), str)
                and (best is None or e["ts"] > best["ts"])
            ):
                best = e
    return best


def check_clock(root: Path, now=None) -> tuple[str, str, str, str]:
    """G07: FAIL when the newest event is dated over a day ahead of now (a clock set too far
    ahead; the log is append-only, so such an event is cancelled with `keepfold void`)."""
    from datetime import UTC, datetime, timedelta

    name, now = "Clock skew", now or datetime.now(UTC)
    e = _newest_event(root)
    if e is None:
        return "PASS", name, "no events yet", ""
    try:
        ts = datetime.strptime(e["ts"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError:
        return "PASS", name, "newest event has no readable time", ""
    if ts > now + timedelta(days=1):
        return (
            "FAIL",
            name,
            f"event {e.get('id')} is dated {e['ts']}, in the future",
            "Fix the computer's clock, then run `keepfold void <id> --reason \"clock was "
            'wrong"` for each future event.',
        )
    return "PASS", name, "the newest event is not in the future", ""


# ---- full-disk encryption, and a business vault with no business package -----------


def is_business(root: Path) -> bool:
    """Is `root` a Keepfold Business vault (a team space)? shortcut: reads the marker directly
    until seams.py (C1) lands; then call seams.business_mode."""
    return (Path(root) / ".keepfold" / "business.json").is_file()


def check_fde(
    path: Path,
    what: str,
    *,
    strict: bool = False,
    runner=None,
    system: str | None = None,
    status=None,
) -> tuple[str, str, str, str]:
    """Is the disk under `path` encrypted (BitLocker, FileVault, LUKS/dm-crypt, ZFS)? PASS when on;
    otherwise WARN (FAIL when `strict`: a business vault, which the team server refuses to run
    from). Unknown (a probe that cannot tell) counts as off. `what` names the folder."""
    from keepfold import fde

    name = f"Disk encryption ({what})"
    s = status or fde.status(path, **({"runner": runner} if runner else {}), system=system)
    if s.on:
        return "PASS", name, f"{s.method}: {s.detail}", ""
    return (
        "FAIL" if strict else "WARN",
        name,
        f"{s.state}: {s.detail}. Anyone holding a lost or retired disk could read it",
        fde.how_to(system),
    )


def check_business(
    root: Path, *, runner=None, system: str | None = None
) -> list[tuple[str, str, str, str]]:
    """The rows for `keepfold doctor`: disk encryption for the vault and for the backup folder
    (when one can be named), and, for a business vault, whether the business package that
    enforces its permissions is installed."""
    from importlib.metadata import entry_points

    from keepfold import backup

    root = Path(root).resolve()
    strict = is_business(root)
    if not strict:  # a personal vault: one row, none when the probe cannot tell (no noise)
        from keepfold import fde

        s = fde.status(root, **({"runner": runner} if runner else {}), system=system)
        return [] if s.state == "unknown" else [check_fde(root, "vault", status=s, system=system)]
    rows = [check_fde(root, "vault", strict=strict, runner=runner, system=system)]
    try:
        rows.append(
            check_fde(backup.folder(root), "backups", strict=strict, runner=runner, system=system)
        )
    except VaultError:  # backup.folder is inside the vault: the backup rows say so
        pass
    if strict:
        name = "Business package"
        found = entry_points(group="keepfold.business", name="filter")
        loads = False
        for ep in found:
            try:
                ep.load()
                loads = True
            except Exception:  # any failure to load means no enforcement
                pass
        rows.append(
            ("PASS", name, "keepfold-business is installed", "")
            if loads
            else (
                "FAIL",
                name,
                f"{root} is a business vault with no business package: nothing in it can be read",
                "Install keepfold-business, or release the vault with "
                "`keepfold vault release <path>`",
            )
        )
    return rows


def check_backups(root: Path) -> list[tuple[str, str, str, str]]:
    """R37: whether backups are encrypted (`keepfold backup setup` has run) and how many days ago
    the passphrase last opened the recovery key (`keepfold backup check`). Also deletes stale
    backup-snap-* files a crash left in ~/.keepfold/tmp."""
    from keepfold import backup, taint

    backup.sweep_snapshots()
    rows = _encryption_rows(taint.config().get("backup"))
    return [rows[0], *_age_rows(root), *rows[1:]]


def _age_rows(root: Path) -> list[tuple[str, str, str, str]]:
    """G12: when the newest backup was made, and the free space on the vault's drive (G05)."""
    import shutil

    from keepfold import backup

    age = backup.age_days(root)
    if age is not None and age < 8:
        rows = [("PASS", "Last backup", f"{age} days ago", "")]
    else:
        rows = [("WARN", "Last backup", *backup.stale(root))]
    try:
        free = shutil.disk_usage(root).free
    except OSError:
        return rows
    if free < 1e9:
        return [
            *rows,
            (
                "WARN",
                "Free space",
                f"only {free / 1e6:.0f} MB free on the vault's "
                "drive: a backup needs twice the vault's size",
                "Free some space, or "
                "move the backups to another drive (`backup.folder` in config.yaml).",
            ),
        ]
    return [*rows, ("PASS", "Free space", f"{free / 1e9:.0f} GB free on the vault's drive", "")]


def _encryption_rows(cfg) -> list[tuple[str, str, str, str]]:
    from datetime import date

    cfg = cfg if isinstance(cfg, dict) else {}
    name = "Backup encryption"
    if not cfg.get("recovery"):
        return [
            (
                "WARN",
                name,
                "backups are not encrypted: a backup zip holds everything in the "
                "notes folder, private browsing included",
                "Run `keepfold backup setup`.",
            )
        ]
    rows = [("PASS", name, "backups are encrypted to your recovery key", "")]
    name = "Backup passphrase"
    try:
        days = (date.today() - date.fromisoformat(str(cfg.get("checked")))).days
    except ValueError:
        return [
            *rows,
            (
                "WARN",
                name,
                "never checked: nothing has shown the passphrase still opens your backups",
                "Run `keepfold backup check`.",
            ),
            restore_test(cfg),
        ]
    rows.append(("PASS", name, f"last checked {days} days ago", ""))
    return [*rows, restore_test(cfg)]


def restore_test(cfg: dict) -> tuple[str, str, str, str]:
    """G13: when `keepfold backup verify` last restored a backup and compared it with the vault."""
    from datetime import date

    name, fix = "Last restore test", "Run `keepfold backup verify`."
    v = cfg.get("verified") if isinstance(cfg, dict) else None
    try:
        days = (date.today() - date.fromisoformat(str(v["at"]))).days
    except TypeError, KeyError, ValueError:
        return ("WARN", name, "never run: nothing has shown a backup restores", fix)
    if not v.get("ok"):
        return ("WARN", name, f"{days} days ago: the backup did not match the vault", fix)
    if days > 30:
        return ("WARN", name, f"last passed {days} days ago", fix)
    return ("PASS", name, f"passed {days} days ago", "")


def _old_repo(root: Path) -> bool:
    """git is off but the vault still has a repo git can read: its remotes and history still
    matter for privacy, so those read-only checks still run."""
    return (root / ".git").exists() and git_exe() is not None


def _remote_warn(name: str, remotes: list[str], off: bool) -> tuple[str, str, str, str]:
    return (
        "WARN",
        name,
        ("git is off in your settings, but the vault's repo still has " if off else "")
        + f"remotes: {', '.join(remotes)}",
        "Remove them with `git remote remove <name>`; a push would publish private "
        "people pages and voice samples. The vault stays local.",
    )


def check_git(root: Path) -> tuple[str, str, str, str]:
    name = "Vault git: no remote, push blocked"
    root = Path(root).resolve()
    if not git_choice()[0]:
        if _old_repo(root) and (remotes := _git(root, "remote").stdout.split()):
            return _remote_warn(name, remotes, off=True)
        return (
            "PASS",
            name,
            "git is off in your settings (your choice): Keepfold keeps no "
            "history of the vault and `keepfold undo` is off",
            "",
        )
    if not (root / ".git").is_dir() and git_exe() is None:
        return (
            "WARN",
            name,
            "git is not installed, so the vault has no history and undo does nothing",
            "Install git: in the Keepfold app, Status → Git → Install Git "
            "(Windows; or run `winget install --id Git.Git -e --scope user`); else get it "
            "from git-scm.com. The app then starts the vault's history by itself; from a "
            "terminal, run `keepfold init <vault>` after the install.",
        )
    if not (root / ".git").is_dir():
        return "FAIL", name, "the vault has no git repo", "Run `keepfold init <vault>`."
    if not (root / ".git" / "hooks" / "pre-push").is_file():
        return "FAIL", name, "no pre-push hook", "Run `keepfold init <vault>` to add it."
    remotes = _git(root, "remote").stdout.split()
    if remotes:
        return _remote_warn(name, remotes, off=False)
    return "PASS", name, "no remote; pre-push hook present", ""


def check_private_browse_git(root: Path) -> tuple[str, str, str, str]:
    """v7 C3: private browse pages must not be in the vault's git. Keepfold untracks them on the
    next browse import, but never rewrites history; this says how."""
    from keepfold.browse import forget

    name = "Private browsing out of git"
    root = Path(root)
    git_on, kept = git_choice()
    if not git_on:
        if _old_repo(root) and (n := forget.private_in_history(root)):
            return _history_warn(name, n)
        return "PASS", name, "git is off in your settings (see Vault git)", ""
    if kept:
        return "PASS", name, "private browsing pages are kept in git by your choice", ""
    if not (root / ".git").exists():
        return "PASS", name, "no repo (see Vault git)", ""
    if _git(root, "ls-files", "--", PRIVATE_BROWSE_DIR).stdout.strip():
        return (
            "WARN",
            name,
            "browse/private/ is still tracked by git",
            "Run `keepfold browse import` once (it untracks the folder), or run "
            "`git rm -r --cached browse/private` in the vault and commit.",
        )
    if _git(root, "check-ignore", "-q", PRIVATE_BROWSE_DIR + "/x.md").returncode:
        if not (root / PRIVATE_BROWSE_DIR).exists():  # an older vault, nothing private yet
            return (
                "PASS",
                name,
                "no private pages yet; the .gitignore line is added before the first one",
                "",
            )
        return (
            "WARN",
            name,
            "browse/private/ is not in the vault's .gitignore",
            f"Run `keepfold init {root}` or `keepfold browse import`; either adds the line.",
        )
    n = forget.private_in_history(root)
    if n:
        return _history_warn(name, n)
    return "PASS", name, "browse/private/ is ignored and in no commit", ""


def check_chat_archive_git(root: Path) -> tuple[str, str, str, str]:
    """v9 C5: imported chat pages sit in archive/chats/, which the vault's .gitignore keeps out
    of git."""
    name = "Chat archive out of git"
    root = Path(root)
    if not (root / ".git").exists():
        return "PASS", name, "no repo (see Vault git)", ""
    if _git(root, "check-ignore", "-q", CHAT_ARCHIVE + "/x.md").returncode:
        return (
            "WARN",
            name,
            f"{CHAT_ARCHIVE}/ is not in the vault's .gitignore",
            f"Run `keepfold init {root}` or `keepfold chats archive`; either adds the line.",
        )
    if _git(root, "ls-files", "--", CHAT_ARCHIVE).stdout.strip():
        return (
            "WARN",
            name,
            f"{CHAT_ARCHIVE}/ is still tracked by git",
            f"Run `git rm -r --cached {CHAT_ARCHIVE}` in the vault and commit.",
        )
    return "PASS", name, f"{CHAT_ARCHIVE}/ is ignored", ""


def check_browse_legacy(root: Path) -> tuple[str, str, str, str]:
    """F3: the browse files from before the store (`browse.legacy`), not read in yet."""
    from keepfold.browse import legacy
    from keepfold.vault import Vault

    name = "Old browse files"
    left = legacy.pending(Vault(root))
    if not left:
        return "PASS", name, "none left to read in", ""
    return (
        "WARN",
        name,
        f"{len(left)} not read into the browsing store yet: "
        + ", ".join(Path(r).name for r in left),
        "Run `keepfold browse import` (or open the app): it reads them in and renames each "
        "to <name>.migrated.",
    )


def _history_warn(name: str, n: int) -> tuple[str, str, str, str]:
    return (
        "WARN",
        name,
        f"{n} commit{'s' * (n != 1)} in the vault's git history hold private browse pages",
        "They are no longer committed, but old commits keep them. To remove them, "
        "back up the vault, then in it run `git filter-repo --path browse/private "
        '--invert-paths` (or `git filter-branch --index-filter "git rm -r -q --cached '
        '--ignore-unmatch browse/private" -- --all`), then `git reflog expire '
        "--expire=now --all` and `git gc --prune=now`. Keepfold never rewrites history "
        "itself.",
    )


def check_git_identity(root: Path) -> tuple[str, str, str, str]:
    """N11: with no git identity every session commit fails silently, so `keepfold undo` has
    nothing to revert."""
    name = "Vault git identity"
    if not git_choice()[0]:
        return "PASS", name, "git is off in your settings (see Vault git)", ""
    if not (Path(root) / ".git").is_dir():
        return "PASS", name, "no repo (see Vault git)", ""
    email = _git(Path(root), "config", "user.email").stdout.strip()
    if not email:
        return (
            "WARN",
            name,
            "git has no user.email here, so session commits fail and `keepfold undo` does nothing",
            f"Run `keepfold init {root}`; it sets Keepfold <keepfold@localhost> for this "
            "vault only.",
        )
    return "PASS", name, email, ""


def _ago(seconds: float) -> str:
    for unit, n in (("day", 86400), ("hour", 3600), ("minute", 60)):
        if seconds >= n:
            k = int(seconds // n)
            return f"{k} {unit}{'s' * (k != 1)} ago"
    return "just now"


def check_git_state(root: Path) -> list[tuple[str, str, str, str]]:
    """The age of the vault's newest commit, and whether a git lock is left in its repo."""
    import time

    last, lock = "Last vault commit", "index.lock present"
    root = Path(root)
    if not git_choice()[0]:
        return [
            ("PASS", n, "git is off in your settings (see Vault git)", "") for n in (last, lock)
        ]
    if not (root / ".git").is_dir():
        return [("PASS", n, "no repo (see Vault git)", "") for n in (last, lock)]
    t = _git(root, "log", "-1", "--format=%ct").stdout.strip()
    rows = [("PASS", last, _ago(time.time() - int(t)) if t.isdigit() else "none yet", "")]
    try:
        age = time.time() - (root / ".git" / "index.lock").stat().st_mtime
    except OSError:
        return [*rows, ("PASS", lock, "no", "")]
    return [
        *rows,
        (
            "WARN",
            lock,
            f"yes, {_ago(age)}",
            "A git command may still be running. If none is, Keepfold removes a lock "
            "older than 10 minutes by itself, or delete .git/index.lock in the vault.",
        ),
    ]


MODEL_READY = ".complete"  # `keepfold model download` writes it into models_dir() when it is done


def search_model_ready(preset: str | None = None, root: Path | None = None) -> bool:
    """The search model of `preset` (None: the one search uses for the vault at `root`, the
    config's when None, `semantic.active`) is whole: its download finished
    (`semantic.downloaded`). The fast preset's older downloads have no marker; they count when
    no file of it is left half-written (Hugging Face's `*.incomplete`)."""
    from keepfold import semantic

    return semantic.downloaded(preset or semantic.active(root))


def installer() -> bool:
    """Keepfold runs from a KeepfoldSetup.exe install (no terminal commands for its user)."""
    from keepfold import update  # update imports cli, which imports this module

    return update.mode() == "installer"


def app_place() -> str | None:
    """Where this user opens the app from, worded as server.reopen() words it: the Start menu
    for an installer install, Applications or the app menu for the Mac or Linux app; None for
    a terminal install."""
    from keepfold import update

    m = update.mode()
    if m == "installer":
        return "the Start menu"
    if m == "app":
        return "Applications or Launchpad" if sys.platform == "darwin" else "the app menu"
    return None


def app_hint() -> str:
    """How this user opens the app: from where app_place() says, else the command."""
    return f"open Keepfold from {p}" if (p := app_place()) else "run `keepfold app`"


def check_search_model() -> tuple[str, str, str, str]:
    from keepfold import semantic

    d = semantic.models_dir()
    if search_model_ready():
        return "PASS", "Search model", str(d), ""
    return (
        "WARN",
        "Search model",
        "not downloaded: recall uses keywords only and a history "
        "import files every page under Other",
        "In the Keepfold app (Start menu), Setup → Search model → Use this model."
        if installer()
        else f"Open Keepfold from {p}, then Setup → Search model → Use this model."
        if (p := app_place())
        else "Run `keepfold model download` (about 65 MB, once) or use `keepfold app` → Setup.",
    )


def check_on_path() -> tuple[str, str, str, str]:
    """The Claude Code plugin's server and hooks run `keepfold` by name; hooks fail silently."""
    if found := shutil.which("keepfold"):
        return "PASS", "`keepfold` on PATH", found, ""
    return (
        "WARN",
        "`keepfold` on PATH",
        "not found: the Claude Code plugin's server and hooks cannot start it",
        "Sign out of Windows and in again (setup added Keepfold to your PATH), or run "
        "KeepfoldSetup.exe again."
        if installer()
        else "Run `uv tool update-shell`, then open a new terminal.",
    )


def check_ai_apps() -> tuple[str, str, str, str]:
    """N9: WARN when no AI app the app's Connect section lists has a `keepfold` entry."""
    name = "AI app connected"
    on = [t.label for t in targets.targets() if t.connected()]
    if on:
        return "PASS", name, ", ".join(on), ""
    return (
        "WARN",
        name,
        "no AI app runs Keepfold yet, so nothing reads or records anything",
        f"Open Keepfold from {p} and tick an app under Connect AI apps."
        if (p := app_place())
        else "Run `keepfold app` and tick an app under Connect, or `keepfold setup`.",
    )


def check_old_connections() -> tuple[str, str, str, str]:
    """R4: WARN while an AI app still holds an entry under the old name Cortex (an MCP entry,
    a hook, a rules block, the cortex@cortex plugin): targets.migrate_old_entries, dry run."""
    name = "Old Cortex connections"
    try:
        rows = [r for r in targets.migrate_old_entries(dry_run=True) if r["action"] != "nothing"]
    except Exception as e:  # noqa: BLE001  (a check never stops doctor)
        return "WARN", name, f"could not check: {e}", ""
    if not rows:
        return "PASS", name, "none left", ""
    return (
        "WARN",
        name,
        "; ".join(f"{r['app']}: {r['file']}" for r in rows),
        " ".join(
            dict.fromkeys(
                (
                    f"{r['app']}: run `keepfold migrate` to move it ({r['note']})."
                    if r["action"] == "moved"
                    else f"{r['app']}: {r['note']}"
                )
                for r in rows
            )
        ),
    )


def check_local_model() -> tuple[str, str, str, str]:
    from keepfold import localllm
    from keepfold.taint import config

    name = "Local model"
    conf = config()
    if not localllm.enabled(conf):
        return "PASS", name, "off", ""
    got = localllm.status(conf)  # read-only, like `keepfold llm status`
    if got["error"]:  # a non-loopback url or a cloud model
        return "WARN", name, got["error"], "Fix `localllm` in ~/.keepfold/config.yaml."
    if (runner := got["runner"]) is None:
        return (
            "WARN",
            name,
            "on, but not running: no local runner answers with the configured model",
            "Run `keepfold llm start` (or `keepfold app` → Setup → Start).",
        )
    return "PASS", name, runner.describe(), ""


def check_gpu() -> tuple[str, str, str, str]:
    """R64 T1/R68: the NVIDIA GPU and the optional GPU pack, a state; WARN only when the pack is
    installed but cannot run (driver below 580, no nvidia-smi, or the last run fell back)."""
    from keepfold.gpu import detect

    got, name = detect.state(), "GPU"
    if got["name"] is None:
        text = detect.NONE
    else:
        short = got["name"].removeprefix("NVIDIA GeForce ").removeprefix("NVIDIA ")
        text = (
            f"{short}, driver {got['driver']}, {round(got['vram_mb'] / 1024)} GB "
            f"({round(got['free_mb'] / 1024)} GB free)"
        )
    if got["pack"] is None:
        if got["name"] is None:
            return "PASS", name, "none found (not needed; Keepfold runs on the CPU)", ""
        if not got["usable"]:  # the pack refuses this driver, so name no command it refuses
            return (
                "PASS",
                name,
                f"{text}; Keepfold embeds on the CPU (the optional GPU "
                f"speed-up needs driver {detect.MIN_DRIVER} or newer)",
                "",
            )
        return (
            "PASS",
            name,
            f"{text}; Keepfold embeds on the CPU; `keepfold model download "
            "--gpu` adds the optional GPU speed-up",
            "",
        )
    if not got["usable"]:
        return (
            "WARN",
            name,
            f"{text}; GPU pack installed, but {got['why']}",
            "Update the NVIDIA driver to 580 or newer.",
        )
    if why := detect.last_failure():
        return (
            "WARN",
            name,
            f"{text}; GPU pack installed, but the last run fell back to the CPU ({why})",
            "Run `keepfold doctor --report` to share it.",
        )
    return "PASS", name, text + "; GPU pack installed", ""


def check_kill(root: Path) -> tuple[str, str, str, str]:
    """v5 PHASE4 V5: show the kill switch state (a state, not a fault)."""
    on = share.killed(Vault(root))
    return (
        "PASS",
        "Kill switch",
        ("on: act-as-me and the reader role are refused (`keepfold kill --off`)" if on else "off"),
        "",
    )


def check_key_store() -> tuple[str, str, str, str]:
    """R74: which store holds the redaction keys (a state, not a fault: the file is what a
    headless server uses). It asks the store nothing, so no keychain prompt opens."""
    from keepfold import credstore, tombstone

    if credstore.is_file():
        return (
            "PASS",
            "Redaction key store",
            f"the key file {tombstone.key_file()} ({credstore.why()})",
            "",
        )
    return "PASS", "Redaction key store", credstore.backend(), ""


def check_exclude() -> tuple[str, str, str, str]:
    """Folders where Claude Code gets no priming and no Keepfold tools (a state); FAIL while
    ~/.keepfold/config.yaml cannot be read, since every privacy choice then fails closed; WARN on
    a top-level key nothing in Keepfold reads (a misspelt `exclude:` excludes nothing)."""
    from keepfold.taint import CONFIG_FIX, config_error, exclude_list, unknown_keys

    if err := config_error():
        return "FAIL", "Settings file", err, CONFIG_FIX
    folders = "; ".join(exclude_list()) or "none"
    if odd := unknown_keys():
        return (
            "WARN",
            "Excluded folders",
            f"{folders}; the settings file has a key Keepfold does not read: {', '.join(odd)}",
            "Check the spelling in ~/.keepfold/config.yaml (a misspelt `exclude:` excludes "
            "nothing), or delete the line.",
        )
    return "PASS", "Excluded folders", folders, ""


def check_me_pages(root: Path) -> tuple[str, str, str, str]:
    """Pages added by later versions (e.g. me/voice.md) on an older vault."""
    from keepfold.cli import ME_PAGES  # cli imports doctor at module level

    missing = [rel for rel in ME_PAGES if not (Path(root) / rel).exists()]
    if missing:
        return (
            "WARN",
            "me/ pages",
            "missing: " + ", ".join(missing),
            f"Run `keepfold init {root}`; it adds missing pages and changes nothing else.",
        )
    return "PASS", "me/ pages", f"{len(ME_PAGES)} present", ""


SYNC_COPY_FIX = "Open both, keep what you want in the original, delete the copy."


def check_sync_copies(root: Path) -> tuple[str, str, str, str]:
    """WARN on a sync tool's conflict copies (sync_copies.find_visible): a copied page is not
    read (its edit lives only there); the event log reads each event once, copies included.
    Up to 5 are named; a private page's copies are only counted, as an agent may run doctor."""
    from keepfold import sync_copies, sync_resolve

    name = "Sync conflict copies"
    vault = Vault(root)
    shown, private = sync_copies.find_visible(vault)
    if not shown and not private:
        return "PASS", name, "none", ""
    try:  # G15: how many `keepfold sync resolve` settles by itself; a count never fails doctor
        auto = sum(p["action"] in ("same", "merge") for p in sync_resolve.plan(vault, shown))
    except Exception:  # noqa: BLE001
        auto = 0
    hint = (
        f" `keepfold sync resolve` settles {auto} of the {len(shown)} automatically "
        "(a copy that only differs in Keepfold's own status lines, or that only adds lines "
        "the original lacks; a changed or removed line is left for you) and lists the rest."
        if auto
        else ""
    )
    parts = [", ".join(c for c, _ in shown[:5])] if shown else []
    if len(shown) > 5:
        parts.append(f"{len(shown) - 5} more")
    if private:
        parts.append(f"{private} cop{'y' if private == 1 else 'ies'} of private pages")
    return (
        "WARN",
        name,
        f"{len(shown) + private} found: {' and '.join(parts)}",
        f"{SYNC_COPY_FIX} Keepfold does not read a copied page, so an edit made on the "
        f"other device is only in the copy.{hint}",
    )


def check_damaged_stores(root: Path) -> list[tuple[str, str, str, str]]:
    """One WARN naming the damaged stores Keepfold moved aside (keepfold.quarantine) and started
    again; no row when there are none."""
    from keepfold import quarantine

    names = [
        p.relative_to(root).as_posix()
        for p in quarantine.found(root)
        if quarantine.STORE.fullmatch(p.name)
    ]
    if not names:
        return []
    return [
        (
            "WARN",
            "Damaged databases moved aside",
            ", ".join(names),
            "Keepfold found these damaged (often a sync tool copying a database apart from its "
            "-wal file), set them aside and started fresh ones: search vectors are built "
            "again, chats are read again. Delete the copies (with their -wal and -shm files) "
            "once recall and chat import work again.",
        )
    ]


STORE_FIX = "Run `keepfold index rebuild` to build it again from your pages."


def check_index_store(root: Path, deep: bool = False) -> list[tuple[str, str, str, str]]:
    """R71: the search index file (.keepfold/index.db) in rows: its mode (on disk, or in memory
    and why), a WARN when the vault sits on a network share or in a synced folder (SQLite's WAL
    cannot be trusted there, so the store runs from memory and builds again at every start),
    leftover copies of a damaged file (they hold note text) and old generations of the vector
    files a program kept mapped; with `deep` the file's integrity (SQLite's check and FTS5's,
    which read it all). Opens no file but to read it, makes none."""
    from keepfold import index_ro, sync_copies
    from keepfold.index_store import IndexStore

    name, root = "Search index store", Path(root)
    store = IndexStore(Vault(root))  # decides the mode from the folder; opens no file
    file = root / ".keepfold" / index_ro.DB_FILE
    rows = []
    if store.mode == "memory":
        env = os.environ.get("KEEPFOLD_INDEX", "").lower() == "memory"
        net = str(store.why_memory).startswith("the vault is on")  # index_store.network_reason
        rows.append(
            (
                "PASS" if env else "WARN",
                name,
                f"memory ({store.why_memory}): the index is built again at every start",
                ""
                if env
                else "Keep the vault on a local, unsynced folder to get the persistent index."
                if net
                else "Free disk space or give the folder write access to get the persistent index.",
            )
        )
    else:
        detail = "on disk, not built yet (made at first use)"
        if got := index_ro.summary(root):
            detail = f"on disk, {file.stat().st_size // 1024:,} KB, {got[0]} pages" + (
                "" if got[1] else " (first build not finished: it continues at the next start)"
            )
            rows.append(("PASS", name, detail, ""))
        elif file.is_file():
            rows.append(("WARN", name, "the index file cannot be read", STORE_FIX))
        else:
            rows.append(("PASS", name, detail, ""))
        if service := sync_copies.sync_service(root):
            rows.append(
                (
                    "WARN",
                    name,
                    f"the index file sits in {service}'s folder",
                    "A sync tool can copy the file apart from its -wal and corrupt it: move "
                    "the vault out of the synced folder, or set KEEPFOLD_INDEX=memory.",
                )
            )
    if bad := sorted(p.name for p in file.parent.glob(f"{index_ro.DB_FILE}.bad-*")):
        rows.append(
            (
                "WARN",
                "Copies of a damaged search index",
                ", ".join(bad),
                "They hold note text and are deleted at the next start; "
                "`keepfold index rebuild` deletes them now.",
            )
        )
    if left := _vector_leftovers(root):
        rows.append(
            (
                "WARN",
                "Old vector files",
                ", ".join(left),
                "A program kept an old generation mapped when it was replaced; it goes at "
                "the next search, or run `keepfold index rebuild --vectors`.",
            )
        )
    if msg := _ann_status(root):
        rows.append(
            (
                "WARN",
                "Fast vector index",
                msg,
                "Search still works and is exact; only a very large vault is slower.",
            )
        )
    if deep and store.mode == "disk" and file.is_file():
        try:
            ok = store.integrity()
        except sqlite3.Error:
            ok = False
        finally:
            store.release()
        rows.append(
            ("PASS", "Search index integrity", "SQLite and full-text checks passed", "")
            if ok
            else ("FAIL", "Search index integrity", "the index file is damaged", STORE_FIX)
        )
    return rows


def _ann_status(root: Path) -> str:
    try:
        from keepfold import ann
    except ImportError:  # numpy is missing: no vectors
        return ""
    return ann.status(root)


def check_folds(root: Path) -> tuple[str, str, str, str]:
    """R72: the fold checkpoints (.keepfold/folds). Read-only. Each slot is loaded as a new
    process would and the result resumed from it is compared with a full fold (a log over
    200,000 events is not refolded here). FAIL when they differ: that is a bug, and the fix is
    to delete the folder; WARN on a damaged file (it is deleted and refolded at the next use,
    never a wrong answer)."""
    from datetime import UTC, datetime

    from keepfold import foldcache, levels
    from keepfold.events import local_day

    name, vault = "Fold checkpoints", Vault(root)
    if not foldcache.slots(vault, levels.SPEC.name):
        return "PASS", name, "none yet (made by a long-running Keepfold)", ""
    view = EventLog(vault).view()
    ctx = levels._Ctx(view, levels.problem_concepts(vault), frozenset())
    rows = foldcache.audit(vault, levels.SPEC, ctx, local_day(datetime.now(UTC)))
    count = {
        v: sum(r[1] == v for r in rows) for v in ("ok", "stale", "corrupt", "differs", "skipped")
    }
    detail = ", ".join(f"{n} {v}" for v, n in count.items() if n) or "none"
    fix = "Delete the .keepfold/folds folder; the next run folds the log again."
    if count["differs"]:
        return "FAIL", name, f"a resumed fold differs from the full fold ({detail})", fix
    if count["corrupt"]:
        return "WARN", name, f"{detail}", "A damaged file is deleted and refolded at the next use."
    return "PASS", name, detail, ""


def _vector_leftovers(root: Path) -> list[str]:
    """Names of the vector files' generations the stores no longer use (`Matrix.leftovers`)."""
    try:
        from keepfold import semantic, vecmap
    except ImportError:  # numpy is missing: nothing was mapped
        return []
    out = []
    for p in semantic.stores(root):
        try:
            out += [f.name for f in vecmap.Matrix(p, 0).leftovers()]  # not `open`: no sweep
        except sqlite3.Error, OSError:
            continue
    return out


def check_id_clashes(root: Path) -> tuple[str, str, str, str]:
    name = "Note ids unique across kinds"
    seen: dict[str, list[str]] = {}
    for kind in Vault.KIND_DIRS:
        for path in sorted(p for d in Vault.dirs(kind) for p in (Path(root) / d).glob("*.md")):
            seen.setdefault(path.stem, []).append(kind)
    clashes = [f"{id} ({', '.join(kinds)})" for id, kinds in seen.items() if len(kinds) > 1]
    if clashes:
        return (
            "WARN",
            name,
            f"{len(clashes)} clash(es): {'; '.join(clashes)}",
            "Rename one note in each pair; the index keeps only one note per id.",
        )
    return "PASS", name, f"{len(seen)} ids", ""


# RR-38: the import header (`Source: <label> · Date:`) or a chat page's Timeline line
_IMPORT_HEAD = re.compile(
    r"^(?:Timeline: [^\n]*?)?Source: ([^·\n]+?) · Date: [^\n]*$", re.MULTILINE
)
OTHER_SOURCE = "other"  # a label no Keepfold importer writes: never printed, it may be page text


def _quartiles(xs: list[int]) -> list[int]:
    s = sorted(xs)
    return [s[round(q * (len(s) - 1))] for q in (0.25, 0.5, 0.75)]


def check_import_shapes(root: Path) -> list[tuple[str, str, str, str]]:
    """RR-38: per import source, its pages' length quartiles (characters below the header
    line) and the share of pages that are mostly links (sources.link_lines over 60% of the
    lines, the quality gate's rule) or numbers only (under 10% letters and at least 30% digits
    of their non-space characters). Numbers only: no page text, and a label Keepfold's importers
    do not write shows as OTHER_SOURCE."""
    from keepfold import chat_import, importers, sources

    known = {
        *chat_import.LABELS.values(),
        *importers.LABELS.values(),
        "Calendar",
        "Documents",
        "Git",
        "Highlights",
        "Pocket",
    }
    shapes: dict[str, list[tuple[int, bool, bool]]] = {}
    for p in Vault(root).note_paths("resource"):
        try:
            text = p.read_text("utf-8", errors="replace")
        except OSError:
            continue
        if not (m := _IMPORT_HEAD.search(text, text.find("\n---", 3) + 1)):
            continue
        body = text[m.end() :]
        lines = [ln.strip() for ln in body.splitlines() if ln.strip()]
        chars = [c for c in body if not c.isspace()]
        links = bool(lines) and sources.link_lines(lines) > 0.6 * len(lines)
        numbers = (
            bool(chars)
            and sum(c.isalpha() for c in chars) < 0.1 * len(chars)
            and sum(c.isdigit() for c in chars) >= 0.3 * len(chars)
        )
        label = m.group(1).strip() if m.group(1).strip() in known else OTHER_SOURCE
        shapes.setdefault(label, []).append((len(body.strip()), links, numbers))
    if not shapes:
        return [("PASS", "Import shapes", "no imported pages", "")]
    out = []
    for label, rows in sorted(shapes.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        q, n = _quartiles([r[0] for r in rows]), len(rows)
        out.append(
            (
                "PASS",
                f"Import shapes: {label}",
                (
                    f"{n:,} page{'s' * (n != 1)}, length quartiles {q[0]:,} / {q[1]:,} / {q[2]:,} "
                    f"characters, mostly links {sum(r[1] for r in rows) / n:.0%}, numbers only "
                    f"{sum(r[2] for r in rows) / n:.0%}"
                ),
                "",
            )
        )
    return out


def check_claims(root: Path) -> tuple[str, str, str, str]:
    """Live claims per authorship tier (v5 F3); a preview, so doctor records no baseline."""
    v = Vault(root)
    rows = claims.tiers(v, EventLog(v).iter_events())
    return (
        "PASS",
        "Claim tiers",
        ", ".join(f"{t} {sum(r['tier'] == t for r in rows)}" for t in claims.TIERS),
        "",
    )


def check_contract_size(root: Path) -> tuple[str, str, str, str]:
    name = "Teaching contract size"
    p = Path(root) / "me" / "teaching-contract.md"
    n = len(p.read_bytes().decode("utf-8")) if p.is_file() else 0  # whole file, before scoping
    if n > CONTRACT_MAX_CHARS:
        return (
            "WARN",
            name,
            f"me/teaching-contract.md is {n} characters (whole file, before "
            f"domain scoping); keepfold_start cuts the contract at {CONTRACT_MAX_CHARS} "
            "(about 1,200 tokens)",
            "Trim the core rules or move domain-specific ones under `## Domain overrides`.",
        )
    return "PASS", name, f"{n} characters", ""


def _base(s) -> str:
    """File name of a Windows or POSIX path, whatever OS reads it."""
    return re.split(r"[\\/]", str(s))[-1].casefold()


def _is_keepfold_server(entry) -> bool:
    if not isinstance(entry, dict):
        return False
    base = _base
    args = entry.get("args") if isinstance(entry.get("args"), list) else []
    return base(entry.get("command", "")).startswith("keepfold") or (
        "mcp" in args and any(base(a).startswith("keepfold") for a in args)
    )


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except OSError, ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _has_keepfold(path: Path) -> bool:
    """`path`'s mcpServers hold a Keepfold server."""
    servers = _read_json(path).get("mcpServers")
    return isinstance(servers, dict) and any(_is_keepfold_server(e) for e in servers.values())


def plugin_enabled(settings: Path | None = None) -> bool:
    """True when ~/.claude/settings.json enables a `keepfold@...` Claude Code plugin."""
    settings = settings or Path.home() / ".claude" / "settings.json"
    plugins = _read_json(settings).get("enabledPlugins")
    return isinstance(plugins, dict) and any(
        str(k).startswith("keepfold@") and v is True for k, v in plugins.items()
    )


def last_calls(root: Path) -> dict[str, float]:
    """Client name -> the time (epoch s) of its latest call, from the marks the server writes
    (mcp_server.SEEN: one file per client, its mtime the call, rewritten at most once a
    minute)."""
    out = {}
    for p in (Path(root) / ".keepfold" / "clients").glob("*.txt"):
        try:
            out[p.read_text(encoding="utf-8").strip() or p.stem] = p.stat().st_mtime
        except OSError:
            continue
    return out


def _when(t: float | None) -> str:
    from datetime import datetime

    return f"last call {datetime.fromtimestamp(t):%Y-%m-%d %H:%M}" if t else "no call recorded yet"


def check_clients(
    root: Path, settings: Path | None = None, desktop_configs: list[Path] | None = None
) -> list[tuple[str, str, str, str]]:
    """Per Claude client: Keepfold configured, the Claude Code prime hook, and its last call."""
    calls = last_calls(root)
    seen = {k.casefold(): t for k, t in calls.items()}

    def last(chat: bool) -> float | None:  # the Chat tab names itself claude-ai; Code claude-code
        ts = [t for k, t in seen.items() if "claude" in k and ("claude-code" in k) != chat]
        return max(ts, default=None)

    rows = []
    paths = claude_desktop_config_paths() if desktop_configs is None else desktop_configs
    have = [str(p) for p in paths if _has_keepfold(p)]
    name, t = "Claude Desktop (Chat)", last(True)
    if not paths:
        rows.append(("PASS", name, "not installed", ""))
    elif not have:
        rows.append(
            (
                "WARN",
                name,
                f"Keepfold is not in {paths[0]}, so its chats are not logged",
                "Tick Claude Desktop under Connect in the Keepfold app (or run "
                "`keepfold setup`), then quit Claude Desktop from the tray and open it "
                "again.",
            )
        )
    else:
        rows.append(
            (
                "PASS" if t else "WARN",
                name,
                f"Keepfold in {'; '.join(have)}; {_when(t)}",
                ""
                if t
                else "Quit Claude Desktop from the tray, open it again and start "
                "a new chat; if no call shows up, see docs/INSTALL.md (Troubleshooting).",
            )
        )
    home = Path.home()
    settings = settings or home / ".claude" / "settings.json"
    plugin = plugin_enabled(settings)
    entry = _has_keepfold(home / ".claude.json")
    hook = plugin or "prime-hook" in json.dumps(_read_json(settings).get("hooks") or {})
    name, t = "Claude Code", last(False)
    if not targets.ClaudeCode().detect():  # the app's test: `claude` on PATH counts too
        rows.append(("PASS", name, "not installed", ""))
        return rows
    how = (
        "plugin"
        if plugin
        else "~/.claude.json"
        if entry
        else "the desktop config only (its Code tab)"
        if have
        else ""
    )
    detail = (
        f"Keepfold from {how}" if how else "Keepfold not configured"
    ) + f"; prime hook {'installed' if hook else 'missing'}; {_when(t)}"
    ok = bool(how) and hook and t
    rows.append(
        (
            "PASS" if ok else "WARN",
            name,
            detail,
            ""
            if ok
            else "Tick Claude Code under Connect in the Keepfold app: it installs the Keepfold "
            "plugin, which brings the server and the prime hook. Its chats are saved "
            "from their transcripts either way."
            if not (plugin and hook)
            else "Restart Claude Code and start a new chat; if no call shows up, see "
            "docs/INSTALL.md (Troubleshooting).",
        )
    )
    return rows


def check_hidden_errors() -> tuple[str, str, str, str]:
    """G04: WARN when a hook or the MCP server crashed in the last 7 days (crashlog: type and
    place only, never a message)."""
    name, rows = "Hidden process errors", crashlog.recent()
    if not rows:
        return "PASS", name, "none in the last 7 days", ""
    where, typ = rows[-1]
    return (
        "WARN",
        name,
        f"{len(rows)} in the last 7 days; newest: {where}, {typ}",
        f"A hook or the server failed without telling you. See {crashlog.path()} (it holds "
        "no note text) and report the line.",
    )


def check_duplicate_servers(
    settings: Path | None = None, desktop_configs: list[Path] | None = None
) -> tuple[str, str, str, str]:
    """WARN when the Claude Code plugin and a desktop-config entry both register Keepfold."""
    name = "One Keepfold server per client"
    plugin_on = plugin_enabled(settings)
    desktop = [
        str(p)
        for p in (claude_desktop_config_paths() if desktop_configs is None else desktop_configs)
        if _has_keepfold(p)
    ]
    if plugin_on and desktop:
        return (
            "WARN",
            name,
            "the Claude Code plugin and the desktop config "
            f"({'; '.join(desktop)}) both register Keepfold; the desktop app's Code tab loads "
            "both, so every tool and session is duplicated there",
            "Keep both if you use them: Claude Chat needs the desktop entry and the Claude "
            "Code CLI needs the plugin. In the desktop Code tab, expect two copies.",
        )
    return "PASS", name, "plugin" if plugin_on else ("desktop config" if desktop else "none"), ""


def check_moved(root: Path | None) -> list[tuple[str, str, str, str]]:
    """R3: "Moved from Cortex" (keepfold.migrate.status: done, nothing to move, not moved yet,
    both folders), and a WARN while a CORTEX_* variable is set (Keepfold reads only KEEPFOLD_*)."""
    from keepfold import migrate

    state, value, fix = migrate.status(root)
    rows = (
        []
        if value == "nothing to move"
        else [  # only for people who had Cortex
            ("PASS" if state == "ok" else "WARN", "Moved from Cortex", value, fix)
        ]
    )
    if old := migrate.old_env():
        rows.append(
            (
                "WARN",
                "Old setting names",
                ", ".join(old) + " still set",
                "Rename "
                + ", ".join(f"{k} to KEEPFOLD_{k[len('CORTEX_') :]}" for k in old)
                + ": Keepfold no longer reads the CORTEX_ names.",
            )
        )
    return rows


# the skill copies Claude syncs or caches: claude.ai's uploaded skill (Chat, Cowork) under
# %LOCALAPPDATA%, and each cached version of the Claude Code plugin under ~/.claude
CHAT_SKILL = "Claude-Data/*/local-agent-mode-sessions/skills-plugin/*/*/skills/keepfold"
CODE_SKILL = ".claude/plugins/cache/keepfold/keepfold/*/skills/keepfold"
SKILL_ASSET = Path(__file__).parent / "assets" / "skill"  # the wheel's copy (force-include)
SKILL_STALE = {
    "Claude Chat": "Your Claude Chat skill is older than this Keepfold: download "
    "keepfold-skill.zip and upload it again (Settings → Capabilities → Skills).",
    "Claude Code": "Your Claude Code plugin's skill is older than this Keepfold: run "
    "/plugin update keepfold@keepfold, then restart Claude Code.",
}


def _skill_hash(folder: Path, five: bool = False) -> str | None:
    """A hash of a skill folder's SKILL.md body (the frontmatter differs between copies by
    design) and its modes/*.md by name; `five`: as build_skills --five rewrites them. None
    when there is no SKILL.md or a file cannot be read."""
    import hashlib

    from keepfold.tools5 import five_text

    try:
        texts = {
            m.name: m.read_text(encoding="utf-8-sig")
            for m in sorted((folder / "modes").glob("*.md"))
        }
        body = (folder / "SKILL.md").read_text(encoding="utf-8-sig")
    except OSError:
        return None
    if body.startswith("---\n") and "\n---\n" in body[4:]:
        body = body[4:].split("\n---\n", 1)[1]
    h = hashlib.sha256()
    for name, text in [("SKILL.md", body), *texts.items()]:  # read_text made CRLF into LF
        h.update(f"{name}\0{five_text(text) if five else text}\0".encode())
    return h.hexdigest()


def skill_copies(
    local: str | Path | None = None, home: Path | None = None, shipped: Path | None = None
) -> dict[str, bool]:
    """App ("Claude Chat", "Claude Code") -> whether its installed keepfold skill matches
    this Keepfold's (`shipped`, either build), for each app with a copy found; a copy that
    matches is enough (old plugin versions stay cached). Read-only. {} when this Keepfold has
    no skill to compare with. `shipped` defaults to the wheel's copy (SKILL_ASSET), else the
    checkout's; `local` and `home` default to %LOCALAPPDATA% and the home folder."""
    from keepfold.update import CHECKOUT

    shipped = shipped or next(
        (p for p in (SKILL_ASSET, CHECKOUT / "skills" / "keepfold") if (p / "SKILL.md").is_file()),
        SKILL_ASSET,
    )
    want = {h for five in (False, True) if (h := _skill_hash(shipped, five))}
    if not want:
        return {}
    local = os.environ.get("LOCALAPPDATA") if local is None else local
    out = {}
    for app, base, pattern in (
        ("Claude Chat", local, CHAT_SKILL),
        ("Claude Code", home or Path.home(), CODE_SKILL),
    ):
        found = {_skill_hash(d) for d in Path(base).glob(pattern)} - {None} if base else set()
        if found:
            out[app] = bool(found & want)
    return out


def stale_skills(**kw) -> list[str]:
    """The message for each installed skill copy older than this Keepfold (skill_copies)."""
    return [SKILL_STALE[app] for app, ok in skill_copies(**kw).items() if not ok]


def check_skills(**kw) -> list[tuple[str, str, str, str]]:
    """One row per app with an installed keepfold skill: PASS when it matches this Keepfold's,
    else WARN with how to update it. No row when there is nothing to compare."""
    return [
        ("PASS", f"{app} skill", "same as this Keepfold", "")
        if ok
        else ("WARN", f"{app} skill", "older than this Keepfold", SKILL_STALE[app])
        for app, ok in skill_copies(**kw).items()
    ]
