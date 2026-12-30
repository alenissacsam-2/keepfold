"""`keepfold remote-hook KIND`: the server's half of hook forwarding (REMOTE-DESIGN 4.5).

A computer that joined this server (`keepfold remote`) runs its AI apps' hooks there over ssh:

    keepfold remote-hook prime|taint|skill|ping|home|recall --remote-protocol 1 [--client C]
        [--remote-label L]

The hook's JSON payload comes on stdin, never in argv. `prime` answers on stdout exactly what
`keepfold prime-hook` would print, `ping` one JSON object; `taint` and `skill` print nothing and
exit 0 when they wrote, 1 when they did not. A refusal prints one stderr line and exits 2 (bad
argv or stdin) or 3 (a protocol this server does not speak). Stdout carries only the answer.

SSH already authenticated the caller as the user who owns the vault, so nothing here is a new
privilege: the command does what `keepfold prime-hook`, `taint` and `skill-hook` do for that user.
It accepts no event field (id, ts, day, source, actor, predicted_p, grader): the events it
writes are stamped here. It keeps only the payload fields each kind needs, so a client path such
as `transcript_path` is never opened on this machine. A label only adds exposure (see label.py).
`prime` and `skill` refuse an unencrypted disk over SSH, as `keepfold mcp` does (remote_guard).

`home` and `recall` serve the joined computer's shell (`keepfold shell`): `home` answers the
facts `keepfold tui-data --json` prints, `recall` the hits `keepfold recall --json` prints (as
`{"hits": [...]}`). They read note titles, so they refuse an unencrypted disk too. The search
words come in the stdin JSON (`{"query": "...", "limit": N}`) and nowhere else: they are data to
the search, never argv and never a shell word, which is why the client's token rule needs no
space or quote.

Stdlib at import: the heavy modules load inside the kind that needs them."""

from __future__ import annotations

import json
import re
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import BinaryIO

from keepfold import remote_guard
from keepfold.brain_proto import OP_MAX
from keepfold.remote import REMOTE_PRIME_BUDGET_S
from keepfold.remote.label import RemoteArgs, RemoteArgsError, split

KINDS = ("prime", "taint", "skill", "ping", "home", "recall")
# the flags each kind takes besides --remote-protocol (which every call needs)
FLAGS = {
    "prime": ("--client", "--remote-label"),
    "taint": ("--remote-label",),
    "skill": (),
    "ping": (),
    "home": (),
    "recall": (),
}
CLIENT_RE = re.compile(r"[a-z][a-z0-9-]{0,19}")
# the only fields of a prime payload that are read here: the prompt and what names its event.
# `cwd` is forced to null and `transcript_path` dropped: they would name this computer's files.
PRIME_KEYS = ("session_id", "hook_event_name", "prompt", "source")
TOOL_MAX = 200  # characters of a tool name that taint keeps
QUERY_MAX = 2000  # characters of a search query that `recall` takes
RECALL_MAX = 50  # most hits one `recall` returns
RECALL_DEFAULT = 20


class Refusal(Exception):
    """A call this command will not serve: `code` is its exit status (2 bad, 3 protocol)."""

    def __init__(self, message: str, code: int = 2):
        super().__init__(message)
        self.code = code


def _parse(args: list[str]) -> tuple[str, dict[str, str]]:
    """(kind, its flags) for the argv after `remote-hook`. Strict: an unknown or repeated flag, a
    flag with no value or a value that looks like a flag exits 2; a missing or unsupported
    --remote-protocol exits 3; a bad label or client exits 2. Nothing is echoed back."""
    if not args or args[0] not in KINDS:
        raise Refusal(f"keepfold remote-hook: KIND is one of {', '.join(KINDS)}")
    kind, known = args[0], {"--remote-protocol", *FLAGS[args[0]]}
    got: dict[str, str] = {}
    rest = iter(args[1:])
    for flag in rest:
        value = next(rest, "")
        if flag not in known or flag in got or not value or value[0] == "-":
            raise Refusal("keepfold remote-hook: bad or repeated argument")
        got[flag] = value
    if "--remote-protocol" not in got:
        raise Refusal("keepfold remote-hook: --remote-protocol is required; update this client", 3)
    try:
        RemoteArgs.parse(got["--remote-protocol"], got.get("--remote-label"))
    except RemoteArgsError as e:
        raise Refusal(str(e), e.code) from None
    if "--client" in got and not CLIENT_RE.fullmatch(got["--client"]):
        raise Refusal("keepfold remote-hook: bad --client")
    return kind, got


def _payload(stdin: BinaryIO) -> dict:
    """The JSON object on stdin: at most OP_MAX bytes of UTF-8, else a Refusal."""
    data = stdin.read(OP_MAX + 1)
    if len(data) > OP_MAX:
        raise Refusal("keepfold remote-hook: stdin is too large")
    try:
        payload = json.loads(data.decode("utf-8"))
    except ValueError, RecursionError:  # not UTF-8, not JSON, or nested past the parser
        raise Refusal("keepfold remote-hook: stdin is not a JSON object") from None
    if not isinstance(payload, dict):
        raise Refusal("keepfold remote-hook: stdin is not a JSON object")
    return payload


def _allowed(probe) -> tuple[bool, Path | None]:
    """(may serve a read or an event here, the vault's folder or None): remote_guard over SSH only
    from an encrypted disk, or with the override, which warns on stderr. The vault is the hooks'
    (taint._vault_root: config.yaml's, or KEEPFOLD_VAULT when none is set)."""
    from keepfold import taint

    root = taint._vault_root()
    ok, line = remote_guard.allowed(root, probe=probe)
    if line:
        print(line, file=sys.stderr)
    return ok, root


