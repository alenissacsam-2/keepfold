"""W4: turn one HTML page into clean, safe Markdown. Standard library only, no I/O.

The page is untrusted. What a reader cannot see (hidden nodes, text the colour of its inline
background, comments, scripts, zero-width and bidi characters) is removed before any Markdown is
written. A stylesheet rule that hides a class is not read, only inline styles. Images
are dropped and links become their text, so no URL reaches the output. Text is
escaped so it can never become a tag or a link. The walk is iterative: a page
nested 10,000 deep cannot overflow the stack.

Known limit: the standard library parser is the bottleneck. A 1 MB article-shaped page
takes about 0.3 to 0.45 s, but a tag-dense 1 MB page (one tag per 17 bytes) takes about
1.5 to 2.2 s, of which about 0.9 s is html.parser alone. Pages over 5 MB are refused.
"""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

MAX_CHARS = 5 * 1024 * 1024
_MAX_CTX = 16  # list, item and quote levels shown; deeper ones are flattened
_LD_CAP = 200_000
_MIN_WORDS = 20
_COOKIE_MAX_WORDS = 150


class PageTooLarge(ValueError):
    """The page text is over 5 MB."""


@dataclass
class Clean:
    markdown: str = ""
    title: str = ""
    description: str = ""
    canonical: str = ""
    published: str = ""
    lang: str = ""
    words: int = 0
    unreadable: bool = False


_SKIP = frozenset(
    "script style noscript template form iframe object embed svg canvas head title".split()
)
_VOID = frozenset("area base br col embed hr img input link meta param source track wbr".split())
_CHROME = frozenset(("nav", "footer", "aside"))
_HEADS = {f"h{i}": i for i in range(1, 7)}
_BLOCK = frozenset(
    "p div section article main header footer nav aside ul ol li dl dt dd table thead tbody tfoot "
    "tr td th caption blockquote pre figure figcaption hr address details summary fieldset legend "
    "body html center form h1 h2 h3 h4 h5 h6".split()
)
_P_CLOSERS = frozenset(
    "p div ul ol li dl dt dd table pre blockquote section article aside header footer nav main "
    "h1 h2 h3 h4 h5 h6 hr form fieldset figure details".split()
)
_DESCEND = frozenset(("div", "section", "article", "main", "body", "html", "center", "#doc"))

# CSS that hides text from a reader. Comments are removed first; "max-height:0" is not matched.
_HID = re.compile(
    r"(?:^|;)\s*(?:display\s*:\s*none"
    r"|visibility\s*:\s*(?:hidden|collapse)"
    r"|(?:font-size|opacity|width|height)\s*:\s*0(?:\.0+)?[a-z%]*\s*(?:!\s*important\s*)?(?:;|$)"
    r"|(?:left|right|top|bottom|text-indent|margin-left|margin-top)\s*:\s*-\s*\d{3,}"
    r"|color\s*:\s*(?:transparent|(?:(?:rgb|hsl)a\([^)]*,|(?:rgb|hsl)a?\([^)]*/)\s*0(?:\.0+)?%?\s*\)))",
    re.IGNORECASE,
)
_CSSC = re.compile(r"/\*.*?\*/", re.DOTALL)
_COLOUR = re.compile(r"#[0-9a-f]{3,8}\b|(?:rgb|hsl)a?\([^)]*\)|\b(?:white|black)\b", re.IGNORECASE)
_WHITE = re.compile(
    r"white|#f{3}|#f{6}|#f{4}|#f{8}|rgba?\(255,255,255(?:,1(?:\.0+)?)?\)|"
    r"hsla?\(\d+,\d+%,100%(?:,1(?:\.0+)?)?\)"
)


def _ink(v: str) -> str:
    """A CSS colour made comparable: lower case, no spaces, and white in one spelling."""
    v = re.sub(r"\s+", "", v.lower())
    return "w" if _WHITE.fullmatch(v) else v


def _camouflaged(style: str, bg: str | None) -> tuple[bool, str | None]:
    """(is the text the colour of its background, the background below this element). `bg` is
    the nearest inline background above, None when no ancestor sets one: the page is taken to be
    white, so white text with no background is hidden too (shortcut: a stylesheet or a dark
    image behind it is not seen, so white text on a dark hero set by a class is dropped as well)."""
    css = {}
    for d in _CSSC.sub("", style).split(";"):
        k, _, v = d.partition(":")
        css[k.strip().lower()] = v.strip().lower()
    b = (
        css.get("background-color") or css.get("background") or css.get("background-image")
    )  # white text on an inline hero image is kept
    if b and (m := _COLOUR.search(b)):
        bg = _ink(m[0])
    elif b and not re.search(r"transparent|none|inherit|initial", b):
        bg = "image"  # an image or gradient: unknown, so the text is kept
    c = css.get("color")
    return bool(c and (m := _COLOUR.search(c)) and _ink(m[0]) == (bg or "w")), bg


