"""Turn one HTML page into clean, safe Markdown. Standard library only, no I/O.

The page is untrusted. What a reader cannot see (hidden nodes, text the colour of its inline
background, comments, scripts, zero-width and bidi characters) is removed before any Markdown is
written. Inline styles and the page's own <style> blocks (simple selectors only, see
`_style_hidden`) hide text. Images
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

MAX_CHARS = 5 * 1024 * 1024  # a longer page is refused (PageTooLarge)
_MAX_CTX = 16  # list, item and quote levels shown; deeper ones are flattened
_LD_CAP = 200_000  # a JSON-LD script longer than this is not parsed
_MIN_WORDS = 20  # fewer words than this and the page is called unreadable
_COOKIE_MAX_WORDS = 150  # a longer page is never a cookie wall


class PageTooLarge(ValueError):
    """The page text is over 5 MB."""


@dataclass
class Clean:
    """What `clean` returns. `unreadable` is set for a page with too few words or a cookie wall."""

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
_HEAD_TAGS = frozenset(("meta", "link", "img"))  # read for what they say, never part of the text
# An opening tag ends open tags a lazy page left unclosed: tag -> (open tag to close, how many
# ancestors to look through, tags it may not cross).
_IMPLIED_ENDS = {
    "li": (("li", 6, ("ul", "ol")),),
    "dt": (("dt", 4, ("dl",)), ("dd", 4, ("dl",))),
    "dd": (("dt", 4, ("dl",)), ("dd", 4, ("dl",))),
    "tr": (("td", 3, ("table",)), ("th", 3, ("table",)), ("tr", 4, ("table",))),
    "td": (("td", 2, ("tr", "table")), ("th", 2, ("tr", "table"))),
    "th": (("td", 2, ("tr", "table")), ("th", 2, ("tr", "table"))),
}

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
_STYLE_CAP = 200_000  # characters of <style> text read; the rest of a longer block is ignored
_RULE_CAP = 2000  # hiding rules kept
_SIMPLE_SEL = re.compile(r"(?P<tag>[a-z][a-z0-9]*)?(?:\.(?P<cls>[\w-]+)|#(?P<id>[\w-]+))?")
_OFFSCREEN = re.compile(r"-\s*\d{4,}(?:\.\d+)?\s*(?:px)?\s*$")
_CLIP_HIDES = re.compile(
    r"rect\(\s*0(?:px)?[\s,]+0(?:px)?[\s,]+0(?:px)?[\s,]+0(?:px)?\s*\)"
    r"|inset\(\s*(?:50|100)%|circle\(\s*0(?:px|%)?\s*[)a]"
)
_COLOUR = re.compile(r"#[0-9a-f]{3,8}\b|(?:rgb|hsl)a?\([^)]*\)|\b(?:white|black)\b", re.IGNORECASE)
_WHITE = re.compile(
    r"white|#f{3}|#f{6}|#f{4}|#f{8}|rgba?\(255,255,255(?:,1(?:\.0+)?)?\)|"
    r"hsla?\(\d+,\d+%,100%(?:,1(?:\.0+)?)?\)"
)


def _ink(colour: str) -> str:
    """A CSS colour made comparable: lower case, no spaces, and white in one spelling."""
    colour = re.sub(r"\s+", "", colour.lower())
    return "w" if _WHITE.fullmatch(colour) else colour


def _camouflaged(style: str, bg: str | None) -> tuple[bool, str | None]:
    """(is the text the colour of its background, the background below this element). `bg` is
    the nearest inline background above, None when no ancestor sets one: the page is taken to be
    white, so white text with no background is hidden too (shortcut: a stylesheet or a dark
    image behind it is not seen, so white text on a dark hero set by a class is dropped as well)."""
    css = {}
    for declaration in _CSSC.sub("", style).split(";"):
        prop, _, value = declaration.partition(":")
        css[prop.strip().lower()] = value.strip().lower()
    declared = (
        css.get("background-color") or css.get("background") or css.get("background-image")
    )  # white text on an inline hero image is kept
    if declared and (m := _COLOUR.search(declared)):
        bg = _ink(m[0])
    elif declared and not re.search(r"transparent|none|inherit|initial", declared):
        bg = "image"  # an image or gradient: unknown, so the text is kept
    ink = css.get("color")
    return bool(ink and (m := _COLOUR.search(ink)) and _ink(m[0]) == (bg or "w")), bg


# characters a reader cannot see: zero-width, bidi controls, tag characters, C0 controls
_INVIS = re.compile("[​‎‏‪-‮⁠-⁤⁦-⁩﻿؜᠎\U000e0000-\U000e007f\x00-\x08\x0e-\x1f\x7f]")
# zero-width (non-)joiners, which a few scripts need and which can also hide a word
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
# a line start that would read as a heading or bullet (_LEAD1), a numbered item (_LEAD2) or a
# rule (_LEAD3) gets its first mark escaped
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


_LEADCH = frozenset("#+-*=_0123456789")  # the characters a line must start with for _lead


def _lead(line: str) -> str:
    """`line` with the first mark escaped when it would start a heading, list item or rule."""
    return _LEAD3.sub("\\\\", _LEAD2.sub(r"\1\\\2", _LEAD1.sub(r"\\\1", line)))


def _neutral(text: str) -> str:
    """`text` with `<script` and `javascript:`, `vbscript:` and `data:` schemes defused."""
    return _NEUT.sub(lambda m: "&lt;" if m.group() == "<" else m.group(1) + "&#58;", text)


def _zw(match: re.Match) -> str:
    """What replaces one run of zero-width joiners: the run itself only where a script needs it."""
    text, start, end = match.string, match.start(), match.end()
    if end - start > 1 or start == 0:
        return ""  # runs and a joiner at the start go
    before = text[start - 1]
    if unicodedata.name(before, "").endswith("VIRAMA"):
        return match.group()  # old-style chillu (n, virama, ZWJ) needs it even at a word end
    if end == len(text):
        return ""
    # Otherwise kept only between non-ASCII letters or marks (Persian); ASCII could hide a word.
    joins = lambda c: not c.isascii() and (c.isalpha() or unicodedata.category(c)[0] == "M")  # noqa: E731
    return match.group() if joins(before) and joins(text[end]) else ""


def _clean(text: str) -> str:
    """`text` without invisible characters (ASCII text that prints is returned as it is)."""
    if text.isascii():
        return text if text.isprintable() else _INVIS.sub("", text)
    return _ZW.sub(_zw, _INVIS.sub("", text))


def plain(text: str) -> str:
    """Text that has no markup of its own (a PDF's) made as inert as a cleaned page: invisible
    characters gone, `<`, `[`, `]` and backticks escaped (no tag, link or image), script schemes
    defused. Lines stay lines."""
    return "\n".join(_neutral(_clean(line).translate(_ESC)) for line in text.split("\n"))


def _line(text: str, cap: int) -> str:
    """`text` as one clean line of at most `cap` characters."""
    return _neutral(" ".join(_clean(text).split()))[:cap]


def _css_hides(decls: str) -> bool:
    """Whether the declarations of one rule hide its element from a reader."""
    css = {}
    for declaration in decls.split(";"):
        prop, _, value = declaration.partition(":")
        css[prop.strip().lower()] = re.sub(r"\s*!\s*important", "", value.strip().lower())
    if (
        css.get("display") == "none"
        or css.get("visibility") in ("hidden", "collapse")
        or re.fullmatch(r"0(?:\.0+)?", css.get("opacity", "x"))
        or re.fullmatch(r"0(?:\.0+)?[a-z%]*", css.get("font-size", "x"))
        or any(_CLIP_HIDES.search(css.get(k, "")) for k in ("clip", "clip-path"))
    ):
        return True
    return css.get("position") in ("absolute", "fixed") and any(
        _OFFSCREEN.search(css.get(k, "")) for k in ("left", "top")
    )


def _css_rules(text: str):
    """(selector text, declarations) of each top-level `selector{...}` block of `text`, an
    at-rule block (`@media{...}`) included with its `@` prelude; an unclosed block is dropped."""
    depth = start = 0
    prelude = ""
    for i, ch in enumerate(text):
        if ch == "{":
            if not depth:
                prelude, start = text[start:i].strip().lower(), i + 1
            depth += 1
        elif ch == "}" and depth:
            depth -= 1
            if not depth:
                yield prelude, text[start:i]
                start = i + 1


def _style_hidden(sheets: str) -> set:
    """The (tag, class, id) selectors that the page's own CSS hides: `.c`, `#i`, `tag`, `tag.c`,
    `tag#i`, alone or in a comma list. shortcut: a descendant or other combinator, a pseudo-class,
    an attribute selector and every at-rule block (media queries) is not applied, so text hidden
    only that way stays visible, upgrade if real pages need a full selector engine."""
    found = set()
    for prelude, decls in _css_rules(_CSSC.sub("", sheets[:_STYLE_CAP])):
        if len(found) >= _RULE_CAP:
            break
        if not prelude.startswith("@") and _css_hides(decls):
            matches = (
                _SIMPLE_SEL.fullmatch(sel.strip()) for sel in prelude.split(",") if sel.strip()
            )
            found.update((m["tag"], m["cls"], m["id"]) for m in matches if m)
    return found


class _Node:
    """One element of the parsed page, with what the parser learned about it.

    `kids` holds child nodes and text strings in document order. `skip` means a reader would not
    see it (it, or an ancestor, is hidden or a non-text tag); `background` is the nearest inline
    background colour above (see `_camouflaged`). `text_len` counts the text below it and
    `link_len` the part of that inside links; `has_heading` and `has_table` say whether a heading
    or a table sits below it; `pushed` says the writer opened an indent level for it."""

    __slots__ = (
        "tag",
        "attrs",
        "parent",
        "kids",
        "text_len",
        "link_len",
        "skip",
        "in_link",
        "in_article",
        "has_heading",
        "has_table",
        "pushed",
        "background",
    )

    def __init__(self, tag, attrs, parent):
        self.tag, self.attrs, self.parent = tag, attrs, parent
        self.kids: list = []
        self.text_len = self.link_len = 0
        self.has_heading = self.has_table = self.pushed = False
        if parent is None:
            self.skip = self.in_link = self.in_article = False
            self.background = None
        else:
            self.background = parent.background
            self.skip = parent.skip or tag in _SKIP
            self.in_link = parent.in_link or tag == "a"
            self.in_article = parent.in_article or parent.tag == "article"


def _hide_by_attributes(node: _Node, attributes: dict) -> None:
    """Hide `node` when its attributes or inline style hide it from a reader; otherwise note
    the inline colour and background it sets (see `_camouflaged`)."""
    style = attributes.get("style")
    if (
        "hidden" in attributes
        or (attributes.get("aria-hidden") or "").strip().lower() == "true"
        or (style and _HID.search(_CSSC.sub("", style)))
    ):
        node.skip = True
    elif style and ("color" in (low := style.lower()) or "background" in low):
        node.skip, node.background = _camouflaged(style, node.background)


class _Parser(HTMLParser):
    """Builds a tree of `_Node`s, closing tags a lazy page left open, and collects the page's
    metadata (meta tags, canonical link, language, title, time stamp, JSON-LD scripts)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = self.cur = _Node("#doc", None, None)
        self.nodes = [self.root]
        self.open: dict[str, int] = {}
        self.meta: dict[str, str] = {}
        self.lang = self.canon = self.time = ""
        self.title_node = None
        self.ld: list[_Node] = []

    def _pop(self):
        node = self.cur
        self.cur = node.parent
        self.open[node.tag] -= 1

    def _up_to(self, tag, limit, stops):
        """Close the nearest open `tag` within `limit` entries, not crossing `stops`."""
        if not self.open.get(tag):
            return
        node, depth = self.cur, 0
        while node is not None and depth < limit:
            if node.tag == tag:
                while self.cur is not node.parent:
                    self._pop()
                return
            if node.tag in stops:
                return
            node, depth = node.parent, depth + 1

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs) if attrs else {}
        if tag in _HEAD_TAGS:
            self._read_head_tag(tag, attributes)
            return
        if tag == "html":
            self.lang = self.lang or (attributes.get("lang") or "")
        for name, limit, stops in _IMPLIED_ENDS.get(tag, ()):
            self._up_to(name, limit, stops)
        if tag in _P_CLOSERS and self.cur.tag == "p":
            self._pop()
        node = _Node(tag, attributes or None, self.cur)
        if attributes and not node.skip:
            _hide_by_attributes(node, attributes)
        self.cur.kids.append(node)
        self.nodes.append(node)
        if tag in ("title", "time", "script"):
            self._note_page_data(tag, node, attributes)
        if tag not in _VOID:
            self.cur = node
            self.open[tag] = self.open.get(tag, 0) + 1

    def _read_head_tag(self, tag, attributes):
        """Keep what a `meta` or `link` tag says (first one wins); `img` says nothing we keep."""
        if tag == "meta":
            key = (
                (
                    attributes.get("property")
                    or attributes.get("name")
                    or attributes.get("itemprop")
                    or ""
                )
                .strip()
                .lower()
            )
            if key and attributes.get("content") and key not in self.meta:
                self.meta[key] = attributes["content"]
        elif (
            tag == "link"
            and not self.canon
            and "canonical" in (attributes.get("rel") or "").lower().split()
        ):
            self.canon = attributes.get("href") or ""

    def _note_page_data(self, tag, node, attributes):
        """Remember the title node, the first `time` stamp and up to 5 JSON-LD scripts."""
        if tag == "title" and self.title_node is None:
            self.title_node = node
        elif tag == "time" and not self.time:
            self.time = attributes.get("datetime") or ""
        elif (
            tag == "script"
            and len(self.ld) < 5
            and "ld+json" in (attributes.get("type") or "").lower()
        ):
            self.ld.append(node)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if self.open.get(tag):
            while True:
                node = self.cur
                self._pop()
                if node.tag == tag:
                    break

    def handle_data(self, data):
        node = self.cur
        node.kids.append(data)
        length = len(data.strip())
        if length:
            node.text_len += length
            if node.in_link:
                node.link_len += length

    def _apply_styles(self):
        """Mark nodes hidden by simple <style> rules; parents come first in `nodes`, so a hidden
        node hides its whole subtree."""
        sheets = "\n".join(
            k for n in self.nodes if n.tag == "style" for k in n.kids if isinstance(k, str)
        )
        rules = _style_hidden(sheets) if sheets else None
        if not rules:
            return
        for node in self.nodes[1:]:
            attrs = node.attrs or {}
            classes = (attrs.get("class") or "").lower().split()
            ident = (attrs.get("id") or "").strip().lower() or None
            hit = any(
                (tag or cls or i) and (tag, cls, i) in rules
                for tag in (None, node.tag)
                for cls in (None, *classes)
                for i in (None, ident)
            )
            node.skip = node.skip or hit or node.parent.skip

    def finish(self):
        """Hide what the page's <style> blocks hide, then fold counts upwards (reverse document
        order, so children come before parents)."""
        self._apply_styles()
        for node in reversed(self.nodes[1:]):
            parent = node.parent
            if node.tag in _HEADS:
                node.has_heading = True
            if node.has_heading:
                parent.has_heading = True
            if node.has_table or node.tag == "table":
                parent.has_table = True
            if not node.skip and node.tag not in _CHROME:
                parent.text_len += node.text_len
                parent.link_len += node.link_len


