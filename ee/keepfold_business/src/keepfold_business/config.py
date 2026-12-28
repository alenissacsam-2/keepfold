"""`<team-root>/team.yaml`: the server's own settings, read by `serve` and the CLI.
It is not a vault file and holds no secrets (OIDC: by file; webhooks: by env name)."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path, PurePosixPath, PureWindowsPath
from urllib.parse import urlsplit

from keepfold import atomic

FILE = "team.yaml"
DEFAULT_PORT = 8443
UNCLAIMED_DAYS = 90


class ConfigError(ValueError):
    """team.yaml is unreadable or holds a value the server cannot run with."""


@dataclass(frozen=True)
class TeamConfig:
    """Every team.yaml setting; `extra` keeps the keys this version does not know."""

    hosts: tuple[str, ...] = ("localhost", "127.0.0.1")  # the Host header allowlist, and cert SANs
    bind: str = "0.0.0.0"
    port: int = DEFAULT_PORT
    tls: str = "generated"  # "generated" (our CA + server cert) or "files" (the firm's PEM files)
    tls_cert: str = ""  # PEM paths, when tls == "files"
    tls_key: str = ""
    oidc: tuple[dict, ...] = ()  # sign-in providers (oidc.py)
    saml: tuple[dict, ...] = ()  # SAML 2.0 providers (saml.py), checked here
    zero_egress: bool = True
    zero_egress_except_connectors: tuple[str, ...] = ()  # connector ids allowed their public host
    cloud_model: str = ""  # refused while zero_egress is on
    git: bool = False  # a forget cannot reach git history: off unless an admin turns it on
    backup_dir: str = ""
    token_ttl_days: int = 90
    session_idle_minutes: int = 30
    session_hours: int = 8
    max_body_bytes: int = 1_000_000
    oauth_dcr: bool = False  # AI apps may register themselves (RFC 7591, deprecated): oauth.py
    webhooks: tuple[dict, ...] = ()  # SIEM/webhook endpoints: name, url, secret_env, events
    backup_kms: dict = field(default_factory=dict)  # BYOK key service (kms.py): provider, key, ...
    extra: dict = field(default_factory=dict)  # keys this version does not know (kept on save)


def path(root: Path) -> Path:
    """Where team.yaml of the team root lives."""
    return Path(root) / FILE


def _check(c: TeamConfig) -> TeamConfig:
    """`c` itself when every setting is one the server can run with; else a ConfigError."""
    _check_network(c)
    _check_limits(c)
    _check_unclaimed_days(c.extra)
    if not all(isinstance(i, str) and i for i in c.zero_egress_except_connectors):
        raise ConfigError("team.yaml: zero_egress_except_connectors must be a list of ids")
    from keepfold_business import webhooks

    webhooks.validate(c.webhooks)
    _check_saml(c.saml)
    _check_sign_in_domains(c)
    _check_kms(c.backup_kms)
    if c.saml and any("*" in h for h in c.hosts):  # SAML's audience and ACS come from Host
        raise ConfigError("team.yaml: with saml, hosts must be exact names (no *)")
    return c


def _check_sign_in_domains(c: TeamConfig) -> None:
    """Refuse a sign-in provider (oidc or saml) with no allowed email domains: without the list,
    any account at the provider may join. There is no opt-out; users are still added by an admin."""
    for kind, entries in (("oidc", c.oidc), ("saml", c.saml)):
        for i, e in enumerate(entries):
            if kind == "oidc" and not (
                isinstance(e, dict) and e.get("issuer") and e.get("client_id")
            ):
                continue  # an unusable oidc entry is skipped, not a provider (oidc.providers)
            if not e.get("domains"):
                raise ConfigError(
                    f"team.yaml: {kind} entry {i + 1} has no allowed email domains. Set "
                    f"`domains: [firm.example]` on it, or any account at the sign-in provider "
                    f"could join the team server."
                )


def _check_network(c: TeamConfig) -> None:
    """The hosts, port and TLS settings."""
    if not c.hosts or not all(isinstance(h, str) and h for h in c.hosts):
        raise ConfigError("team.yaml: hosts must be a list of names or addresses")
    if not 0 < c.port < 65536:
        raise ConfigError("team.yaml: port must be 1-65535")
    if c.tls not in ("generated", "files"):
        raise ConfigError("team.yaml: tls must be 'generated' or 'files'")
    if c.tls == "files" and not (c.tls_cert and c.tls_key):
        raise ConfigError("team.yaml: tls: files needs tls_cert and tls_key")


def _check_limits(c: TeamConfig) -> None:
    """The on/off switches (really booleans) and the time and size limits."""
    for key in ("zero_egress", "oauth_dcr"):  # `zero_egress: fasle` is a string, and truthy
        if not isinstance(getattr(c, key), bool):
            raise ConfigError(f"team.yaml: {key} must be true or false")
    if min(c.token_ttl_days, c.session_idle_minutes, c.session_hours, c.max_body_bytes) < 1:
        raise ConfigError("team.yaml: ttl, session and body limits must be positive")


def _unclaimed_days(extra: dict):
    """The `imports.unclaimed_days` value as written (UNCLAIMED_DAYS when it is not set)."""
    imp = extra.get("imports")
    return imp.get("unclaimed_days", UNCLAIMED_DAYS) if isinstance(imp, dict) else UNCLAIMED_DAYS


def _check_unclaimed_days(extra: dict) -> None:
    """`imports.unclaimed_days`, when set, is a whole number of days from 1 to 365."""
    imp = extra.get("imports")  # not a field of its own: the one key lives in `extra`
    days = _unclaimed_days(extra)
    if (
        (imp is not None and not isinstance(imp, dict))
        or isinstance(days, bool)
        or not (isinstance(days, int) and 0 < days <= 365)
    ):
        raise ConfigError(
            "team.yaml: imports.unclaimed_days must be a whole number of days, 1 to 365"
        )


def _check_kms(k: dict) -> None:
    """`backup_kms` names a key service and its key, never a secret (those sit in credstore)."""
    if not k:
        return
    if (
        not isinstance(k, dict)
        or k.get("provider") not in ("vault", "aws", "azure", "gcp")
        or not isinstance(k.get("key"), str)
        or not k["key"]
    ):
        raise ConfigError("team.yaml: backup_kms needs provider (vault, aws, azure or gcp) and key")
    for name, v in k.items():
        if not isinstance(v, str) or re.search(
            r"secret|token|password|credential", str(name), re.IGNORECASE
        ):
            raise ConfigError(
                "team.yaml: backup_kms holds names and addresses as text, never a "
                "secret (the credential store keeps those)"
            )


SAML_KEYS = {
    "id",
    "name",
    "entity_id",
    "sso_url",
    "cert_file",
    "email_attribute",
    "groups_attribute",
    "domains",
    "email_trusted",
}
SAML_ID = re.compile(r"^[A-Za-z0-9_-]{1,40}$")


def _check_saml(entries: tuple) -> None:
    """Refuse a bad `saml:` entry (unlike `oidc:`, where an entry without an issuer is skipped:
    a typo here would turn a sign-in off or, worse, a safety setting off). Messages name the
    entry's place, never a value."""
    seen: set[str] = set()
    for i, e in enumerate(entries):
        _check_saml_entry(e, f"team.yaml: saml entry {i + 1}", seen)


