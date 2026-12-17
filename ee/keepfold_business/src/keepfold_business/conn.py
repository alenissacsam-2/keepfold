"""Connectors: the framework core. A connector mirrors an upstream system (GitHub first) so
members find its items through the same five tools as vault pages, under the upstream's own access
rules, failing closed. This module holds what every other conn module shares:

- the protocol a connector kind implements and its types, the principal vocabulary and the ref and
  id shapes;
- the helpers kinds share: the ACL answer that confirms an unchanged etag, and the token cache;
- the kind registry and the config checks: every value is range-checked, an unknown key is
  refused, a zero or a typo never means "off" or "never";
- admin control: `/api/team/admin/connectors*` and `keepfold business connector ...`. Definitions
  live in team.db (store.connectors_*); the credential lives in the credential store under
  `conn-<id>` and nowhere else: not team.db, not the audit chain, not a log line, an error or argv.

The sync job, the item store, identity mapping and the member-facing search are other modules."""

from __future__ import annotations

import argparse
import getpass
import importlib
import ipaddress
import json
import re
import shutil
import sys
import unicodedata
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from types import MappingProxyType
from typing import NamedTuple, Protocol

from starlette.routing import Route
from ulid import ULID

from keepfold import credstore
from keepfold import egress as core
from keepfold.vault import VaultError
from keepfold_business import audit
from keepfold_business.store import GROUP_RE, USER_RE, Store
from keepfold_business.tokens import ROOT, cli_store
from keepfold_business.web_member import Refuse, endpoint, store, text

CID_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,30}")  # also the credential `conn-<id>`
IID_RE = re.compile(r"i-[0-9a-z]{26}")  # a local opaque item id, never the upstream key
KIND_RE = re.compile(r"[a-z][a-z0-9]{0,15}")
EXT_RE = re.compile(r"[A-Za-z0-9._@+=\-]{1,128}")  # an upstream id inside a principal: no colon
KEY_RE = re.compile(r"[A-Za-z0-9][\w.:/@+=\-]{0,255}")  # an upstream item key or scope id
PRINCIPAL_RE = re.compile(r"c:([a-z0-9][a-z0-9-]{0,30}):([ugd]):([A-Za-z0-9._@+=\-]{1,128})")
REF_RE = re.compile(r"@conn/([a-z0-9][a-z0-9-]{0,30})/(i-[0-9a-z]{26})")
SECRET_MAX = 8192
_BIDI = dict.fromkeys([*range(0x202A, 0x202F), *range(0x2066, 0x206A)])  # bidi overrides, isolates


# ---- the protocol --------------------------------------------------------------------------------


@dataclass(frozen=True)
class Change:
    """One entry of a changes page: an item `key` in `scope` that was added, edited or (when
    `deleted`) removed upstream, with its upstream `updated` time when the page says it."""

    key: str
    scope: str
    deleted: bool = False
    updated: str = ""


@dataclass(frozen=True)
class ItemText:
    """The text of one item as the store keeps it. Every field is untrusted upstream text until
    the framework cleans and caps it."""

    key: str
    scope: str
    kind: str
    title: str
    body: str
    url: str
    author: str
    origin: str
    updated: str


@dataclass(frozen=True)
class Acl:
    """Who may read every item of `scope`: its `readers`, or everyone when `public`. `etag` is the
    upstream's own version of the answer, so the next pass can ask whether it changed."""

    scope: str
    readers: frozenset[str]  # `*` (only when `public`) or principals of this connector
    public: bool
    etag: str | None = None


class Unchanged(Exception):
    """The ACL is the same as `etag` (an HTTP 304): confirm it, write nothing."""


class Http(Protocol):
    """What a connector gets in place of a network library: `egress.fetch_raw` bound to the
    connector's hosts, credential, rate limiter and run budget (built by the sync job)."""

    def __call__(
        self,
        url: str,
        *,
        method: str = "GET",
        headers: dict | None = None,
        body: bytes | None = None,
        auth: bool = True,
    ) -> tuple[int, dict[str, str], bytes]: ...

    # auth=False: send none of the kind's auth headers (X3: a pre-authenticated download URL, so
    # the token never goes to another host). The URL is then a bearer secret: never log or store it.


