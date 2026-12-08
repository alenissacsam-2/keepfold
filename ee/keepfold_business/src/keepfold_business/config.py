"""`<team-root>/team.yaml`: the server's own settings, read by `serve` and the CLI (design §1.2).
It is not a vault file and holds no secrets (OIDC: by file; webhooks: by env name)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from keepfold import atomic

FILE = "team.yaml"
DEFAULT_PORT = 8443
UNCLAIMED_DAYS = 90


class ConfigError(ValueError):
    """team.yaml is unreadable or holds a value the server cannot run with."""


@dataclass(frozen=True)
class TeamConfig:
    hosts: tuple[str, ...] = ("localhost", "127.0.0.1")  # the Host header allowlist, and cert SANs
    bind: str = "0.0.0.0"
    port: int = DEFAULT_PORT
    tls: str = "generated"  # "generated" (our CA + server cert) or "files" (the firm's PEM files)
    tls_cert: str = ""  # PEM paths, when tls == "files"
    tls_key: str = ""
    oidc: tuple[dict, ...] = ()  # providers, read by B4
    zero_egress: bool = True
    cloud_model: str = ""  # refused while zero_egress is on
    git: bool = False  # a forget cannot reach git history: off unless an admin turns it on
    backup_dir: str = ""
    token_ttl_days: int = 90
    session_idle_minutes: int = 30
    session_hours: int = 8
    max_body_bytes: int = 1_000_000
    oauth_dcr: bool = False  # AI apps may register themselves (RFC 7591, deprecated): oauth.py
    webhooks: tuple[dict, ...] = ()  # SIEM/webhook endpoints: name, url, secret_env, events
    extra: dict = field(default_factory=dict)  # keys this version does not know (kept on save)


def path(root: Path) -> Path:
    return Path(root) / FILE


def _check(c: TeamConfig) -> TeamConfig:
    if not c.hosts or not all(isinstance(h, str) and h for h in c.hosts):
        raise ConfigError("team.yaml: hosts must be a list of names or addresses")
    if not 0 < c.port < 65536:
        raise ConfigError("team.yaml: port must be 1-65535")
    if c.tls not in ("generated", "files"):
        raise ConfigError("team.yaml: tls must be 'generated' or 'files'")
    if c.tls == "files" and not (c.tls_cert and c.tls_key):
        raise ConfigError("team.yaml: tls: files needs tls_cert and tls_key")
    for key in ("zero_egress", "oauth_dcr"):  # `zero_egress: fasle` is a string, and truthy
        if not isinstance(getattr(c, key), bool):
            raise ConfigError(f"team.yaml: {key} must be true or false")
    if min(c.token_ttl_days, c.session_idle_minutes, c.session_hours, c.max_body_bytes) < 1:
        raise ConfigError("team.yaml: ttl, session and body limits must be positive")
    imp = c.extra.get("imports")  # not a field of its own: the one key lives in `extra`
    days = imp.get("unclaimed_days", UNCLAIMED_DAYS) if isinstance(imp, dict) else UNCLAIMED_DAYS
    if (imp is not None and not isinstance(imp, dict)) or isinstance(days, bool) or not (
            isinstance(days, int) and 0 < days <= 365):
        raise ConfigError("team.yaml: imports.unclaimed_days must be a whole number of days, "
                          "1 to 365")
    from keepfold_business import webhooks
    webhooks.validate(c.webhooks)
    return c


def unclaimed_days(c: TeamConfig) -> int:
    """How long an import's unclaimed lines wait for their person (`imports.unclaimed_days`)."""
    imp = c.extra.get("imports")
    return imp.get("unclaimed_days", UNCLAIMED_DAYS) if isinstance(imp, dict) else UNCLAIMED_DAYS


def from_dict(data: dict) -> TeamConfig:
    known = {f.name for f in fields(TeamConfig)} - {"extra"}
    kw = {k: v for k, v in data.items() if k in known}
    for k in ("hosts", "oidc", "webhooks"):
        if k in kw:
            if not isinstance(kw[k], (list, tuple)):
                raise ConfigError(f"team.yaml: {k} must be a list")
            kw[k] = tuple(kw[k])
    try:
        return _check(TeamConfig(**kw, extra={k: v for k, v in data.items() if k not in known}))
    except TypeError as e:  # never quotes a value
        raise ConfigError("team.yaml: a value has the wrong type") from e


def load(root: Path) -> TeamConfig:
    """The team's settings; the defaults when team.yaml is missing."""
    from ruamel.yaml import YAML, YAMLError
    p = path(root)
    try:
        data = YAML(typ="safe").load(p.read_text(encoding="utf-8")) or {}
    except FileNotFoundError:
        return TeamConfig()
    except (OSError, ValueError, YAMLError) as e:
        raise ConfigError(f"team.yaml cannot be read: {type(e).__name__}") from e
    if not isinstance(data, dict):
        raise ConfigError("team.yaml cannot be read: it is not `key: value` lines")
    return from_dict(data)


def save(root: Path, cfg: TeamConfig) -> None:
    import io

    from ruamel.yaml import YAML
    data = {k: (list(v) if isinstance(v, tuple) else v) for k, v in asdict(cfg).items()
            if k != "extra"}
    data.update(cfg.extra)
    buf = io.StringIO()
    YAML(typ="safe").dump(data, buf)
    atomic.replace(path(root), buf.getvalue())