_INVIS = re.compile("[​‎‏‪-‮⁠-⁤⁦-⁩﻿؜᠎\U000e0000-\U000e007f\x00-\x08\x0e-\x1f\x7f]")
_ZW = re.compile("[‌‍]+")
_WS = re.compile(r"[^\S\n]+")
_ESC = str.maketrans(
    {
        "<": "&lt;",
        ">": "&gt;",
        "[": "\\[",
        "]": "\\]",
        "`": "\\`",
        "\n": " ",
        "\r": " ",
    }  # only <br> breaks a line
)
_LEAD1 = re.compile(r"^([#+\-*])(?=\s|$)")
_LEAD2 = re.compile(r"^(\d+)([.)])(?=\s|$)")
_LEAD3 = re.compile(r"^(?=([-=*_])\1{2,}\s*$)")
# last line of defence on the whole output: no script tag, no script-scheme text
_NEUT = re.compile(r"<(?=/?\s*script)|\b(javascript|vbscript|data):(?=\S)", re.IGNORECASE)
_LANG = re.compile(r"^[A-Za-z]{2,3}(?:[-_][A-Za-z0-9]{2,8})*$")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}(?:[T ][0-9:.,+\-Zz ]{0,40})?")
_CODELANG = re.compile(r"(?:^|\s)(?:language|lang)-([\w+#.\-]{1,30})")
_CJK = re.compile("[㐀-䶿一-鿿぀-ヿ가-힯]")
_WORD = re.compile(r"\S*[^\W_]\S*")
_COOKIE = ("cookie", "consent", "accept", "reject", "preferences", "privacy")


_LEADCH = frozenset("#+-*=_0123456789")


def _lead(x: str) -> str:
    return _LEAD3.sub("\\\\", _LEAD2.sub(r"\1\\\2", _LEAD1.sub(r"\\\1", x)))


def _neutral(s: str) -> str:
    return _NEUT.sub(lambda m: "&lt;" if m.group() == "<" else m.group(1) + "&#58;", s)


def _zw(m: re.Match) -> str:
    s, i, j = m.string, m.start(), m.end()
    if j - i > 1 or i == 0:
        return ""  # runs and a joiner at the start go
    a = s[i - 1]
    if unicodedata.name(a, "").endswith("VIRAMA"):
        return m.group()  # old-style chillu (n, virama, ZWJ) needs it even at a word end
    if j == len(s):
        return ""
    # Otherwise kept only between non-ASCII letters or marks (Persian); ASCII could hide a word.
    ok = lambda c: not c.isascii() and (c.isalpha() or unicodedata.category(c)[0] == "M")  # noqa: E731
    return m.group() if ok(a) and ok(s[j]) else ""


def _clean(s: str) -> str:
    if s.isascii():
        return s if s.isprintable() else _INVIS.sub("", s)
    return _ZW.sub(_zw, _INVIS.sub("", s))


def plain(s: str) -> str:
    """Text that has no markup of its own (a PDF's) made as inert as a cleaned page: invisible
    characters gone, `<`, `[`, `]` and backticks escaped (no tag, link or image), script schemes
    defused. Lines stay lines."""
    return "\n".join(_neutral(_clean(x).translate(_ESC)) for x in s.split("\n"))


def _line(s: str, cap: int) -> str:
    return _neutral(" ".join(_clean(s).split()))[:cap]


class _N:
    __slots__ = (
        "tag",
        "a",
        "parent",
        "kids",
        "tl",
        "ll",
        "skip",
        "inlink",
        "inart",
        "hh",
        "ht",
        "pushed",
        "bg",
    )

    def __init__(self, tag, a, parent):
        self.tag, self.a, self.parent = tag, a, parent
        self.kids: list = []
        self.tl = self.ll = 0
        self.hh = self.ht = self.pushed = False
        if parent is None:
            self.skip = self.inlink = self.inart = False
            self.bg = None
        else:
            self.bg = parent.bg  # the nearest inline background above (`_camouflaged`)
            self.skip = parent.skip or tag in _SKIP
            self.inlink = parent.inlink or tag == "a"
            self.inart = parent.inart or parent.tag == "article"