class Connector(Protocol):
    """What a connector kind implements. Every method either answers whole or raises: a part of an
    answer is never returned."""

    kind: str

    def hosts(self) -> tuple[str, ...]:
        """The egress allowlist for this config."""
        ...

    def scopes(self, http: Http) -> list[tuple[str, bool]]:
        """Every scope (one ACL unit) now, each with whether it is public."""
        ...

    def changes(
        self, http: Http, cursor: str | None, limit: int
    ) -> tuple[list[Change], str | None, bool]:
        """One page of changes after `cursor`: (changes, next cursor, more pages)."""
        ...

    def text(self, http: Http, key: str) -> ItemText | None:
        """The item's text, or None when it is gone upstream."""
        ...

    def acl(self, http: Http, scope: str, etag: str | None) -> Acl:
        """The whole ACL of `scope`, or `Unchanged` when it still has `etag`."""
        ...

    def keys(self, http: Http, scope: str) -> list[str]:
        """Every item key of `scope`: the reconcile listing."""
        ...

    def identities(self, http: Http) -> list[tuple[str, str, str]]:
        """Upstream identities as (ext id, how, value), for the identity mapping."""
        ...

    # Optional hooks (a kind without one behaves as before; conn_sync looks them up with getattr):
    #   auth(secret, http) -> {header: value}   a token exchange; default `Authorization: Bearer`
    #   members(http) -> [(group ext, user ext)]  X1: the group closure, FLAT (nested groups
    #       expanded to users), whole or raise. Run each ACL pass; the framework builds the
    #       principals. A failure keeps the old closure until `stale_after`, then it is emptied.
    #   limited(status, body) -> bool            X2: True when a 200, 400 or 403 answer (body: its
    #       first 4 KB, bytes) is a rate limit; the framework raises RateLimited. Never log it.


# ---- ids, refs, principals, untrusted strings ----------------------------------------------------


def new_iid() -> str:
    """A fresh local item id: `i-` and a lowercase ULID, never derived from the upstream key."""
    return f"i-{str(ULID()).lower()}"


def make_ref(cid: str, iid: str) -> str:
    """The member-facing reference to an item: `@conn/<cid>/<iid>`."""
    return f"@conn/{cid}/{iid}"


def parse_ref(ref: str) -> tuple[str, str] | None:
    """`(cid, iid)` of `@conn/<cid>/<iid>`, else None."""
    m = REF_RE.fullmatch(ref) if isinstance(ref, str) else None
    return (m[1], m[2]) if m else None


def principal(cid: str, tag: str, ext: str) -> str:
    """`c:<cid>:u|g|d:<upstream id>`: a user, a group or an email domain of one connector. A
    Keepfold `u-` or `g-` id is never a reader of a connector item, so ids cannot collide."""
    p = f"c:{cid}:{tag}:{ext}"
    if not PRINCIPAL_RE.fullmatch(p):
        raise ValueError("principal")
    return p


def reader_ok(cid: str, p: str, public: bool) -> bool:
    """May the item store write reader `p` for connector `cid`? `*` only for a scope the
    connector marked public, else only this connector's own principals, so a reader id can never
    collide with another connector's or with a Keepfold user."""
    if p == "*":
        return public
    m = PRINCIPAL_RE.fullmatch(p) if isinstance(p, str) else None
    return bool(m) and m[1] == cid


def in_audience(audience: list[str], mine: frozenset[str]) -> bool:
    """Is the caller (`groups.principals`) inside a connector's audience? The audience only
    narrows: it never grants what the upstream ACL does not."""
    return bool(set(audience) & mine)


def clean(s, cap: int) -> str:
    """A string from upstream made safe to store: NFC, no control characters (a newline and tab
    stay), no bidi overrides, cut at `cap` characters. A non-string is empty."""
    if not isinstance(s, str):
        return ""
    s = "".join(c for c in s if c in "\n\t" or unicodedata.category(c) not in ("Cc", "Cs"))
    return unicodedata.normalize("NFC", s.translate(_BIDI))[:cap]  # stripped first: idempotent


# ---- what the kinds share ------------------------------------------------------------------------


def acl_unless_unchanged(
    scope: str, readers: Iterable[str], etag: str | None, digest: str, *, public: bool = False
) -> Acl:
    """The whole ACL of `scope`, or `Unchanged` when `digest` is the `etag` the caller holds.
    `readers` is only consumed after that check, so an unchanged ACL builds no principals."""
    if digest == etag:
        raise Unchanged
    return Acl(scope, frozenset(readers), public, digest)


