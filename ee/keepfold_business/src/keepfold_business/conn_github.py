"""The GitHub connector (R46): one organisation's repositories, read through a GitHub App
installation, mirrored under GitHub's own access rules (R45 plan D4 to D12).

What it mirrors, per repository (scope `repo:<numeric repo id>`): issues and pull requests (`issue:`
and `pull:` keys, from one `/issues` list), issue and PR conversation comments (`comment:`), and
Markdown files on the default branch (`file:`, found by a first tree listing and then by compare
between the last indexed commit and the head). Keys carry the numeric repo id, never a name, so a
rename or a transfer cannot re-use one. Review comments and wikis are left out.

Who may read a scope (the ACL):
- a public repository: `*` (the framework writes it from `Acl.public`);
- a private repository: every collaborator from `GET /repos/{r}/collaborators?affiliation=all` whose
  `permissions.pull` is true. `all` holds direct collaborators, outside collaborators, team members
  and organisation members through the base permission. A user missing from that list gets nothing,
  so an incomplete answer can only hide, never show;
- an internal repository: the same, plus every member of the organisation.
A principal is `c:<cid>:u:<numeric GitHub user id>`. A login is never a principal: it can be renamed
and re-used. The ACL digest (`Acl.etag`) is a hash of the visibility and the sorted readers, so an
unchanged ACL is `Unchanged` and writes nothing.

Identities (`identities`): `login` entries (every member and outside collaborator: they settle an
admin's mapping by login), `email` entries (verified-domain emails of the org's members, GraphQL)
and `idp` entries (SAML name ids of the org's external identities, GraphQL). A source GitHub
refuses to this App (no SAML, no owner rights) is skipped: it only grants less.

Permissions the App needs (read only): Metadata, Issues, Pull requests and Contents on repositories,
Members on the organisation. Nothing is ever written upstream.

Authentication: a short RS256 JWT from the App key (PEM or DER; `credential_der` makes the DER form
the credential store keeps) buys an installation token, kept in this process only, at most 50
minutes, and dropped at the first refusal. Every list sends `If-None-Match`; a 304 reuses the
parsed page kept in memory (a page of members or collaborators, never item text) or, for a changes
page, means "still empty".

Every upstream string is untrusted: the framework strips and caps it. This module never imports a
network library: `http` is the framework's, bound to this connector's host."""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

import jwt
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from keepfold_business import conn
from keepfold_business.conn_sync import Denied, NotFound, Stop, SyncError

API_VERSION = "2022-11-28"
HEADERS = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": API_VERSION}
TOKEN_LIFE = timedelta(minutes=50)  # the plan's cap; GitHub's own is 60
TOKEN_MARGIN = timedelta(minutes=5)  # never use a token within 5 minutes of its own expiry
JWT_LIFE, JWT_SKEW = 540, 60  # seconds: under GitHub's 10 minute limit; back-dated for clock drift
PER = 50  # items per changes call: the framework's page size
LIST_PER = 100  # members, collaborators, repositories, key listings
MAX_PAGES = 200  # a list longer than 20 000 entries is an error, never a silent cut
COMPARE_PAGES = 3  # GitHub's compare shows at most 300 files; that many means "list the tree"
CACHE_PAGES = 4000

ORG_RE = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})")
APP_RE = re.compile(r"[A-Za-z0-9._-]{1,40}")  # the numeric App id or its client id
REPO_RE = re.compile(r"[A-Za-z0-9._-]{1,100}/[A-Za-z0-9._-]{1,100}")
SCOPE_RE = re.compile(r"repo:([0-9]{1,18})")
KEY_RE = re.compile(r"(issue|pull|comment|file):([0-9]{1,18}):([A-Za-z0-9_=-]{1,230})")
TIME_RE = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")
SKIP_DIRS = {"node_modules", "vendor", ".git"}
MEMBER = {"OWNER", "MEMBER", "COLLABORATOR"}  # author_association values that mean "ours" (D12)