def _check_saml_entry(e, where: str, seen: set[str]) -> None:
    """One `saml:` entry; adds its id to `seen`."""
    if not isinstance(e, dict) or not set(e) <= SAML_KEYS:
        raise ConfigError(
            f"{where} must be `key: value` lines with only these keys: "
            + ", ".join(sorted(SAML_KEYS))
        )
    _check_saml_text(e, where)
    if not SAML_ID.match(e["id"]) or e["id"] in seen:
        raise ConfigError(f"{where}: id must be unique, 1 to 40 letters, digits, - or _")
    seen.add(e["id"])
    if len(e["entity_id"]) > 512 or e["entity_id"] != e["entity_id"].strip():
        raise ConfigError(f"{where}: entity_id is not valid")
    _check_sso_url(e["sso_url"], where)
    _check_saml_optional(e, where)


def _check_saml_text(e: dict, where: str) -> None:
    """The text keys of a `saml:` entry: four are needed, three may be given."""
    for k in ("id", "entity_id", "sso_url", "cert_file"):
        if not isinstance(e.get(k), str) or not e[k].strip():
            raise ConfigError(f"{where} needs {k}")
    for k in ("name", "email_attribute", "groups_attribute"):
        if k in e and not (isinstance(e[k], str) and len(e[k]) <= 512):
            raise ConfigError(f"{where}: {k} must be text")


def _check_sso_url(url: str, where: str) -> None:
    """The sign-in address is plain https: a host, no credentials, no fragment, no spaces."""
    u = urlsplit(url)
    if (
        u.scheme != "https"
        or not u.hostname
        or u.username
        or u.password
        or u.fragment
        or any(c.isspace() or ord(c) < 32 for c in url)
    ):
        raise ConfigError(f"{where}: sso_url must be an https:// address")


def _check_saml_optional(e: dict, where: str) -> None:
    """The certificate path (inside the team folder), and the optional domains and trust flag."""
    cert = (PurePosixPath(e["cert_file"]), PureWindowsPath(e["cert_file"]))  # either OS's rules
    if any(c.anchor or ".." in c.parts for c in cert):
        raise ConfigError(f"{where}: cert_file must be a path inside the team folder")
    if "domains" in e and not (
        isinstance(e["domains"], (list, tuple))
        and all(isinstance(d, str) and d for d in e["domains"])
    ):
        raise ConfigError(f"{where}: domains must be a list of names")
    if "email_trusted" in e and not isinstance(e["email_trusted"], bool):
        raise ConfigError(f"{where}: email_trusted must be true or false")


def unclaimed_days(c: TeamConfig) -> int:
    """How long an import's unclaimed lines wait for their person (`imports.unclaimed_days`)."""
    return _unclaimed_days(c.extra)


def from_dict(data: dict) -> TeamConfig:
    """A checked TeamConfig from parsed team.yaml; ConfigError for a value it cannot run with."""
    known = {f.name for f in fields(TeamConfig)} - {"extra"}
    kw = {k: v for k, v in data.items() if k in known}
    for k in ("hosts", "oidc", "saml", "webhooks", "zero_egress_except_connectors"):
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
    """Write the settings (and the unknown keys) back to team.yaml."""
    import io

    from ruamel.yaml import YAML

    data = {
        k: (list(v) if isinstance(v, tuple) else v) for k, v in asdict(cfg).items() if k != "extra"
    }
    data.update(cfg.extra)
    buf = io.StringIO()
    YAML(typ="safe").dump(data, buf)
    atomic.replace(path(root), buf.getvalue())
