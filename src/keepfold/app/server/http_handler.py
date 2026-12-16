"""The HTTP request handler: host, origin and token checks, the static pages, the JSON routes,
the streamed chat turn and the upload."""

from __future__ import annotations

import hmac
import html
import json
import os
import secrets
import threading
import unicodedata
from http.server import BaseHTTPRequestHandler
from pathlib import PurePosixPath
from urllib.parse import parse_qs, unquote, urlsplit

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
    expired,
    reopen,
    snapshot_name,
)

__all__ = (
    "MAX_BODY",
    "KEEPALIVE_S",
    "_handler",
)


MAX_BODY = 64 * 1024


# ---- jobs -------------------------------------------------------------------------------------


KEEPALIVE_S = 3  # seconds between {"t": "wait"} lines while a chat answer is quiet


# ---- HTTP -----------------------------------------------------------------------------------


def _handler(app: App):
    class H(BaseHTTPRequestHandler):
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
            given = self.headers.get("X-Keepfold-Token") or query_token or ""
            if not hmac.compare_digest(given.encode(), app.token.encode()):
                if self.command == "GET" and urlsplit(self.path).path == "/":
                    self._send(
                        401, expired(update.mode() == "installer"), "text/html; charset=utf-8"
                    )
                else:
                    self._send(401, {"error": "token"})
                return False
            app.touch()
            return True

        def do_GET(self):
            url = urlsplit(self.path)
            static = STATIC.get(url.path)
            qt = (parse_qs(url.query).get("t") or [None])[0] if static else None
            if not self._gate(qt, need_token=not static):
                return
            if static:
                path, ctype = static
                # the key goes only into a page opened with it
                ok = bool(qt) and hmac.compare_digest(qt.encode(), app.token.encode())
                key = app.token if ok else ""
                if url.path == "/":
                    try:
                        app.need_root()
                    except ValueError:  # first run: no vault yet, so Setup
                        self._redirect("/manage" + (f"?t={key}" if key else "") + "#setup")
                        return
                data = path.read_bytes()
                if url.path in PAGES:
                    data = data.replace(b"{{T}}", key.encode()).replace(
                        b"{{REOPEN}}", html.escape(reopen()).encode()
                    )
                    if url.path != "/capture":
                        data = data.replace(b"{{READONLY}}", app.banner(), 1)
                    data = i18n.fill_page(data.decode(), PAGES[url.path])[0].encode()
                self._send(200, data, ctype)
            elif url.path == "/api/vault/snapshot":  # Export snapshot in the browser: a download
                self._run(
                    app.snapshot,
                    ctype="text/html; charset=utf-8",
                    extra={"Content-Disposition": f'attachment; filename="{snapshot_name()}"'},
                )
            elif url.path in app.get:
                self._run(
                    app.get[url.path], *([parse_qs(url.query)] if url.path in QUERY_GETS else [])
                )
            elif url.path in app.post:
                self._send(405, {"error": "use POST"})
            else:
                self._send(404, {"error": "not found"})

        def do_POST(self):
            path = urlsplit(self.path).path
            if not self._gate():
                return
            if path not in app.post:
                self._send(
                    405 if path in app.get or path in STATIC else 404, {"error": "not found"}
                )
                return
            ctype = self.headers.get("Content-Type", "").split(";")[0].strip().lower()
            if path == UPLOAD:
                self._upload(ctype)
                return
            if ctype != "application/json":
                self._send(415, {"error": "Content-Type must be application/json"})
                return
            try:
                n = int(self.headers.get("Content-Length", ""))
            except ValueError:
                self._send(411, {"error": "length"})
                return
            if not 0 <= n <= (PICTURE_MAX * 3 // 2 if path == PICTURE else MAX_BODY):
                self.close_connection = True
                self._send(413, {"error": "too large"})
                return
            self._drained = True
            try:
                body = json.loads(self.rfile.read(n) or b"{}")
            except ValueError, UnicodeDecodeError, RecursionError:
                body = None
            if not isinstance(body, dict):
                self._send(400, {"error": "the body must be a JSON object"})
                return
            if path == "/api/chat":
                self._chat(body)
                return
            status.forget()  # an action: Status asks its slow probes again
            self._run(app.post[path], body)

        def _chat(self, body: dict):
            """Stream one chat turn as NDJSON on this thread (not a job: chat works while an
            import runs). The client going away sets cancel; the partial answer is kept."""
            from keepfold import chat, localllm

            try:
                vault, cid, text = app.chat_begin(body)
            except Busy as e:
                self._send(409, {"error": str(e)})
                return
            except ValueError as e:
                self._send(400, {"error": str(e)[:500]})
                return
            cancel, ended, wlock = threading.Event(), threading.Event(), threading.Lock()

            def emit(ev: dict):
                if cancel.is_set():
                    return
                app.touch()
                with wlock:  # the keepalive thread writes too
                    if ended.is_set():
                        return
                    try:
                        self.wfile.write(json.dumps(ev).encode() + b"\n")
                        self.wfile.flush()
                    except OSError:  # BrokenPipe, ConnectionReset/Aborted: the page stopped
                        cancel.set()
                    if ev.get("t") in ("done", "err"):
                        ended.set()

            def keepalive():
                # a closed page shows only on a write: while the model reads or reasons quietly,
                # write now and then, so Stop ends the turn (and frees the slot) early
                while not ended.wait(KEEPALIVE_S):
                    emit({"t": "wait"})

            try:
                self.close_connection = True  # no length: the end of the answer ends the body
                self._head(200, "application/x-ndjson", None)
                threading.Thread(target=keepalive, daemon=True, name="chat-keepalive").start()
                # local only, never cloudllm; looked up only when the turn needs the model. An
                # attached file (C1) is asked like any question: the person asked, so the
                # configured local model may start, as for every Chat turn
                files = app.files.get(body.get("files"))
                chat.reply(
                    vault,
                    cid,
                    text,
                    localllm.find,
                    emit,
                    cancel,
                    files=files,
                    settings=app.reply_settings(emit),  # D-16: the Hello pass
                    pages=body.get("pages"),
                )  # UX-B: ids picked with "#"
            except Exception as e:  # noqa: BLE001  (the type only: a message could quote a page)
                emit(
                    {
                        "t": "err",
                        "code": "internal",
                        "message": f"internal error ({type(e).__name__})",
                    }
                )
            finally:
                ended.set()
                app.chatting.release()
                app.piggyback()  # C8: the model is warm; a short fact-harvest pass

        def _upload(self, ctype: str):
            """Stream an export to ~/.keepfold/tmp/upload-<id>-<stem><ext>, owner-only (0600).
            Of the client's name (X-Keepfold-Name) only the extension and up to 40 letters,
            digits, combining marks, _ and - of its stem are kept: `importers.detect` reads
            names such as MyActivity.json. The size is capped at MAX_UPLOAD."""
            self.close_connection = True  # a refused body is left unread
            if ctype != "application/octet-stream":
                self._send(415, {"error": "Content-Type must be application/octet-stream"})
                return
            raw = unquote(self.headers.get("X-Keepfold-Name", ""))
            name = PurePosixPath(raw.replace("\\", "/"))
            ext = name.suffix.lower()
            if ext not in UPLOAD_EXT:
                self._send(
                    400,
                    {
                        "error": "Add the export as it came: a .zip, .json, .html, .md, "
                        ".txt, .ics, .mbox, .pdf, .docx, .apkg or .colpkg "
                        "file."
                    },
                )
                return
            # letters, digits and combining marks of any script (Devanagari vowel signs are
            # marks), so takeout.activity_file still knows MeineAktivitäten or मेरीगतिविधि
            stem = "".join(
                c
                for c in unicodedata.normalize("NFC", name.stem)
                if c.isalnum() or c in "_-" or unicodedata.category(c)[0] == "M"
            )[:40]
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
            d = actions.tmp_dir()
            d.mkdir(mode=0o700, parents=True, exist_ok=True)  # Windows: the profile's own ACL
            uid = secrets.token_hex(8)
            p, left = d / f"upload-{uid}{'-' * bool(stem)}{stem}{ext}", n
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
            app.uploads[uid] = p
            self._send(200, {"upload": uid, "size": n})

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
                if getattr(e, "code", None) == "read_only":  # G08: fixed text, no note text
                    self._send(423, {"error": str(e)})
                    return
                self._send(500, {"error": f"internal error ({type(e).__name__})"})

        def _refuse(self):
            self._send(405, {"error": "method"})

        do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _refuse  # noqa: N815

    return H
