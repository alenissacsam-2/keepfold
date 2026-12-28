"""P3 of the sync transports: `keepfold.sync.gitrelay`, a git remote as the carrier. The remote is
a local bare repository reached as `file://`; devices are temp homes (`sync_world`), each with its
own private relay folder and bare repo. No real ~/.keepfold, no network, no fixed ports."""

import hashlib
import subprocess
from pathlib import Path

import pytest
from sync_world import commit, event_ids, log_event, pages, pair

from keepfold import devicekeys as dk
from keepfold.session.git_run import git_exe
from keepfold.sync import engine, gitrelay, mirror, relay
from keepfold.sync.gitrelay import GitRelay, TreeSource, check_remote, clean, repo_path
from keepfold.vault import Vault, VaultError

pytestmark = pytest.mark.skipif(git_exe() is None, reason="git is not installed")

NOTE = "# Zebra\n\nstripes\n"
SECRET = "SECRETTOKEN-4f1c9"


def sh(*args, cwd=None, data=None):
    """A plain git call for the tests (their own repos, never Keepfold's)."""
    done = subprocess.run(
        [git_exe(), *args], cwd=cwd, input=data, capture_output=True, check=True, timeout=60
    )
    return done.stdout.decode().strip()


class Net:
    """Devices a and b (paired), a bare remote, and per device a relay folder and a GitRelay."""

    def __init__(self, w, base):
        self.w = w
        self.remote = base / "remote.git"
        sh("init", "--bare", "-q", "--initial-branch=main", str(self.remote))
        self.url = self.remote.as_uri()
        self.rel, self.kid, self.git = {}, {}, {}
        for who in w.paths:
            self.rel[who] = base / f"rel{who}"
            self.rel[who].mkdir()
            with w.on(who):
                self.kid[who] = dk.my_kid()
            self.git[who] = GitRelay(self.url, base / f"git{who}.git")

    def trip(self, who):
        """A transport run: pull, one engine round, push. Returns (pull, push) reports."""
        with self.w.on(who):
            vault, folder, me = self.w.vault(who), self.rel[who], self.kid[who]
            pulled = self.git[who].pull(vault, folder, me)
            engine.sync_now(vault, folder)
            return pulled, self.git[who].push(vault, folder, me)

    def count(self):
        return int(sh("rev-list", "--count", "main", cwd=self.remote))


@pytest.fixture
def net(tmp_path, root, monkeypatch):
    Vault(root).create_note("note", "zebra", {"title": "Zebra"}, NOTE)
    commit(root)
    w = pair(tmp_path / "world", root)
    commit(w.paths["b"])
    monkeypatch.setattr(gitrelay, "_sleep", lambda seconds: None)
    return Net(w, tmp_path)


def converge(net, rounds=2):
    for _ in range(rounds):
        for who in ("a", "b"):
            net.trip(who)


def log(net, who, text):
    with net.w.on(who):
        return log_event(net.w.vault(who), text)["id"]


def assert_everywhere(net, ids):
    """Every event id is in both vaults, once."""
    for who in ("a", "b"):
        have = event_ids(net.w.paths[who])
        assert all(have.count(i) == 1 for i in ids), who


# ---- two devices through a remote ---------------------------------------------------------------


def test_a_and_b_sync_through_a_bare_remote(net):
    ids = [log(net, "a", "from a"), log(net, "b", "from b")]
    _, first = net.trip("a")
    assert first.pushed and not first.problems and first.tries == 1
    converge(net)
    assert_everywhere(net, ids)
    assert pages(net.w.paths["a"]) == pages(net.w.paths["b"])


def test_the_remote_holds_only_relay_files_and_a_count_message(net):
    with net.w.on("a"):
        log_event(net.w.vault("a"), "one")
    net.trip("a")
    tree = sh("ls-tree", "-r", "--name-only", "main", cwd=net.remote).splitlines()
    assert tree and all(mirror.classify(p) for p in tree)
    assert sh("log", "-1", "--format=%an <%ae>|%s", "main", cwd=net.remote).startswith(
        "Keepfold <keepfold@invalid>|keepfold sync: "
    )
    assert not (net.git["a"].repo / "refs" / "heads").exists() or not list(
        (net.git["a"].repo / "refs" / "heads").iterdir()
    )  # nothing is ever checked out or branched in the private repo
    assert not list(net.git["a"].repo.parent.glob("*.md"))


