"""The HTTP request handler: host, origin and token checks, the static pages, the JSON routes,
the streamed chat turn and the upload.

`_handler(app)` makes the handler class for one `App`. Every request passes `_gate` first: the
Host and Origin must be the app's own loopback address (DNS rebinding), a cross-site POST is
refused, and everything but the static page shells needs the per-launch token."""

from __future__ import annotations

import hmac
import html
import json
import os
import secrets
import sys
import threading
import unicodedata
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler
from pathlib import PurePosixPath
from urllib.parse import parse_qs, unquote, urlencode, urlsplit

from keepfold import i18n, update
from keepfold.app import actions, status
from keepfold.app.routes._common import Busy, NotFound

from .application import App
from .web import (
    CSP,
    HOST,
    MAX_UPLOAD,
    PAGES,
    PICTURE,
    PICTURE_MAX,
    QUERY_GETS,
    STATIC,
    UPLOAD,
    UPLOAD_EXT,
    build_id,
    expired,
    reopen,
    snapshot_name,
)

__all__ = (
    "MAX_BODY",
    "KEEPALIVE_S",
    "WAKE_ROUTES",
    "_handler",
)


MAX_BODY = 64 * 1024
KEEPALIVE_S = 3  # seconds between {"t": "wait"} lines while a chat answer is quiet
HTML_TYPE = "text/html; charset=utf-8"
# the only routes the wake token (the one in app.json) opens: find the app and wake it
WAKE_ROUTES = frozenset(
    {
        ("GET", "/api/job"),
        ("POST", "/api/window/show"),
        ("POST", "/api/window/capture"),
        ("POST", "/api/window/open-browser"),
    }
)
UPLOAD_KINDS_TEXT = (
    "Add the export as it came: a .zip, .json, .html, .md, .txt, .ics, .mbox, .pdf, .docx, "
    ".apkg or .colpkg file."
)


class _ChatStream:
    """One streamed chat turn's output: NDJSON events written to the client, and a keepalive
    that notices a closed page. The client going away sets `cancel`; the partial answer is
    kept by the chat code."""

    def __init__(self, wfile, touch):
        self.wfile, self.touch = wfile, touch
        self.cancel, self.ended, self.lock = threading.Event(), threading.Event(), threading.Lock()

    def emit(self, event: dict) -> None:
        """Write one event line, unless the turn was cancelled or already ended."""
        if self.cancel.is_set():
            return
        self.touch()
        with self.lock:  # the keepalive thread writes too
            if self.ended.is_set():
                return
            try:
                self.wfile.write(json.dumps(event).encode() + b"\n")
                self.wfile.flush()
            except OSError:  # BrokenPipe, ConnectionReset/Aborted: the page stopped
                self.cancel.set()
            if event.get("t") in ("done", "err"):
                self.ended.set()

    def keepalive(self) -> None:
        """A closed page shows only on a write: while the model reads or reasons quietly,
        write now and then, so Stop ends the turn (and frees the slot) early."""
        while not self.ended.wait(KEEPALIVE_S):
            self.emit({"t": "wait"})


def _upload_stem(name: PurePosixPath) -> str:
    """Up to 40 letters, digits, combining marks, _ and - of the client's file stem."""
    # letters, digits and combining marks of any script (Devanagari vowel signs are
    # marks), so takeout.activity_file still knows MeineAktivitäten or मेरीगतिविधि
    return "".join(
        c
        for c in unicodedata.normalize("NFC", name.stem)
        if c.isalnum() or c in "_-" or unicodedata.category(c)[0] == "M"
    )[:40]


FAILED = "That did not work. Try again. If it keeps happening, copy the details from Status."
I18N_KEYS = (FAILED,)  # tests/test_i18n.py reads the keys a module words through a name


def _failed(e: Exception, path: str) -> str:
    """What the learner reads when a request fails inside the app: a plain sentence. The detail
    (the exception's type and the route, never its message: that could quote a page) goes to the
    log, which is stderr, app.log for the installed app."""
    if sys.stderr:
        print(
            f"internal error ({type(e).__name__}) on {urlsplit(path).path}",
            file=sys.stderr,
            flush=True,
        )
    return i18n.t(FAILED)