class _Parser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = self.cur = _N("#doc", None, None)
        self.nodes = [self.root]
        self.open: dict[str, int] = {}
        self.meta: dict[str, str] = {}
        self.lang = self.canon = self.time = ""
        self.title_node = None
        self.ld: list[_N] = []

    def _pop(self):
        n = self.cur
        self.cur = n.parent
        self.open[n.tag] -= 1

    def _up_to(self, tag, limit, stops):
        """Close the nearest open `tag` within `limit` entries, not crossing `stops`."""
        if not self.open.get(tag):
            return
        n, depth = self.cur, 0
        while n is not None and depth < limit:
            if n.tag == tag:
                while self.cur is not n.parent:
                    self._pop()
                return
            if n.tag in stops:
                return
            n, depth = n.parent, depth + 1

    def handle_starttag(self, tag, attrs):
        a = dict(attrs) if attrs else {}
        if tag == "meta":
            k = (a.get("property") or a.get("name") or a.get("itemprop") or "").strip().lower()
            if k and a.get("content") and k not in self.meta:
                self.meta[k] = a["content"]
            return
        if tag == "link":
            if not self.canon and "canonical" in (a.get("rel") or "").lower().split():
                self.canon = a.get("href") or ""
            return
        if tag == "img":
            return
        if tag == "html":
            self.lang = self.lang or (a.get("lang") or "")
        elif tag == "li":
            self._up_to("li", 6, ("ul", "ol"))
        elif tag in ("dt", "dd"):
            self._up_to("dt", 4, ("dl",))
            self._up_to("dd", 4, ("dl",))
        elif tag == "tr":
            self._up_to("td", 3, ("table",))
            self._up_to("th", 3, ("table",))
            self._up_to("tr", 4, ("table",))
        elif tag in ("td", "th"):
            self._up_to("td", 2, ("tr", "table"))
            self._up_to("th", 2, ("tr", "table"))
        if tag in _P_CLOSERS and self.cur.tag == "p":
            self._pop()
        n = _N(tag, a or None, self.cur)
        if a and not n.skip:
            s = a.get("style")
            if (
                "hidden" in a
                or (a.get("aria-hidden") or "").strip().lower() == "true"
                or (s and _HID.search(_CSSC.sub("", s)))
            ):
                n.skip = True
            elif s and ("color" in (low := s.lower()) or "background" in low):
                n.skip, n.bg = _camouflaged(s, n.bg)
        self.cur.kids.append(n)
        self.nodes.append(n)
        if tag == "title" and self.title_node is None:
            self.title_node = n
        elif tag == "time" and not self.time:
            self.time = a.get("datetime") or ""
        elif tag == "script" and len(self.ld) < 5 and "ld+json" in (a.get("type") or "").lower():
            self.ld.append(n)
        if tag not in _VOID:
            self.cur = n
            self.open[tag] = self.open.get(tag, 0) + 1

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if self.open.get(tag):
            while True:
                n = self.cur
                self._pop()
                if n.tag == tag:
                    break

    def handle_data(self, data):
        c = self.cur
        c.kids.append(data)
        n = len(data.strip())
        if n:
            c.tl += n
            if c.inlink:
                c.ll += n

    def finish(self):
        """Fold counts upwards (reverse document order, so children come before parents)."""
        for n in reversed(self.nodes[1:]):
            p = n.parent
            if n.tag in _HEADS:
                n.hh = True
            if n.hh:
                p.hh = True
            if n.ht or n.tag == "table":
                p.ht = True
            if not n.skip and n.tag not in _CHROME:
                p.tl += n.tl
                p.ll += n.ll


class _Writer:
    def __init__(self):
        self.out: list[str] = []
        self.buf: list[str] = []
        self.ctx: list[list] = []
        self.nli = 0
        self.want_blank = False
        self.fresh = False  # a list or quote just opened: its first block needs no blank line

    def prefix(self, first: bool) -> str:
        parts = []
        for c in self.ctx:
            if c[0] == "q":
                parts.append("> ")
            elif c[0] == "li":
                if first and not c[2]:
                    parts.append(c[1])
                    c[2] = True
                else:
                    parts.append(" " * len(c[1]))
        return "".join(parts)

    def emit(self, lines: list[str]):
        if not lines:
            return
        if self.out and not self.fresh and (self.want_blank or not self.nli):
            self.out.append(self.prefix(False).rstrip())
        self.want_blank = self.fresh = False
        first = self.prefix(True)
        cont = self.prefix(False)
        for i, line in enumerate(lines):
            self.out.append(((first if i == 0 else cont) + line).rstrip())

    def flush(self, heading: int = 0):
        raw = "".join(self.buf)
        self.buf.clear()
        if not raw.strip():
            return
        lines = [x.strip() for x in _WS.sub(" ", _clean(raw)).split("\n")]
        lines = [x for x in lines if x]
        if not lines:
            return
        if heading:
            lines = ["#" * heading + " " + " ".join(lines)]
        else:  # a line that would read as a heading, list item or rule gets its first mark escaped
            lines = [_lead(x) if x[0] in _LEADCH else x for x in lines]
        self.emit(lines)