class _Writer:
    """Collects the Markdown lines. Text of the current block waits in `buf` until `flush`;
    `ctx` is the stack of open indent levels: ["q"] a quote, ["list", is_numbered, count] a list,
    ["li", marker, marker_used] a list item; `nli` counts the open list items."""

    def __init__(self):
        self.out: list[str] = []
        self.buf: list[str] = []
        self.ctx: list[list] = []
        self.nli = 0
        self.want_blank = False
        self.fresh = False  # a list or quote just opened: its first block needs no blank line

    def prefix(self, first: bool) -> str:
        """The indent of a line: a `> ` per quote and a list item's marker (on its first line
        only, when `first`), else spaces under it."""
        parts = []
        for level in self.ctx:
            if level[0] == "q":
                parts.append("> ")
            elif level[0] == "li":
                if first and not level[2]:
                    parts.append(level[1])
                    level[2] = True
                else:
                    parts.append(" " * len(level[1]))
        return "".join(parts)

    def emit(self, lines: list[str]):
        """Write the lines of one block, after a blank line when the block needs one."""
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
        """Write the waiting text as one block: a paragraph, or a heading of level `heading`."""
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

    def emit_block(self, lines: list[str]):
        """`emit` for a code block, rule or table: a blank line before it unless inside a list."""
        if not self.nli:
            self.want_blank = True
        self.emit(lines)

    def enter(self, node: _Node, tag: str):
        """Open the list, quote or list item `node`, unless it sits deeper than _MAX_CTX levels."""
        if len(self.ctx) >= _MAX_CTX:
            return
        if tag == "li":
            self._open_item(node)
        else:
            self._open_container(node, tag)

    def _open_container(self, node: _Node, tag: str):
        if not self.nli:  # blank line now, in the outer prefix, before the new one exists
            if self.out and not self.fresh:
                self.out.append(self.prefix(False).rstrip())
            self.fresh = True
        self.ctx.append(["q"] if tag == "blockquote" else ["list", tag == "ol", 0])
        node.pushed = True

    def _open_item(self, node: _Node):
        top = self.ctx[-1] if self.ctx and self.ctx[-1][0] == "list" else None
        numbered = bool(top and top[1])
        if numbered:
            top[2] += 1
        self.ctx.append(["li", f"{top[2]}. " if numbered else "- ", False])
        self.nli += 1
        node.pushed = True

    def leave(self):
        """Close the list, quote or list item opened last."""
        level = self.ctx.pop()
        if level[0] == "li":
            self.nli -= 1
        elif not self.nli:
            self.want_blank = True


