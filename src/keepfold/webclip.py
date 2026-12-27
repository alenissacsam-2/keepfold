"""A web page saved as a vault page. `clip(vault, urls)` fetches each address with
`webfetch.fetch`, cleans it with `webclean.clean` and writes it through `sources.run` as a `web`
source, so it gets the same secret redaction, quality gate, tombstone check, tier, dedupe and
vault write as every other import. `keepfold clip` (cli) and the opt-in `keepfold_clip`
tool (mcp_server, only with web.agent_fetch on) call it.

A page is `web-<title>`: `Source: Web · Date: <published, else today> · From: <canonical address>`,
then the facts and the clean Markdown. The dedupe key is the canonical address (not the text), so
`updates` can find the page again when the site changed it, and `keeps_edits` leaves a page the
owner edited alone. The canonical address (`canonical`) has no fragment, no user info, no tracking
or credential parameter, and no path segment or value that looks like a secret
(`/s/<secret>/`, a token, a UUID, an email; a path secret becomes a short hash, so two secret
links stay two addresses), so no secret lands in a `From:` line. The
page's own `<link rel=canonical>` is used only when it names the same site (host and port) as the
page really came from, and never on a host where each user has their own pages (lists.MULTI_TENANT:
medium.com, github.io), so one page cannot overwrite another one's clip.

Tier: the source default (or the last remembered choice), made private for one page when its
address or title is on the browse hard-drop or sensitive lists (browse.privacy). A `tier` given
is applied only when it is stricter. The page is untrusted text: `sources.scrub` redacts secrets
in it, webclean has already removed hidden text and links. The vault keeps ID numbers in full
(idmask only guards what goes to a cloud app), as for every import. A page that came over plain
http says so in its text and in the report.

A PDF (fetched with `pdf=True`, 20 MB) is parsed only by `more_sources._Parser`, the documents
import's child process, then saved the same way: same canonical address, tier, scrub and
tombstone checks; its key is its address, as for a page, so a changed PDF updates its page.
A parse timeout, an encrypted PDF or one with no text is a skip. Its text goes through
`webclean.plain` (no invisible character, tag, link or image), as inert as a cleaned page.
"""

from __future__ import annotations

import dataclasses
import hashlib
import re
import time
from datetime import UTC, date, datetime
from pathlib import Path, PurePosixPath
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit

from keepfold import importers, more_sources, sources, tombstone, webclean, webfetch
from keepfold.browse import lists, privacy
from keepfold.vault import Vault
from keepfold.webfetch import WebFetchError

LABEL = "Web"
NO_TEXT = "no readable text on the page"
TOO_BIG = "the page text is over 5 MB"
PDF_SKIPS = ("encrypted", "scanned or no text", "unreadable", "parse timed out")
# Tracking and credential names are dropped; any other parameter whose value looks secret keeps a
# short hash instead (`_hide`), so two pages that differ only there (`?t=1`, `?t=2`) stay two clips.
_TRACKING = frozenset({"fbclid", "gclid", "mc_cid", "mc_eid", "ref", "ref_src"})
_SECRET = lists.SECRET_KEYS | {"api_key", "sid", "sig", "signature"}
# a path segment after one of these names is a capability link's secret (`/s/<secret>/`)
_SECRET_AFTER = frozenset(
    {"s", "share", "shared", "invite", "token", "key", "reset", "verify", "confirm", "access"}
    | {"unsubscribe", "auth", "secret", "session", "magic", "password", "signed", "private"}
)
_HASHED = re.compile(r"~[0-9a-f]{8}")  # what `_hide` leaves, so canonical stays idempotent
_EMAIL = re.compile(r"[^@/\s]+@[^@/\s]+\.[^@/\s]+")  # not a `/@handle`
_UUID_OR_HEX = re.compile(r"[0-9a-fA-F-]{32,}")
_TOKEN = re.compile(r"[A-Za-z0-9_-]{20,}")
_SLUG_PART = re.compile(r"[A-Z]?[a-z]+|[A-Z]+|\d+")  # a word or a number: `Python-3-Release`
_DEFAULT_PORT = {"http": 80, "https": 443}
_UNTITLED = "keepfold untitled pdf"  # the stem `more_sources._doc_items` gives a PDF with no title
_parser = more_sources._Parser  # tests replace it


def _drops(name: str) -> bool:
    k = name.lower()
    return (
        k in _TRACKING
        or k in _SECRET
        or k.startswith(("utm_", "x-amz-"))
        or any(p in k for p in lists.SECRET_PARTS)
    )