# an installation token and the parsed pages that ETags make cheap, both in memory only
# (api, installation) -> (hash of the key, token, valid until)
_TOKENS: dict[tuple, tuple[bytes, str, datetime]] = {}
_LISTS: dict[tuple, tuple[str, list]] = {}  # (api, installation, url) -> (etag, parsed items)


def _utcnow() -> datetime:
    return datetime.now(UTC)


# ---- config ------------------------------------------------------------------------------------

OWN = {"org", "app_id", "installation_id", "host", "max_files_per_repo", "max_file_kb"}


def check(rest: dict) -> dict:
    """The kind's own keys. `host` (a GitHub Enterprise Server name, https only, API under
    /api/v3) is optional: absent means github.com. `make` gets the connector's own id as `cid`
    from `conn_sync`, never from the admin's config."""
    if set(rest) - OWN:
        raise ValueError("unknown setting")
    out: dict = {}
    org = rest.get("org")
    if not isinstance(org, str) or not ORG_RE.fullmatch(org):
        raise ValueError("org must be the GitHub organisation login")
    out["org"] = org
    app = rest.get("app_id")
    app = str(app) if isinstance(app, int) and not isinstance(app, bool) else app
    if not isinstance(app, str) or not APP_RE.fullmatch(app):
        raise ValueError("app_id must be the App id or client id")
    out["app_id"] = app
    out["installation_id"] = conn._int("installation_id", rest.get("installation_id"), 1, 2**53)
    if "host" in rest and rest["host"] not in ("github.com", None):
        out["host"] = conn.check_host(rest["host"])
    out["max_files_per_repo"] = conn._int(
        "max_files_per_repo", rest.get("max_files_per_repo", 500), 0, 5000
    )
    out["max_file_kb"] = conn._int("max_file_kb", rest.get("max_file_kb", 256), 1, 256)
    return out


def make(cfg: dict) -> GitHub:
    return GitHub(cfg)


# ---- the App key and the installation token -----------------------------------------------------


def _load_key(secret: bytes) -> rsa.RSAPrivateKey:
    """The App's RSA key from PEM or DER. A reason word on any failure, never key text."""
    try:
        load = (
            serialization.load_pem_private_key
            if secret.lstrip().startswith(b"-----")
            else serialization.load_der_private_key
        )
        key = load(secret, password=None)
    except ValueError, TypeError, UnsupportedAlgorithm:
        raise Denied("bad_credential") from None
    if not isinstance(key, rsa.RSAPrivateKey) or key.key_size < 2048:
        raise Denied("bad_credential")
    return key


def credential_der(secret: bytes) -> bytes:
    """The App key as PKCS#8 DER (about 1.2 KB), the form the credential store should keep: a PEM
    in base64 comes near the Windows Credential Manager limit (R45 D3)."""
    return _load_key(secret).private_bytes(
        serialization.Encoding.DER, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )


def _time(s) -> datetime | None:
    try:
        t = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError, AttributeError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=UTC)


# ---- small parsers -------------------------------------------------------------------------------


def _int(v) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else None


def _json(raw: bytes):
    try:
        return json.loads(raw)
    except ValueError:
        raise SyncError("bad_answer") from None


def _list(raw: bytes, key: str | None = None) -> list[dict]:
    data = _json(raw)
    if key is not None:
        data = data.get(key) if isinstance(data, dict) else None
    if not isinstance(data, list) or not all(isinstance(x, dict) for x in data):
        raise SyncError("bad_answer")
    return data


def _page_url(url: str, page: int) -> str:
    p = urlsplit(url)
    q = [(k, v) for k, v in parse_qsl(p.query) if k != "page"] + [("page", str(page))]
    return urlunsplit(p._replace(query=urlencode(q)))


def _page_of(url: str) -> int:
    return int(dict(parse_qsl(urlsplit(url).query)).get("page", "1") or 1)


def _has_next(link: str | None) -> bool:
    return bool(link and re.search(r'<[^>]+>\s*;\s*rel="next"', link))


def _stamp(s) -> str:
    return s if isinstance(s, str) and TIME_RE.fullmatch(s) else ""


