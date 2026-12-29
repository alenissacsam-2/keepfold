"""The client's half of hook forwarding (REMOTE-DESIGN 4): on a computer that ran `keepfold remote
join`, the AI apps' own hook commands (`prime-hook`, `taint`, `skill-hook`) send their payload to
the server's `keepfold remote-hook KIND` over ssh instead of touching a local vault. A joined
computer never writes to a local vault from a hook: that would split the memory in two.

- `prime`: the server's answer is printed as it came (when it is a hook answer and not a shell's
  banner). On any failure the local nudge ("call keepfold_prime") is printed once per chat,
  then nothing: the model's `keepfold_prime` call goes over `keepfold remote mcp`, which shows
  the reason.
- `taint`: the exposure marker is forwarded at most once per REFRESH_S per chat. The stamp that
  says so is written only after the server confirmed; a failure backs off for TAINT_BACKOFF_S.
- `skill`: one best-effort forward, no retry, no stamp.

Every forward is one `transport.run` within HOOK_CAP_S wall clock. The payload goes on stdin and
only the fields the server needs (never `cwd`, `transcript_path` or `tool_input`); the folder
goes as a label (label.py), never a path. A folder in the `exclude:` list sends nothing. State
(stamps) lives in remote.state_dir(), never in the vault. Nothing here logs a payload, a label or
ssh's text: a failure records its class name only.

Stdlib at import: the hooks run on every prompt and every Read and Bash. The ssh, config and
label modules load when a forward is made, and the prompt hook's nudge text only on a failure."""

from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path

from keepfold import remote, taint

ANSWER_CAP = 256 * 1024  # bytes of a prime answer that are printed: more means a broken server
# after a failed taint forward, no new try for this long (offline: not 3 s for every Read)
TAINT_BACKOFF_S = 30
VAULT_KEY = "vault.all"  # the stamp for a payload with no usable session id (not a valid sid)
# the only fields of a prime payload that leave this computer (serve.PRIME_KEYS)
PRIME_KEYS = ("session_id", "hook_event_name", "prompt", "source")
CLIENT_RE = re.compile(r"[a-z][a-z0-9-]{0,19}")  # serve.CLIENT_RE: the server rejects the rest


class RemoteHookFailed(Exception):
    """A forward that did not work; its subclass name carries the failure class (see `_failed`)."""


def _failed(cls: str) -> None:
    """Record that a forward failed, by class name only (never the payload or ssh's text)."""
    from keepfold import crashlog

    crashlog.record("remote_hook", type(f"RemoteHook_{cls}", (RemoteHookFailed,), {})())


def _crashed(e: Exception) -> None:
    from keepfold import crashlog  # a hook's stderr is unseen

    crashlog.record("remote_hook", e)


def _clash() -> bool:
    """Both a team and a server joined: it would split the memory, so a hook sends nothing."""
    return taint.joined_team()


def _dirs(hook: dict) -> tuple:
    """The folders the hook's chat runs in (taint.session_dirs of its `cwd`); an unreadable
    process folder (removed under the app) leaves only CLAUDE_PROJECT_DIR."""
    cwd = hook.get("cwd")
    try:
        return taint.session_dirs(cwd if isinstance(cwd, str) and cwd else None)
    except OSError:
        return None, os.environ.get("CLAUDE_PROJECT_DIR")


def _call(kind: str, payload: dict, *, dirs: tuple | None = None, client: str | None = None):
    """One forward: `payload` on the stdin of `remote-hook KIND`, labelled with the folder `dirs`
    when given. The server's stdout bytes when it exited 0 and ssh worked, else None (the failure
    is recorded by class). One wall clock, HOOK_CAP_S, for all of it."""
    try:
        from keepfold import brain_proto
        from keepfold.remote import config, label, transport

        try:
            cfg = config.load()
        except config.RemoteConfigError:
            return _failed("config")
        if cfg is None:  # remote.json went away since `joined()`
            return None
        data = json.dumps(payload).encode("utf-8")
        if len(data) > brain_proto.OP_MAX:  # the server refuses more than this on stdin
            return _failed("oversize")
        tokens = [cfg.keepfold_path, "remote-hook", kind]
        if client:
            tokens += ["--client", client]
        tokens += label.RemoteArgs(label.make(cfg, dirs) if dirs else None).to_args()
        got = transport.run(cfg, tokens, data, remote.HOOK_CAP_S)
        if got.code != 0:
            return _failed(transport.classify(got.code, got.stderr_tail))
        return got.stdout
    except Exception as e:  # noqa: BLE001  (a bad token, plumbing: a hook never fails the chat)
        _crashed(e)
        return None


# ---- prime -----------------------------------------------------------------------------------


def _printable(raw: bytes, event: object) -> str | None:
    """The server's prime answer as text, or None when it is not what `prime-hook` prints: too
    long, not UTF-8, or text a shell printed before it (a banner would reach the model's
    context). That is nothing, a `hookSpecificOutput` object, or for PreCompact one of its lines."""
    if len(raw) > ANSWER_CAP:
        return None
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
    if not text.strip():
        return ""
    if event == "PreCompact":
        from keepfold import prime_hook

        known = (prime_hook.PRECOMPACT, prime_hook.PRECOMPACT_FIVE, prime_hook.OFF_LINE)
        return text if text.strip() in known else None
    try:
        answer = json.loads(text)
    except ValueError, RecursionError:
        return None
    return text if isinstance(answer, dict) and "hookSpecificOutput" in answer else None


def _nudge_once(sid: str) -> bool:
    """True the first time for chat `sid` (it records that the nudge was shown, by one file)."""
    try:
        path = remote.state_dir(create=True) / "nudged" / sid
        path.parent.mkdir(exist_ok=True)
        with path.open("x"):
            return True
    except OSError:  # already shown (the usual case), or the state folder is unusable
        return False