_TICK = object()


def _inline(n: _N) -> str:
    """The text of one cell or caption on a single line."""
    parts: list[str] = []
    st: list = [n]
    while st:
        x = st.pop()
        if type(x) is str:
            parts.append(x.translate(_ESC))
        elif x is _TICK:
            parts.append("`")
        elif not x.skip:
            if x.tag == "br":
                parts.append(" ")
                continue
            if x.tag == "code":
                parts.append("`")
                st.append(_TICK)
            elif x.tag in _BLOCK:
                parts.append(" ")
                st.append(" ")
            st.extend(reversed(x.kids))
    return " ".join(_clean("".join(parts)).split())


def _raw(n: _N) -> str:
    parts: list[str] = []
    st: list = list(reversed(n.kids))
    while st:
        x = st.pop()
        if type(x) is str:
            parts.append(x)
        elif not x.skip:
            if x.tag == "br":
                parts.append("\n")
            st.extend(reversed(x.kids))
    return "".join(parts)


def _code_lang(n: _N) -> str:
    cands = [n] + [k for k in n.kids if type(k) is not str and k.tag == "code"][:1]
    for c in cands:
        m = _CODELANG.search((c.a or {}).get("class") or "")
        if m:
            return m.group(1)
    return ""


def _table(n: _N):
    """(rows of cell nodes, caption node) when n is a real data table, else None."""
    rows, cap, nested = [], None, False
    st = [k for k in reversed(n.kids) if type(k) is not str]
    while st:
        x = st.pop()
        if x.skip:
            continue
        if x.tag == "tr":
            cells = [
                c for c in x.kids if type(c) is not str and c.tag in ("td", "th") and not c.skip
            ]
            nested = nested or any(c.ht for c in cells)
            rows.append(cells)
        elif x.tag == "table":
            nested = True
        elif x.tag == "caption":
            cap = x
        else:
            st.extend(k for k in reversed(x.kids) if type(k) is not str)
    width = max((len(r) for r in rows), default=0)
    if nested or len(rows) < 2 or width < 2:
        return None
    return rows, cap, width


def _render(roots: list[_N]) -> str:
    w = _Writer()
    st: list = list(reversed(roots))  # nodes enter, strings are text, a 1-tuple is a node leaving
    while st:
        x = st.pop()
        k = type(x)
        if k is str:
            w.buf.append(x.translate(_ESC))
            continue
        if k is tuple:
            x = x[0]
            t = x.tag
            if t in _HEADS:
                w.flush(_HEADS[t])
            else:
                w.flush()
                if x.pushed:
                    c = w.ctx.pop()
                    if c[0] == "li":
                        w.nli -= 1
                    if c[0] != "li" and not w.nli:
                        w.want_blank = True
            continue
        t = x.tag
        if x.skip or t in _CHROME or (t == "header" and not x.hh):
            continue
        if t == "br":
            w.buf.append("\n")
            continue
        if t == "pre":
            w.flush()
            lang = _code_lang(x)
            body = _clean(_raw(x)).strip("\n")
            if body.strip():
                fence = "`" * max(3, max((len(m) for m in re.findall("`+", body)), default=0) + 1)
                if not w.nli:
                    w.want_blank = True
                w.emit([fence + lang, *body.split("\n"), fence])
            continue
        if t == "hr":
            w.flush()
            if not w.nli:
                w.want_blank = True
            w.emit(["---"])
            continue
        if t == "table":
            w.flush()
            tb = _table(x)
            if tb:
                rows, cap, width = tb
                if cap is not None and (c := _inline(cap)):
                    w.emit([c])
                grid = [
                    [_inline(c).replace("|", "\\|") for c in r] + [""] * (width - len(r))
                    for r in rows
                ]
                lines = ["| " + " | ".join(g) + " |" for g in grid]
                lines.insert(1, "|" + " --- |" * width)
                if not w.nli:
                    w.want_blank = True
                w.emit(lines)
                continue
        if t in _BLOCK or t in _HEADS:
            w.flush()
            if t in ("ul", "ol", "blockquote") and len(w.ctx) < _MAX_CTX:
                if not w.nli:  # blank line now, in the outer prefix, before the new one exists
                    if w.out and not w.fresh:
                        w.out.append(w.prefix(False).rstrip())
                    w.fresh = True
                if t == "blockquote":
                    w.ctx.append(["q"])
                else:
                    w.ctx.append(["list", t == "ol", 0])
                x.pushed = True
            elif t == "li" and len(w.ctx) < _MAX_CTX:
                top = w.ctx[-1] if w.ctx and w.ctx[-1][0] == "list" else None
                if top and top[1]:
                    top[2] += 1
                w.ctx.append(["li", f"{top[2]}. " if top and top[1] else "- ", False])
                w.nli += 1
                x.pushed = True
            st.append((x,))
        st.extend(reversed(x.kids))
    w.flush()  # trailing inline text with no block around it
    return _neutral("\n".join(w.out)).strip("\n") + "\n" if w.out else ""