def test_an_empty_remote_is_not_a_problem(net):
    with net.w.on("a"):
        report = net.git["a"].pull(net.w.vault("a"), net.rel["a"], net.kid["a"])
    assert report.problems == [] and report.tip == "" and report.merge is None


def test_a_push_with_nothing_new_makes_no_commit(net):
    with net.w.on("a"):
        log_event(net.w.vault("a"), "one")
    net.trip("a")
    before = net.count()
    _, again = net.trip("a")
    assert not again.problems and not again.pushed
    assert net.count() == before


# ---- the push race ------------------------------------------------------------------------------


def test_a_push_that_loses_a_race_tries_again_and_both_converge(net, monkeypatch):
    ids = [log(net, "a", "from a"), log(net, "b", "from b")]
    net.trip("b")  # the remote has a first commit
    net.trip("a")
    real, fetches, slept = net.git["a"]._fetch, [], []

    def racing_fetch():
        tip = real()
        fetches.append(tip)
        if len(fetches) == 2:  # the pull was the first; b pushes between the push's fetch and push
            ids.append(log(net, "b", "b again"))
            net.trip("b")
            with net.w.on("a"):
                pass  # the credential store follows the home again
        return tip

    ids.append(log(net, "a", "a again"))
    monkeypatch.setattr(net.git["a"], "_fetch", racing_fetch)
    monkeypatch.setattr(gitrelay, "_sleep", lambda seconds: slept.append(seconds))
    _, report = net.trip("a")
    assert report.pushed and report.tries == 2 and not report.problems
    assert len(slept) == 1 and 1.0 <= slept[0] <= 5.0
    monkeypatch.undo()
    converge(net)
    assert_everywhere(net, ids)


def test_a_race_that_never_ends_gives_up_with_a_plain_problem(net, monkeypatch):
    with net.w.on("a"):
        log_event(net.w.vault("a"), "one")
    monkeypatch.setattr(net.git["a"], "_publish", lambda *a, **k: False)
    _, report = net.trip("a")
    assert report.tries == gitrelay.PUSH_TRIES and not report.pushed
    assert any("kept pushing" in p for p in report.problems)


# ---- compaction ---------------------------------------------------------------------------------


def test_compaction_makes_an_orphan_commit_and_b_still_syncs(net, monkeypatch):
    monkeypatch.setattr(gitrelay, "COMPACT_BYTES", 1)

    def b_receives():
        with net.w.on("b"):
            vault, folder = net.w.vault("b"), net.rel["b"]
            assert not net.git["b"].pull(vault, folder, net.kid["b"]).problems
            engine.sync_now(vault, folder, send=False)

    ids = [log(net, "a", "one")]
    assert not net.trip("a")[1].compacted
    b_receives()  # b holds a shallow copy of the first commit
    ids += [log(net, "a", "two"), log(net, "a", "three")]
    _, second = net.trip("a")
    assert second.pushed and second.compacted and not second.problems
    assert net.count() == 1 and "parent" not in sh("cat-file", "-p", "main", cwd=net.remote)
    b_receives()
    assert all(event_ids(net.w.paths["b"]).count(i) == 1 for i in ids)
    ids.append(log(net, "a", "four"))
    assert not net.trip("a")[1].compacted  # the counter restarted
    b_receives()
    assert all(event_ids(net.w.paths["b"]).count(i) == 1 for i in ids)


# ---- a hostile remote ---------------------------------------------------------------------------


def hostile_tree(git_dir, files):
    """A tree object from {path: (mode, bytes)} built with plumbing (any name, any mode)."""
    tree = {}
    for path, (mode, data) in files.items():
        *folders, name = path.split("/")
        node = tree
        for part in folders:
            node = node.setdefault(part, {})
        node[name] = (mode, data)

    def write(node):
        lines = []
        for name, value in node.items():
            if isinstance(value, dict):
                lines.append(f"040000 tree {write(value)}\t{name}\n")
            else:
                mode, data = value
                oid = sh("--git-dir", str(git_dir), "hash-object", "-w", "--stdin", data=data)
                lines.append(f"{mode} blob {oid}\t{name}\n")
        return sh("--git-dir", str(git_dir), "mktree", data="".join(lines).encode())

    return write(tree)


def plant(net, files, branch="main"):
    tree = hostile_tree(net.remote, files)
    sha = sh("--git-dir", str(net.remote), "commit-tree", tree, "-m", "x",
             "--no-gpg-sign", data=b"")  # fmt: skip
    sh("--git-dir", str(net.remote), "update-ref", f"refs/heads/{branch}", sha)


