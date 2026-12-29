"""The folder label: what a server sees of this computer's project folder instead of its path.

    label = KEY [ ":" NAME { "," NAME } ]     KEY = 16 hex of HMAC-SHA256(salt, anchor folder)

The salt lives in remote.json and never leaves this computer, so the key cannot be confirmed by
guessing a path, and differs between computers. A repo's worktrees share one anchor (the main
working tree), so they share one key. NAMEs are project-name slugs (at most three), sent in the
default `names` mode so the server can put the project's page first. A path, drive letter, user
name or git URL never goes in a label. Stdlib at import (projectid reads git's files directly).

The server uses a label only to add exposure or refusal, never to remove either."""

from __future__ import annotations

import hashlib
import hmac
import os
import re
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

from keepfold import projectid
from keepfold.remote import REMOTE_PROTOCOL, SERVER_PROTOCOLS

if TYPE_CHECKING:
    from keepfold.remote.config import Remote

KEY_LEN = 16
MAX_NAMES = 3
SLUG_MAX = 64
_NAME = r"[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?"
NAME_RE = re.compile(_NAME)  # one name of a label (a slug)
LABEL_RE = re.compile(rf"[0-9a-f]{{{KEY_LEN}}}(?::{_NAME}(?:,{_NAME}){{0,{MAX_NAMES - 1}}})?")


class RemoteArgsError(ValueError):
    """`--remote-*` flags a server must refuse; `code` is its exit status (2 bad, 3 protocol)."""

    def __init__(self, message: str, code: int):
        super().__init__(message)
        self.code = code


class RemoteArgs(NamedTuple):
    """What the client tells `keepfold mcp` and `remote-hook` about its folder: a label, or
    that the folder is excluded on the client (no label then), or neither."""

    label: str | None = None
    excluded: bool = False

    def to_args(self) -> list[str]:
        """The server's argv tokens (each is allow-listed by transport.SshTransport.argv)."""
        args = ["--remote-protocol", str(REMOTE_PROTOCOL)]
        if self.label:
            args += ["--remote-label", self.label]
        if self.excluded:
            args.append("--remote-excluded")
        return args

    @staticmethod
    def parse(
        protocol: str | None, label: str | None = None, excluded: bool = False
    ) -> RemoteArgs | None:
        """The RemoteArgs the server's `--remote-protocol`, `--remote-label` and
        `--remote-excluded` flags give; None when none was given. RemoteArgsError for a
        protocol this server does not speak (3), a missing protocol, a bad label, or a label
        together with excluded (2)."""
        if protocol is None and label is None and not excluded:
            return None
        if protocol is None:
            raise RemoteArgsError("keepfold: --remote-protocol is required with --remote-*", 2)
        if (
            not protocol.isascii()
            or not protocol.isdigit()
            or int(protocol) not in SERVER_PROTOCOLS
        ):
            speaks = ", ".join(str(n) for n in sorted(SERVER_PROTOCOLS))
            raise RemoteArgsError(
                f"keepfold: remote protocol {protocol[:20]} is not supported by this server "
                f"(it speaks {speaks}); update the older Keepfold",
                3,
            )
        if label is not None and not LABEL_RE.fullmatch(label):
            raise RemoteArgsError("keepfold: bad --remote-label", 2)
        if label is not None and excluded:
            raise RemoteArgsError(
                "keepfold: --remote-excluded and --remote-label exclude each other", 2
            )
        return RemoteArgs(label, excluded)


def slug(text: object) -> str:
    """Lower-case words joined by dashes, at most SLUG_MAX characters (a stdlib twin of
    prime_hook._slug, which this module must not import: it is heavy)."""
    words = re.sub(r"[^a-z0-9]+", "-", str(text).casefold()).strip("-")
    return words[:SLUG_MAX].strip("-")


def split(label: str) -> tuple[str, list[str]]:
    """(key, names) of a label that matches LABEL_RE."""
    key, _, names = label.partition(":")
    return key, names.split(",") if names else []


def anchor(dirs: tuple) -> Path | None:
    """The folder that identifies the project: CLAUDE_PROJECT_DIR when set (it stays fixed when
    a chat `cd`s into a subfolder), else the cwd; the main working tree when that is in a git
    repo, so every worktree of one repo agrees. `dirs` is taint.session_dirs(). None when there
    is no usable folder."""
    if (base := _base(dirs)) is None:
        return None
    repo = projectid.find(base)
    try:
        return (repo.main_root if repo else Path(base)).resolve()
    except OSError, ValueError, RuntimeError:  # a null byte, or a loop of links
        return None


def _base(dirs: tuple) -> str | None:
    cwd, project = dirs
    return next((d for d in (project, cwd) if isinstance(d, str) and d), None)


def _key(salt_hex: str, folder: Path) -> str:
    data = os.path.normcase(str(folder)).encode("utf-8")
    return hmac.new(bytes.fromhex(salt_hex), data, hashlib.sha256).hexdigest()[:KEY_LEN]


def make(cfg: Remote, dirs: tuple) -> str | None:
    """The label to send for `dirs`, or None when nothing is to be sent: label_mode `none`, or
    no usable folder. `hash` gives the key alone; `names` adds up to three project-name slugs."""
    if cfg.label_mode == "none" or (folder := anchor(dirs)) is None:
        return None
    key = _key(cfg.label_salt, folder)
    if cfg.label_mode == "hash":
        return key
    base = _base(dirs) or str(folder)  # anchor found a folder, so one of dirs is a string
    found = projectid.names(base) or [Path(base).name]
    names = [n for n in dict.fromkeys(slug(n) for n in found) if n][:MAX_NAMES]
    return f"{key}:{','.join(names)}" if names else key


def preview(cfg: Remote, dirs: tuple) -> str:
    """What would be sent for `dirs`, in words, for `remote join` and `remote status`."""
    from keepfold import taint

    if taint.excluded(*dirs):
        return "this folder is excluded; nothing is sent"
    label = make(cfg, dirs)
    if label is None:
        return "nothing"
    names = split(label)[1]
    return f"a key and the names {', '.join(names)}" if names else "only a key"