def _find_date(obj) -> str:
    st, seen = [obj], 0
    while st and seen < 5000:
        o = st.pop()
        seen += 1
        if isinstance(o, dict):
            v = o.get("datePublished")
            if isinstance(v, str):
                return v
            st.extend(v for v in o.values() if isinstance(v, (dict, list)))
        elif isinstance(o, list):
            st.extend(v for v in o if isinstance(v, (dict, list)))
    return ""


def _canonical(href: str, base: str) -> str:
    try:
        u = urlsplit(urljoin(base, href.strip()))
        if u.scheme not in ("http", "https") or not u.hostname or u.username is not None:
            return ""
        return u.geturl()[:2048] if u.geturl().isprintable() else ""
    except ValueError:
        return ""


def _count_words(text: str) -> int:
    if not _CJK.search(text):
        return len(_WORD.findall(text))
    return len(_CJK.findall(text)) + len(_WORD.findall(_CJK.sub(" ", text)))


def _pick_roots(p: _Parser) -> list[_N]:
    live = [n for n in p.nodes if not n.skip]
    main = next((n for n in live if n.tag == "main"), None)
    if main and main.tl >= 80:
        return [main]
    arts = [n for n in live if n.tag == "article" and not n.inart]
    if arts and sum(a.tl for a in arts) >= 80:
        return arts
    # No main or article: step down into the one container that holds most of the plain text.
    cur = next((n for n in live if n.tag == "body"), p.root)
    while True:
        need = 0.6 * (cur.tl - cur.ll)
        nxt = next(
            (
                k
                for k in cur.kids
                if type(k) is not str
                and not k.skip
                and k.tag in _DESCEND
                and k.tag not in _CHROME
                and k.tl - k.ll >= need > 0
            ),
            None,
        )
        if nxt is None:
            return [cur]
        cur = nxt


def clean(html: str, url: str) -> Clean:
    """One page to Markdown and metadata. Raises PageTooLarge over 5 MB of text."""
    if len(html) > MAX_CHARS:
        raise PageTooLarge("page text is over 5 MB")
    p = _Parser()
    p.feed(html)
    p.close()
    p.finish()
    md = _render(_pick_roots(p))
    words = _count_words(md)
    low = md.lower()
    cookie = words < _COOKIE_MAX_WORDS and sum(k in low for k in _COOKIE) >= 3
    meta = p.meta
    title = ""
    if p.title_node is not None:
        title = "".join(k for k in p.title_node.kids if type(k) is str)
    title = _line(title or meta.get("og:title", ""), 200)
    published = ""
    cands = [meta.get("article:published_time"), meta.get("datepublished")]
    for c in cands:
        if c and _DATE.fullmatch(c.strip()):
            published = c.strip()
            break
    if not published:
        for n in p.ld:
            raw = "".join(k for k in n.kids if type(k) is str)
            if len(raw) > _LD_CAP:
                continue
            try:
                c = _find_date(json.loads(raw))
            except ValueError:
                continue
            if _DATE.fullmatch(c.strip()):
                published = c.strip()
                break
    if not published and _DATE.fullmatch(p.time.strip()):
        published = p.time.strip()
    lang = p.lang.strip()
    return Clean(
        markdown=md,
        title=title,
        description=_line(meta.get("description") or meta.get("og:description", ""), 500),
        canonical=_canonical(p.canon, url) if p.canon else "",
        published=published,
        lang=lang if _LANG.match(lang) else "",
        words=words,
        unreadable=words < _MIN_WORDS or cookie,
    )