def cached_token(cache: dict, key, fingerprint: bytes, now: datetime) -> str | None:
    """The token cached under `key` while it was bought for this credential (`fingerprint`) and
    has not run out; a stale or foreign entry is dropped so the caller buys a new token. Entries
    are `(fingerprint, token, valid_until)`."""
    hit = cache.get(key)
    if hit and hit[0] == fingerprint and now < hit[2]:
        return hit[1]
    cache.pop(key, None)
    return None


# ---- config checks -------------------------------------------------------------------------------

# key: (default, lowest, highest); an int, never a bool, never outside the range
COMMON = {
    "stale_after_minutes": (60, 15, 1440),
    "changes_every_minutes": (5, 1, 1440),
    "acl_every_minutes": (10, 1, 1440),
    "identities_every_minutes": (60, 1, 1440),
    "reconcile_every_minutes": (1440, 60, 10080),
    "max_requests": (600, 1, 600),  # per run: it can only be lowered
    "max_items": (200_000, 1, 200_000),
    "max_age_days": (None, 1, 36500),  # None: no age limit
}
FLAGS = {"in_prime": False}  # connector text reaches prime and context only when set


@dataclass(frozen=True)
class Settings:
    """The common settings of one connector, read from its stored config by `settings`."""

    stale_after: timedelta
    changes_every: timedelta
    acl_every: timedelta
    identities_every: timedelta
    reconcile_every: timedelta
    max_requests: int
    max_items: int
    max_age_days: int | None
    in_prime: bool


def _int(key: str, v, lo: int, hi: int) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
        raise ValueError(f"{key} must be a whole number from {lo} to {hi}")
    return v


def check_host(h) -> str:
    """A host name for a connector's config. No scheme, port, path or user; no address that is
    link-local, loopback or unspecified; a name that is all digits (an inet_aton shorthand for an
    address) must be a plain dotted IPv4 address. Names are resolved at fetch time, where the
    pin refuses link-local again."""
    h = h.strip().lower() if isinstance(h, str) else ""
    if not re.fullmatch(r"[a-z0-9]([a-z0-9.\-]{0,251}[a-z0-9])?", h) or ".." in h:
        raise ValueError("host must be a plain host name")
    if h == "localhost" or h.endswith(".localhost"):
        raise ValueError("host must not be local")
    if all(re.fullmatch(r"0x[0-9a-f]*|\d+", lab) for lab in h.split(".")):
        try:
            ip = ipaddress.IPv4Address(h)
        except ValueError:
            raise ValueError("host must be a plain host name") from None
        if core.denied(h, public_only=False) or ip.is_loopback:
            raise ValueError("host must not be link-local or loopback")
    return h


def _common_values(config: dict) -> dict:
    """The common keys of `config`, each checked: a whole number in its range, a flag true or
    false. Keys this module does not own are left for the kind."""
    out: dict = {}
    for key, (_, lo, hi) in COMMON.items():
        if key in config:
            out[key] = _int(key, config[key], lo, hi)
    for key in FLAGS:
        if key in config:
            if not isinstance(config[key], bool):
                raise ValueError(f"{key} must be true or false")
            out[key] = config[key]
    return out


def _require_acl_pass_before_stale(config: dict) -> None:
    """The ACL pass must run more often than items go stale, else every item would hide between
    two ACL passes."""
    s = settings(config)
    if s.acl_every >= s.stale_after:
        raise ValueError("acl_every_minutes must be less than stale_after_minutes")


def check_config(kind: str, config) -> dict:
    """The cleaned config of connector kind `kind`, or ValueError (never quoting a value). Unknown
    keys are refused (a typo must not be silently ignored) unless the kind takes them."""
    k = find_kind(kind)
    if k is None:
        raise ValueError("unknown connector kind")
    if not isinstance(config, dict) or not all(isinstance(x, str) for x in config):
        raise ValueError("config must be an object")
    out = _common_values(config)
    for key, v in k.defaults.items():  # stored, so sync and the read side see one value
        out.setdefault(key, v)
    _require_acl_pass_before_stale(out)
    rest = {x: v for x, v in config.items() if x not in COMMON and x not in FLAGS}
    own = k.check(rest)
    if set(own) & (COMMON.keys() | FLAGS.keys()):
        raise ValueError("a kind may not redefine a common key")
    return {**out, **own}


def settings(config: dict) -> Settings:
    """The common settings of a stored (checked) config, defaults filled in."""

    def get(key):
        return config.get(key, COMMON[key][0])

    return Settings(
        stale_after=timedelta(minutes=get("stale_after_minutes")),
        changes_every=timedelta(minutes=get("changes_every_minutes")),
        acl_every=timedelta(minutes=get("acl_every_minutes")),
        identities_every=timedelta(minutes=get("identities_every_minutes")),
        reconcile_every=timedelta(minutes=get("reconcile_every_minutes")),
        max_requests=get("max_requests"),
        max_items=get("max_items"),
        max_age_days=get("max_age_days"),
        in_prime=config.get("in_prime", FLAGS["in_prime"]),
    )


