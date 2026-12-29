"""`keepfold app`: auth (401 and 403, POST with JSON only, GET never changes anything) and the
status shapes with their cached slow probes. Nothing runs `claude`, installs or downloads:
every subprocess, opener and runner probe is faked (tests/_app_helpers.py). Other test files
import this module's fixtures and call helpers."""

import http.client
import socket
import threading
import time

import pytest
from _app_helpers import _install as _install
from _app_helpers import _serve as _serve
from _app_helpers import app as app
from _app_helpers import call as call
from _app_helpers import chat_stream as chat_stream
from _app_helpers import daytime as daytime
from _app_helpers import embed as embed
from _app_helpers import fakes as fakes
from _app_helpers import llm as llm
from _app_helpers import snapshot
from _app_helpers import vault as vault
from _app_helpers import wait_job as wait_job

from keepfold import ai_apps
from keepfold.app import server, status

pytestmark = pytest.mark.usefixtures("home")

REAL_KEPT = status.kept  # before conftest's fixture makes every probe fresh


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# ---- auth ----------------------------------------------------------------------------------


def test_no_token_401_and_the_page_takes_it_from_the_url(app):
    assert call(app, "GET", "/api/status", token=False)[0] == 401
    assert call(app, "GET", "/api/status", token="wrong")[0] == 401
    # the page shell holds no data, so a reload without the key still loads it (the tab keeps
    # the key in sessionStorage); every API call still needs the key
    status_, _, raw, _ = call(app, "GET", "/manage", token=False)
    assert status_ == 200 and app.token.encode() not in raw
    status_, _, raw, r = call(app, "GET", f"/manage?t={app.token}", token=False)
    assert status_ == 200 and f"./next.js?v={server.build_id()}".encode() in raw
    assert app.token.encode() not in raw  # the key stays in the address, never in the page
    assert b"<script>" not in raw and b"{{" not in raw  # no inline script
    csp = r.getheader("Content-Security-Policy")
    assert "default-src 'self'" in csp and "unsafe" not in csp
    assert r.getheader("Referrer-Policy") == "no-referrer"
    # the build's files load without the key (the key reaches the page, not its assets)
    assert call(app, "GET", f"/next.js?t={app.token}", token=False)[0] == 200
    assert call(app, "GET", f"/next.css?t={app.token}", token=False)[0] == 200
    # FX4: the browser asks for /favicon.ico without the key: the app's icon, not a 401
    st, _, body, r = call(app, "GET", "/favicon.ico", token=False)
    assert st == 200 and body == (server.WEB.parent / "keepfold.ico").read_bytes()
    assert r.getheader("Content-Type") == "image/x-icon"
    assert call(app, "GET", "/favicon.png", token=False)[0] == 401  # only that path


def test_home_is_the_live_dashboard(app):
    """`/` is the one document (the page /manage serves, which draws Home from the address),
    filled live from /api/home: no inline script or style and no data in the page; its files
    load without the key; every API call still needs it."""
    status_, _, raw, r = call(app, "GET", f"/?t={app.token}", token=False)
    assert status_ == 200 and b'id="data"' not in raw and b"{{" not in raw
    assert b"<script>" not in raw and b"<style>" not in raw and b"http-equiv" not in raw
    for name in ("next.css", "next.js"):
        assert f"./{name}?v={server.build_id()}".encode() in raw
        st, _, body, rr = call(app, "GET", f"/{name}", token=False)
        assert st == 200 and body == (server.WEB / name).read_bytes()
        assert rr.getheader("Content-Security-Policy") == server.CSP
    assert (
        b"dash.js" not in raw and raw == call(app, "GET", f"/manage?t={app.token}", token=False)[2]
    )
    # the snapshot's build is still served, though no live page loads it
    for name in ("dash.css", "dash.js"):
        st, _, body, rr = call(app, "GET", f"/{name}", token=False)
        assert st == 200 and body == (server.WEB / name).read_bytes()
        assert rr.getheader("Content-Security-Policy") == server.CSP
    # the old page's files and the trial route are gone (the engine is inside next.js and dash.js)
    for gone in ("dashboard.css", "d3.v7.min.js", "brain3d.js", "dashboard.js", "next-dash"):
        assert call(app, "GET", f"/{gone}")[0] == 404, gone
    csp = r.getheader("Content-Security-Policy")
    assert "default-src 'self'" in csp and "unsafe" not in csp
    assert r.getheader("Referrer-Policy") == "no-referrer"
    raw = call(app, "GET", "/?t=wrong", token=False)[2]
    assert app.token.encode() not in raw and f"./next.js?v={server.build_id()}".encode() in raw
    assert call(app, "GET", "/api/home", token=False)[0] == 401
    assert call(app, "GET", "/api/home/version", token="wrong")[0] == 401
    assert call(app, "GET", "/api/home/version")[0] == 200
    assert call(app, "POST", "/", {})[0] == 405