def _looks_secret(text: str) -> bool:
    """An email, a UUID or hex run, or a long mixed-case token with digits (a Drive file id), not
    a readable slug of words and numbers."""
    slug = all(_SLUG_PART.fullmatch(w) for w in re.split(r"[-_]", text))
    mixed = bool(_TOKEN.fullmatch(text)) and any(c.isdigit() for c in text) and not slug
    return bool(
        _EMAIL.search(text)
        or _UUID_OR_HEX.fullmatch(text)
        or (mixed and any(c.isupper() for c in text))
    )


def _hide(segment: str) -> str:
    """A stable stand-in for a secret segment: two secret links stay two addresses."""
    return "~" + hashlib.sha256(segment.encode()).hexdigest()[:8]


def _safe_path(path: str) -> str:
    out, prev = [], ""
    for seg in path.split("/"):
        plain = unquote(seg)
        if not _HASHED.fullmatch(plain) and (prev in _SECRET_AFTER or _looks_secret(plain)):
            seg = _hide(plain)
        out.append(seg)
        prev = plain.lower()
    return "/".join(out)


def _safe_query(query: str) -> str:
    """`query` sorted, without tracking or credential names, a secret-looking value hashed."""
    pairs = parse_qsl(query, keep_blank_values=True)
    return urlencode(sorted((k, _safe_value(v)) for k, v in pairs if not _drops(k)))


def _safe_value(v: str) -> str:
    return _hide(v) if _looks_secret(v) and not _HASHED.fullmatch(v) else v


def canonical(url: str) -> str:
    """The address a clip is known by (see the module docstring); ValueError for anything that
    is not an http or https address with a site name. Idempotent."""
    url = url.strip()
    if not url or len(url) > webfetch.MAX_URL or any(c <= " " or c in "\\\x7f" for c in url):
        raise ValueError("not a web address")
    u = urlsplit(url)  # ValueError on a broken port or bracket
    host, port = (u.hostname or "").rstrip("."), u.port
    if u.scheme not in _DEFAULT_PORT or not host:
        raise ValueError("not a web address")
    if ":" in host:
        host = f"[{host}]"
    else:
        host = host.encode("idna").decode("ascii")  # UnicodeError is a ValueError
        while host.startswith("www.") and len(host) > 4:
            host = host[4:]
    if port and port != _DEFAULT_PORT[u.scheme]:
        host += f":{port}"
    query = _safe_query(u.query)
    # a page's own claim may hold `<`, so the path is quoted
    path = quote(_safe_path(u.path.rstrip("/")), safe=webfetch.PATH_SAFE)
    return f"{u.scheme}://{host}{path}" + (f"?{query}" if query else "")


def _origin(final: str, page_says: str) -> str:
    """The canonical address of the page fetched from `final`: the page's own claim only on
    the same site, and never on a multi-tenant host."""
    base = canonical(final)
    try:
        said = canonical(page_says)
    except ValueError:
        return base
    b, s = urlsplit(base), urlsplit(said)
    if s.netloc == b.netloc and not privacy.in_domains(b.hostname or "", lists.MULTI_TENANT):
        return said
    return base


def _day(published: str) -> str:
    today = datetime.now(UTC).date()
    try:
        d = date.fromisoformat(published[:10])
    except ValueError:
        return today.isoformat()
    return min(d, today).isoformat()


def _private(typed: str, final: str, title: str) -> bool:
    """On the browse hard-drop lists (sign-in, payment, a secret in the address) or the
    sensitive categories: the page is kept private."""
    if any(privacy.drop_reason(u) for u in (typed, final) if u):
        return True
    u = urlsplit(final)
    return privacy.category(u.hostname or "", u.path, title)[0] is not None


def _pdf_item(page, parse):
    """A fetched PDF as an Item (or a skip reason), read by the documents import's own code in
    its child process (`parse`, never this process). Title: the PDF's, else the file name in the
    address, else the host. The caller sets the key (the address)."""
    data = page.data
    name = _UNTITLED + ".pdf"
    got = next(
        more_sources._doc_items(
            Path(name), [(name, len(data), time.time(), lambda: data)], (), parse
        )
    )
    if isinstance(got, str):
        return got
    u = urlsplit(page.url)
    stem = PurePosixPath(unquote(u.path)).stem
    title = (stem or u.hostname or "") if got.title == _UNTITLED else got.title
    return sources.Item(title, got.date, got.text, "")


def _typed_address(url) -> str:
    """The canonical form of an address as typed, or "" when it is not a usable address."""
    try:
        return canonical(url) if isinstance(url, str) else ""
    except ValueError:
        return ""