_TICK = object()


def _inline(node: _Node) -> str:
    """The text of one cell or caption on a single line."""
    parts: list[str] = []
    stack: list = [node]
    while stack:
        item = stack.pop()
        if type(item) is str:
            parts.append(item.translate(_ESC))
        elif item is _TICK:
            parts.append("`")
        elif not item.skip:
            if item.tag == "br":
                parts.append(" ")
                continue
            if item.tag == "code":
                parts.append("`")
                stack.append(_TICK)
            elif item.tag in _BLOCK:
                parts.append(" ")
                stack.append(" ")
            stack.extend(reversed(item.kids))
    return " ".join(_clean("".join(parts)).split())


def _raw(node: _Node) -> str:
    """The text of `node` as it is, line breaks kept (for a code block)."""
    parts: list[str] = []
    stack: list = list(reversed(node.kids))
    while stack:
        item = stack.pop()
        if type(item) is str:
            parts.append(item)
        elif not item.skip:
            if item.tag == "br":
                parts.append("\n")
            stack.extend(reversed(item.kids))
    return "".join(parts)


def _code_lang(node: _Node) -> str:
    """The language a `pre` (or its first `code`) names in a `language-x` or `lang-x` class."""
    candidates = [node] + [kid for kid in node.kids if type(kid) is not str and kid.tag == "code"][
        :1
    ]
    for candidate in candidates:
        found = _CODELANG.search((candidate.attrs or {}).get("class") or "")
        if found:
            return found.group(1)
    return ""