def test_hand_over_re_encodes_the_query(app):
    # a decoded CR LF in a value must not reach the Location header as a header break
    c = http.client.HTTPConnection("127.0.0.1", app.port, timeout=30)
    c.request("GET", f"/manage?t={app.token}&x=a%0d%0ab", headers={"Sec-Fetch-Mode": "navigate"})
    r = c.getresponse()
    assert r.status == 302 and r.getheader("Location") == "/manage?x=a%0D%0Ab"


def test_first_run_home_goes_to_setup(home):
    srv, a = _serve(None)
    try:
        st, _, _, r = call(a, "GET", f"/?t={a.token}", token=False)
        assert st == 302 and r.getheader("Location") == f"/manage?t={a.token}#setup"
        st, _, _, r = call(a, "GET", "/", token=False)
        assert st == 302 and r.getheader("Location") == "/manage#setup"
        assert call(a, "GET", "/manage", token=False)[0] == 200
    finally:
        srv.shutdown()
        srv.server_close()


def test_start_tries_the_fixed_port_first(vault, monkeypatch):
    """One origin across launches keeps the page's theme and brain style; a taken port falls
    back to any free one."""
    other = socket.socket()
    other.bind(("127.0.0.1", 0))
    other.listen()
    try:
        for port, busy in ((_free_port(), False), (other.getsockname()[1], True)):
            monkeypatch.setattr(server, "PORT", port)
            srv, a, url = server.start(vault, echo=lambda *x: None)
            try:
                assert (a.port == port) is not busy and url.startswith(
                    f"http://127.0.0.1:{a.port}/"
                )
            finally:
                server.finish(srv, a)
    finally:
        other.close()


def test_wrong_host_or_origin_403(app):
    assert call(app, "GET", "/api/status", host="evil.example:80")[0] == 403
    assert call(app, "GET", "/api/status", host=f"127.0.0.1:{app.port + 1}")[0] == 403
    assert call(app, "GET", "/api/status", origin="http://evil.example")[0] == 403
    assert call(app, "POST", "/api/quit", {}, origin="null")[0] == 403
    assert call(app, "GET", "/api/status", origin=f"http://127.0.0.1:{app.port}")[0] == 200
    assert call(app, "GET", "/api/status", host=f"localhost:{app.port}")[0] == 200
    assert not app.stop.is_set()


def test_writes_need_post_with_json(app):
    assert call(app, "POST", "/api/quit", {}, ctype="text/plain")[0] == 415
    assert call(app, "POST", "/api/quit", {}, token=False)[0] == 401
    assert call(app, "GET", "/api/quit")[0] == 405
    assert call(app, "PUT", "/api/quit", {})[0] == 405
    assert not app.stop.is_set()
    assert call(app, "POST", "/api/quit", {})[0] == 200
    assert app.stop.is_set()


def test_get_never_changes_anything(app, vault, home, fakes):
    (home / ".cursor").mkdir()
    before = snapshot(home, vault)
    for path in [*app.get, *app.post]:  # a site or passage with none named: not found
        code = call(app, "GET", path)[0]
        assert code in (
            (404,)
            if path in ("/api/home/site", "/api/home/page", "/api/chat/passage", "/api/home/mesh")
            else (400,)  # Then and now with no day: the sentence, never a 500
            if path == "/api/then"
            else (200, 405)
        ), path
    after = snapshot(home, vault)
    # /api/home lays the brain out once and keeps it there, and stores the blob it drew and
    # its build's memo for the next start: view caches, as the dashboard's
    # and the search index, a cache: index.db, its -wal and -shm
    for name in (
        "brain-layout.json",
        "brain-blob.json",
        "brain-memo.json",
        "index.db",
        "index.db-wal",
        "index.db-shm",
    ):
        after.pop(str(vault / ".keepfold" / name), None)
    assert after == before
    assert app.jobs.cur is None and not app.stop.is_set()
    assert fakes == []  # A1/A10: no page load runs a program (no schtasks query any more)


# ---- status --------------------------------------------------------------------------------