def _fetch_clean(url):
    """(page, cleaned) for one address, cleaned None for a PDF; or the skip reason."""
    try:
        page = webfetch.fetch(url, pdf=True)
        c = None if page.data else webclean.clean(page.text, page.url)
    except WebFetchError as e:
        return str(e)
    except webclean.PageTooLarge:
        return TOO_BIG
    return page, c


def _with_notice(page, text: str, stats: dict) -> str:
    """The text with a plain-http note when the page came over http (counted in `stats`)."""
    if page.notice:
        stats["http"] += 1
        text += f"\n\nNote: {page.notice}"
    return text


def _save_page(page, c, typed: str, tomb, stats: dict):
    """The item for an HTML page, or a skip reason, or FORGOTTEN."""
    if c.unreadable:
        return NO_TEXT
    origin = _origin(page.url, c.canonical)
    host = urlsplit(origin).hostname or ""
    if tomb and tomb.host(host):  # a forgotten site's page is never kept
        return sources.FORGOTTEN
    text = _with_notice(page, c.markdown.strip(), stats)
    title = c.title or host
    private = _private(typed, page.url, title)
    return sources.Item(
        title,
        _day(c.published),
        text,
        origin,
        private=private,
        key=f"web {origin}",
        summary=c.description,
    )


def _save_pdf(page, typed: str, parse, tomb, stats: dict):
    """The item for a PDF (its text is parsed in the child process), or a skip reason."""
    got = _pdf_item(page, parse)
    if isinstance(got, str):
        return got
    origin = _origin(page.url, "")
    host = urlsplit(origin).hostname or ""
    if tomb and tomb.host(host):  # a forgotten site's PDF is never kept either
        return sources.FORGOTTEN
    text = _with_notice(page, webclean.plain(got.text).strip(), stats)
    title = got.title or host
    private = _private(typed, page.url, title)
    return dataclasses.replace(
        got, title=title, text=text, origin=origin, private=private, key=f"web {origin}"
    )


def _save_one(url, typed: str, parse, tomb, stats: dict):
    """What one address yields: its item, a skip reason, or FORGOTTEN."""
    if typed and tomb and tomb.host(urlsplit(typed).hostname):
        return sources.FORGOTTEN  # before the fetch: a forgotten site is never visited
    read = _fetch_clean(url)
    if isinstance(read, str):
        return read
    page, c = read
    if c is None:
        return _save_pdf(page, typed, parse, tomb, stats)
    return _save_page(page, c, typed, tomb, stats)


def source(urls, stats: dict | None = None) -> sources.Source:
    """One page per address in `urls`. A page that cannot be saved is a skip reason, never an
    error. `stats["http"]` counts the pages that came over plain http."""
    stats = stats if stats is not None else {}
    stats.setdefault("http", 0)

    def items():
        parse = _parser()
        try:
            yield from pages(parse)
        finally:
            parse.close()

    def pages(parse):
        tomb = tombstone.load(src.vault)
        seen = set()
        for url in urls:
            typed = _typed_address(url)
            if typed and typed in seen:  # the same address twice in one run is fetched once
                continue
            seen.add(typed)
            yield _save_one(url, typed, parse, tomb, stats)

    def made(vault, it, nid, hidden, r):  # a page written or rewritten, never in a dry run
        stats.setdefault("ids", []).append(nid)

    src = sources.Source(
        "web",
        LABEL,
        "file",
        items,
        prefix="web",
        skips=(NO_TEXT, TOO_BIG, *PDF_SKIPS),
        updates=True,
        keeps_edits=True,
        made=made,
    )
    return src


def clip(vault: Vault, urls, *, tier: str | None = None, dry_run: bool = False) -> dict:
    """Save each address in `urls` as a page. The `sources.run` report plus `http` (pages that
    came over plain http). `tier` ("private", "normal" or "skip") counts only when it is
    stricter than the source's tier. A dry run still fetches (it must, to count) and writes
    nothing."""
    stats: dict = {}
    src = source(urls, stats)
    picked, _ = sources.pick_tier(vault, src, save=False)
    given = sources.tier(tier) if tier is not None else picked
    r = sources.run(vault, src, max(picked, given, key=sources._STRICT.index), dry_run)
    r["http"] = stats["http"]
    r["ids"] = stats.get("ids", [])  # the pages written or rewritten
    return r


def report_line(r: dict) -> str:
    n = r.get("http", 0)
    return importers.report_line(LABEL, r) + (
        f". {n:,} page{'s' * (n != 1)} came over plain http, without encryption." if n else ""
    )
