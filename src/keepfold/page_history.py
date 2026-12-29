"""Page history: the vault's git log of one page, one old version of it, and putting that
version back. Built on the vault's git, so it is off when git is off. A forget does not rewrite
git history (verify_forgotten), so a forgotten page's old versions are never shown or restored.

Page ids are checked against `ID_RE` and a rev against hex only before either reaches git; git
gets literal pathspecs (`session._gitz`) and no user text is ever read as an option."""

import contextlib
import io
import re
import subprocess
from datetime import datetime
from pathlib import Path

from keepfold import session, tombstone
from keepfold._proc import NO_WINDOW
from keepfold.vault import CHAT_ARCHIVE, ID_RE, PRIVATE_BROWSE_DIR, Vault, VaultError, scan_secrets

REV_RE = re.compile(r"[0-9a-fA-F]{7,40}")
SESSION_RE = re.compile(r"^(?:keepfold|cortex): (?:session|undo) (s_[0-9A-HJKMNP-TV-Z]{26})")
_CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f‪-‮⁦-⁩]")  # keeps \n and \t
PRIVATE_DIR = PRIVATE_BROWSE_DIR + "/"


class HistoryOff(VaultError):
    """History is not on for this page; `str(e)` says why and how to turn it on."""

    def __init__(self, why: str):
        super().__init__("history_off", why)


def _dirs() -> list[str]:
    return [
        *Vault.KIND_DIRS.values(),
        *Vault.ROOM_DIRS.values(),
        CHAT_ARCHIVE,
        Vault.ROOM_CHATS,
        PRIVATE_BROWSE_DIR,
    ]


def _off(v: Vault) -> str | None:
    """Why the vault has no history, in a sentence that says how to turn it on; else None."""
    if not session.git_choice()[0]:
        return (
            "git is off in your settings, so Keepfold keeps no history of your pages. Turn on "
            '"Keep the vault\'s history in git" under Vault in the app (or set `git: '
            "{enabled: true}` in ~/.keepfold/config.yaml); changes made after that are kept."
        )
    if session.git_exe() is None:
        return (
            "git is not installed, so the vault has no history. Install git (`keepfold "
            "doctor` says how), then run `keepfold init <vault>`."
        )
    if not (v.root / ".git").exists():
        return "the vault has no git repo yet. Run `keepfold init <vault>`."
    return None


def _paths(v: Vault, page_id: str) -> list[str]:
    """The vault-relative paths page `page_id` (a bare id or `<folder>/<id>`) has had or may
    have, in every folder a page can sit in; HistoryOff for a private browse page git leaves out."""
    folder, _, stem = str(page_id).strip().removesuffix(".md").rpartition("/")
    if not ID_RE.fullmatch(stem):
        raise VaultError(
            "invalid_id",
            "A page id is lowercase letters, digits, dots and dashes, as its file name shows it.",
        )
    dirs = _dirs()
    if folder and folder not in dirs:
        raise VaultError("unknown_id", f"No page folder '{folder[:40]}'; use the page's id.")
    paths = [f"{d}/{stem}.md" for d in ([folder] if folder else dirs)]
    if not session.git_choice()[1]:
        live = [p for p in paths if (v.root / p).is_file()]
        if folder == PRIVATE_BROWSE_DIR or (live and all(p.startswith(PRIVATE_DIR) for p in live)):
            raise HistoryOff(
                "private browsing pages are kept out of git, so they have no "
                "history. (Set `git: {private_browsing: true}` in "
                "~/.keepfold/config.yaml to keep them in git from then on.)"
            )
        paths = [p for p in paths if not p.startswith(PRIVATE_DIR)]
    return paths


def _forgotten(v: Vault, page_id: str, paths: list[str]) -> bool:
    tomb = tombstone.read(v)
    stem = page_id.strip().removesuffix(".md").rpartition("/")[2]
    return tomb.has(*tombstone.id_entry(stem)) or any(
        tomb.has(*tombstone.page_entry(p)) for p in paths
    )


def _check_text(v: Vault, text: str) -> None:
    tomb = tombstone.read(v)
    if tomb.redact(text, lines=True) != text:
        raise VaultError(
            "forgotten",
            "That version holds text you asked Keepfold to forget, so it is not shown or restored.",
        )


def _gone(page_id: str) -> VaultError:
    return VaultError(
        "forgotten",
        f"{page_id[:60]} was forgotten. A forget does not rewrite "
        "the vault's git history, so its old versions are not shown or restored.",
    )


def _log(v: Vault, args: list[str], paths: list[str]) -> str:
    r = session._gitz(v.root, "log", *args, "--", *paths)
    if r.returncode:
        raise VaultError("invalid_argument", f"git log failed: {r.stderr.strip()[:200]}")
    return r.stdout


def _open(v: Vault, page_id: str) -> list[str]:
    """The page's candidate paths, when history can be read; HistoryOff or VaultError."""
    if why := _off(v):
        raise HistoryOff(why)
    return _paths(v, page_id)


