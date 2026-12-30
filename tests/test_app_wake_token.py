"""S2: the app's two keys. ~/.keepfold/app.json holds a WAKE token that finds and wakes the
running app and nothing else; the SESSION token stays in the app's memory and opens the rest.
A browser tab is opened by the app itself through a single-use launch nonce (`?o=`)."""

import http.client
import json
import socket
import sys
import time
from pathlib import Path

import pytest
from _app_helpers import app as app
from _app_helpers import call, daytime
from _app_helpers import fakes as fakes
from _app_helpers import vault as vault

from keepfold import brain_client, entry, migrate, prime_hook, taint
from keepfold.app import brain, server
from keepfold.app.server import application, lifecycle

WAKE_GETS = {"/api/job"}
WAKE_POSTS = {"/api/window/show", "/api/window/capture", "/api/window/open-browser"}


def raw_reply(app, method, path, headers, body=b""):
    """(status, response headers lower-cased) of one hand-written request."""
    lines = [f"{method} {path} HTTP/1.0", *(f"{k}: {v}" for k, v in headers.items())]
    if body:
        lines.append(f"Content-Length: {len(body)}")
    with socket.create_connection(("127.0.0.1", app.port), timeout=10) as s:
        s.sendall(("\r\n".join(lines) + "\r\n\r\n").encode() + body)
        data = b""
        while chunk := s.recv(65536):
            data += chunk
    head = data.split(b"\r\n\r\n", 1)[0].decode().split("\r\n")
    out = {k.lower(): v.strip() for k, _, v in (ln.partition(":") for ln in head[1:])}
    return int(head[0].split(" ", 2)[1]), out


def opened(fakes) -> list[str]:
    return [c[1] for c in fakes if c[0] == "open"]


def nonce_of(fakes) -> str:
    """The one link the app opened: a launch nonce, no session key."""
    (url,) = opened(fakes)
    assert url.startswith("http://127.0.0.1:") and "?o=" in url and "t=" not in url
    return url.split("?o=")[1].split("#")[0]


# ---- the file ----------------------------------------------------------------------------


def test_app_json_holds_the_wake_token_only(app):
    assert app.wake_token != app.session_token and app.token == app.session_token
    server._save_state(app)
    st = json.loads(server.state_file().read_text(encoding="utf-8"))
    assert st == {
        "port": app.port,
        "token": app.wake_token,
        "wake_token": app.wake_token,
        "ls": 1,  # reads the local-state pointer (keepfold.localstate.PROTOCOL)
        "pid": st["pid"],
    }
    # the session token is in no file of the (throwaway) home and in no reply the wake token gets
    wake = call(app, "GET", "/api/job", token=app.wake_token)[2]
    wake += call(app, "POST", "/api/window/open-browser", {}, token=app.wake_token)[2]
    assert app.session_token.encode() not in wake
    for p in Path.home().rglob("*"):
        if p.is_file():
            assert app.session_token.encode() not in p.read_bytes(), p


def test_drop_state_removes_only_our_file(app):
    server._save_state(app)
    server._drop_state(app)
    assert not server.state_file().exists()
    server.state_file().write_text(json.dumps({"port": 1, "token": "x", "wake_token": "x"}))
    server._drop_state(app)  # another app's file stays
    assert server.state_file().exists()
    assert json.loads(server.state_file().read_text())["wake_token"] == "x"
    assert [p.name for p in server.state_file().parent.iterdir()] == ["app.json"]  # no leftover


def test_drop_state_never_deletes_a_file_written_after_the_read(app, monkeypatch):
    """Another app starts between our read and our delete: its app.json is not ours to remove."""
    server._save_state(app)
    real = Path.read_text

    def late(self, *a, **k):
        text = real(self, *a, **k)
        server.state_file().write_text(json.dumps({"port": 2, "token": "y", "wake_token": "y"}))
        return text

    monkeypatch.setattr(Path, "read_text", late)
    server._drop_state(app)
    monkeypatch.setattr(Path, "read_text", real)
    assert json.loads(server.state_file().read_text())["wake_token"] == "y"