def _string(payload: dict, key: str) -> str:
    """`payload[key]`, which must be a string."""
    if isinstance(value := payload.get(key), str):
        return value
    raise Refusal(f"keepfold remote-hook: {key} must be a string")


def _opt_string(payload: dict, key: str) -> str | None:
    """`payload[key]`, which must be a string or absent/null."""
    return None if payload.get(key) is None else _string(payload, key)


def _prime(payload: dict, opts: dict[str, str], probe) -> int:
    """The prime hook's answer for a remote chat: the running brain's, else the cold path within
    REMOTE_PRIME_BUDGET_S. Nothing is printed when the disk guard refuses (the model's
    `keepfold_prime` call then meets the guard's reason) or no answer comes."""
    from keepfold import brain_client, entry, prime_hook

    client = opts.get("--client", "claude-code")
    if client not in prime_hook.CLIENTS:
        raise Refusal("keepfold remote-hook: unknown --client")
    if not _allowed(probe)[0]:
        return 0
    start = time.monotonic()
    kept = {k: v for k in PRIME_KEYS if isinstance(v := payload.get(k), str)}
    raw = json.dumps({**kept, "cwd": None})  # the folder is the client's: only its names come
    label = opts.get("--remote-label")
    names = None if label is None else split(label)[1]
    out = brain_client.prime(raw, client, names)
    if out is None:  # no brain, or it refused before acting: this process answers
        entry._prime_cold(raw, client, start, names=names, budget=REMOTE_PRIME_BUDGET_S)
    elif out:
        sys.stdout.write(out)
    return 0


def _taint(payload: dict, opts: dict[str, str], probe) -> int:
    """The exposure marker for the client's chat, through taint.run_remote (0 written, 1 not)."""
    from keepfold import taint

    tool = _string(payload, "tool_name")
    sid = _opt_string(payload, "session_id")
    label = opts.get("--remote-label")
    key = None if label is None else split(label)[0]
    return 0 if taint.run_remote(sid, tool[:TOOL_MAX], key) else 1


def _skill(payload: dict, opts: dict[str, str], probe) -> int:
    """One `skill_use` event for the client's chat, through skill_hook.run_remote (0 or 1)."""
    from keepfold import skill_hook

    sid, name = _string(payload, "session_id"), _string(payload, "name")
    if not _allowed(probe)[0]:
        return 1
    return 0 if skill_hook.run_remote(sid, name) else 1


def _ping(payload: dict, opts: dict[str, str], probe) -> int:
    """One JSON line for `keepfold remote test`: this server's vault, disk guard and version.
    It writes nothing."""
    from importlib.metadata import version

    ok, root = _allowed(probe)
    answer = {
        "ok": True,
        "vault": root is not None and root.is_dir(),
        "guard": "ok" if ok else "refuse",
        "version": version("keepfold"),
    }
    sys.stdout.write(json.dumps(answer))
    return 0


def _served_root(probe) -> Path | None:
    """The vault `home` and `recall` read; None (one stderr line says why) when the disk guard
    refuses (its own line, printed by `_allowed`) or there is no vault."""
    ok, root = _allowed(probe)
    if not ok:
        return None
    if root is None or not root.is_dir():
        print("keepfold remote-hook: no vault on this server", file=sys.stderr)
        return None
    return root


def _home(payload: dict, opts: dict[str, str], probe) -> int:
    """The shell's Home facts as one JSON object (`tui.data.home`, what `tui-data --json`
    prints). Read only. Exit 1 when there is nothing to read."""
    from datetime import UTC, datetime

    from keepfold.tui import data

    if (root := _served_root(probe)) is None:
        return 1
    sys.stdout.write(json.dumps(data.home(root, datetime.now(UTC))))
    return 0


def _recall(payload: dict, opts: dict[str, str], probe) -> int:
    """The hits for `payload["query"]` as `{"hits": [...]}`, the list `keepfold recall --json`
    prints (an object, because transport.classify reads output not starting with `{` as noise).
    The query is a string value of the JSON on stdin: it reaches the search as data."""
    query = _string(payload, "query")
    limit = payload.get("limit", RECALL_DEFAULT)
    if not query.strip() or len(query) > QUERY_MAX:
        raise Refusal(f"keepfold remote-hook: query must be 1 to {QUERY_MAX} characters")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= RECALL_MAX:
        raise Refusal(f"keepfold remote-hook: limit must be a whole number from 1 to {RECALL_MAX}")
    if (root := _served_root(probe)) is None:
        return 1
    from keepfold.cli.search import recall_json
    from keepfold.vault import Vault

    sys.stdout.write(json.dumps({"hits": recall_json(Vault(root), query, limit=limit)}))
    return 0


HANDLERS: dict[str, Callable[[dict, dict[str, str], object], int]] = {
    "prime": _prime,
    "taint": _taint,
    "skill": _skill,
    "ping": _ping,
    "home": _home,
    "recall": _recall,
}


def main(argv: list[str], stdin: BinaryIO, *, probe=None) -> int:
    """Serve one `remote-hook` call: `argv` is what follows the command name, `stdin` the binary
    stream with the payload. Returns the exit code (see the module's docs). `probe` is the disk
    probe of remote_guard.allowed (tests)."""
    try:
        kind, opts = _parse(argv)
        payload = _payload(stdin)
        return HANDLERS[kind](payload, opts, probe)
    except Refusal as e:
        print(e, file=sys.stderr)
        return e.code
    except Exception as e:  # noqa: BLE001  (a hook must not hang the client; the code says so)
        from keepfold import crashlog  # class name only: never the payload

        crashlog.record("remote_hook", e)
        return 1
