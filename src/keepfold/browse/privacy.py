"""The browse privacy filter, as pure functions.

It runs first, before anything is kept: a record it drops is never stored anywhere. Order:
hard drop (scheme, local hosts, sign-in, payment and bank pages, secret-carrying URLs), URL
scrubbing (no query or fragment but a search term or a YouTube `v=`), the user's lists, then
the sensitive categories (`browse.skip_categories` drops; one not in `browse.cloud_categories`
stays on the private pages; by default adult is skipped and every other category kept private).
`filter_record` is the whole filter.

In: a URL, a title and (for a video) its channel, with the user's `Settings`. Out: a `Kept`
record, or None when it must not be stored. Nothing here touches the vault; `load_settings` is
the only function that reads config.
"""

from __future__ import annotations

import contextlib
import hashlib
import ipaddress
import re
import unicodedata
from dataclasses import dataclass, replace
from typing import NamedTuple
from urllib.parse import parse_qsl, quote, unquote, urlsplit

from keepfold.browse import lists
from keepfold.vault import secret_pattern

HOST_RE = re.compile(r"^[a-z0-9.-]+$")
_WORD = re.compile(r"[a-z0-9]+")
_HYPHENED = re.compile(r"[^\W_]+(?:-[^\W_]+)+")
_NOTIFY = re.compile(r"^\(\d+\+?\)\s*")  # "(3) Title": an unread-count prefix
TITLE_MAX, TERM_MAX = 300, 200
ADULT = ("skip", "private")
SENSITIVE = ("private", "skip")


@dataclass(frozen=True)
class Settings:
    """`browse:` in ~/.keepfold/config.yaml. adult: skip|private (code default skip);
    sensitive: private|skip; deny/allow/private: domain lists (a domain covers subdomains);
    visible_to_claude: write the public pages, journal lines and touches (code default False:
    only private pages, so nothing from browsing reaches Claude)."""

    adult: str = "skip"
    sensitive: str = "private"
    deny: tuple[str, ...] = ()
    allow: tuple[str, ...] = ()
    private: tuple[str, ...] = ()
    visible_to_claude: bool = False
    browsers: tuple[str, ...] = ()  # `browsers:` which browsers to read; empty = every one found
    # categories (lists.CATEGORIES) kept only under browse/private/, never shown to Claude
    hidden_from_claude: tuple[str, ...] = lists.CATEGORIES
    # never saved at all; None: from the legacy adult/sensitive "skip" (adult by default)
    skip_categories: tuple[str, ...] | None = None
    private_mcp: bool = False  # allow `keepfold mcp --private` (local models only)
    cloud_processing: bool = False  # a cloud model may process cloud-audience browsing
    skip_profiles: tuple[str, ...] = ()  # source keys unticked in the app: no automatic import

    def __post_init__(self):
        if self.skip_categories is None:
            object.__setattr__(
                self,
                "skip_categories",
                tuple(
                    c
                    for c in lists.CATEGORIES
                    if (self.adult if c == "adult" else self.sensitive) == "skip"
                ),
            )


def _as_list(value) -> list | None:
    """A config value as a list: a string is one item; None when it is neither."""
    if isinstance(value, str):
        return [value]
    return value if isinstance(value, list) else None


def _names(items) -> set[str]:
    """The non-empty items as stripped lower-case strings."""
    return {str(x).strip().lower() for x in items if str(x).strip()}


def _domain_list(browse: dict, key: str) -> tuple[str, ...]:
    """A sorted tuple of the domains listed under `key` (hosts are stored as punycode)."""
    domains = {n.lstrip(".") for n in _names(_as_list(browse.get(key) or []) or [])}
    return tuple(sorted({_ascii_host(d) or d for d in domains}))


def _category_list(browse: dict, key: str) -> tuple[str, ...] | None:
    """The known categories listed under `key`, in the order of lists.CATEGORIES; None when the
    key is absent or not a list."""
    items = _as_list(browse.get(key))
    if items is None:
        return None
    listed = {str(x).strip().lower() for x in items}
    return tuple(c for c in lists.CATEGORIES if c in listed)