# ---- what each key opens ------------------------------------------------------------------


def test_the_wake_token_opens_only_wake_routes(app, fakes):
    assert call(app, "GET", "/api/job", token=app.wake_token)[0] == 200
    for path in ("/api/window/show", "/api/window/capture"):
        code, js, _, _ = call(app, "POST", path, {}, token=app.wake_token)
        assert (code, js) == (200, {"shown": False})  # the browser app has no window
    assert call(app, "POST", "/api/window/open-browser", {}, token=app.wake_token)[0] == 200
    # every other route refuses it before anything runs
    for path in sorted(set(app.get) - WAKE_GETS):
        assert call(app, "GET", path, token=app.wake_token)[:2] == (401, {"error": "token"}), path
    for path in sorted(set(app.post) - WAKE_POSTS):
        got = call(app, "POST", path, {}, token=app.wake_token)
        assert got[:2] == (401, {"error": "token"}), path
    # a wake route is not the same path with another method
    assert call(app, "POST", "/api/job", {}, token=app.wake_token)[0] == 401
    assert call(app, "GET", "/api/window/show", token=app.wake_token)[0] == 401
    assert not app.stop.is_set()


def test_window_show_takes_only_a_page_id(app, fakes):
    for bad in ("", 5, "x" * 201):
        code, js, _, _ = call(app, "POST", "/api/window/show", {"read": bad}, token=app.wake_token)
        assert code == 400, bad
    ok = call(app, "POST", "/api/window/show", {"read": "a b"}, token=app.wake_token)
    assert (ok[0], ok[1]) == (200, {"shown": False})  # the browser app has no window


def test_the_wake_token_counts_only_as_the_header(app):
    """Not as `?t=` and not as the cookie."""
    key = app.wake_token
    assert call(app, "GET", f"/api/job?t={key}", token=False)[0] == 401
    host = {"Host": f"127.0.0.1:{app.port}", "Cookie": f"keepfold_t_{app.port}={key}"}
    assert raw_reply(app, "GET", "/api/job", host)[0] == 401
    assert call(app, "GET", "/api/job", token=key + "x")[0] == 401


def test_the_session_token_opens_what_it_did_before(app):
    assert call(app, "GET", "/api/status")[0] == 200
    assert call(app, "GET", "/api/job")[0] == 200
    assert call(app, "POST", "/api/window/show", {})[0] == 200
    assert call(app, "POST", "/api/trust", {"app": "claude-desktop", "trusted": True})[0] == 200
    assert call(app, "GET", "/api/status", token=app.session_token)[0] == 200


# ---- the launch nonce ---------------------------------------------------------------------


def test_open_browser_hands_the_browser_a_single_use_nonce(app, fakes, monkeypatch):
    daytime(monkeypatch)
    code, js, body, _ = call(app, "POST", "/api/window/open-browser", {}, token=app.wake_token)
    assert (code, js) == (200, {"opened": True})
    nonce = nonce_of(fakes)
    assert nonce.encode() not in body
    nav = {"Host": f"127.0.0.1:{app.port}", "Sec-Fetch-Mode": "navigate"}
    code, h = raw_reply(app, "GET", f"/?o={nonce}", nav)
    assert code == 302 and h["location"] == "/"
    cookie = h["set-cookie"]
    assert cookie.startswith(f"keepfold_t_{app.port}={app.session_token};")
    assert "HttpOnly" in cookie and "SameSite=Strict" in cookie
    # the cookie opens the page's data; the same nonce a second time gets nothing
    jar = {"Host": nav["Host"], "Cookie": cookie.split(";")[0]}
    assert raw_reply(app, "GET", "/api/status", jar)[0] == 200
    code, h = raw_reply(app, "GET", f"/?o={nonce}", nav)
    assert code == 401 and "set-cookie" not in h