def _table(node: _Node):
    """(rows of cell nodes, caption node, width) when the node is a real data table, else None:
    a layout table (nested, under two rows or two columns) is not one."""
    rows, caption, nested = [], None, False
    stack = [kid for kid in reversed(node.kids) if type(kid) is not str]
    while stack:
        elem = stack.pop()
        if elem.skip:
            continue
        if elem.tag == "tr":
            cells = [
                cell
                for cell in elem.kids
                if type(cell) is not str and cell.tag in ("td", "th") and not cell.skip
            ]
            nested = nested or any(cell.has_table for cell in cells)
            rows.append(cells)
        elif elem.tag == "table":
            nested = True
        elif elem.tag == "caption":
            caption = elem
        else:
            stack.extend(kid for kid in reversed(elem.kids) if type(kid) is not str)
    width = max((len(row) for row in rows), default=0)
    if nested or len(rows) < 2 or width < 2:
        return None
    return rows, caption, width


def _code_block(writer: _Writer, node: _Node) -> bool:
    """A `pre` as a fenced block, long enough a fence not to end inside the code."""
    writer.flush()
    lang = _code_lang(node)
    body = _clean(_raw(node)).strip("\n")
    if body.strip():
        fence = "`" * max(3, max((len(ticks) for ticks in re.findall("`+", body)), default=0) + 1)
        writer.emit_block([fence + lang, *body.split("\n"), fence])
    return True