def _digest(*parts) -> str:
    return hashlib.blake2b("\0".join(map(str, parts)).encode(), digest_size=16).hexdigest()


def _is_md(path: str, size, max_bytes: int) -> bool:
    parts = path.split("/")
    return (
        path.lower().endswith((".md", ".markdown"))
        and not SKIP_DIRS & set(parts)
        and isinstance(size, int)
        and size <= max_bytes
    )


def _md_path(p) -> bool:
    return (
        isinstance(p, str)
        and p.lower().endswith((".md", ".markdown"))
        and not SKIP_DIRS & set(p.split("/"))
    )


def file_key(rid: int, path: str) -> str | None:
    """`file:<repo id>:<url-safe base64 of the path>`: reversible, so `text` needs no lookup.
    None for a path too long to fit a key or holding a control character."""
    if not path or any(ord(c) < 32 for c in path):
        return None
    k = f"file:{rid}:" + base64.urlsafe_b64encode(path.encode()).decode()
    return k if conn.KEY_RE.fullmatch(k) and KEY_RE.fullmatch(k) else None


def _path_of(b64: str) -> str | None:
    try:
        return base64.urlsafe_b64decode(b64).decode()
    except ValueError, binascii.Error:
        return None


# ---- the connector -------------------------------------------------------------------------