def test_an_old_or_unknown_nonce_gets_no_cookie(app, fakes, monkeypatch):
    daytime(monkeypatch)
    call(app, "POST", "/api/window/open-browser", {}, token=app.wake_token)
    nonce = nonce_of(fakes)
    nav = {"Host": f"127.0.0.1:{app.port}", "Sec-Fetch-Mode": "navigate"}
    for n in ("nope", nonce[:-1]):
        code, h = raw_reply(app, "GET", f"/manage?o={n}", nav)
        assert code == 401 and "set-cookie" not in h, n
    app.nonces[nonce] = time.monotonic() - 1  # past NONCE_TTL_S
    code, h = raw_reply(app, "GET", f"/?o={nonce}", nav)
    assert code == 401 and "set-cookie" not in h and not app.nonces


def test_a_script_does_not_spend_a_nonce(app, fakes, monkeypatch):
    daytime(monkeypatch)
    call(app, "POST", "/api/window/open-browser", {}, token=app.wake_token)
    nonce = nonce_of(fakes)
    host = {"Host": f"127.0.0.1:{app.port}", "Sec-Fetch-Mode": "cors"}
    _, h = raw_reply(app, "GET", f"/?o={nonce}", host)
    assert "set-cookie" not in h and nonce in app.nonces


def test_nonces_are_few_and_short_lived(app):
    got = [app.mint_nonce() for _ in range(application.NONCE_MAX + 3)]
    assert len(app.nonces) == application.NONCE_MAX and got[0] not in app.nonces
    assert application.NONCE_TTL_S == 15
    assert app.take_nonce(got[-1]) and not app.take_nonce(got[-1])


def test_the_session_link_still_opens_the_page_but_the_wake_link_does_not(app):
    nav = {"Host": f"127.0.0.1:{app.port}", "Sec-Fetch-Mode": "navigate"}
    code, h = raw_reply(app, "GET", f"/manage?t={app.session_token}", nav)
    assert code == 302 and app.session_token in h["set-cookie"]
    code, h = raw_reply(app, "GET", f"/manage?t={app.wake_token}", nav)
    assert code == 200 and "set-cookie" not in h


# ---- the cookie on a trust POST -----------------------------------------------------------


def test_the_cookie_changes_trust_only_from_the_page_itself(app):
    own = f"http://127.0.0.1:{app.port}"
    host = {"Host": f"127.0.0.1:{app.port}", "Content-Type": "application/json"}
    jar = {"Cookie": f"keepfold_t_{app.port}={app.session_token}"}
    body = json.dumps({"app": "claude-desktop", "trusted": True}).encode()

    def post(**extra):
        return raw_reply(app, "POST", "/api/trust", {**host, **jar, **extra}, body)[0]

    assert post(Origin=own) == 200
    assert post(Origin=own, **{"Sec-Fetch-Site": "same-origin"}) == 200
    assert post(Origin=own, **{"Sec-Fetch-Site": "cross-site"}) == 403
    assert post(Origin=own, **{"Sec-Fetch-Site": "same-site"}) == 401
    assert post() == 401  # no Origin
    assert post(Origin="http://evil.example") == 403
    assert (
        raw_reply(app, "POST", "/api/trust", {**host, **jar, "Host": "evil.example"}, body)[0]
        == 403
    )


# ---- the clients ----------------------------------------------------------------------------


def test_running_url_show_and_open_browser_work_against_a_live_app(app, fakes, monkeypatch):
    daytime(monkeypatch)
    server._save_state(app)
    url = server.running_url()
    assert url == f"http://127.0.0.1:{app.port}/?t={app.wake_token}"
    assert app.session_token not in url
    assert server.show_window(url) is False and server.show_capture(url) is False
    assert server.open_browser(url) is True
    nonce_of(fakes)
    # an app.json with only `token` (an older app) still finds the app
    f = server.state_file()
    st = json.loads(f.read_text(encoding="utf-8"))
    f.write_text(json.dumps({k: v for k, v in st.items() if k != "wake_token"}))
    assert server.running_url() == url
    assert server.open_browser("http://127.0.0.1:1/?t=x") is False  # nothing answers there