def _fallback(hook: dict, client: str) -> str:
    """What a prime that could not be forwarded prints (4.3): the local nudge, once per chat
    (PreCompact's line is a different message and has no limit), or nothing."""
    from keepfold import prime_hook

    event, sid = hook.get("hook_event_name"), hook.get("session_id")
    if event == "PreCompact":
        return prime_hook.PRECOMPACT
    event_out = prime_hook.CLIENTS.get(client, prime_hook.CLIENTS["claude-code"])[1]
    prompt = hook.get("prompt")
    if event == "SessionStart" and hook.get("source") in prime_hook.AGAIN_SOURCES:
        text = prime_hook.AGAIN_NUDGE.format(source=prime_hook.AGAIN_SOURCES[hook["source"]])
    elif (
        event == event_out
        and isinstance(prompt, str)
        and prompt.strip()
        and not prime_hook.MACHINE.match(prompt)
    ):
        text = prime_hook.NUDGE
    else:
        return ""
    if not (isinstance(sid, str) and taint.SID_OK.fullmatch(sid) and _nudge_once(sid)):
        return ""
    return prime_hook._out("SessionStart" if event == "SessionStart" else event_out, text)


def prime_answer(raw: str, client: str | None) -> str:
    """The text `keepfold prime-hook` prints on a joined computer for `raw`. Never raises."""
    try:
        hook = json.loads(raw)
        if not isinstance(hook, dict) or _clash():
            return ""
        dirs = _dirs(hook)
        if taint.excluded(*dirs):  # a folder the learner excluded sends nothing at all
            return ""
        client = client if client and CLIENT_RE.fullmatch(client) else "claude-code"
        kept = {k: v for k in PRIME_KEYS if isinstance(v := hook.get(k), str)}
        out = _call("prime", kept, dirs=dirs, client=client)
        text = None if out is None else _printable(out, hook.get("hook_event_name"))
        if text is None:
            return _fallback(hook, client)
        return text
    except Exception as e:  # noqa: BLE001
        _crashed(e)
        return ""


def forward_prime(raw: str, client: str | None) -> None:
    """The prime hook of a joined computer: print the server's answer (or the fallback)."""
    if text := prime_answer(raw, client):
        taint.utf8_stdio()
        sys.stdout.write(text)
        sys.stdout.flush()


# ---- taint -----------------------------------------------------------------------------------


def _stamp(*parts: str) -> Path:
    return remote.state_dir().joinpath(*parts)


def _fresh(path: Path, window: float) -> bool:
    """Whether `path` exists and was touched less than `window` seconds ago."""
    try:
        return time.time() - path.stat().st_mtime < window
    except OSError:
        return False


def _touch(*parts: str) -> None:
    """Stamp now (the state folder is made owner-only the first time). Never raises."""
    try:
        remote.state_dir(create=True)
        path = _stamp(*parts)
        path.parent.mkdir(exist_ok=True)
        path.touch()
    except OSError:
        pass  # no stamp only means the next call tries again


def _taint_key(hook: dict) -> str:
    sid = hook.get("session_id")
    return sid if isinstance(sid, str) and taint.SID_OK.fullmatch(sid) else VAULT_KEY


def recently_forwarded(hook: dict) -> bool:
    """Whether this payload's taint forward is not due: the chat's marker was confirmed less than
    REFRESH_S ago, or a forward failed less than TAINT_BACKOFF_S ago (`taint._exposing`'s switch
    on a joined computer, in place of the local marker check). Read-only and cheap."""
    return _fresh(_stamp("taint", _taint_key(hook)), taint.REFRESH_S) or _fresh(
        _stamp("taint-fail"), TAINT_BACKOFF_S
    )


def _prune() -> None:
    """Delete the stamps and nudge marks untouched for PRUNE_S, so the folders never grow."""
    for name in ("taint", "nudged"):
        try:
            for p in _stamp(name).iterdir():
                if time.time() - p.stat().st_mtime > taint.PRUNE_S:
                    p.unlink(missing_ok=True)
        except OSError:
            continue


def forward_taint(raw: str) -> None:
    """The taint hook of a joined computer: tell the server this chat read outside text, when the
    call exposes, the chat's last confirmed forward is old and its folder is not excluded. The
    stamp is written only after the server's ok; a failure stamps the back-off instead."""
    try:
        if _clash() or (got := taint._exposing(raw)) is None:
            return
        tool, hook = got
        dirs = _dirs(hook)
        if taint.excluded(*dirs):
            return
        key = _taint_key(hook)
        chat = key != VAULT_KEY  # without a chat id the server writes the vault-wide marker
        payload = {"session_id": key if chat else None, "tool_name": tool[:200]}
        if _call("taint", payload, dirs=dirs if chat else None) is None:
            _touch("taint-fail")
            return
        _touch("taint", key)
        _prune()
    except Exception as e:  # noqa: BLE001  (garbage stdin: never the chat's)
        _crashed(e)


# ---- skill -----------------------------------------------------------------------------------


def forward_skill(raw: str) -> None:
    """The skill hook of a joined computer: one best-effort `skill_use` event on the server for a
    Skill or Agent call (`skill:<name>` or `agent:<type>`, never the tool's input)."""
    try:
        from keepfold import skill_hook

        hook = json.loads(raw)
        name = skill_hook._name(hook.get("tool_name"), hook.get("tool_input"))
        sid = hook.get("session_id")
        if name is None or not (isinstance(sid, str) and taint.SID_OK.fullmatch(sid)):
            return
        if _clash() or taint.excluded(*_dirs(hook)):
            return
        _call("skill", {"session_id": sid, "name": name})
    except Exception as e:  # noqa: BLE001
        _crashed(e)