def check_audience(st: Store, raw) -> list[str]:
    """A connector's audience: `*`, live groups and active-or-invited users, at least one. There is
    no default: an admin always says who may see the connector."""
    if (
        not isinstance(raw, list)
        or not 1 <= len(raw) <= 50
        or not all(isinstance(p, str) for p in raw)
    ):
        raise ValueError("audience is a list of 1 to 50 of *, g-... and u-...")
    for p in raw:
        ok = (
            p == "*"
            or (GROUP_RE.fullmatch(p) and st.groups_get(p))
            or (USER_RE.fullmatch(p) and (u := st.users_get(p)) and u["status"] != "deleted")
        )
        if not ok:
            raise ValueError("audience names an unknown user or group")
    return sorted(set(raw))


# ---- the kind registry ---------------------------------------------------------------------------


class Kind(NamedTuple):
    """A registered connector kind: how to check its own config and how to build its connector."""

    check: Callable[[dict], dict]  # the kind's own non-secret keys: cleaned, or ValueError
    make: Callable[[dict], Connector]  # a connector from a checked config
    defaults: Mapping[str, int] = MappingProxyType({})  # X6: COMMON keys this kind defaults
    email_verified: bool = True  # L4: False = upstream does not vouch for an email, see conn_ids


KINDS: dict[str, Kind] = {}
KIND_MODULES = (  # imported on first need; each module calls `register`
    "conn_github",
    "conn_slack",
    "conn_linear",
    "conn_notion",
    "conn_sharepoint",
    "conn_gdrive",
    "conn_confluence",
    "conn_jira",
    "conn_teams",
    "conn_outlook",
    "conn_gmail",
    "conn_hubspot",
    "conn_zoom",
    "conn_gmeet",
    "conn_salesforce",
)


def register(
    name: str,
    check: Callable[[dict], dict],
    make: Callable[[dict], Connector],
    *,
    defaults: Mapping[str, int] | None = None,
    email_verified: bool = True,
) -> None:
    """`email_verified=False` (L4): the upstream does not say an email is verified (Notion, Linear),
    so `conn_ids` maps its `email` identities only for a team domain. `defaults`: COMMON keys whose
    default differs for this kind (X6: a kind with no deletion feed reconciles hourly).
    Range-checked here, so a bad row fails at import, never at runtime."""
    if not KIND_RE.fullmatch(name):
        raise ValueError("a kind name is a short lowercase word")
    d = dict(defaults or {})
    for key, v in d.items():
        if key not in COMMON:
            raise ValueError("defaults name a common setting")
        _int(key, v, COMMON[key][1], COMMON[key][2])
    _require_acl_pass_before_stale(d)
    if not isinstance(email_verified, bool):
        raise ValueError("email_verified is true or false")
    KINDS[name] = Kind(check, make, MappingProxyType(d), email_verified)


def find_kind(name) -> Kind | None:
    """The registered kind, else None (an unknown or not yet built kind: fail closed)."""
    if name not in KINDS:
        for mod in KIND_MODULES:
            try:
                importlib.import_module(f"keepfold_business.{mod}")
            except ImportError as e:
                if e.name != f"keepfold_business.{mod}":
                    raise
    return KINDS.get(name) if isinstance(name, str) else None


# ---- admin operations (shared by the web routes and the CLI) -------------------------------------


def cred_name(cid: str) -> str:
    """The credential store name of connector `cid`; its secret lives under this name only."""
    return f"conn-{cid}"


def _live(st: Store, cid) -> dict:
    c = st.connectors_get(cid) if isinstance(cid, str) and CID_RE.fullmatch(cid) else None
    if c is None:
        raise Refuse(404, "unknown_id")
    return c


def _note(root, action: str, actor: str, via: str, **meta) -> None:
    audit.record(root, action, actor=actor, via=via, meta=meta)


def add(root, st: Store, actor: str, via: str, cid, *, kind, audience, config) -> None:
    """A new enabled connector. It has no credential yet, so it syncs nothing until one is set."""
    if not isinstance(cid, str) or not CID_RE.fullmatch(cid) or not isinstance(kind, str):
        raise ValueError("id")
    cfg = check_config(kind, config)
    st.connectors_add(cid, kind, cfg, check_audience(st, audience), actor)
    _note(root, "connector.add", actor, via, connector=cid, kind=kind)


