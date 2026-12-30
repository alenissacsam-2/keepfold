"""A git remote as a sync carrier (see `keepfold.sync`): the relay's files travel as one git tree
on a branch of a repository the user owns (GitHub, GitLab, a home server, a bare repo on a drive).
`GitRelay.pull` fetches the branch and merges its tree into the local relay; `push` builds the
new tree and pushes it. Both go through `keepfold.sync.mirror`, so the rules for which file may be
copied or deleted are the same as for a USB drive.

The remote is untrusted. Git runs only as plumbing, in a bare repo Keepfold made under
`~/.keepfold/sync/git/` (never in the vault), with no checkout, no hooks, no submodules, no
prompt and only the https, ssh and file transports. Nothing from the remote is written to disk
except through the mirror, which keeps to its allowlist of relay names. Every commit is built on
the commit just fetched, so there are no merges and no conflicts; when the bytes pushed since the
last compaction pass `COMPACT_BYTES`, the next push is an orphan commit that drops the history.
A token or a password in the remote address, or in git's own text, never reaches a report."""

from __future__ import annotations

import hashlib
import os
import random
import re
import subprocess
import tempfile
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple

from keepfold import kfhome
from keepfold._proc import NO_WINDOW
from keepfold.session.git_run import git_exe, no_hooks
from keepfold.vault import Vault, VaultError, invalid

from . import mirror, relay

GIT_TIMEOUT = 120  # seconds for one git call; a hung host or a pinentry must not stall a round
PUSH_TRIES = 3  # fetch-merge-commit-push rounds when another device pushes at the same time
RETRY_WAIT = (1.0, 5.0)  # a random wait in this range between two tries
COMPACT_BYTES = 200 << 20  # pushed since the last orphan commit; then the next push is one
REF = "refs/keepfold/remote"  # where the fetched branch lands in the bare repo
AUTHOR = ("Keepfold", "keepfold@invalid")
CHUNK = 1 << 20
_REMOTE = re.compile(r"(?:(?:https|ssh|file)://|[\w.-]+@[\w.-]+:)[^\s\x00-\x1f]+")
_BRANCH = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,100}")
_USERINFO = re.compile(r"(?<=://)([^/@\s]*)@")
_MISSING_BRANCH = "couldn't find remote ref"
_KEEP_ENV = {"GIT_SSH", "GIT_SSH_COMMAND", "GIT_EXEC_PATH"}  # every other GIT_* is dropped
_MODES = {b"100644", b"100755"}  # regular files; a link or a submodule is never read


class CheckResult(NamedTuple):
    ok: bool
    text: str  # git's own words with any credential removed


@dataclass
class GitReport:
    tip: str = ""  # the commit that was fetched (empty: the remote has no branch yet)
    pushed: bool = False
    compacted: bool = False  # the pushed commit was an orphan
    tries: int = 0
    merge: mirror.MergeReport | None = None
    problems: list[str] = field(default_factory=list)  # plain text, no credential
    unavailable: int = 0  # how many of `problems` are git or the host not answering (offline,
    # refused, busy), not a refusal of what the remote holds

    def note(self, e: VaultError) -> None:
        self.problems.append(str(e))
        self.unavailable += e.code in ("git_failed", "git_missing")


def check_remote(remote: str) -> str:
    """`remote` when it is an https, ssh or file address (or `user@host:path`); `invalid_argument`
    for anything else, so git never gets an option or a transport such as `ext::`."""
    if not isinstance(remote, str) or not _REMOTE.fullmatch(remote):
        raise invalid("The git address must start with https://, ssh://, file:// or user@host:.")
    return remote


def repo_path(family: str) -> Path:
    """The bare repo of a device family (its first device's id), outside any vault."""
    if not relay.KID.fullmatch(family):
        raise invalid("That is not a device family id.")
    return kfhome.home() / "sync" / "git" / f"{family}.git"