def _rule(writer: _Writer, node: _Node) -> bool:
    """An `hr` as `---`."""
    writer.flush()
    writer.emit_block(["---"])
    return True


def _data_table(writer: _Writer, node: _Node) -> bool:
    """A real data table as a Markdown table. False for a layout table: its cells are read
    as ordinary blocks."""
    writer.flush()
    table = _table(node)
    if not table:
        return False
    rows, caption, width = table
    if caption is not None and (caption_text := _inline(caption)):
        writer.emit([caption_text])
    grid = [
        [_inline(text).replace("|", "\\|") for text in cells] + [""] * (width - len(cells))
        for cells in rows
    ]
    lines = ["| " + " | ".join(row) + " |" for row in grid]
    lines.insert(1, "|" + " --- |" * width)
    writer.emit_block(lines)
    return True


_SPECIAL_BLOCKS = {"pre": _code_block, "hr": _rule, "table": _data_table}
_CONTEXT_TAGS = frozenset(("ul", "ol", "blockquote", "li"))  # these open an indent level


def _enter(writer: _Writer, node: _Node, stack: list) -> None:
    """Start element `node`: write what it is itself, and push what is left of it on `stack`."""
    tag = node.tag
    if node.skip or tag in _CHROME or (tag == "header" and not node.has_heading):
        return
    if tag == "br":
        writer.buf.append("\n")
        return
    special = _SPECIAL_BLOCKS.get(tag)
    if special and special(writer, node):
        return
    if tag in _BLOCK:
        writer.flush()
        if tag in _CONTEXT_TAGS:
            writer.enter(node, tag)
        stack.append((node,))
    stack.extend(reversed(node.kids))