def _hidden_categories(browse: dict) -> tuple[str, ...]:
    """The categories kept out of Claude's sight. The cloud allowlist is stored, so a category
    added later is local; a config from before it (`hidden_from_claude`) counts every category
    it could not know of as hidden."""
    cloud = _category_list(browse, "cloud_categories")
    if cloud is not None:
        return tuple(c for c in lists.CATEGORIES if c not in cloud)
    legacy = _category_list(browse, "hidden_from_claude")
    if legacy is None:
        return lists.CATEGORIES
    return tuple(c for c in lists.CATEGORIES if c in legacy or c not in lists.CATEGORIES_V1)


def _choice(browse: dict, key: str, allowed: tuple[str, ...], default: str) -> str:
    """The value under `key` when it is one of `allowed`, else `default`."""
    return browse[key] if browse.get(key) in allowed else default


def load_settings(config: dict | None = None) -> Settings:
    """Settings from a config dict (default: ~/.keepfold/config.yaml); bad values fall back."""
    if config is None:
        from keepfold.taint import config as read

        config = read()
    browse = config.get("browse") if isinstance(config, dict) else None
    browse = browse if isinstance(browse, dict) else {}
    profiles = browse.get("skip_profiles")
    return Settings(
        adult=_choice(browse, "adult", ADULT, "skip"),
        hidden_from_claude=_hidden_categories(browse),
        skip_categories=_category_list(browse, "skip_categories"),
        private_mcp=browse.get("private_mcp") is True,
        cloud_processing=browse.get("cloud_processing") is True,
        sensitive=_choice(browse, "sensitive", SENSITIVE, "private"),
        deny=_domain_list(browse, "deny_domains"),
        allow=_domain_list(browse, "allow_domains"),
        private=_domain_list(browse, "private_domains"),
        visible_to_claude=browse.get("visible_to_claude") is True,
        skip_profiles=tuple(sorted({x for x in profiles if isinstance(x, str)}))
        if isinstance(profiles, list)
        else (),
        browsers=tuple(sorted(_names(_as_list(browse.get("browsers")) or []))),
    )


@dataclass(frozen=True)
class Kept:
    """A record that passed the filter. `url` is scrubbed; `title` is still untrusted text
    (escape it when rendering); `category` is one of lists.CATEGORIES or None;
    `maybe` marks a category from a soft word only; it is private all the same."""

    url: str
    title: str
    host: str
    category: str | None = None
    private: bool = False
    search: str | None = None  # the kept search term
    engine: str | None = None
    video: str | None = None  # a YouTube video id
    maybe: bool = False
    # kept local because its text has no local-model verdict yet (a local model is set up)
    local: bool = False


def in_domains(host: str, domains) -> bool:
    """Is `host` one of `domains` or a subdomain of one?"""
    return any(host == d or host.endswith("." + d) for d in domains)


def _local(host: str) -> bool:
    """A host that is not on the public internet: localhost, a local-network name or address."""
    if host == "localhost" or host.endswith(
        (".localhost", ".local", ".internal", ".lan", ".corp", ".home", ".intranet")
    ):
        return True
    try:
        ip = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return "." not in host  # an intranet single-label host
    # ::ffff:192.168.1.5 is 192.168.1.5 (Python before 3.12.4 judges mapped addresses apart)
    ip = getattr(ip, "ipv4_mapped", None) or ip
    return not ip.is_global  # private, loopback, link-local, CGNAT 100.64/10, reserved...


def _heads(parts) -> set[str]:
    """Per part (a path segment or host label): its first word, and its first two joined
    ("sign-in" -> signin), so "/how-oauth-works" is not a sign-in page but "/oauth/x" is."""
    out = set()
    for p in parts:
        w = _WORD.findall(p.lower())
        if w:
            out.add(w[0])
            if len(w) > 1:
                out.add(w[0] + w[1])
    return out


def _all_words(parts) -> set[str]:
    """Every word of every part."""
    return {w for p in parts for w in _WORD.findall(p.lower())}