def clean(text: str, remote: str = "") -> str:
    """`text` as one short line for a report: the remote address and any `user:password@` part
    removed, lines the server sent (`remote:`) dropped, control characters gone."""
    if remote:
        text = text.replace(remote, "the remote")
        for part in _userinfo(remote):
            text = text.replace(part, "***")
    kept = [ln for ln in text.splitlines() if not ln.startswith("remote:")]
    text = _USERINFO.sub("", " ".join(kept))
    return "".join(c if c.isprintable() else " " for c in text).strip()[:300]


def _userinfo(remote: str) -> list[str]:
    match = _USERINFO.search(remote)
    return [p for p in (match[1].split(":") if match else []) if p]


def _env() -> dict[str, str]:
    """The environment for git: no prompt, no askpass, no GIT_DIR or other GIT_* of a parent."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") or k in _KEEP_ENV}
    env.pop("SSH_ASKPASS", None)
    env.update(GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never", LC_ALL="C", LANGUAGE="C")
    return env


def _config() -> list[str]:
    """-c options for every call: no hook, only three transports, objects checked, no gc."""
    settings = [
        "protocol.allow=never",
        "protocol.https.allow=always",
        "protocol.ssh.allow=always",
        "protocol.file.allow=user",
        "transfer.fsckObjects=true",
        "fetch.recurseSubmodules=false",
        "gc.auto=0",
        "maintenance.auto=false",
        "commit.gpgsign=false",
        f"user.name={AUTHOR[0]}",
        f"user.email={AUTHOR[1]}",
    ]
    return [*no_hooks(), *(a for s in settings for a in ("-c", s))]


def _sleep(seconds: float) -> None:  # tests replace this
    time.sleep(seconds)


class GitRelay:
    """One remote and one branch, kept in one bare repo (`repo_path`). `remote` is an address
    `check_remote` accepts; credentials are the user's own git setup, never read here."""

    def __init__(self, remote: str, repo: Path, *, branch: str = "main"):
        if not _BRANCH.fullmatch(branch) or ".." in branch or branch.endswith((".", ".lock")):
            raise invalid("That is not a branch name.")
        self.remote, self.repo, self.branch = check_remote(remote), Path(repo), branch
        self.exe = git_exe()
        if self.exe is None:
            raise VaultError("git_missing", "Git is not installed, so a git remote cannot be used.")

    # -- public

    def check(self) -> CheckResult:
        """Whether the remote answers (`git ls-remote`): success, or git's error text, cleaned."""
        done = self._run(
            ["ls-remote", "--heads", "--", self.remote], cwd=Path(tempfile.gettempdir())
        )
        if done.returncode == 0:
            return CheckResult(True, "The repository answered.")
        return CheckResult(False, clean(self._text(done.stderr), self.remote) or "git failed.")

    def pull(
        self, vault: Vault | None, dst: Path, me: str | None, *, dst_is_mine: bool = True
    ) -> GitReport:
        """Fetch the branch and merge its tree into `dst` (`mirror.merge`): the local relay with
        `dst_is_mine` True, a staging folder (a new device pairing, `vault` None) with False."""
        report = GitReport()
        try:
            tip = self._fetch()
            report.tip = tip or ""
            if tip:
                source = TreeSource(self, tip)
                report.merge = mirror.merge(vault, source, dst, me=me, dst_is_mine=dst_is_mine)
        except VaultError as e:
            report.note(e)
        return report

    def push(self, vault: Vault | None, local: Path, me: str | None) -> GitReport:
        """Put the local relay's files on the branch: fetch, build the new tree with the carrier
        rules, commit on the fetched commit, push; a push another device beat is tried again
        (`PUSH_TRIES`, a random `RETRY_WAIT` between)."""
        report = GitReport()
        try:
            for attempt in range(1, PUSH_TRIES + 1):
                report.tries = attempt
                if self._push_once(vault, local, me, report):
                    return report
                if attempt < PUSH_TRIES:
                    _sleep(random.uniform(*RETRY_WAIT))
            report.problems.append("Other devices kept pushing at the same time; try again soon.")
            report.unavailable += 1
        except VaultError as e:
            report.note(e)
        return report

    # -- running git

    def _run(
        self,
        args: list[str],
        *,
        cwd: Path | None = None,
        data: bytes | None = None,
        bare: bool = False,
    ) -> subprocess.CompletedProcess[bytes]:
        git_dir = ["--git-dir", str(self.repo)] if bare else []
        cmd = [self.exe or "git", *git_dir, *_config(), *args]
        try:
            return subprocess.run(
                cmd,
                input=data,
                stdin=None if data is not None else subprocess.DEVNULL,
                capture_output=True,
                timeout=GIT_TIMEOUT,
                env=_env(),
                cwd=cwd or self.repo,
                creationflags=NO_WINDOW,
            )
        except subprocess.TimeoutExpired:
            return subprocess.CompletedProcess(cmd, 1, b"", b"git timed out")

    def _git(self, *args: str, cwd: Path | None = None, data: bytes | None = None) -> bytes:
        """Stdout of a git call on the bare repo; `git_failed` with cleaned text when it fails."""
        self._ensure_repo()
        done = self._run(list(args), cwd=cwd, data=data, bare=True)
        if done.returncode != 0:
            raise self._failed(done)
        return done.stdout

    def _failed(self, done: subprocess.CompletedProcess[bytes]) -> VaultError:
        text = clean(self._text(done.stderr), self.remote)
        return VaultError("git_failed", f"git failed: {text or 'no reason given'}")

    @staticmethod
    def _text(data: bytes) -> str:
        return data.decode("utf-8", "replace")

    def _ensure_repo(self) -> None:
        if (self.repo / "HEAD").is_file():
            return
        self.repo.mkdir(parents=True, exist_ok=True)
        done = self._run(["init", "--bare", "-q", "--template=", str(self.repo)], cwd=self.repo)
        if done.returncode != 0:
            raise self._failed(done)

    def blob_chunks(self, oid: str, cap: int) -> Iterator[bytes]:
        """The bytes of blob `oid` in chunks; `relay_file_too_big` past `cap`."""
        self._ensure_repo()
        cmd = [self.exe or "git", "--git-dir", str(self.repo), *_config(), "cat-file", "blob", oid]
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            env=_env(),
            cwd=self.repo,
            creationflags=NO_WINDOW,
        )
        total = 0
        try:
            assert proc.stdout is not None
            while chunk := proc.stdout.read(CHUNK):
                total += len(chunk)
                if total > cap:
                    raise VaultError("relay_file_too_big", "A file on the remote is too big.")
                yield chunk
            if proc.wait() != 0:
                raise VaultError("git_failed", "git could not read a file from its repository.")
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()

    # -- fetch

    def _fetch(self) -> str | None:
        """The branch's commit after a depth-1 fetch into `REF`; None when the remote has no such
        branch yet (an empty repository)."""
        self._ensure_repo()
        spec = f"+refs/heads/{self.branch}:{REF}"
        args = ["fetch", "--depth=1", "--no-tags", "--no-recurse-submodules", "--force"]
        done = self._run([*args, "--", self.remote, spec], bare=True)
        if done.returncode != 0:
            if _MISSING_BRANCH in self._text(done.stderr):
                self._run(["update-ref", "-d", REF], bare=True)
                return None
            raise self._failed(done)
        return self._git("rev-parse", "--verify", f"{REF}^{{commit}}").decode().strip()

    # -- push

    def _push_once(
        self, vault: Vault | None, local: Path, me: str | None, report: GitReport
    ) -> bool:
        """One fetch-merge-commit-push. True when done (pushed, or nothing to push); False when
        the push lost a race."""
        tip = self._fetch()
        report.tip = tip or ""
        with tempfile.TemporaryDirectory(prefix="keepfold-git-") as scratch:
            stage = Path(scratch) / "tree"
            stage.mkdir()
            known = self._materialize(tip, stage) if tip else set()
            report.merge = mirror.merge(
                vault, mirror.FolderSource(local), stage, me=me, dst_is_mine=False
            )
            files = mirror.FolderSource(stage).files()
            if not files:
                return True
            oids = self._hash_files(stage, files)
            tree = self._make_tree(oids)
            if tip and tree == self._git("rev-parse", f"{tip}^{{tree}}").decode().strip():
                return True
            fresh = sum(size for path, (size, _) in files.items() if oids[path] not in known)
            return self._publish(tip, tree, fresh, len(files), report)

    def _materialize(self, tip: str, stage: Path) -> set[str]:
        """The allowed files of the fetched tree written into `stage` (so the mirror rules see
        what the remote holds); returns their git object ids."""
        source = TreeSource(self, tip)
        for path, (size, digest) in source.files().items():
            name = mirror.classify(path)
            if name is None or not digest or size > _cap(name):
                continue
            target = stage.joinpath(*path.split("/"))
            target.parent.mkdir(parents=True, exist_ok=True)
            source.copy_to(path, target, _cap(name))
        return {oid for oid, _ in source.entries.values()}

    def _hash_files(self, stage: Path, files: dict[str, tuple[int, str]]) -> dict[str, str]:
        """Store each file as a git blob (`hash-object -w`, no filters); path -> object id."""
        paths = sorted(files)
        out = self._git(
            "hash-object", "-w", "--no-filters", "--stdin-paths",
            cwd=stage, data="".join(p + "\n" for p in paths).encode("ascii"),
        )  # fmt: skip
        oids = out.decode().split()
        if len(oids) != len(paths):
            raise VaultError("git_failed", "git did not store every file.")
        return dict(zip(paths, oids, strict=True))

    def _make_tree(self, oids: dict[str, str]) -> str:
        """The tree of the files: one `mktree` per folder, then the top one."""
        top: list[str] = []
        folders: dict[str, list[str]] = {}
        for path, oid in oids.items():
            head, _, tail = path.rpartition("/")
            line = f"100644 blob {oid}\t{tail}\n"
            (folders.setdefault(head, []) if head else top).append(line)
        for folder, lines in sorted(folders.items()):
            sub = self._git("mktree", data="".join(lines).encode("ascii")).decode().strip()
            top.append(f"040000 tree {sub}\t{folder}\n")
        return self._git("mktree", data="".join(top).encode("ascii")).decode().strip()

    def _publish(
        self, tip: str | None, tree: str, fresh: int, count: int, report: GitReport
    ) -> bool:
        state = self._state()
        compact = bool(tip) and state["pushed"] >= COMPACT_BYTES
        parent = ["-p", tip] if tip and not compact else []
        message = f"keepfold sync: {count} files"
        commit = self._git("commit-tree", tree, *parent, "-m", message).decode().strip()
        lease = [f"--force-with-lease=refs/heads/{self.branch}:{tip}"] if compact else []
        args = ["push", "--porcelain", "--no-verify", "--no-recurse-submodules", *lease]
        args += self._receive_pack()
        done = self._run(
            [*args, "--", self.remote, f"{commit}:refs/heads/{self.branch}"], bare=True
        )
        if done.returncode != 0:
            if "[rejected]" in self._text(done.stdout):
                return False
            raise self._failed(done)
        report.pushed, report.compacted = True, compact
        self._save_state(0 if compact else state["pushed"] + fresh)
        if compact:
            self._git("gc", "--prune=now", "--quiet")
        return True

    def _receive_pack(self) -> list[str]:
        """A file:// remote's receive-pack runs here, on a repo someone else made, and `-c` does not
        reach it (git clears it for a local push): its own command line switches its hooks off."""
        if not self.remote.startswith("file://"):
            return []
        hooks = no_hooks()[1].partition("=")[2].replace("\\", "/")
        exe = (self.exe or "git").replace("\\", "/")
        return [f"--receive-pack='{exe}' -c 'core.hooksPath={hooks}' receive-pack"]

    def _state(self) -> dict[str, int]:
        self._ensure_repo()
        try:
            doc = relay.read_json(self.repo / "keepfold-state.json", relay.SMALL_MAX) or {}
        except VaultError:
            doc = {}
        pushed = doc.get("pushed")
        return {"pushed": pushed if type(pushed) is int and pushed >= 0 else 0}

    def _save_state(self, pushed: int) -> None:
        relay.write_json(self.repo / "keepfold-state.json", {"pushed": pushed})


