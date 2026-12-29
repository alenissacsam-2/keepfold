"""A fake `ssh` for the `keepfold remote` tests (REMOTE-DESIGN section 7.1).

Tests run it as `[sys.executable, FAKE, *ssh_argv]`. It checks the argv the client built
against the contract of section 3.5, logs it, then plays one server behaviour chosen by
$FAKE_SSH_MODE. Exit codes of its own: 97 = the argv broke the contract, 98 = the server
home is unsafe. It never touches the network and never reads the real ~/.keepfold.

Env: FAKE_SSH_MODE, FAKE_SSH_LOG (a JSONL file), FAKE_SSH_SERVER_HOME (the server's HOME).
"""

import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

TOKEN = re.compile(r"^[A-Za-z0-9._~/:,=+-]+$")  # allow-list for remote tokens (section 3.5)
FLAG = re.compile(r"^--?[a-z][a-z0-9-]*$")  # a leading "-" is only for fixed flag names
REQUIRED = ("BatchMode=yes", "StrictHostKeyChecking=yes", "ForwardAgent=no")
STDERR_MODES = {  # mode -> (stderr text, exit code)
    "fail255": ("ssh: connect to host x port 22: Connection refused", 255),
    "hostkey": ("Host key verification failed.", 255),
    "auth": ("Permission denied (publickey).", 255),
    "guard": ("keepfold: refusing to start over SSH: the disk is not known to be encrypted.", 1),
    "appbusy": ("bind [127.0.0.1]:5000: Address already in use\ncannot listen to port: 5000", 255),
    "notfound": ("bash: ~/.local/bin/keepfold: No such file or directory", 127),
}
HOOK_COMMAND = "remote-hook"  # its stdin is one payload; the log keeps only a hash of it


def reject(rule: str) -> None:
    print(f"fake-ssh: {rule}", file=sys.stderr)
    sys.exit(97)


def parse(argv: list[str]) -> list[str]:
    """Assert the section 3.5 contract on ssh's argv and return the remote tokens."""
    if "--" not in argv:
        reject("no -- before the host")
    cut = argv.index("--")
    options, rest = argv[:cut], argv[cut + 1 :]
    if not rest:
        reject("no host after --")
    host, tokens = rest[0], rest[1:]
    if host.startswith("-"):
        reject("host starts with -")
    if "-T" not in options:
        reject("-T missing")
    values = {options[i + 1] for i, a in enumerate(options[:-1]) if a == "-o"}
    for need in REQUIRED:
        if need not in values:
            reject(f"-o {need} missing")
    if not any(v.startswith("ConnectTimeout=") for v in values):
        reject("-o ConnectTimeout= missing")
    if not tokens:
        reject("no remote command")
    for t in tokens:
        if not TOKEN.match(t) or (t.startswith("-") and not FLAG.match(t)):
            reject(f"remote token not on the allow-list: {t!r}")
    return tokens


def record(argv: list[str], stdin_sha: str | None = None) -> None:
    path = os.environ.get("FAKE_SSH_LOG")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"argv": argv, "stdin_sha256": stdin_sha}) + "\n")


def server_home() -> str:
    """The server's HOME, or exit 98: unset or equal to the client's HOME is never allowed."""
    s = os.environ.get("FAKE_SSH_SERVER_HOME")
    client = os.environ.get("HOME") or os.environ.get("USERPROFILE")
    if not s:
        print("fake-ssh: FAKE_SSH_SERVER_HOME is unset", file=sys.stderr)
        sys.exit(98)
    if client and Path(s).resolve() == Path(client).resolve():
        print("fake-ssh: the server home is the client's HOME", file=sys.stderr)
        sys.exit(98)
    return s


def serve(argv: list[str], tokens: list[str], die_after: int | None, noise: bool) -> int:
    """Run the remote command with keepfold swapped for this interpreter's keepfold."""
    s = server_home()
    env = {
        **os.environ,
        "HOME": s,
        "USERPROFILE": s,
        "KEEPFOLD_NO_BRAIN": "1",
        "SSH_CONNECTION": "fake 1 fake 22",
    }
    cmd = [sys.executable, "-m", "keepfold", *tokens[1:]]
    if os.environ.get("FAKE_SSH_GATE"):  # a key locked by `keepfold ssh-gate`: sshd's way
        env["SSH_ORIGINAL_COMMAND"] = " ".join(tokens)
        cmd = [sys.executable, "-m", "keepfold", "ssh-gate"]
    if noise:
        print("Welcome to the server", flush=True)
    feed = None
    if HOOK_COMMAND in tokens:  # a hook's stdin is one finite payload: hash it, pass it on
        feed = sys.stdin.buffer.read()
        record(argv, hashlib.sha256(feed).hexdigest())
    child = subprocess.Popen(
        cmd,
        env=env,
        stdin=subprocess.PIPE if feed is not None else sys.stdin,
        stdout=subprocess.PIPE if die_after is not None else sys.stdout,
    )
    if feed is not None:
        child.stdin.write(feed)
        child.stdin.close()
    if die_after is None:
        return child.wait()
    for n, line in enumerate(child.stdout, 1):  # relay N lines, then the link "dies"
        sys.stdout.buffer.write(line)
        sys.stdout.buffer.flush()
        if n >= die_after:
            child.kill()
            return 255
    return child.wait()


def main() -> int:
    argv = sys.argv[1:]
    tokens = parse(argv)
    mode = os.environ.get("FAKE_SSH_MODE", "run")
    if HOOK_COMMAND not in tokens:  # hooks are logged in serve(), with their stdin hash
        record(argv)
    if mode in STDERR_MODES:
        text, code = STDERR_MODES[mode]
        print(text, file=sys.stderr)
        return code
    if mode.startswith(("applink:", "applinkexit:")):  # prints the link, then sleeps or exits
        kind, link = mode.split(":", 1)
        port = tokens[tokens.index("--port") + 1] if "--port" in tokens else "0"
        print("Keepfold app: " + link.replace("{port}", port), flush=True)
        if kind == "applink":
            if "--exit-with-stdin" in tokens:  # the real server's app ends when ssh's stdin does
                sys.stdin.buffer.read()
            else:
                time.sleep(60)
        return 0
    if mode == "hang":
        time.sleep(60)
        return 255
    if mode == "run":
        return serve(argv, tokens, None, noise=False)
    if mode == "noise":
        return serve(argv, tokens, None, noise=True)
    if mode.startswith("die_after:"):
        return serve(argv, tokens, int(mode.split(":", 1)[1]), noise=False)
    print(f"fake-ssh: unknown mode {mode!r}", file=sys.stderr)
    return 97


if __name__ == "__main__":
    sys.exit(main())