def _secret_query(query: str) -> bool:
    """Does a query string carry a key that names a secret (token, password, api key ...)?"""
    for k, _ in parse_qsl(query, keep_blank_values=True):
        k = k.lower()
        if k in lists.SECRET_KEYS or any(p in k for p in lists.SECRET_PARTS):
            return True
    return False


def _ascii_host(host: str) -> str | None:
    """An IDN host as punycode ("bücher.de" -> "xn--bcher-kva.de"), or None when it has no
    valid IDNA form."""
    if host.isascii():
        return host
    try:
        return host.encode("idna").decode("ascii")
    except UnicodeError:
        return None


def _shape_reason(parts, host: str | None) -> str | None:
    """The hard drops that need no word lists: not http(s), no valid host, a password in the
    URL, or a local host."""
    if parts.scheme.lower() not in ("http", "https"):
        return "scheme"
    if not host or not HOST_RE.match(host):
        return "scheme"
    if parts.username or parts.password:
        return "secret"
    if _local(host):
        return "local"
    return None


def _page_reason(parts, host: str) -> str | None:
    """The hard drops that read a host and its path words: sign-in, payment and bank pages, and
    secrets carried in the query or fragment."""
    segments = [unquote(p) for p in parts.path.split("/")] + host.split(".")
    words, heads = _all_words(segments), _heads(segments)  # heads also join "sign_in" -> signin
    if in_domains(host, lists.AUTH_HOSTS) or (words | heads) & lists.AUTH_WORDS:
        return "sign-in"
    if (
        in_domains(host, lists.PAY_HOSTS)
        or in_domains(host, lists.BANK_HOSTS)
        or heads & lists.PAY_WORDS
        or words & lists.BANK_WORDS
        or any(lists.BANK_LABEL in label for label in host.split("."))
    ):
        return "payment"
    if _secret_query(parts.query) or _secret_query(parts.fragment):
        return "secret"
    return None


def drop_reason(url: str) -> str | None:
    """Why `url` is dropped outright (scheme, secret, local, sign-in, payment), or None."""
    try:
        parts = urlsplit(url.strip())
        host = _ascii_host((parts.hostname or "").rstrip("."))
        _ = parts.port  # raises on a garbage port
    except ValueError:
        return "scheme"
    return _shape_reason(parts, host) or _page_reason(parts, host)


class _Engine(NamedTuple):
    """A search page: its name, the query key that holds the term, and the path it lives at."""

    name: str
    key: str
    path: str = ""
    exact: bool = True  # False: any path that starts with `path`

    def serves(self, path: str) -> bool:
        """Does `path` belong to this engine's search page?"""
        return path == self.path if self.exact else path.startswith(self.path)


_ENGINES = {  # host without "www." or "m."
    "bing.com": _Engine("bing", "q", "/search"),
    "duckduckgo.com": _Engine("duckduckgo", "q", exact=False),
    "html.duckduckgo.com": _Engine("duckduckgo", "q", exact=False),
    "search.brave.com": _Engine("brave", "q", "/search", exact=False),
    "youtube.com": _Engine("youtube", "search_query", "/results"),
    "perplexity.ai": _Engine("perplexity", "q", "/search", exact=False),
    "github.com": _Engine("github", "q", "/search"),
}
# country domains: google.com, google.co.uk, amazon.in, amazon.co.uk ...
_ENGINE_FAMILIES = (
    (re.compile(r"google(\.[a-z]{2,3}){1,2}"), _Engine("google", "q", "/search")),
    (re.compile(r"amazon(\.[a-z]{2,3}){1,2}"), _Engine("amazon", "k", "/s")),
)


def _bare_host(host: str) -> str:
    """`host` without a leading "www." or "m."."""
    return host.removeprefix("www.").removeprefix("m.")


def _engine(host: str, path: str) -> tuple[str, str] | None:
    """(engine, query key) of a known search page, or None."""
    bare = _bare_host(host)
    engine = _ENGINES.get(bare) or next(
        (e for rx, e in _ENGINE_FAMILIES if rx.fullmatch(bare)), None
    )
    return (engine.name, engine.key) if engine and engine.serves(path) else None