def test_status_shapes(app, vault):
    _, js, _, _ = call(app, "GET", "/api/status")
    assert js["first_run"] is False and js["vault"] == str(vault.resolve())
    ids = [r["id"] for r in js["rows"]]
    assert ids == ["vault", "backup", "disk", "git", "embed", "apps", "llm", "history"]
    for r in js["rows"]:
        assert r["state"] in ("ok", "warn", "off") and r["label"] and r["detail"]
    v = js["rows"][0]
    assert v["state"] == "ok" and v["count"] > 0
    for path in ("/api/connect", "/api/llm", "/api/browse", "/api/vault", "/api/setup"):
        code, body, _, _ = call(app, "GET", path)
        assert code == 200 and isinstance(body, dict), path
    _, llm, _, _ = call(app, "GET", "/api/llm")
    assert llm["enabled"] is False and llm["lms"] is None and llm["ollama"] is None


def test_status_keeps_its_slow_probes_and_asks_again_after_an_action(app, monkeypatch):
    """The Status board's slow probes (runners, `lms`) are kept: a second
    read answers at once without asking them; any POST, a finished job and Check again
    (?fresh=1) ask again; a stale answer is refreshed in the background."""
    monkeypatch.setattr(status, "kept", REAL_KEPT)
    status.forget()
    asked = []

    hold, finished = threading.Event(), []

    def slow_ollama():
        asked.append("ollama")
        if len(asked) >= 4:  # the background refresh: held, so a read that waited on it shows
            hold.wait(10)
            finished.append(1)
        return ["qwen3:1.7b"]

    monkeypatch.setattr(status, "ollama_models", slow_ollama)
    first = call(app, "GET", "/api/status")[1]
    assert asked == ["ollama"]
    again = call(app, "GET", "/api/status")[1]
    assert len(asked) == 1  # kept
    assert again["rows"] == first["rows"]
    call(app, "GET", "/api/status?fresh=1")  # Check again
    assert len(asked) == 2
    call(app, "POST", "/api/whats_new/seen", {})  # any action
    call(app, "GET", "/api/status")
    assert len(asked) == 3
    monkeypatch.setattr(status, "KEEP_S", 0.0)  # stale: the kept answer now, a fresh one behind
    assert call(app, "GET", "/api/status")[1]["rows"] == first["rows"]  # the kept answer, now
    assert not finished  # the fresh one is still running behind it: the read did not wait
    for _ in range(50):
        if len(asked) == 4:
            break
        time.sleep(0.05)
    assert len(asked) == 4
    hold.set()
    status.forget()


def test_status_is_warmed_at_start_and_reads_meanwhile_do_not_ask_again(app, monkeypatch):
    """`warm_status` (run by `start`) asks the slow probes once in the background; a read made
    meanwhile answers at once (those rows say Checking, tests/test_status_checking.py) instead
    of asking again, and reads after the warm-up are kept."""
    monkeypatch.setattr(status, "kept", REAL_KEPT)
    status.forget()
    asked = []
    monkeypatch.setattr(status, "ollama_models", lambda: (asked.append(1), time.sleep(0.5), [])[2])
    app.warm_status()
    assert call(app, "GET", "/api/status")[0] == 200
    app.warming.join()
    assert asked == [1]  # asked once, not twice
    call(app, "GET", "/api/status")
    assert asked == [1]
    status.forget()


def test_setup_keeps_its_slow_probes_and_the_warm_up_asks_them(app, monkeypatch):
    """Settings opens on Setup until it is done: its runner probes (~2.7 s on Windows), also
    the Local model page's, are asked by the warm-up at start and kept, so neither page's
    first read waits on them; any action asks again."""
    monkeypatch.setattr(status, "kept", REAL_KEPT)
    status.forget()
    asked = []
    monkeypatch.setattr(status, "ollama_models", lambda: (asked.append(1), time.sleep(0.4), [])[2])
    app.warm_status()
    app.warming.join()
    n = len(asked)
    assert n >= 1
    for path in ("/api/setup", "/api/llm"):  # Setup and the Local model page
        assert call(app, "GET", path)[0] == 200
        assert len(asked) == n, path  # kept from the warm-up
    call(app, "POST", "/api/whats_new/seen", {})  # any action
    call(app, "GET", "/api/setup")
    assert len(asked) == n + 1
    status.forget()


def test_status_logs_only_unexpected_errors(monkeypatch, caplog):
    """T8: a runner that is not running stays silent; a bug is logged and still reads as
    "not available"."""
    from keepfold import browse, localllm

    assert status.ollama_models() is None and status.browse_settings()["available"] is True
    assert not caplog.records  # the fixture's runner raises OSError: an expected state

    def boom(*a, **k):
        raise RuntimeError("bug")

    monkeypatch.setattr(localllm, "_request", boom)
    monkeypatch.setattr(browse, "load_settings", boom)
    assert status.ollama_models() is None and status.browse_settings() == {"available": False}
    assert [r.levelname for r in caplog.records] == ["ERROR", "ERROR"]
    assert all(r.exc_info for r in caplog.records)


