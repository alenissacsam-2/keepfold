"""remote.json: which server this computer's AI apps use, read strictly. Anything wrong (not JSON,
an unknown or missing key, a bad value, a newer version, a reserved transport) raises
RemoteConfigError, and every caller treats that as "joined but broken". Nothing falls back to a
local vault: that would split the memory in two. Stdlib only at import.

Every value that becomes an ssh argument is checked against the patterns in `keepfold.clients`
(no leading "-", no spaces): the trust boundary for CWE-88."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

from keepfold import clients
from keepfold.remote import remote_json_path

SCHEMA_VERSION = 1
LABEL_MODES = ("names", "hash", "none")
SSH_NAMES = ("ssh", "ssh.exe")  # never a .cmd or .bat: batch-file argument quoting is unsafe
SALT_RE = re.compile(r"[0-9a-f]{64}")
STAMP_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]+)?Z")
HOST_MAX, USER_MAX, PATH_MAX, VERSION_MAX = 253, 64, 1024, 64


class RemoteConfigError(Exception):
    """remote.json cannot be used; `reason` is one plain sentence for a person."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True, kw_only=True)
class Remote:
    """A valid remote.json (the field order is the file's key order). The salt keys the folder
    label's HMAC and never leaves this computer; keep it out of logs and argv."""

    transport: str = "ssh"
    host: str
    user: str | None = None  # None: ~/.ssh/config or ssh's default decides
    port: int | None = None
    vault: str | None = None  # the server's vault; None: the server's configured one
    keepfold_path: str = clients.REMOTE_KEEPFOLD
    label_mode: str = "names"
    label_salt: str
    ssh_path: str
    multiplex: bool = False
    joined_at: str
    server_version: str


def is_windows() -> bool:
    return os.name == "nt"  # a function so a test can pretend, without breaking pathlib


def ssh_path_problem(value: object) -> str | None:
    """Why `value` is not a usable ssh executable (absolute, an existing file named ssh or
    ssh.exe), or None."""
    if not isinstance(value, str) or not value:
        return "must be a text path"
    path = Path(value)
    if not path.is_absolute() or path.name.lower() not in SSH_NAMES:
        return "must be the absolute path of ssh or ssh.exe"
    if not path.is_file():
        return "names a file that does not exist"
    return None


def _pattern(pattern: re.Pattern[str], limit: int, what: str, *, nullable: bool = False):
    def check(value: object) -> str | None:
        if value is None and nullable:
            return None
        if not isinstance(value, str) or len(value) > limit or not pattern.fullmatch(value):
            return f"is not {what}"
        return None

    return check