def update(
    root, st: Store, actor: str, via: str, cid, *, enabled=None, audience=None, config=None
) -> None:
    """Enable or disable a connector, or replace its audience or its config (checked whole)."""
    c, fields = _live(st, cid), {}
    if enabled is not None:
        if not isinstance(enabled, bool):
            raise ValueError("enabled")
        fields["enabled"] = enabled
    if audience is not None:
        fields["audience"] = check_audience(st, audience)
    if config is not None:
        fields["config"] = check_config(c["kind"], config)
    if not fields or not st.connectors_set(c["id"], **fields):
        raise ValueError("nothing to change")
    _note(root, "connector.update", actor, via, connector=c["id"], changed=",".join(sorted(fields)))


def remove(root, st: Store, actor: str, via: str, cid) -> None:
    """Delete a connector: its credential, then its definition and mappings (hidden at the next
    call), then its store folder. A credential that cannot be deleted stops it with nothing
    changed, so it can be retried."""
    c = _live(st, cid)
    credstore.delete(cred_name(c["id"]))
    maps = st.connectors_delete(c["id"])
    _note(root, "connector.remove", actor, via, connector=c["id"], mappings=maps or 0)
    folder = Path(root) / "connectors" / c["id"]
    if folder.exists():
        shutil.rmtree(folder)


def set_credential(root, st: Store, actor: str, via: str, cid, *, secret: bytes) -> None:
    """Store (or rotate) the credential. The audit record holds the backend name only."""
    c = _live(st, cid)
    if not isinstance(secret, bytes) or not 0 < len(secret) <= SECRET_MAX:
        raise ValueError("secret")
    change = "rotate" if credstore.get(cred_name(c["id"])) is not None else "set"
    credstore.put(cred_name(c["id"]), secret)
    _note(
        root,
        "connector.credential",
        actor,
        via,
        connector=c["id"],
        change=change,
        backend=credstore.backend().replace(" ", "-"),
    )


def clear_credential(root, st: Store, actor: str, via: str, cid) -> bool:
    """Delete the credential; True when there was one. The audit record holds the backend only."""
    c = _live(st, cid)
    gone = credstore.delete(cred_name(c["id"]))
    _note(
        root,
        "connector.credential",
        actor,
        via,
        connector=c["id"],
        change="delete",
        backend=credstore.backend().replace(" ", "-"),
    )
    return gone


def has_credential(cid: str) -> bool:
    """Is a credential stored for connector `cid`?"""
    try:
        return credstore.get(cred_name(cid)) is not None
    except VaultError:
        return False  # fail closed: a store that will not answer has no credential for us


# ---- admin routes --------------------------------------------------------------------------------


def _row(c: dict) -> dict:
    return {
        "id": c["id"],
        "kind": c["kind"],
        "enabled": c["enabled"],
        "audience": c["audience"],
        "config": c["config"],
        "created_at": c["created_at"],
        "updated_at": c["updated_at"],
        "credential": has_credential(c["id"]),
    }


def _list(request, p, view, body):
    return {"connectors": [_row(c) for c in store(request).connectors_list()]}


def _add(request, p, view, body):
    add(
        request.app.state.root,
        store(request),
        p.user_id,
        "web",
        body.get("id"),
        kind=body.get("kind"),
        audience=body.get("audience"),
        config=body.get("config", {}),
    )
    return {"ok": True}


def _update(request, p, view, body):
    """`{"id", "enabled"?, "audience"?, "config"?}`; a config replaces the whole config."""
    update(
        request.app.state.root,
        store(request),
        p.user_id,
        "web",
        body.get("id"),
        enabled=body.get("enabled"),
        audience=body.get("audience"),
        config=body.get("config"),
    )
    return {"ok": True}


def _remove(request, p, view, body):
    remove(request.app.state.root, store(request), p.user_id, "web", body.get("id"))
    return {"ok": True}


def _credential(request, p, view, body):
    """`{"id", "secret"}`: the secret is stored, never echoed."""
    set_credential(
        request.app.state.root,
        store(request),
        p.user_id,
        "web",
        body.get("id"),
        secret=text(body, "secret", SECRET_MAX).encode(),
    )
    return {"ok": True}


def _credential_remove(request, p, view, body):
    clear_credential(request.app.state.root, store(request), p.user_id, "web", body.get("id"))
    return {"ok": True}