def _leave(writer: _Writer, node: _Node) -> None:
    """End element `node`: a heading becomes its line, a list or quote closes its indent."""
    writer.flush(_HEADS.get(node.tag, 0))
    if node.pushed:
        writer.leave()


def _render(roots: list[_Node]) -> str:
    """The Markdown for the chosen root nodes, walked without recursion."""
    writer = _Writer()
    # on the stack: a node enters, a string is text, a 1-tuple is a node leaving
    stack: list = list(reversed(roots))
    while stack:
        item = stack.pop()
        kind = type(item)
        if kind is str:
            writer.buf.append(item.translate(_ESC))
        elif kind is tuple:
            _leave(writer, item[0])
        else:
            _enter(writer, item, stack)
    writer.flush()  # trailing inline text with no block around it
    return _neutral("\n".join(writer.out)).strip("\n") + "\n" if writer.out else ""


def _find_date(obj) -> str:
    """The first `datePublished` string in parsed JSON-LD (looks at 5000 objects at most)."""
    stack, seen = [obj], 0
    while stack and seen < 5000:
        item = stack.pop()
        seen += 1
        if isinstance(item, dict):
            value = item.get("datePublished")
            if isinstance(value, str):
                return value
            stack.extend(child for child in item.values() if isinstance(child, (dict, list)))
        elif isinstance(item, list):
            stack.extend(child for child in item if isinstance(child, (dict, list)))
    return ""