def relay_state(folder):
    return {
        p.relative_to(folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(folder.rglob("*"))
        if p.is_file()
    }


def test_a_hostile_remote_with_hooks_and_unknown_paths_changes_nothing(net, tmp_path):
    kid = net.kid["b"]
    hook = b"#!/bin/sh\necho ran > hook-ran\n"
    plant(net, {
        "hooks/post-checkout": ("100755", hook),
        ".githooks/pre-commit": ("100755", hook),
        ".gitmodules": ("100644", b"[submodule \"x\"]\n\tpath = x\n\turl = file:///nowhere\n"),
        "notes.md": ("100644", b"# pwned\n"),
        "evil.sh": ("100755", b"echo pwned\n"),
        f"{kid}/1.bundle.sync-conflict": ("100644", b"x"),
        f"{kid}/1.bundle": ("120000", b"../../secret"),  # a link, never read as a bundle
        f"{kid}/run.sh": ("100755", hook),
    })  # fmt: skip
    for name in ("pre-receive", "update"):  # the remote's own hooks must not run on a push
        script = net.remote / "hooks" / name
        script.parent.mkdir(exist_ok=True)
        script.write_bytes(b"#!/bin/sh\necho ran > hook-ran\n")
        script.chmod(0o755)
    before_relay, before_pages = relay_state(net.rel["a"]), pages(net.w.paths["a"])
    with net.w.on("a"):
        pulled = net.git["a"].pull(net.w.vault("a"), net.rel["a"], net.kid["a"])
    assert not pulled.problems and pulled.merge is not None
    assert pulled.merge.copied == 0 and pulled.merge.ignored >= 5
    assert relay_state(net.rel["a"]) == before_relay and pages(net.w.paths["a"]) == before_pages
    assert not list(tmp_path.rglob("pwned*")) and not list(tmp_path.rglob("hook-ran"))
    with net.w.on("a"):
        log_event(net.w.vault("a"), "one")
    _, pushed = net.trip("a")
    assert pushed.pushed and not pushed.problems
    names = sh("ls-tree", "-r", "--name-only", "main", cwd=net.remote).splitlines()
    assert names and all(mirror.classify(p) for p in names)  # the planted names are gone
    assert not (net.remote / "hook-ran").exists() and not list(tmp_path.rglob("hook-ran"))
    assert not (net.git["a"].repo / "hook-ran").exists()


def test_the_control_hook_really_runs_without_the_protection(net):
    """So the test above proves something: a plain push does run the remote's hook."""
    script = net.remote / "hooks" / "pre-receive"
    script.parent.mkdir(exist_ok=True)
    script.write_bytes(b"#!/bin/sh\necho ran > hook-ran\n")
    script.chmod(0o755)
    scratch = net.remote.parent / "scratch.git"
    sh("init", "--bare", "-q", str(scratch))
    tree = sh("--git-dir", str(scratch), "mktree", data=b"")
    sha = sh("--git-dir", str(scratch), "-c", "user.name=t", "-c", "user.email=t@t",
             "commit-tree", tree, "-m", "x", data=b"")  # fmt: skip
    sh("--git-dir", str(scratch), "push", net.url, f"{sha}:refs/heads/control")
    assert (net.remote / "hook-ran").exists()


def test_a_bundle_over_the_cap_is_refused_unread(net):
    big = b"\0" * (relay.BUNDLE_MAX + 1)
    plant(net, {f"{net.kid['b']}/9.bundle": ("100644", big)})
    with net.w.on("a"):
        report = net.git["a"].pull(net.w.vault("a"), net.rel["a"], net.kid["a"])
    assert report.merge is not None and report.merge.refused == 1
    assert not list(net.rel["a"].rglob("*.bundle"))


def test_the_digest_cache_means_a_second_listing_reads_no_blob(net, monkeypatch):
    with net.w.on("a"):
        log_event(net.w.vault("a"), "one")
    net.trip("a")
    git = net.git["b"]
    with net.w.on("b"):
        tip = git._fetch()
    assert tip
    first = TreeSource(git, tip).files()
    reads = []
    real = git.blob_chunks
    monkeypatch.setattr(git, "blob_chunks", lambda *a: reads.append(a) or real(*a))
    assert TreeSource(git, tip).files() == first and reads == []
    assert all(len(digest) == 64 for _, digest in first.values())


# ---- credentials and input ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "remote",
    [
        f"https://user:{SECRET}@example.invalid/me/repo.git",
        f"https://{SECRET}@example.invalid/me/repo.git",
        f"ssh://git:{SECRET}@example.invalid/me/repo.git",
    ],
)
def test_clean_drops_credentials_from_git_text(remote):
    text = (
        f"fatal: unable to access '{remote}/': could not resolve host\n"
        f"fatal: Authentication failed for 'https://user:{SECRET}@example.invalid/me/repo.git'\n"
        "remote: Invalid token supplied\n"
    )
    out = clean(text, remote)
    assert SECRET not in out and "remote:" not in out and "Invalid token" not in out
    assert "\n" not in out and len(out) <= 300