def history(vault: Vault, page_id: str, limit: int = 20) -> dict:
    """{"on": False, "why"} or {"on": True, "page", "commits": [{rev, day, session, added,
    removed, path}, ...]} newest first. A move between folders is one entry with the new path (two,
    a delete and an add, when git does not see a rename). A forgotten page's commits are listed,
    with no text."""
    try:
        paths = _open(vault, page_id)
    except HistoryOff as e:
        return {"on": False, "why": str(e)}
    out = _log(
        vault,
        [
            "-n",
            str(max(1, int(limit))),
            "--relative",
            "--raw",
            "--numstat",
            "--format=%x1e%H%x1f%ct%x1f%s",
        ],
        paths,
    )
    commits = []
    for chunk in out.split("\x1e")[1:]:
        head, _, rest = chunk.partition("\n")
        sha, ts, subject = (head.split("\x1f", 2) + ["", ""])[:3]
        gone, kept, counts = [], [], {}
        for ln in rest.splitlines():
            if ln.startswith(":"):
                meta, *ps = ln.split("\t")
                st = meta.split()[-1]
                (gone if st[0] == "D" else kept).append(ps[-1])  # a rename: its new path
            elif ln.count("\t") == 2:
                a, r, p = ln.split("\t")
                counts[p] = (int(a) if a.isdigit() else 0, int(r) if r.isdigit() else 0)
        shown = kept or gone  # a move: the path it has after it
        if not shown:
            continue
        m = SESSION_RE.match(subject)
        commits.append(
            {
                "rev": sha[:10],
                "day": datetime.fromtimestamp(int(ts)).date().isoformat(),
                "session": m[1] if m else None,
                "added": sum(counts.get(p, (0, 0))[0] for p in shown),
                "removed": sum(counts.get(p, (0, 0))[1] for p in shown),
                "path": shown[0],
            }
        )
    if (
        not commits
        and not any((vault.root / p).is_file() for p in paths)
        and not _forgotten(vault, page_id, paths)
    ):
        raise VaultError(
            "unknown_id", f"No page '{str(page_id)[:60]}'; use its id, as its file name shows it."
        )
    return {"on": True, "page": str(page_id).strip().removesuffix(".md"), "commits": commits}


def _version(v: Vault, page_id: str, rev: str) -> tuple[str, str]:
    """(full sha, path at it) of a commit that touches this page and still has it; the page is
    checked against the tombstone first. VaultError when `rev` is not hex, not a commit that
    touches this page, or a commit that deleted it."""
    paths = _open(v, page_id)
    if _forgotten(v, page_id, paths):
        raise _gone(page_id)
    if not REV_RE.fullmatch(str(rev)):
        raise VaultError(
            "invalid_argument",
            "A revision is 7 to 40 hex digits, as `keepfold history <page>` lists them.",
        )
    r = session._gitz(v.root, "rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}")
    sha = r.stdout.strip()
    if r.returncode or sha not in _log(v, ["--format=%H"], paths).split():
        raise VaultError(
            "invalid_argument",
            f"{rev[:12]} is not a commit that changed this "
            "page; pick one from `keepfold history <page>`.",
        )
    tree = session._gitz(v.root, "ls-tree", "--name-only", sha, "--", *paths).stdout.split()
    if not tree:
        raise VaultError("invalid_argument", f"{rev[:12]} deleted the page; pick an earlier one.")
    return sha, tree[0]


def _blob(v: Vault, sha: str, path: str) -> bytes:
    """The page's bytes at `sha`, as git has them (a text-mode read would turn CRLF to LF)."""
    cmd = [
        session.git_exe(),
        *session.no_hooks(),
        "--literal-pathspecs",
        "-C",
        str(v.root),
        "cat-file",
        "blob",
        f"{sha}:./{path}",
    ]
    try:
        r = subprocess.run(
            cmd,
            capture_output=True,
            timeout=session.GIT_TIMEOUT_S,
            creationflags=NO_WINDOW,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        raise VaultError("invalid_argument", "git timed out reading that version.") from None
    if r.returncode:
        raise VaultError("invalid_argument", "git could not read that version.")
    return r.stdout


def _text(v: Vault, data: bytes) -> str:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise VaultError("invalid_argument", "That version is not UTF-8 text.") from None
    _check_text(v, text)
    return text


def show(vault: Vault, page_id: str, rev: str) -> str:
    """The page's text at commit `rev`, safe for a terminal (control characters other than
    newline and tab dropped: note text is untrusted)."""
    sha, path = _version(vault, page_id, rev)
    return _CTRL.sub("", _text(vault, _blob(vault, sha, path)))


def restore(vault: Vault, page_id: str, rev: str) -> dict:
    """Put the page back as it was at `rev`: written through the vault (lock, temp file,
    os.replace), then the tool props and Today.md restamped and one commit, as `keepfold undo`
    does. Refused while the repo is mid-operation or has uncommitted changes."""
    from keepfold import cli, duplicates

    with vault.lock():
        sha, path = _version(vault, page_id, rev)
        if busy := session.git_busy(vault.root):
            raise VaultError(
                "invalid_argument",
                f"The vault repo is mid-operation ({busy}); finish or abort it in git first.",
            )
        if dirty := [
            ln[3:]
            for ln in session._git(vault.root, "status", "--porcelain").stdout.splitlines()
            if ln.strip()
        ]:
            names = ", ".join(duplicates.safe(p, 80) for p in dirty[:5])
            raise VaultError(
                "invalid_argument",
                f"The vault has uncommitted changes ({names}"
                f"{f' and {len(dirty) - 5} more' if len(dirty) > 5 else ''}); "
                "close the open session or commit them first.",
            )
        data = _blob(vault, sha, path)
        scan_secrets(_text(vault, data))
        target = vault.root / path
        res = {"page": path, "from": sha[:10], "commit": None, "changed": False}
        if target.is_file() and target.read_bytes() == data:
            return res
        target.parent.mkdir(parents=True, exist_ok=True)
        vault._atomic_write(target, data)
        # replay and today are commands: one level deeper, so they do not commit on their own,
        # and silent, so a --json run stays JSON
        cli._depth += 1
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                cli.replay(dry_run=False, vault=vault)
                cli.today(vault=vault)
        finally:
            cli._depth -= 1
        res["changed"] = True
        res["commit"] = (
            session._commit(vault, f"keepfold: restore {Path(path).stem} {sha[:10]}") or ""
        )[:10] or None
    return res