def _cap(name: mirror.Name) -> int:
    return {
        "list": relay.LIST_MAX,
        "bundle": relay.BUNDLE_MAX,
        "age": mirror.SNAPSHOT_MAX,
    }.get(name.kind, relay.SMALL_MAX)


class TreeSource:
    """A fetched commit's tree as a mirror `Source`: listed with `ls-tree`, read with `cat-file`,
    never checked out. Only regular files are offered. The sha256 the mirror checks is computed
    here once per blob and remembered by object id in the bare repo, so a pull reads only new
    blobs; a blob over its cap is offered with no digest, and the mirror refuses it unread."""

    def __init__(self, git: GitRelay, commit: str):
        self.git = git
        self.entries: dict[str, tuple[str, int]] = {}  # path -> (object id, size)
        out = git._git("ls-tree", "-r", "-l", "-z", commit)
        for record in filter(None, out.split(b"\0")):
            meta, _, raw = record.partition(b"\t")
            parts = meta.split()
            if len(parts) == 4 and parts[0] in _MODES and parts[1] == b"blob":
                name = _decode(raw)
                if name is not None:
                    self.entries[name] = (parts[2].decode(), int(parts[3]))

    def files(self) -> dict[str, tuple[int, str]]:
        cache_path = self.git.repo / "keepfold-sha256.json"
        try:
            cached = relay.read_json(cache_path, relay.LIST_MAX) or {}
        except VaultError:
            cached = {}
        found, kept = {}, {}
        for path, (oid, size) in self.entries.items():
            digest = self._digest(path, oid, size, cached)
            if digest:
                kept[oid] = digest
            found[path] = (size, digest)
        if kept != cached:
            relay.write_json(cache_path, kept)
        return found

    def _digest(self, path: str, oid: str, size: int, cached: dict) -> str:
        name = mirror.classify(path)
        if name is None or size > _cap(name):
            return ""
        known = cached.get(oid)
        if isinstance(known, str) and re.fullmatch(r"[0-9a-f]{64}", known):
            return known
        digest = hashlib.sha256()
        for chunk in self.git.blob_chunks(oid, _cap(name)):
            digest.update(chunk)
        return digest.hexdigest()

    def read(self, path: str, cap: int) -> bytes:
        oid, size = self._entry(path)
        if size > cap:
            raise VaultError("relay_file_too_big", "A file on the remote is too big.")
        return b"".join(self.git.blob_chunks(oid, cap))

    def copy_to(self, path: str, out_path: Path, cap: int) -> None:
        oid, size = self._entry(path)
        if size > cap:
            raise VaultError("relay_file_too_big", "A file on the remote is too big.")
        with open(out_path, "wb") as out:
            for chunk in self.git.blob_chunks(oid, cap):
                out.write(chunk)
            out.flush()
            os.fsync(out.fileno())

    def _entry(self, path: str) -> tuple[str, int]:
        if mirror.classify(path) is None or path not in self.entries:
            raise invalid("That is not a relay file.")
        return self.entries[path]


def _decode(raw: bytes) -> str | None:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