def test_lands_on_setup_until_the_vault_and_an_app_or_a_skipped_connect(app, monkeypatch):
    """Status once the vault is set up and an AI app is connected, or Connect
    was skipped; the skip is kept in ~/.keepfold/config.yaml and un-skipping clears it."""
    from keepfold import taint

    taint.write_config({"app": {"other": 1}})
    assert call(app, "GET", "/api/status")[1]["land"] == "setup"  # vault only
    assert call(app, "GET", "/api/setup")[1]["connect_skipped"] is False
    assert call(app, "POST", "/api/setup/skip", {"skipped": True})[0] == 200
    assert taint.config()["app"] == {"other": 1, "connect_skipped": True}
    assert call(app, "GET", "/api/status")[1]["land"] == "status"
    assert call(app, "GET", "/api/setup")[1]["connect_skipped"] is True
    assert call(app, "POST", "/api/setup/skip", {"skipped": False})[0] == 200
    assert taint.config()["app"] == {"other": 1}
    assert call(app, "GET", "/api/status")[1]["land"] == "setup"
    assert call(app, "POST", "/api/setup/skip", {"skipped": "yes"})[0] == 400
    monkeypatch.setattr(ai_apps, "describe", lambda base: [{"label": "Claude", "connected": True}])
    assert call(app, "GET", "/api/status")[1]["land"] == "status"


def test_the_welcome_guide_is_done_once_and_keeps_the_other_app_keys(app):
    """WG: Finish, Skip, Esc or close posts welcome_done: true into config.yaml's `app:` (the
    other keys kept); only true is accepted, and /api/setup reports it."""
    from keepfold import taint

    taint.write_config({"app": {"other": 1, "first_run_hidden": True}})
    assert call(app, "GET", "/api/setup")[1]["welcome_done"] is False
    # the page's quick look at boot: no probes, just the flag and whether a vault is set up
    assert call(app, "GET", "/api/app/welcome")[1] == {"welcome_done": False, "vault": True}
    for bad in (
        {"welcome_done": False},
        {"welcome_done": "yes"},
        {},
        {"welcome_done": True, "other": 2},
    ):
        assert call(app, "POST", "/api/app/welcome", bad)[0] == 400, bad
    assert taint.config()["app"] == {"other": 1, "first_run_hidden": True}
    assert call(app, "POST", "/api/app/welcome", {"welcome_done": True})[1] == {
        "welcome_done": True
    }
    assert taint.config()["app"] == {"other": 1, "first_run_hidden": True, "welcome_done": True}
    assert call(app, "GET", "/api/setup")[1]["welcome_done"] is True
    assert call(app, "GET", "/api/app/welcome")[1]["welcome_done"] is True


def test_llm_board_shows_a_refused_config(app):
    """The Local model page reads `localllm.status`, so a cloud model says why."""
    from keepfold import taint

    taint.write_config({"localllm": {"enabled": True, "model": "gpt-oss:120b-cloud"}})
    _, llm, _, _ = call(app, "GET", "/api/llm")
    assert "cloud model is refused" in llm["error"]
    taint.write_config({"localllm": {"enabled": True}})
    assert call(app, "GET", "/api/llm")[1]["error"] is None


def test_first_run_without_a_vault():
    srv, a = _serve(None)
    try:
        _, js, _, _ = call(a, "GET", "/api/status")
        assert js["first_run"] is True and js["rows"][0]["state"] == "off"
        code, body, _, _ = call(a, "POST", "/api/vault/backup", {})
        assert code == 400 and "notes folder" in body["error"]
    finally:
        srv.shutdown()
        srv.server_close()


def test_run_prints_the_link_and_quits(vault, monkeypatch):
    daytime(monkeypatch)
    lines: list[str] = []
    t = threading.Thread(
        target=server.run,
        args=(vault,),
        kwargs={"open_browser": False, "echo": lines.append},
        daemon=True,
    )
    t.start()
    for _ in range(100):
        if lines:
            break
        time.sleep(0.05)
    url = lines[0].split(": ", 1)[1]
    port, token = int(url.split(":")[2].split("/")[0]), url.split("?t=")[1]
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    c.request(
        "POST",
        "/api/quit",
        body=b"{}",
        headers={
            "Host": f"127.0.0.1:{port}",
            "X-Keepfold-Token": token,
            "Content-Type": "application/json",
        },
    )
    assert c.getresponse().status == 200
    t.join(15)
    assert not t.is_alive()
