"""What the server serves and how: the loopback host, the built pages and their files, the
string table each page takes, the content-security policy, the body size limits, and the
small pages the server builds itself (the expired-link page, the snapshot name, how to reopen)."""

from __future__ import annotations

import sys
import time
from pathlib import Path

from keepfold import i18n, update

__all__ = (
    "HOST",
    "PICTURE",
    "PICTURE_MAX",
    "MAX_UPLOAD",
    "UPLOAD",
    "UPLOAD_EXT",
    "WEB",
    "_JS",
    "_CSS",
    "_HTML",
    "STATIC",
    "PAGES",
    "QUERY_GETS",
    "CSP",
    "expired",
    "snapshot_name",
    "reopen",
)


HOST = "127.0.0.1"
PICTURE = "/api/brain/picture"  # Save picture: a PNG in base64, so it has its own body cap
PICTURE_MAX = 8 * 1024 * 1024  # decoded bytes
MAX_UPLOAD = 4 * 2**30
UPLOAD = "/api/import/upload"  # the one raw (not JSON) POST: an export file, streamed to disk
UPLOAD_EXT = (
    ".zip",
    ".json",
    ".html",
    ".md",
    ".txt",
    ".ics",
    ".mbox",
    ".pdf",
    ".docx",  # these two: a document, or a file attached in Chat
    ".apkg",
    ".colpkg",
)  # the last two: Anki exports
# the built React UI (web/ at the repo root; the build is committed)
WEB = Path(__file__).resolve().parents[2] / "assets" / "web"
_JS, _CSS = "text/javascript; charset=utf-8", "text/css; charset=utf-8"
_HTML = "text/html; charset=utf-8"
# path -> (its file, type); "/" is the dashboard (the live home) and "/manage" the app, both
# filled by the same templating (`{{T}}`, `{{REOPEN}}`, `{{READONLY}}`, then `i18n.fill_page`)
# shortcut: built files keep the next.* names, rename with the dashboard cut-over
STATIC = {
    "/": (WEB / "dash.html", _HTML),
    "/manage": (WEB / "index.html", _HTML),
    "/next.js": (WEB / "next.js", _JS),
    "/next.css": (WEB / "next.css", _CSS),
    # the dashboard's own two files
    "/dash.js": (WEB / "dash.js", _JS),
    "/dash.css": (WEB / "dash.css", _CSS),
    # quick capture's box (the desktop app's hotkey): its own page and script
    "/capture": (WEB / "capture.html", _HTML),
    "/capture-next.js": (WEB / "capture-next.js", _JS),
    # the chunk the app and quick capture share (i18n.ts + React; vite.config.ts names it)
    "/next-shared.js": (WEB / "next-shared.js", _JS),
    # the built Anek fonts (content-hashed names); only files that exist, no path parameter
    **{"/fonts/" + p.name: (p, "font/woff2") for p in (WEB / "fonts").glob("*.woff2")},
    "/favicon.ico": (WEB.parent / "keepfold.ico", "image/x-icon"),
}  # browsers ask unasked
# the templated pages and the string-table page each one takes (`i18n.page_table`)
PAGES = {"/": "dash", "/manage": "app", "/capture": "capture"}
QUERY_GETS = {
    "/api/chat/get",
    "/api/chat/passage",
    "/api/home",  # GETs that read the query
    "/api/home/delta",
    "/api/home/site",
    "/api/status",
    "/api/browse/private-chats",
    "/api/chat/pages",
    "/api/page/from",
}
CSP = (
    "default-src 'self'; img-src 'self' data:; base-uri 'none'; form-action 'none'; "
    "frame-ancestors 'none'"
)


def expired(installed: bool) -> bytes:
    """The page a link without a valid key gets, in the current language."""
    body = (
        i18n.t("This link has no valid key. Open Keepfold from the Start menu again.")
        if installed
        else i18n.t(
            "This link has no valid key. Open the link that {cmd} printed, or run it again.",
            cmd="<code>keepfold app</code>",
        )
    )
    return (
        "<!doctype html><meta charset=utf-8><title>Keepfold</title><p>" + body + "</p>"
    ).encode()


def snapshot_name() -> str:
    """The file name of today's snapshot download."""
    return f"keepfold-snapshot-{time.strftime('%Y-%m-%d')}.html"


def reopen() -> str:
    """How this user reopens the app the Start menu for an installer install."""
    m = update.mode()
    if m == "app":
        return i18n.t(
            "Open Keepfold from Applications or Launchpad to reopen it."
            if sys.platform == "darwin"
            else "Open Keepfold from the app menu to reopen it."
        )
    return i18n.t(
        "Open Keepfold from the Start menu to reopen it."
        if m == "installer"
        else "Run keepfold app again to reopen it."
    )