class GitHub:
    kind = "github"

    def __init__(self, cfg: dict):
        self.cid = cfg["cid"]
        self.org, self.app_id, self.inst = cfg["org"], cfg["app_id"], cfg["installation_id"]
        host = cfg.get("host")
        self.host = host or "api.github.com"
        self.base = f"https://{host}/api/v3" if host else "https://api.github.com"
        self.graphql = f"https://{host}/api/graphql" if host else "https://api.github.com/graphql"
        self.max_files = cfg.get("max_files_per_repo", 500)
        self.max_bytes = cfg.get("max_file_kb", 256) * 1024
        self._repos: dict[int, dict] | None = None
        self._members_ids: set[int] | None = None
        self._texts: dict[str, conn.ItemText] = {}  # items a changes page already carried
        self._heads: dict[int, tuple[str, str]] = {}
        self._todo: dict[tuple, list] = {}

    def hosts(self) -> tuple[str, ...]:
        return (self.host,)

    # -- auth

    def auth(self, secret: bytes, http) -> dict[str, str]:
        """An installation token for this turn: cached in memory, at most 50 minutes. The cache
        key holds a hash of the key, so a rotated key buys a new token at once."""
        ck, fp, now = (
            (self.base, self.inst),
            hashlib.blake2b(secret, digest_size=16).digest(),
            _utcnow(),
        )
        hit = _TOKENS.get(ck)
        if not (hit and hit[0] == fp and now < hit[2]):
            _TOKENS.pop(ck, None)
            iat = int(now.timestamp())
            signed = jwt.encode(
                {"iat": iat - JWT_SKEW, "exp": iat + JWT_LIFE, "iss": self.app_id},
                _load_key(secret),
                algorithm="RS256",
            )
            _, _, raw = http(
                f"{self.base}/app/installations/{self.inst}/access_tokens",
                method="POST",
                headers={**HEADERS, "Authorization": f"Bearer {signed}"},
            )
            data = _json(raw)
            token = data.get("token") if isinstance(data, dict) else None
            if not isinstance(token, str) or not token.isascii() or not token.strip():
                raise Denied("bad_token")  # the length of a token is never assumed
            until = now + TOKEN_LIFE
            if (exp := _time(data.get("expires_at"))) is not None:
                until = min(until, exp - TOKEN_MARGIN)
            _TOKENS[ck] = hit = (fp, token, until)
        return {**HEADERS, "Authorization": f"Bearer {hit[1]}"}

    def _req(self, http, url, **kw):
        try:
            return http(url, **kw)
        except Denied:
            _TOKENS.pop((self.base, self.inst), None)  # a refused token is bought again next turn
            raise

    # -- lists with ETags

    def _fetch(self, http, url: str, mode: str, key: str | None = None):
        """One page: `(items, more)`. `mode` is what a 304 may reuse: `all` (the parsed page; for
        lists of ids and logins), `empty` (only an empty answer; a changes page is never skipped
        unless it held nothing) or `none` (no conditional request at all)."""
        ck = (self.base, self.inst, url)
        hit = _LISTS.get(ck) if mode != "none" else None
        status, h, raw = self._req(http, url, headers={"If-None-Match": hit[0]} if hit else {})
        if status == 304:
            if not hit:
                raise SyncError("bad_answer")
            items = hit[1]
            return items, len(items) >= LIST_PER  # a full page: the next one is probed
        items = _list(raw, key)
        more = _has_next(h.get("link"))
        if mode == "all" or (mode == "empty" and not items):
            if (e := h.get("etag")) and len(e) < 200:
                _LISTS.pop(ck, None)
                _LISTS[ck] = (e, items)
                while len(_LISTS) > CACHE_PAGES:
                    _LISTS.pop(next(iter(_LISTS)))
        else:
            _LISTS.pop(ck, None)
        return items, more

    def _all(self, http, url: str, mode: str = "all", key: str | None = None) -> list[dict]:
        """Every item of a list or the call raises: a part is never returned (D6 rule 2)."""
        out: list[dict] = []
        sep = "&" if "?" in url else "?"
        page_url = f"{url}{sep}per_page={LIST_PER}&page=1"
        for n in range(1, MAX_PAGES + 1):
            items, more = self._fetch(http, page_url, mode, key)
            out += items
            if not more:
                return out
            page_url = _page_url(page_url, n + 1)
        raise SyncError("too_many_pages")

    # -- the repositories of the installation

    def repos(self, http) -> dict[int, dict]:
        if self._repos is None:
            out = {}
            for r in self._all(http, f"{self.base}/installation/repositories", key="repositories"):
                rid, full = _int(r.get("id")), r.get("full_name")
                owner = r.get("owner")
                if (
                    rid is None
                    or not isinstance(full, str)
                    or not REPO_RE.fullmatch(full)
                    or not isinstance(owner, dict)
                    or str(owner.get("login", "")).lower() != self.org.lower()
                ):
                    continue
                vis, priv = r.get("visibility"), r.get("private")
                # the two fields must agree (an old GHES sends no `visibility`); else: private
                vis = (
                    "public"
                    if priv is False and vis in (None, "public")
                    else "internal"
                    if priv is True and vis == "internal"
                    else "private"
                )
                branch = r.get("default_branch")
                out[rid] = {
                    "full": full,
                    "vis": vis,
                    "pushed": _stamp(r.get("pushed_at")),
                    "branch": branch if isinstance(branch, str) and branch else "",
                }
            self._repos = out
        return self._repos

    def _repo(self, http, rid: int) -> dict:
        info = self.repos(http).get(rid)
        if info is None:
            raise NotFound
        return info

    def scopes(self, http) -> list[tuple[str, bool]]:
        return [
            (f"repo:{rid}", r["vis"] == "public") for rid, r in sorted(self.repos(http).items())
        ]

    # -- who may read

    def _members(self, http) -> set[int]:
        if self._members_ids is None:
            self._members_ids = {
                i
                for u in self._all(http, f"{self.base}/orgs/{self.org}/members")
                if (i := _int(u.get("id"))) is not None
            }
        return self._members_ids

    def acl(self, http, scope: str, etag: str | None) -> conn.Acl:
        m = SCOPE_RE.fullmatch(scope)
        if not m:
            raise NotFound
        info = self._repo(http, int(m[1]))
        ids: set[int] = set()
        if info["vis"] != "public":
            for c in self._all(
                http, f"{self.base}/repos/{info['full']}/collaborators?affiliation=all"
            ):
                perms = c.get("permissions")
                if (
                    (i := _int(c.get("id"))) is not None
                    and isinstance(perms, dict)
                    and perms.get("pull") is True
                ):
                    ids.add(i)
            if info["vis"] == "internal":
                ids |= self._members(http)
        digest = _digest(info["vis"], *sorted(ids))
        if digest == etag:
            raise conn.Unchanged
        return conn.Acl(
            scope,
            frozenset(conn.principal(self.cid, "u", str(i)) for i in ids),
            info["vis"] == "public",
            digest,
        )

    # -- changes

    def changes(self, http, cursor: str | None, limit: int):
        """One stream page per call: (repo, issues | comments | files) in repo-id order. The cursor
        is JSON: the position in this round and, per repo, each stream's `since`, page and (files)
        last indexed commit. A stream that returns nothing still moves the position, so a small
        request budget cannot starve the repos at the end of the list."""
        if limit < PER:  # the page size is fixed: a page that may not fit waits for the next turn
            raise Stop("budget")
        self._texts.clear()
        st = _cursor(cursor)
        repos = self.repos(http)
        streams = [(rid, k) for rid in sorted(repos) for k in "icf"]
        if not streams:
            return [], None, False
        pos = st["p"] if 0 <= st["p"] < len(streams) else 0
        rid, k = streams[pos]
        rs = st["r"].setdefault(str(rid), {})
        got, done = {"i": self._issues, "c": self._comments, "f": self._files}[k](
            http, rid, repos[rid], rs
        )
        pos += done
        more = pos < len(streams)
        st["p"] = pos if more else 0
        st["r"] = {r: v for r, v in st["r"].items() if r.isdigit() and int(r) in repos}
        return got, json.dumps(st, separators=(",", ":"), sort_keys=True), more

    def _stream(self, http, url: str, rs: dict, tag: str, make):
        """A `since` stream (issues or comments): one page, then the next page of the same since;
        at the end `since` moves to the newest `updated_at` seen."""
        since, pg, newest = rs.get(tag, ""), int(rs.get(tag + "p", 1)), rs.get(tag + "m", "")
        q = {"sort": "updated", "direction": "asc", "per_page": PER, "page": pg}
        if since:
            q["since"] = since
        items, more = self._fetch(http, f"{url}{'&' if '?' in url else '?'}{urlencode(q)}", "empty")
        out = []
        for it in items:
            if (ch := make(it)) is not None:
                out.append(ch)
                newest = max(newest, _stamp(it.get("updated_at")))
        if more:
            rs[tag + "p"], rs[tag + "m"] = pg + 1, newest
            return out, False
        rs[tag] = newest or since
        rs.pop(tag + "p", None)
        rs.pop(tag + "m", None)
        return out, True

    def _issues(self, http, rid: int, info: dict, rs: dict):
        def make(it):
            n = _int(it.get("number"))
            if n is None:
                return None
            kind = "pull" if isinstance(it.get("pull_request"), dict) else "issue"
            key = f"{kind}:{rid}:{n}"
            self._texts[key] = conn.ItemText(
                key,
                f"repo:{rid}",
                kind,
                it.get("title"),
                it.get("body") or "",
                it.get("html_url"),
                _login(it),
                _origin(it),
                it.get("updated_at"),
            )
            return conn.Change(key, f"repo:{rid}", updated=_stamp(it.get("updated_at")))

        return self._stream(
            http, f"{self.base}/repos/{info['full']}/issues?state=all", rs, "i", make
        )

    def _comments(self, http, rid: int, info: dict, rs: dict):
        def make(it):
            n = _int(it.get("id"))
            if n is None:
                return None
            key = f"comment:{rid}:{n}"
            self._texts[key] = _comment(rid, it)
            return conn.Change(key, f"repo:{rid}", updated=_stamp(it.get("updated_at")))

        return self._stream(
            http, f"{self.base}/repos/{info['full']}/issues/comments", rs, "c", make
        )

    # -- Markdown files on the default branch

    def _head(self, http, rid: int, info: dict) -> tuple[str, str] | None:
        """`(commit sha, commit date)` of the default branch, or None for an empty repository (a
        409; the framework turns an odd status into a `rejected` refusal)."""
        if rid not in self._heads:
            try:
                _, _, raw = self._req(
                    http,
                    f"{self.base}/repos/{info['full']}/commits/{quote(info['branch'], safe='')}",
                )
            except Denied as e:
                if e.reason != "rejected":
                    raise
                return None
            c = _json(raw)
            c = c if isinstance(c, dict) else {}
            commit = c.get("commit") if isinstance(c.get("commit"), dict) else {}
            who = commit.get("committer") if isinstance(commit.get("committer"), dict) else {}
            sha, when = c.get("sha"), who.get("date")
            if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{40,64}", sha):
                raise SyncError("bad_answer")
            self._heads[rid] = (sha, _stamp(when))
        return self._heads[rid]

    def _tree(self, http, info: dict, sha: str) -> tuple[list[str], bool]:
        """Markdown paths of a commit's tree, sorted, cut at `max_files`; and whether GitHub cut
        its own listing (more than 100 000 entries)."""
        _, _, raw = self._req(http, f"{self.base}/repos/{info['full']}/git/trees/{sha}?recursive=1")
        d = _json(raw)
        if not isinstance(d, dict) or not isinstance(d.get("tree"), list):
            raise SyncError("bad_answer")
        paths = sorted(
            e["path"]
            for e in d["tree"]
            if isinstance(e, dict)
            and e.get("type") == "blob"
            and e.get("mode") != "120000"
            and isinstance(e.get("path"), str)
            and _is_md(e["path"], e.get("size"), self.max_bytes)
        )
        return paths[: self.max_files], d.get("truncated") is True

    def _todo_list(self, http, rid: int, info: dict, base: str | None, head: str):
        """`[("put" | "del", path)]` from `base` (the last indexed commit) to `head`, sorted. A
        first listing, an unreachable base or a diff of 300 files lists the whole tree."""
        if (rid, base, head) in self._todo:
            return self._todo[rid, base, head]
        todo = None
        if base:
            try:
                files, more = [], False
                for n in range(1, COMPARE_PAGES + 1):
                    got, more = self._fetch(
                        http,
                        f"{self.base}/repos/{info['full']}/compare/"
                        f"{base}...{head}?per_page=100&page={n}",
                        "none",
                        "files",
                    )
                    files += got
                    if not more:
                        break
                if more or len(files) >= LIST_PER * COMPARE_PAGES:
                    files = None  # GitHub shows 300 files at most: a diff that big is not whole
                if files is not None:
                    todo = set()
                    for f in files:
                        name, old, status = (
                            f.get("filename"),
                            f.get("previous_filename"),
                            f.get("status"),
                        )
                        if status == "renamed" and _md_path(old):
                            todo.add(("del", old))
                        if _md_path(name):
                            todo.add(("del" if status == "removed" else "put", name))
                    todo = sorted(todo, key=lambda t: (t[1], t[0]))
            except NotFound, Denied:  # a force push that lost the base, or a refused compare
                todo = None
        if todo is None:
            paths, _ = self._tree(http, info, head)
            todo = [("put", p) for p in paths]
        self._todo[rid, base, head] = todo
        return todo

    def _files(self, http, rid: int, info: dict, rs: dict):
        """Changes of the Markdown files: nothing when the repo was not pushed since the last
        indexed commit; else one chunk of the todo list per call (`fo` is the offset, `fh` the head
        it was computed for, so a push in between restarts from the last indexed commit)."""
        if (
            not self.max_files
            or not info["branch"]
            or (rs.get("s") and rs.get("a") == info["pushed"])
        ):
            return [], True
        try:
            head = self._head(http, rid, info)
        except NotFound:
            head = None
        if head is None or head[0] == rs.get("s"):
            rs["a"] = info["pushed"]
            return [], True
        if rs.get("fh") != head[0]:
            rs["fh"], rs["fo"] = head[0], 0
        todo = self._todo_list(http, rid, info, rs.get("s"), head[0])
        off = int(rs.get("fo", 0))
        out = []
        for op, path in todo[off : off + PER]:
            if (key := file_key(rid, path)) is not None:
                out.append(
                    conn.Change(
                        key,
                        f"repo:{rid}",
                        deleted=op == "del",
                        updated="" if op == "del" else head[1],
                    )
                )
        if off + PER < len(todo):
            rs["fo"] = off + PER
            return out, False
        rs["s"], rs["a"] = head[0], info["pushed"]
        rs.pop("fh", None)
        rs.pop("fo", None)
        return out, True

    # -- one item

    def text(self, http, key: str) -> conn.ItemText | None:
        if (it := self._texts.pop(key, None)) is not None:
            return it
        m = KEY_RE.fullmatch(key)
        if not m:
            return None
        kind, rid = m[1], int(m[2])
        info = self.repos(http).get(rid)
        if info is None:
            return None
        full = info["full"]
        if kind == "file":
            return self._file(http, rid, info, _path_of(m[3]), key)
        if not m[3].isdigit():
            return None
        if kind == "comment":
            return _comment(
                rid, _json(self._req(http, f"{self.base}/repos/{full}/issues/comments/{m[3]}")[2])
            )
        it = _json(self._req(http, f"{self.base}/repos/{full}/issues/{m[3]}")[2])
        if not isinstance(it, dict):
            raise SyncError("bad_answer")
        got = "pull" if isinstance(it.get("pull_request"), dict) else "issue"
        return conn.ItemText(
            f"{got}:{rid}:{m[3]}",
            f"repo:{rid}",
            got,
            it.get("title"),
            it.get("body") or "",
            it.get("html_url"),
            _login(it),
            _origin(it),
            it.get("updated_at"),
        )

    def _file(self, http, rid: int, info: dict, path: str | None, key: str):
        if not path or not self.max_files or not info["branch"]:
            return None
        _, _, raw = self._req(
            http,
            f"{self.base}/repos/{info['full']}/contents/"
            f"{quote(path, safe='/')}?ref={quote(info['branch'], safe='')}",
        )
        d = _json(raw)
        if (
            not isinstance(d, dict)
            or d.get("type") != "file"
            or d.get("encoding") != "base64"
            or not isinstance(d.get("content"), str)
            or not _is_md(path, d.get("size"), self.max_bytes)
        ):
            return None  # a directory, a submodule, a file now too big: not mirrored
        try:
            body = base64.b64decode(d["content"]).decode("utf-8", "replace")
        except ValueError, binascii.Error:
            raise SyncError("bad_answer") from None
        head = self._head(http, rid, info)
        heading = next((ln[2:].strip() for ln in body.splitlines() if ln.startswith("# ")), "")
        return conn.ItemText(
            key,
            f"repo:{rid}",
            "file",
            heading or path,
            body,
            d.get("html_url"),
            "",
            "member",
            head[1] if head else "",
        )

    # -- reconcile listing

    def keys(self, http, scope: str) -> list[str]:
        """Every key of the scope, or an error: a listing that does not finish deletes nothing."""
        m = SCOPE_RE.fullmatch(scope)
        if not m:
            raise NotFound
        rid = int(m[1])
        info = self._repo(http, rid)
        full, out = info["full"], set()
        for it in self._all(http, f"{self.base}/repos/{full}/issues?state=all", "none"):
            if (n := _int(it.get("number"))) is not None:
                out.add(
                    f"{'pull' if isinstance(it.get('pull_request'), dict) else 'issue'}:{rid}:{n}"
                )
        for it in self._all(http, f"{self.base}/repos/{full}/issues/comments", "none"):
            if (n := _int(it.get("id"))) is not None:
                out.add(f"comment:{rid}:{n}")
        if self.max_files and info["branch"] and (head := self._head(http, rid, info)):
            paths, cut = self._tree(http, info, head[0])
            if cut:
                raise SyncError("truncated")
            out |= {k for p in paths if (k := file_key(rid, p))}
        return sorted(out)

    # -- identities

    def identities(self, http) -> list[tuple[str, str, str]]:
        out: list[tuple[str, str, str]] = []
        for who in ("members", "outside_collaborators"):
            for u in self._all(http, f"{self.base}/orgs/{self.org}/{who}"):
                if (i := _int(u.get("id"))) is not None and isinstance(u.get("login"), str):
                    out.append((str(i), "login", u["login"]))
        for query, rows in ((_Q_EMAILS, _email_rows), (_Q_SAML, _saml_rows)):
            try:
                out += rows(self._graphql(http, query))
            except Denied, NotFound:
                continue  # this source is not open to this App: it grants less, never more
        return out

    def _graphql(self, http, query: str) -> list[dict]:
        """Every node of a paged GraphQL connection, or [] when GitHub answers with errors."""
        nodes, after = [], None
        for _ in range(MAX_PAGES):
            body = json.dumps({"query": query, "variables": {"org": self.org, "after": after}})
            _, _, raw = self._req(
                http,
                self.graphql,
                method="POST",
                body=body.encode(),
                headers={"Content-Type": "application/json"},
            )
            d = _json(raw)
            org = ((d.get("data") or {}).get("organization")) if isinstance(d, dict) else None
            if not isinstance(d, dict) or d.get("errors") or not isinstance(org, dict):
                return []
            conn_ = org.get("membersWithRole") or (org.get("samlIdentityProvider") or {}).get(
                "externalIdentities"
            )
            if not isinstance(conn_, dict) or not isinstance(conn_.get("nodes"), list):
                return []
            nodes += [n for n in conn_["nodes"] if isinstance(n, dict)]
            info = conn_.get("pageInfo") or {}
            if not info.get("hasNextPage"):
                return nodes
            after = info.get("endCursor")
            if not isinstance(after, str):
                return []
        raise SyncError("too_many_pages")