def scrub(url: str) -> tuple[str, str | None, str | None, str | None]:
    """(url without query or fragment, search term, engine, YouTube id). Only a known
    engine's search term and a YouTube watch `v=` survive, as the only query parameter."""
    parts = urlsplit(url.strip())
    host = (parts.hostname or "").rstrip(".")
    host = _ascii_host(host) or host
    path = parts.path or "/"
    base = f"{parts.scheme.lower()}://{host}{quote(path, safe='/%:@-._~!$&()*+,;=')}"
    query = dict(parse_qsl(parts.query))
    if engine := _engine(host, path):
        name, key = engine
        term = " ".join(query.get(key, "").split())[:TERM_MAX]
        if term:
            return f"{base}?{key}={quote(term)}", term, name, None
        return base, None, None, None
    bare = _bare_host(host)
    video = None
    if bare == "youtube.com" and path == "/watch":
        video = query.get("v")
    elif bare == "youtu.be":
        video = path.strip("/").split("/")[0]
    if video and re.fullmatch(r"[A-Za-z0-9_-]{6,20}", video):
        return f"https://www.youtube.com/watch?v={video}", None, None, video
    return base, None, None, None


def _tokens(s: str) -> list[str]:
    """Words of any script: letters, digits and combining marks (Devanagari vowel signs)."""
    return "".join(
        c if c.isalnum() or unicodedata.category(c)[0] == "M" else " " for c in s
    ).split()


def _leet(token: str) -> str:
    """A token with leetspeak digits and symbols mapped to letters (a lone character always)."""
    letters = any(c.isalpha() for c in token)
    return token.translate(lists.LEET) if letters or len(token) == 1 else token


def _joined(tokens: list[str]) -> list[str]:
    """Runs of single characters joined ("p o r n", "p.o.r.n" -> porn), leetspeak mapped."""
    out, run = [], []
    for t in [*tokens, "  "]:
        if len(t) == 1:
            run.append(t)
            continue
        if len(run) > 1:
            out.append("".join(run).translate(lists.LEET))
        run = []
    return out


def _norm(*texts: str) -> tuple[set[str], str]:
    """(words, the words joined by spaces) for matching: NFKC, casefold, zero-width and soft
    hyphens dropped, Cyrillic/Greek look-alikes and leetspeak mapped, single letters joined.
    The words before the look-alike and leetspeak mapping stay in the set too."""
    s = unicodedata.normalize("NFKC", " ".join(t for t in texts if t)).casefold()
    s = re.sub(r"\bstd\s*::", " ", s.translate(lists.CONFUSABLES))  # C++, not health
    raw = _tokens(s)
    mapped = [_leet(t) for t in _tokens(re.sub(r"[@$]", lambda m: "a" if m[0] == "@" else "s", s))]
    words = set(raw) | set(mapped) | set(_joined(raw)) | set(_HYPHENED.findall(s))
    return words, " " + " ".join(mapped) + " "


def _words(*texts: str) -> set[str]:
    """The matching words of `texts` (see `_norm`)."""
    return _norm(*texts)[0]


def _listed_host(host: str) -> str | None:
    """The category whose built-in domain list holds `host`."""
    return next((c for c in lists.CATEGORIES if in_domains(host, lists.CATEGORY_HOSTS[c])), None)


def _is_adult_host(host: str) -> bool:
    """An adult TLD, or a host label starting with an adult brand ("xvideos2.com")."""
    labels = host.split(".")
    return labels[-1] in lists.ADULT_TLDS or any(
        label.startswith(lists.ADULT_BRANDS) for label in labels
    )


def _soft_category(words: set[str], text: str) -> tuple[str | None, bool]:
    """(category, True) for the first listed word, phrase or stem found in the normalised words
    and text, else (None, False)."""
    for c in lists.CATEGORIES:
        if words & lists.CATEGORY_WORDS[c]:
            return c, True
    for c in lists.CATEGORIES:
        if any(f" {p} " in text for p in lists.PHRASES.get(c, ())):
            return c, True
    for c in lists.STEM_ORDER:
        if any(w.startswith(lists.STEMS[c]) for w in words):
            return c, True
    return None, False


