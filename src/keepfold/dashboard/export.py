"""The offline snapshot: the built dashboard page with its script, style and data inlined."""

from __future__ import annotations

import base64
import hashlib
import json
import re
from datetime import datetime
from pathlib import Path

from keepfold import (
    i18n,
)
from keepfold.vault import Vault

ASSETS = Path(__file__).parent.parent / "assets"


def _sha(script: str) -> str:
    return "'sha256-" + base64.b64encode(hashlib.sha256(script.encode()).digest()).decode() + "'"


WEB = ASSETS / "web"  # the built React UI (web/ at the repo root; the build is committed)
_CSS_URL = re.compile(r"url\(([^)]*)\)")
_FACE = re.compile(r"@font-face\{[^}]*\}")
# the Indic Anek files ship in a snapshot only when its text holds a character of the script
# (U+0900-097F Devanagari, U+0D00-0D7F Malayalam); the Latin files always do
_SCRIPT_FONTS = {
    "anek-devanagari": re.compile("[\u0900-\u097f]"),
    "anek-malayalam": re.compile("[\u0d00-\u0d7f]"),
}


def _inline_fonts(css: str, text: str = "") -> str:
    """Each `url(./fonts/<file>.woff2)` Vite emits becomes a data: URI (the snapshot has no server
    to fetch from; its CSP has font-src data:). A script's `@font-face` whose file is not inlined
    (`_SCRIPT_FONTS`, tested on `text`, the JSON blob before escaping) is removed, never left
    pointing at a URL. Any other url() is an error, never a fallback."""

    def data(ref: str) -> str:
        f = WEB / ref[2:] if ref.startswith("./fonts/") and ".." not in ref else None
        if f is None or f.suffix != ".woff2" or not f.is_file():
            raise ValueError(f"the built CSS has a url the snapshot cannot inline: {ref}")
        return f"url(data:font/woff2;base64,{base64.b64encode(f.read_bytes()).decode()})"

    def face(m: re.Match) -> str:
        block = m.group()
        for ref in _CSS_URL.findall(block):
            name = ref.rsplit("/", 1)[-1]
            if any(name.startswith(k) and not rx.search(text) for k, rx in _SCRIPT_FONTS.items()):
                return ""
        return _CSS_URL.sub(lambda u: data(u.group(1)), block)

    css = _FACE.sub(face, css)
    if left := re.search(r"url\((?!data:)([^)]*)\)", css):
        raise ValueError(f"the built CSS has a url the snapshot cannot inline: {left.group(1)}")
    return css


_SCRIPT_CLOSE = re.compile(r"</script", re.IGNORECASE)


def _escape_script(js: str) -> str:
    """`\\x3C` is valid in JS strings, templates and regex literals; `\\!` is not under u/v."""
    return _SCRIPT_CLOSE.sub(lambda m: "\\x3C" + m.group()[1:], js).replace("<!--", "\\x3C!--")


def _render_snapshot(document: str, name: str, data: dict) -> str:
    """A built page (`<document>.html` with `<name>.js` and `<name>.css`) as one self-contained
    file: the script and the style inlined under a meta CSP that names each by sha256, so no
    'unsafe-inline'. `data` is the JSON block the page reads in place of calling the app (nothing is
    fetched; the CSP allows no connect)."""
    page = (WEB / document).read_text(encoding="utf-8")
    page = page.replace("{{T}}", "").replace("{{REOPEN}}", "").replace("{{READONLY}}", "")
    # inside a <script>, `</script` (any case) and `<!--` would end or change the block; both are
    # only ever inside a string, regex or comment in the bundle, where \x3C means the same
    js = _escape_script((WEB / f"{name}.js").read_text(encoding="utf-8"))
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    page, table = i18n.fill_page(page, "dash")  # lang, dir, data-script and the #strings block
    css = _inline_fonts((WEB / f"{name}.css").read_text(encoding="utf-8"), text + table)
    if "</style" in css:
        raise ValueError("the built CSS holds </style: it cannot be inlined")
    csp = (
        f"default-src 'none'; script-src {_sha(js)}; style-src {_sha(css)}; "
        "img-src data:; font-src data:"
    )
    blob = i18n.escape_data(text)
    page = re.sub(
        rf'<script\b[^>]*\bsrc="\./{name}\.js[^"]*"[^>]*></script>',
        lambda m: f'<script type="module">{js}</script>',
        page,
    )
    page = re.sub(
        rf'<link\b[^>]*\bhref="\./{name}\.css[^"]*"[^>]*>', lambda m: f"<style>{css}</style>", page
    )
    page = page.replace(
        '<meta charset="utf-8">',
        f'<meta charset="utf-8">\n<meta http-equiv="Content-Security-Policy" content="{csp}">',
        1,
    )
    page = page.replace(
        "</body>", f'<script type="application/json" id="data">{blob}</script>\n</body>', 1
    )
    return page


def render_dash_snapshot(data: dict) -> str:
    """The next dashboard (D0) as one self-contained snapshot page, under the same hash-only CSP
    (`default-src 'none'; script-src 'sha256-...'; style-src 'sha256-...'; img-src data:; font-src
    data:`). `data` is the home blob. Fonts: both Latin Mona Sans files always; Devanagari only when
    the blob holds a character of U+0900-097F, Malayalam only for U+0D00-0D7F."""
    return _render_snapshot("dash.html", "dash", data)


def snapshot(vault: Vault, *, now: datetime, cache=None) -> str:
    """The self-contained page Export snapshot saves where the owner chooses (never in the
    vault): the public side of Home's blob (`home.blob`: no private page, no website, the
    pinned layout, edition and picks baked in) in the dashboard's build, CSP default-src 'none'.
    `cache`: the app's HomeCache, so the export does not build the home again."""
    from keepfold import home

    return render_dash_snapshot(home.blob(vault, cache, stem=False, now=now))