def routes() -> list:
    """The admin routes under `/api/team/admin/connectors*`."""
    g, po = ["GET"], ["POST"]
    table = [
        ("connectors", g, _list),
        ("connectors", po, _add),
        ("connectors/update", po, _update),
        ("connectors/remove", po, _remove),
        ("connectors/credential", po, _credential),
        ("connectors/credential/remove", po, _credential_remove),
    ]
    return [
        Route(f"/api/team/admin/{path}", endpoint(work, "admin"), methods=m)
        for path, m, work in table
    ]


def team_parts(root, cfg) -> tuple[list, list]:
    """The routes and the sync job the team server mounts for connectors."""
    from keepfold_business import conn_ids, conn_sync

    return [*routes(), *conn_ids.routes()], [conn_sync.job(root, cfg)]


# ---- command line --------------------------------------------------------------------------------


def _cli_parser() -> argparse.ArgumentParser:
    """The `keepfold business connector` command line."""
    ap = argparse.ArgumentParser(
        parents=[ROOT],
        prog="keepfold business connector",
        description="Connectors: mirror an upstream system under its own access rules.",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="List connectors.", parents=[ROOT])
    p = sub.add_parser("add", help="Add a connector (it has no credential yet).", parents=[ROOT])
    p.add_argument("id", help="A short id: lowercase letters, digits and dashes.")
    p.add_argument("--kind", required=True)
    p.add_argument(
        "--audience",
        action="append",
        required=True,
        metavar="WHO",
        help="Who may see it: * or a group (g-...) or user (u-...) id; repeatable.",
    )
    p.add_argument("--config", default="{}", help="Settings as a JSON object (no secrets).")
    for name, what in (
        ("enable", "Turn a connector on."),
        ("disable", "Turn a connector off."),
        ("rm", "Delete a connector, its credential and its stored items."),
    ):
        sub.add_parser(name, help=what, parents=[ROOT]).add_argument("id")
    p = sub.add_parser(
        "credential",
        help="Set the credential: typed hidden, or piped on standard input. Never an argument.",
        parents=[ROOT],
    )
    p.add_argument("id")
    p.add_argument("--remove", action="store_true", help="Delete the credential instead.")
    return ap


def _cli_list(st: Store, a) -> None:
    for c in st.connectors_list():
        print(
            f"{c['id']}  {c['kind']}  {'on' if c['enabled'] else 'off'}  "
            f"credential {'set' if has_credential(c['id']) else 'missing'}  "
            f"for {', '.join(c['audience'])}"
        )


def _cli_add(st: Store, a) -> None:
    try:
        cfg = json.loads(a.config)
    except ValueError:
        raise ValueError("config is not JSON") from None
    add(st.root, st, "cli", "cli", a.id, kind=a.kind, audience=a.audience, config=cfg)
    print(f"Added {a.id}. Set its credential: keepfold business connector credential {a.id}")


def _cli_credential(st: Store, a) -> None:
    if a.remove:
        clear_credential(st.root, st, "cli", "cli", a.id)
        return
    raw = getpass.getpass("Credential: ") if sys.stdin.isatty() else sys.stdin.read()
    set_credential(st.root, st, "cli", "cli", a.id, secret=raw.rstrip("\r\n").encode())


_CLI_COMMANDS = {
    "list": _cli_list,
    "add": _cli_add,
    "enable": lambda st, a: update(st.root, st, "cli", "cli", a.id, enabled=True),
    "disable": lambda st, a: update(st.root, st, "cli", "cli", a.id, enabled=False),
    "rm": lambda st, a: remove(st.root, st, "cli", "cli", a.id),
    "credential": _cli_credential,
}


def cli_connector(args: list[str]) -> int:
    """`keepfold business connector ...`: the exit code (0 done, 1 refused, 2 no team store)."""
    if args[:1] == ["map"]:  # identity mapping lives in conn_ids
        from keepfold_business import conn_ids

        return conn_ids.cli_map(args[1:])
    a = _cli_parser().parse_args(args)
    if (st := cli_store(getattr(a, "root", None))) is None:
        return 2
    try:
        _CLI_COMMANDS[a.cmd](st, a)
    except Refuse:
        print(f"No connector {a.id!r}.")
        return 1
    except ValueError as e:
        print(f"Not done: {e}.")
        return 1
    except VaultError as e:
        print(f"Not done: {e.code}.")
        return 1
    print(f"Done: {a.cmd}.")
    return 0