def category(
    host: str, path: str, title: str, term: str | None = None, channel: str = ""
) -> tuple[str | None, bool]:
    """(category or None, maybe). A built-in domain, an adult TLD, a host label starting
    with an adult brand ("xvideos2.com"), a STRONG word or a word starting with a STRONG_STEMS
    stem is sure; any other listed word, phrase or stem in the title, search term, channel or
    URL words (normalised, see `_norm`) is a maybe."""
    if listed := _listed_host(host):
        return listed, False
    # an IDN host is matched in its own script, not as punycode
    with contextlib.suppress(UnicodeError):
        host = host.encode("ascii").decode("idna") if "xn--" in host else host
    if _is_adult_host(host):
        return "adult", False
    words, text = _norm(
        title, term or "", channel, host.replace(".", " "), unquote(path).replace("/", " ")
    )
    if words & lists.STRONG or any(w.startswith(lists.STRONG_STEMS) for w in words):
        return "adult", False
    return _soft_category(words, text)


def text_key(text: str) -> str:
    """The key a local-model verdict on `text` is cached under: a hash, never the text."""
    return hashlib.sha256(" ".join(text.casefold().split()).encode("utf-8")).hexdigest()[:16]


def clean_title(title: str) -> str:
    """A page title on one line, without an unread-count prefix, cut to TITLE_MAX."""
    one_line = " ".join(str(title or "").split())
    return _NOTIFY.sub("", one_line)[:TITLE_MAX]


def judge(url: str, title: str, *, settings: Settings, channel: str = "") -> Kept | None:
    """The hard drops, the user's lists and the category, before the category's skip/private
    action (`apply`). None: dropped by a hard rule, a secret, a bank title or the user's lists.
    `channel` (a video's, from the old extension's inbox) counts for the secret and category
    checks."""
    if drop_reason(url):
        return None
    title = clean_title(title)
    if any(phrase in title.casefold() for phrase in lists.BANK_TITLES):
        return None
    clean, term, engine, video = scrub(url)
    # checked decoded, after the scrub: "q=api_key%3D..." hides from a check on the raw URL
    if any(secret_pattern(text) for text in (url, unquote(url), title, term or "", channel)):
        return None
    clean_parts = urlsplit(clean)
    host = clean_parts.hostname or ""
    if in_domains(host, settings.deny) or (settings.allow and not in_domains(host, settings.allow)):
        return None
    if in_domains(host, lists.WEBMAIL_HOSTS):  # the site name only, never the subject
        return Kept(f"https://{host}/", host, host, private=in_domains(host, settings.private))
    if video:
        title = re.sub(r"\s+-\s+YouTube$", "", title)
    found, maybe = category(host, clean_parts.path, title, term, channel)
    return Kept(
        clean, title, host, found, in_domains(host, settings.private), term, engine, video, maybe
    )


def audience(category: str | None, settings: Settings) -> str:
    """Who may read and process a category: "skip" (never stored), "local" (local models only)
    or "cloud". A "maybe" counts as its category; None (uncategorised) follows
    visible_to_claude."""
    if category in settings.skip_categories:
        return "skip"
    if category in settings.hidden_from_claude or not settings.visible_to_claude:
        return "local"
    return "cloud"


def apply(kept: Kept | None, *, settings: Settings) -> Kept | None:
    """The category's action (a "maybe" counts as its category): a category in
    settings.skip_categories drops the record; one in settings.hidden_from_claude keeps it for
    the private pages only; any other stays as it is (a private_domains host stays private)."""
    if kept is None or kept.category is None:
        return kept
    if audience(kept.category, settings) == "skip":
        return None
    return replace(kept, private=True) if kept.category in settings.hidden_from_claude else kept


def filter_record(url: str, title: str, *, settings: Settings, channel: str = "") -> Kept | None:
    """The whole filter for one record (a "maybe" category counts as the category): the
    scrubbed record, or None when it must not be stored at all."""
    return apply(judge(url, title, settings=settings, channel=channel), settings=settings)