class _Handler(BaseHTTPRequestHandler):
    """The app's request handler; `_handler` sets `app` on a subclass."""

    app: App
    server_version = "keepfold-app"
    sys_version = ""
    timeout = 30

    def log_message(self, *a):  # nothing from requests is logged
        pass

    def _send(self, code: int, body, ctype: str = "application/json", extra=None):
        if self.command not in ("GET", "HEAD") and not getattr(self, "_drained", False):
            self._drained = True  # Windows resets a socket closed with unread data
            try:
                n = int(self.headers.get("Content-Length", "0"))
                if 0 < n <= MAX_BODY:
                    self.rfile.read(n)
            except ValueError, OSError:
                pass
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        try:
            self._head(code, ctype, len(data), extra)
            self.wfile.write(data)
        except ConnectionAbortedError, ConnectionResetError, BrokenPipeError:
            self.close_connection = True  # the browser left mid-answer: nothing to tell it

    def _head(self, code: int, ctype: str, length: int | None, extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        if length is not None:
            self.send_header("Content-Length", str(length))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        if "Cache-Control" not in (extra or {}):  # the built files say otherwise
            self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.end_headers()

    def _redirect(self, where: str):
        self.send_response(302)
        self.send_header("Location", where)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()

    def _gate(self, query_token: str | None = None, need_token: bool = True) -> bool:
        """Whether the request may go on; if not, the refusal is already sent."""
        app = self.app
        hosts = {f"{HOST}:{app.port}", f"localhost:{app.port}"}
        if self.headers.get("Host") not in hosts:  # DNS rebinding
            self._send(403, {"error": "host"})
            return False
        origin = self.headers.get("Origin")
        if origin is not None and origin not in {f"http://{h}" for h in hosts}:
            self._send(403, {"error": "origin"})
            return False
        # a browser says where a request comes from; same-origin, none (the address bar) and
        # no header at all (the desktop window, older browsers) stay allowed
        site = (self.headers.get("Sec-Fetch-Site") or "").lower()
        if self.command == "POST" and site == "cross-site":
            self._send(403, {"error": "origin"})
            return False
        if not need_token:  # the static page shell holds no data; the API needs the key
            return True
        if not self._key_ok(query_token):
            if self.command == "GET" and urlsplit(self.path).path == "/":
                self._send(401, expired(update.mode() == "installer"), HTML_TYPE)
            else:
                self._send(401, {"error": "token"})
            return False
        app.touch()
        return True

    def _key_ok(self, query_token: str | None) -> bool:
        """Whether the request carries the session key (header, `?t=` or a safe cookie), or the
        wake key as the header on one of WAKE_ROUTES. Both are compared, no short circuit."""
        header = self.headers.get("X-Keepfold-Token") or ""
        given = header or query_token or ""
        if not given and self._cookie_is_safe():
            given = self._cookie_token()
        is_session = hmac.compare_digest(given.encode(), self.app.session_token.encode())
        is_wake = hmac.compare_digest(given.encode(), self.app.wake_token.encode())
        on_wake_route = (self.command, urlsplit(self.path).path) in WAKE_ROUTES
        return is_session or (is_wake and bool(header) and on_wake_route)

    def _cookie_name(self) -> str:
        """Per port: cookies are shared by every port of a host, two apps must not clobber."""
        return f"keepfold_t_{self.app.port}"

    def _cookie_token(self) -> str:
        """The launch key the browser holds as the HttpOnly cookie (see `_strip_key`), or ""."""
        jar = SimpleCookie()
        try:
            jar.load(self.headers.get("Cookie") or "")
        except CookieError:
            return ""
        morsel = jar.get(self._cookie_name())
        return morsel.value if morsel else ""

    def _cookie_is_safe(self) -> bool:
        """A cookie is sent by the browser on its own, so it counts only for a request the page
        itself made: no cross-site or same-site fetch metadata, and a POST that names its own
        Origin (`_gate` already refused a foreign one). The header key needs none of this."""
        if (self.headers.get("Sec-Fetch-Site") or "").lower() not in ("", "same-origin", "none"):
            return False
        return self.command != "POST" or self.headers.get("Origin") is not None

    def _strip_key(self, url, qt: str | None) -> bool:
        """A browser opening a page with the right `?t=`: answer 302 to the same address without
        it, and hand the key over as an HttpOnly, SameSite=Strict cookie, so the key never stays
        in the address bar, the history or a copied link, and no script can read it. Only a
        navigation (Sec-Fetch-Mode: navigate) is redirected: a script or an older browser keeps
        the `?t=` flow. True when the redirect was sent."""
        if (
            not qt
            or self.headers.get("Sec-Fetch-Mode") != "navigate"
            or not hmac.compare_digest(qt.encode(), self.app.session_token.encode())
        ):
            return False
        self._hand_over(url)
        return True

    def _hand_over(self, url) -> None:
        """302 to `url`'s own address without `t` and `o`, with the session key as the HttpOnly,
        SameSite=Strict cookie."""
        rest = urlencode(
            {
                k: vs
                for k, vs in parse_qs(url.query, keep_blank_values=True).items()
                if k not in ("t", "o")
            },
            doseq=True,
        )  # re-encoded, so a decoded CR or LF in a value cannot split the header
        jar = SimpleCookie()
        jar[self._cookie_name()] = self.app.session_token
        jar[self._cookie_name()].update({"httponly": True, "samesite": "Strict", "path": "/"})
        self.send_response(302)
        self.send_header("Location", url.path + (f"?{rest}" if rest else ""))
        self.send_header("Set-Cookie", jar.output(header="").strip())
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()

    def _hand_key(self, url, qt: str | None) -> bool:
        """A page opened with the session key (`?t=`) or a launch nonce (`?o=`): True when it
        was answered with the redirect and cookie, or refused."""
        qo = (parse_qs(url.query).get("o") or [None])[0]
        return self._strip_key(url, qt) or bool(qo and self._launch(url, qo))

    def _launch(self, url, nonce: str) -> bool:
        """A page opened with a launch nonce (`?o=`, minted by POST /api/window/open-browser or
        by `run`): a live one is used up and answered like `_strip_key`; an expired, used or
        unknown one gets the expired page and no cookie. A script's request (a Sec-Fetch-Mode
        other than navigate) is left alone, the nonce unspent. True when answered."""
        if self.headers.get("Sec-Fetch-Mode") not in (None, "navigate"):
            return False
        if self.app.take_nonce(nonce):
            self._hand_over(url)
        else:
            self._send(401, expired(update.mode() == "installer"), HTML_TYPE)
        return True

    def do_GET(self):
        url = urlsplit(self.path)
        static = STATIC.get(url.path)
        qt = (parse_qs(url.query).get("t") or [None])[0] if static else None
        if not self._gate(qt, need_token=not static):
            return
        if static and url.path in PAGES and self._hand_key(url, qt):
            return
        if static:
            self._serve_static(url.path, static, qt)
        elif url.path == "/api/vault/snapshot":  # Export snapshot in the browser: a download
            self._run(
                self.app.snapshot,
                ctype=HTML_TYPE,
                extra={"Content-Disposition": f'attachment; filename="{snapshot_name()}"'},
            )
        elif url.path == "/api/home/mesh":
            self._serve_mesh((parse_qs(url.query).get("h") or [""])[0])
        elif url.path in self.app.get:
            query = [parse_qs(url.query)] if url.path in QUERY_GETS else []
            self._run(self.app.get[url.path], *query)
        elif url.path in self.app.post:
            self._send(405, {"error": "use POST"})
        else:
            self._send(404, {"error": "not found"})

    def _serve_mesh(self, ref: str):
        """The brain mesh a home named (`ref` is a hash of its bytes): the browser keeps it and
        asks again with its ETag, so a page load that has it gets a 304."""
        try:
            data = self.app.home_mesh(ref)
        except NotFound:
            self._send(404, {"error": "not found"})
            return
        extra = {"ETag": f'"{ref}"', "Cache-Control": "private, no-cache"}
        if self.headers.get("If-None-Match") == extra["ETag"]:
            self._head(304, "application/json", None, extra)
            return
        self._send(200, data, "application/json", extra)

    def _serve_static(self, route: str, static: tuple, query_token: str | None):
        """A built page or file. The launch key is never written into a page (the address bar
        keeps it); a script's URL names the build (`build_id`)."""
        app = self.app
        path, ctype = static
        ok = bool(query_token) and hmac.compare_digest(
            query_token.encode(), app.session_token.encode()
        )
        key = app.session_token if ok else ""
        if route == "/":
            try:
                app.need_root()
            except ValueError:  # first run: no vault yet, so Setup
                self._redirect("/manage" + (f"?t={key}" if key else "") + "#setup")
                return
        extra = None if route in PAGES else self._file_headers(route, path)
        if extra and self.headers.get("If-None-Match") == extra["ETag"]:
            self._head(304, ctype, None, extra)
            return
        data = path.read_bytes()
        if route in PAGES:
            data = data.replace(b"{{V}}", build_id().encode()).replace(
                b"{{REOPEN}}", html.escape(reopen()).encode()
            )
            if route != "/capture":
                data = data.replace(b"{{READONLY}}", app.banner(), 1)
            data = i18n.fill_page(data.decode(), PAGES[route])[0].encode()
        self._send(200, data, ctype, extra)

    @staticmethod
    def _file_headers(route: str, path) -> dict:
        """What the browser may keep of a built script, style, font or icon (no key in it, no user
        data): the second page load then skips the download and compiles from the script's code
        cache. A hashed font never changes under its name; the rest is asked again on every load
        (`no-cache`) and answered 304 while the file is the same, so an update is never stale (the
        page's own `?t=` is empty in a followed link)."""
        st = path.stat()
        keep = "public, max-age=31536000, immutable" if route.startswith("/fonts/") else "no-cache"
        return {"ETag": f'"{st.st_mtime_ns:x}-{st.st_size:x}"', "Cache-Control": keep}

    def do_POST(self):
        path = urlsplit(self.path).path
        if not self._gate():
            return
        if path not in self.app.post:
            known = path in self.app.get or path in STATIC
            self._send(405 if known else 404, {"error": "not found"})
            return
        ctype = self.headers.get("Content-Type", "").split(";")[0].strip().lower()
        if path == UPLOAD:
            self._upload(ctype)
            return
        if (body := self._json_body(path, ctype)) is None:
            return
        if path == "/api/chat":
            self._chat(body)
            return
        status.forget()  # an action: Status asks its slow probes again
        self.app.memo.clear()
        self._run(self.app.post[path], body)

    def _json_body(self, path: str, ctype: str) -> dict | None:
        """The request's JSON object; None, with the refusal sent, when it is not one."""
        if ctype != "application/json":
            self._send(415, {"error": "Content-Type must be application/json"})
            return None
        try:
            n = int(self.headers.get("Content-Length", ""))
        except ValueError:
            self._send(411, {"error": "length"})
            return None
        if not 0 <= n <= (PICTURE_MAX * 3 // 2 if path == PICTURE else MAX_BODY):
            self.close_connection = True
            self._send(413, {"error": "too large"})
            return None
        self._drained = True
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except ValueError, UnicodeDecodeError, RecursionError:
            body = None
        if not isinstance(body, dict):
            self._send(400, {"error": "the body must be a JSON object"})
            return None
        return body

    def _chat(self, body: dict):
        """Stream one chat turn as NDJSON on this thread (not a job: chat works while an
        import runs). The client going away sets cancel; the partial answer is kept."""
        from keepfold import chat, localllm

        app = self.app
        try:
            vault, cid, text = app.chat_begin(body)
        except Busy as e:
            self._send(409, {"error": str(e)})
            return
        except ValueError as e:
            self._send(400, {"error": str(e)[:500]})
            return
        stream = _ChatStream(self.wfile, app.touch)
        try:
            self.close_connection = True  # no length: the end of the answer ends the body
            self._head(200, "application/x-ndjson", None)
            threading.Thread(target=stream.keepalive, daemon=True, name="chat-keepalive").start()
            # local only; looked up only when the turn needs the model. An
            # attached file is asked like any question: the person asked, so the
            # configured local model may start, as for every Chat turn
            files = app.files.get(body.get("files"))
            chat.reply(
                vault,
                cid,
                text,
                localllm.find,
                stream.emit,
                stream.cancel,
                files=files,
                settings=app.reply_settings(stream.emit, body.get("private")),  # the Hello pass
                pages=body.get("pages"),  # ids picked with "#"
                tag_save=app.chat_tag_save,  # //pref, //fact, //forget lines
            )
        except Exception as e:  # noqa: BLE001  (the type only: a message could quote a page)
            stream.emit(
                {
                    "t": "err",
                    "code": "internal",
                    "message": _failed(e, self.path),
                }
            )
        finally:
            stream.ended.set()
            app.chatting.release()
            app.piggyback()  # the model is warm; a short fact-harvest pass

    def _upload(self, ctype: str):
        """Stream an export to ~/.keepfold/tmp/upload-<id>-<stem><ext>, owner-only (0600).
        Of the client's name (X-Keepfold-Name) only the extension and up to 40 letters,
        digits, combining marks, _ and - of its stem are kept: `importers.detect` reads
        names such as MyActivity.json. The size is capped at MAX_UPLOAD."""
        self.close_connection = True  # a refused body is left unread
        if ctype != "application/octet-stream":
            self._send(415, {"error": "Content-Type must be application/octet-stream"})
            return
        name = PurePosixPath(unquote(self.headers.get("X-Keepfold-Name", "")).replace("\\", "/"))
        ext = name.suffix.lower()
        if ext not in UPLOAD_EXT:
            self._send(400, {"error": UPLOAD_KINDS_TEXT})
            return
        stem = _upload_stem(name)
        try:
            n = int(self.headers.get("Content-Length", ""))
        except ValueError:
            self._send(411, {"error": "length"})
            return
        if not 0 < n <= MAX_UPLOAD:
            self._send(
                413,
                {
                    "error": "The file is larger than 4 GB; unzip it and paste "
                    "the path of the file inside instead."
                },
            )
            return
        self._drained = True
        self._save_upload(stem, ext, n)

    def _save_upload(self, stem: str, ext: str, size: int):
        """Write `size` body bytes to a new owner-only file and answer with its upload id."""
        d = actions.tmp_dir()
        d.mkdir(mode=0o700, parents=True, exist_ok=True)  # Windows: the profile's own ACL
        uid = secrets.token_hex(8)
        p, left = d / f"upload-{uid}{'-' * bool(stem)}{stem}{ext}", size
        try:
            fd = os.open(
                p, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600
            )
            with os.fdopen(fd, "wb") as f:
                while left:
                    chunk = self.rfile.read(min(left, 1 << 20))
                    if not chunk:
                        raise OSError("short body")
                    f.write(chunk)
                    left -= len(chunk)
        except OSError:
            p.unlink(missing_ok=True)
            self._send(400, {"error": "The upload stopped before the end; try again."})
            return
        self.app.uploads[uid] = p
        self._send(200, {"upload": uid, "size": size})

    def _run(self, fn, *args, ctype: str = "application/json", extra=None):
        try:
            self._send(200, fn(*args), ctype, extra)
        except Busy as e:
            self._send(409, {"error": str(e)})
        except NotFound:
            self._send(404, {"error": "not found"})
        except ValueError as e:
            self._send(400, {"error": str(e)[:500]})
        except Exception as e:  # noqa: BLE001  (the type only: a message could quote a page)
            if getattr(e, "code", None) == "read_only":  # fixed text, no note text
                self._send(423, {"error": str(e)})
                return
            self._send(500, {"error": _failed(e, self.path)})

    def _refuse(self):
        self._send(405, {"error": "method"})

    do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _refuse  # noqa: N815


def _handler(app: App):
    """The request-handler class for `app` (the server makes one handler object per request)."""
    return type("H", (_Handler,), {"app": app})