def test_the_brain_fallback_still_uses_the_wake_key(root, home, monkeypatch):
    """An older MCP server (protocol 1) reads app.json's `token`, the wake value; the app's brain
    answers to it and the warm hook still writes through it."""
    (home / ".keepfold").mkdir(exist_ok=True)
    (home / ".keepfold" / "config.yaml").write_text("app: {warm_hook: true}\n", encoding="utf-8")
    a = server.App(None)
    a.port = 1
    server._save_state(a)
    lifecycle._start_brain(a, False)
    a.root = root
    try:
        file = json.loads(server.state_file().read_text(encoding="utf-8"))
        key = file["token"].encode()
        assert key != a.session_token.encode()
        assert (a.brain.port, key, 1) in brain_client._candidates()
        with socket.create_connection(("127.0.0.1", a.brain.port), timeout=10) as s:
            f = s.makefile("rb")
            hello = json.loads(f.readline())
            n_c = "c" * 64
            mac = brain.mac(key, "c", hello["n"], n_c)
            s.sendall(json.dumps({"v": 1, "n": n_c, "mac": mac}).encode() + b"\n")
            assert json.loads(f.readline())["ok"] is True
        # a write through the warm path: a //pref lands in the vault, once
        monkeypatch.setenv("KEEPFOLD_VAULT", str(root))
        monkeypatch.setattr(sys, "argv", ["keepfold", "prime-hook"])
        raw = json.dumps(
            {
                "session_id": "s2",
                "hook_event_name": "UserPromptSubmit",
                "prompt": "Explain heaps\n//pref: Replies in British English",
            }
        )
        monkeypatch.setattr(taint, "read_stdin", lambda: raw)
        marks, real = [], prime_hook.answer
        monkeypatch.setattr(
            prime_hook,
            "answer",
            lambda *a, **k: marks.append(k.get("mark_first", True)) or real(*a, **k),
        )
        entry.main()
        assert marks == [False]  # the app's brain answered it (the cold path marks first)
        prefs = (root / "me" / "preferences.md").read_text(encoding="utf-8")
        assert prefs.count("British English") == 1
    finally:
        a.brain.close()
        server._drop_state(a)


@pytest.mark.parametrize("old", [{"token": "T"}, {"token": "T", "wake_token": "W"}])
def test_migrate_reads_the_wake_token_first(tmp_path, monkeypatch, old):
    seen = []

    class Conn:
        def __init__(self, *a, **k):
            pass

        def request(self, method, path, headers=None):
            seen.append(headers)

        def getresponse(self):
            return type("R", (), {"status": 200})()

        def close(self):
            pass

    monkeypatch.setattr(http.client, "HTTPConnection", Conn)
    (tmp_path / "app.json").write_text(json.dumps({"port": 1, **old}))
    assert migrate._old_app(tmp_path) is True
    assert seen[0]["X-Cortex-Token"] == old.get("wake_token", "T")


def test_open_browser_takes_a_page_id_and_opens_it_on_the_nonce_link(app, fakes):
    for bad in ("", 5, "x" * 201):
        got = call(app, "POST", "/api/window/open-browser", {"read": bad}, token=app.wake_token)
        assert got[0] == 400, bad
    ok = call(app, "POST", "/api/window/open-browser", {"read": "a b/c"}, token=app.wake_token)
    assert (ok[0], ok[1]) == (200, {"opened": True})
    (opened,) = [c[1] for c in fakes if c[0] == "open"]
    assert "?o=" in opened and app.token not in opened and opened.endswith("#read=a%20b%2Fc")