_Q_EMAILS = (
    "query($org:String!,$after:String){organization(login:$org){membersWithRole("
    "first:100,after:$after){pageInfo{hasNextPage endCursor} nodes{databaseId "
    "organizationVerifiedDomainEmails(login:$org)}}}}"
)
_Q_SAML = (
    "query($org:String!,$after:String){organization(login:$org){samlIdentityProvider{"
    "externalIdentities(first:100,after:$after){pageInfo{hasNextPage endCursor} nodes{"
    "samlIdentity{nameId emails{value}} user{databaseId}}}}}}"
)


def _email_rows(nodes: list[dict]):
    return [
        (str(i), "email", e)
        for n in nodes
        if (i := _int(n.get("databaseId"))) is not None
        for e in n.get("organizationVerifiedDomainEmails") or []
        if isinstance(e, str)
    ]


def _saml_rows(nodes: list[dict]):
    out = []
    for n in nodes:
        user, saml = n.get("user") or {}, n.get("samlIdentity") or {}
        if (i := _int(user.get("databaseId"))) is None:
            continue
        vals = [
            saml.get("nameId"),
            *[e.get("value") for e in saml.get("emails") or [] if isinstance(e, dict)],
        ]
        out += [(str(i), "idp", v) for v in vals if isinstance(v, str)]
    return out


def _login(it: dict) -> str:
    u = it.get("user")
    return u.get("login") if isinstance(u, dict) and isinstance(u.get("login"), str) else ""


def _origin(it: dict) -> str:
    return "member" if it.get("author_association") in MEMBER else "external"


def _comment(rid: int, it) -> conn.ItemText:
    if not isinstance(it, dict) or _int(it.get("id")) is None:
        raise SyncError("bad_answer")
    n = re.search(r"/issues/(\d{1,18})$", str(it.get("issue_url") or ""))
    return conn.ItemText(
        f"comment:{rid}:{it['id']}",
        f"repo:{rid}",
        "comment",
        f"Comment on #{n[1]}" if n else "Comment",
        it.get("body") or "",
        it.get("html_url"),
        _login(it),
        _origin(it),
        it.get("updated_at"),
    )


def _cursor(raw) -> dict:
    try:
        d = json.loads(raw) if raw else {}
    except ValueError:
        d = {}
    d = d if isinstance(d, dict) else {}
    return {
        "p": d["p"] if isinstance(d.get("p"), int) else 0,
        "r": d["r"] if isinstance(d.get("r"), dict) else {},
    }


conn.register("github", check, make)
