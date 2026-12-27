"""`keepfold app`: a stdlib HTTP server on 127.0.0.1 and one page.

Security, because the app changes other apps' config files:
- two per-launch random tokens. The session token opens every API request: the in-process
  window's address holds it as `?t=`. The wake token is the only one in `app.json`; it opens
  only GET /api/job and POST /api/window/{show,capture,open-browser} (`WAKE_ROUTES`), so a
  second launch can find and wake the app. The browser is opened by the app itself through a
  single-use `?o=` nonce (15 s), never a link that holds a key.
  A browser navigation is answered 302 to the address without it and an HttpOnly, SameSite=Strict
  cookie (per port) carries the key from then on, for a page's own same-origin fetches only; any
  other client keeps `?t=` (the page cleans the URL) and sends the `X-Keepfold-Token` header.
  The page's scripts and styles are named by the build (`?v=`), never by the token;
- the Host must be the app's own loopback address (DNS rebinding), and any Origin its own;
- GET never changes anything; changes are POST with `Content-Type: application/json`;
- CSP `default-src 'self'`, no inline script; the page builds its DOM without innerHTML;
- in the browser it stops after 30 minutes idle, or on Quit; the desktop app (desktop.py: its
  own window and a tray icon) runs until Quit.
Long actions run as background jobs, one at a time, with a progress line (`Jobs`).

The code lives in the submodules; this package re-exports every name the old single module had,
so `server.X` keeps working for callers and for tests that patch it (see `keepfold.pkgforward`).
Layout: `web` (what is served), `opener` (open a file or note), `jobs`, `application` (the `App`
object), `routing` (its route tables), `http_handler` (the request handler), `loops` (the
background threads) and `lifecycle` (the server class, `start`, `finish`, `run` and the state
file).
"""

import json  # noqa: F401  (tests read server.json and server.threading)
import threading  # noqa: F401

from keepfold import pkgforward
from keepfold.app import actions, status  # noqa: F401  (tests patch server.actions)
from keepfold.app.routes._common import (  # noqa: F401  (re-exported: `server.Busy` and the rest)
    CAPTURE_MAX,
    CLOUD_FIELDS,
    DRY_IDLE_S,
    IMPORTS,
    PAGE_ROWS,
    URL_ONLY,
    Busy,
    NotFound,
    _bool,
    _checkout,
    _connect_skipped,
    _disk,
    _domains,
    skill_url,
)

from . import application, http_handler, jobs, lifecycle, loops, opener, routing, web

# Dependency order: each module imports only the ones before it.
_MODULES = (web, opener, jobs, routing, application, http_handler, loops, lifecycle)
pkgforward.install(__name__, _MODULES)