def _port(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 65535:
        return "must be a whole number from 1 to 65535"
    return None


def _one_of(choices: tuple[str, ...]):
    return lambda v: None if v in choices else f"must be one of {', '.join(choices)}"


def _salt(value: object) -> str | None:
    ok = isinstance(value, str) and SALT_RE.fullmatch(value)
    return None if ok else "must be 64 lower-case hex digits"


def _stamp(value: object) -> str | None:
    if isinstance(value, str) and STAMP_RE.fullmatch(value):
        try:
            datetime.fromisoformat(value)
            return None
        except ValueError:
            pass
    return "must be an ISO 8601 UTC time such as 2026-12-29T10:00:00Z"


def _bool(value: object) -> str | None:
    return None if isinstance(value, bool) else "must be true or false"


def _short_text(value: object) -> str | None:
    ok = isinstance(value, str) and len(value) <= VERSION_MAX
    return None if ok else f"must be text of at most {VERSION_MAX} characters"


_PATH = _pattern(clients.REMOTE_PATH, PATH_MAX, "a plain path (letters, digits and ._~/+-)")
# key -> check(value) -> what is wrong, or None. Keys not listed here are not in the file.
RULES: dict[str, Callable[[object], str | None]] = {
    "host": _pattern(clients.SSH_HOSTNAME, HOST_MAX, "a host name (letters, digits and ._-)"),
    "user": _pattern(clients.SSH_USER, USER_MAX, "a user name", nullable=True),
    "port": _port,
    "vault": _pattern(clients.REMOTE_PATH, PATH_MAX, "a plain path", nullable=True),  # or null
    "keepfold_path": _PATH,
    "label_mode": _one_of(LABEL_MODES),
    "label_salt": _salt,
    "ssh_path": ssh_path_problem,
    "multiplex": _bool,
    "joined_at": _stamp,
    "server_version": _short_text,
}
COMMON_REQUIRED = frozenset(
    {"version", "transport", "keepfold_path", "label_mode", "label_salt"}
    | {"joined_at", "server_version"}
)
COMMON_OPTIONAL = frozenset({"vault"})
# transport -> (required keys, optional keys), beyond the common ones. A second transport adds a
# row here and changes no caller. "https" is reserved: it names a row that does not exist yet.
TRANSPORT_KEYS: dict[str, tuple[frozenset[str], frozenset[str]]] = {
    "ssh": (frozenset({"host", "ssh_path", "multiplex"}), frozenset({"user", "port"})),
}
RESERVED_TRANSPORTS = ("https",)


def validate(data: object) -> Remote:
    """The Remote that `data` (a parsed remote.json) describes; RemoteConfigError otherwise.
    `multiplex` reads false on Windows, whose OpenSSH has no connection sharing."""
    if not isinstance(data, dict):
        raise RemoteConfigError("remote.json is not a JSON object")
    _check_version(data.get("version"), "version" in data)
    transport = _check_transport(data)
    required, optional = TRANSPORT_KEYS[transport]
    required, optional = COMMON_REQUIRED | required, COMMON_OPTIONAL | optional
    if missing := sorted(required - data.keys()):
        raise RemoteConfigError(f"remote.json lacks the key {missing[0]!r}")
    if unknown := sorted(data.keys() - required - optional):
        raise RemoteConfigError(f"remote.json has an unknown key {unknown[0][:40]!r}")
    for key, check in RULES.items():
        if key in data and (problem := check(data[key])):
            raise RemoteConfigError(f"remote.json: {key} {problem}")
    fields = {k: v for k, v in data.items() if k != "version"}
    if is_windows():
        fields["multiplex"] = False
    return Remote(**fields)


def _check_version(version: object, present: bool) -> None:
    if not present:
        raise RemoteConfigError("remote.json lacks the key 'version'")
    if isinstance(version, bool) or not isinstance(version, int):
        raise RemoteConfigError("remote.json: version must be a whole number")
    if version > SCHEMA_VERSION:
        raise RemoteConfigError(
            "remote.json is from a newer Keepfold; update this computer's Keepfold"
        )
    if version != SCHEMA_VERSION:
        raise RemoteConfigError(f"remote.json: version {version} is not valid")


def _check_transport(data: dict) -> str:
    if "transport" not in data:
        raise RemoteConfigError("remote.json lacks the key 'transport'")
    transport = data["transport"]
    if transport in RESERVED_TRANSPORTS:
        raise RemoteConfigError(f"transport {transport} is not supported by this Keepfold")
    if not isinstance(transport, str) or transport not in TRANSPORT_KEYS:
        raise RemoteConfigError("remote.json: transport must be ssh")
    return transport


def _no_duplicates(pairs: list[tuple[str, object]]) -> dict:
    keys = [k for k, _ in pairs]
    if len(set(keys)) != len(keys):
        raise ValueError("a key appears twice")
    return dict(pairs)


def _no_constants(name: str):
    raise ValueError(f"{name} is not JSON")


def load() -> Remote | None:
    """The joined server, or None when remote.json does not exist (the only "not joined" state).
    RemoteConfigError for a file that exists but cannot be used."""
    try:
        raw = remote_json_path().read_bytes()
    except FileNotFoundError:
        return None
    except OSError as e:
        raise RemoteConfigError(f"remote.json cannot be read ({type(e).__name__})") from None
    try:
        data = json.loads(
            raw.decode("utf-8-sig"),
            object_pairs_hook=_no_duplicates,
            parse_constant=_no_constants,
        )
    except ValueError, RecursionError:  # JSONDecodeError and UnicodeDecodeError are ValueErrors
        raise RemoteConfigError("remote.json is not valid JSON") from None
    return validate(data)


def write(cfg: Remote) -> bool:
    """Save `cfg` as remote.json (validated first, temp file then replace, owner-only from the
    first byte). True when the file is owner-only; False means it is saved but the label key in
    it is readable by others, and the caller says so."""
    from keepfold import atomic, ownerfile

    data = {"version": SCHEMA_VERSION, **asdict(cfg)}
    validate(data)  # never write a file that load() would refuse
    path = remote_json_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic.replace(path, json.dumps(data, indent=2) + "\n", prepare=ownerfile.secure)
    return ownerfile.secure(path)