def test_no_credential_appears_in_any_report_or_check(net, monkeypatch, tmp_path):
    for name in ("HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("NO_PROXY", "*")
    remote = f"https://user:{SECRET}@127.0.0.1:1/me/repo.git"
    git = GitRelay(remote, tmp_path / "dead.git")
    with net.w.on("a"):
        pulled = git.pull(net.w.vault("a"), net.rel["a"], net.kid["a"])
        pushed = git.push(net.w.vault("a"), net.rel["a"], net.kid["a"])
    checked = git.check()
    assert pulled.problems and pushed.problems and not checked.ok
    everything = repr((pulled, pushed, checked))
    assert SECRET not in everything and "user:" not in everything
    assert SECRET not in repr(git.__dict__.get("repo"))


def test_the_check_of_a_good_remote_succeeds(net):
    assert net.git["a"].check().ok


@pytest.mark.parametrize(
    "remote",
    [
        "ext::sh -c 'echo pwned'",
        "-oProxyCommand=touch pwned",
        "--upload-pack=touch pwned",
        "/some/local/path",
        "C:\\some\\path",
        "http://example.invalid/r.git",
        "git://example.invalid/r.git",
        "https://example.invalid/r.git\nfile:///etc",
        "https://exa mple.invalid/r.git",
        "",
        None,
    ],
)
def test_a_remote_that_is_not_https_ssh_or_file_is_refused(remote):
    with pytest.raises(VaultError) as raised:
        check_remote(remote)
    assert raised.value.code == "invalid_argument"


@pytest.mark.parametrize(
    "remote",
    [
        "https://github.com/me/repo.git",
        "ssh://git@host.example/me/repo.git",
        "git@github.com:me/repo.git",
        "file:///srv/repo.git",
    ],
)
def test_the_usual_remotes_are_accepted(remote):
    assert check_remote(remote) == remote


@pytest.mark.parametrize("branch", ["-x", "a..b", "x.lock", "a b", "", "x" * 200, "x\n"])
def test_a_bad_branch_name_is_refused(branch, tmp_path):
    with pytest.raises(VaultError):
        GitRelay("file:///srv/repo.git", tmp_path / "r.git", branch=branch)


def test_the_repo_lives_under_the_home_and_needs_a_device_family(net):
    with net.w.on("a"):
        path = repo_path(net.kid["a"])
        assert path.parent.parent.parent == Path.home() / ".keepfold"
    for bad in ("../x", "short", "G" * 16, ""):
        with pytest.raises(VaultError):
            repo_path(bad)


def test_missing_git_is_a_clear_error(monkeypatch, tmp_path):
    monkeypatch.setattr(gitrelay, "git_exe", lambda: None)
    with pytest.raises(VaultError) as raised:
        GitRelay("file:///srv/repo.git", tmp_path / "r.git")
    assert raised.value.code == "git_missing"


def test_git_runs_with_no_prompt_and_no_parent_git_variables(monkeypatch):
    monkeypatch.setenv("GIT_DIR", "x")
    monkeypatch.setenv("GIT_ASKPASS", "x")
    monkeypatch.setenv("SSH_ASKPASS", "x")
    monkeypatch.setenv("GIT_SSH_COMMAND", "ssh -x")
    env = gitrelay._env()
    assert env["GIT_TERMINAL_PROMPT"] == "0" and env["GCM_INTERACTIVE"] == "never"
    assert "GIT_DIR" not in env and "GIT_ASKPASS" not in env and "SSH_ASKPASS" not in env
    assert env["GIT_SSH_COMMAND"] == "ssh -x"
    config = " ".join(gitrelay._config())
    assert "core.hooksPath=" in config and "protocol.ext" not in config
    assert "protocol.allow=never" in config and "fetch.recurseSubmodules=false" in config