def _canonical(href: str, base: str) -> str:
    """The canonical link as an absolute http(s) address without user info, else ''."""
    try:
        parts = urlsplit(urljoin(base, href.strip()))
        if (
            parts.scheme not in ("http", "https")
            or not parts.hostname
            or parts.username is not None
        ):
            return ""
        return parts.geturl()[:2048] if parts.geturl().isprintable() else ""
    except ValueError:
        return ""


def _count_words(text: str) -> int:
    """Words in `text`; each CJK character counts as a word."""
    if not _CJK.search(text):
        return len(_WORD.findall(text))
    return len(_CJK.findall(text)) + len(_WORD.findall(_CJK.sub(" ", text)))


def _pick_roots(parser: _Parser) -> list[_Node]:
    """The nodes the Markdown is written from: `main`, else the top-level `article`s, else the
    one container that holds most of the page's plain text."""
    live = [node for node in parser.nodes if not node.skip]
    main = next((node for node in live if node.tag == "main"), None)
    if main and main.text_len >= 80:
        return [main]
    articles = [node for node in live if node.tag == "article" and not node.in_article]
    if articles and sum(article.text_len for article in articles) >= 80:
        return articles
    # No main or article: step down into the one container that holds most of the plain text.
    current = next((node for node in live if node.tag == "body"), parser.root)
    while True:
        need = 0.6 * (current.text_len - current.link_len)
        inner = next(
            (
                kid
                for kid in current.kids
                if type(kid) is not str
                and not kid.skip
                and kid.tag in _DESCEND
                and kid.tag not in _CHROME
                and kid.text_len - kid.link_len >= need > 0
            ),
            None,
        )
        if inner is None:
            return [current]
        current = inner


def _own_text(node: _Node) -> str:
    """The text directly inside `node`, without its child elements."""
    return "".join(kid for kid in node.kids if type(kid) is str)


def _title(parser: _Parser) -> str:
    """The page title: the `title` element's text, else the `og:title` meta tag."""
    title = _own_text(parser.title_node) if parser.title_node is not None else ""
    return _line(title or parser.meta.get("og:title", ""), 200)


def _json_ld_date(scripts: list[_Node]) -> str:
    """The first valid `datePublished` in the JSON-LD scripts, else ''."""
    for script in scripts:
        raw = _own_text(script)
        if len(raw) > _LD_CAP:
            continue
        try:
            found = _find_date(json.loads(raw)).strip()
        except ValueError, RecursionError:  # bad JSON, or nested too deep to parse
            continue
        if _DATE.fullmatch(found):
            return found
    return ""


def _published(parser: _Parser) -> str:
    """The publish date: a meta tag, else JSON-LD, else the first `time` tag, else nothing."""
    for candidate in (parser.meta.get("article:published_time"), parser.meta.get("datepublished")):
        if candidate and _DATE.fullmatch(candidate.strip()):
            return candidate.strip()
    if found := _json_ld_date(parser.ld):
        return found
    return parser.time.strip() if _DATE.fullmatch(parser.time.strip()) else ""


def _is_cookie_wall(md: str, words: int) -> bool:
    """A short page that mostly talks about cookies and consent."""
    low = md.lower()
    return words < _COOKIE_MAX_WORDS and sum(k in low for k in _COOKIE) >= 3


def clean(html: str, url: str) -> Clean:
    """One page to Markdown and metadata. Raises PageTooLarge over 5 MB of text."""
    if len(html) > MAX_CHARS:
        raise PageTooLarge("page text is over 5 MB")
    parser = _Parser()
    parser.feed(html)
    parser.close()
    parser.finish()
    markdown = _render(_pick_roots(parser))
    words = _count_words(markdown)
    lang = parser.lang.strip()
    return Clean(
        markdown=markdown,
        title=_title(parser),
        description=_line(
            parser.meta.get("description") or parser.meta.get("og:description", ""), 500
        ),
        canonical=_canonical(parser.canon, url) if parser.canon else "",
        published=_published(parser),
        lang=lang if _LANG.match(lang) else "",
        words=words,
        unreadable=words < _MIN_WORDS or _is_cookie_wall(markdown, words),
    )
