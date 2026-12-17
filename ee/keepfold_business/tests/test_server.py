"""B1: the app (Host allowlist, headers, pinned config, body caps, jobs), TLS 1.3 only, the disk
check, zero egress, `init` and `doctor`. No network beyond 127.0.0.1."""

from __future__ import annotations

import hashlib
import re
import socket
import ssl
import threading
import time

import pytest
from keepfold_business import cli, config, server, tls
from keepfold_business import root as rootmod
from keepfold_business.config import ConfigError, TeamConfig
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse
from starlette.routing import Route
from typer.testing import CliRunner

from keepfold import egress, taint

# ---- the app -------------------------------------------------------------------------------------


def test_host_allowlist(https_app):
    c = https_app([Route("/p", lambda r: PlainTextResponse("ok"))])
    assert c.get("/p").status_code == 200
    assert c.get("/p", headers={"host": "team.test:8443"}).status_code == 200
    for bad in ("evil.test", "team.test.evil.test", "127.0.0.1", ""):
        assert c.get("/p", headers={"host": bad}).status_code == 400, bad


def test_security_headers_on_every_answer(https_app):
    c = https_app([Route("/p", lambda r: PlainTextResponse("ok"))])
    for r in (c.get("/p"), c.get("/missing"), c.get("/p", headers={"host": "evil.test"})):
        h = r.headers
        assert h["content-security-policy"] == server.CSP
        assert "default-src 'self'" in h["content-security-policy"]
        assert h["strict-transport-security"].startswith("max-age=")
        assert h["cache-control"] == "no-store" and h["x-content-type-options"] == "nosniff"
        assert h["x-frame-options"] == "DENY"


def test_deny_by_default_no_routes_no_docs(https_app):
    c = https_app()
    for path in ("/", "/docs", "/openapi.json", "/api/chat", "/mcp"):
        assert c.get(path).status_code == 404


def test_body_cap(team_root, team_cfg, https_app):
    async def echo(request: Request):
        return JSONResponse({"n": len(await request.body())})

    c = https_app([Route("/e", echo, methods=["POST"])])
    cap = team_cfg.max_body_bytes
    assert c.post("/e", content=b"x" * 10).json() == {"n": 10}
    assert c.post("/e", content=b"x" * (cap + 1)).status_code == 413

    def chunks():  # no Content-Length: counted as it arrives
        for _ in range(cap // 1000 + 2):
            yield b"x" * 1000

    assert c.post("/e", content=chunks()).status_code == 413


def test_requests_run_under_the_pinned_config(team_root, https_app):
    seen = {}

    async def look(request):
        seen.update(taint.config())
        return PlainTextResponse("ok")

    c = https_app([Route("/l", look)])
    assert taint.config() == {}
    c.get("/l")
    assert seen["vault"] == str(team_root)
    assert seen["git"]["enabled"] is False and seen["app"]["night"] is False
    assert taint.config() == {}  # not left set after the request


def test_jobs_run_in_the_lifespan_pinned_and_a_failure_does_not_stop_them(team_root, https_app):
    ran = threading.Event()
    seen, runs = {}, []

    def tick():
        runs.append(1)
        seen.update(taint.config())
        if len(runs) == 1:
            raise RuntimeError("boom: secret text")
        ran.set()

    async def once():
        runs.append("async")

    c = https_app([], [server.Job("tick", tick, every=0.05), server.Job("once", once)])
    assert ran.wait(5)
    assert "async" in runs and seen["vault"] == str(team_root)
    assert c.app.state.task_group is not None
    assert c.app.state.root == team_root


def test_a_failed_job_logs_its_type_only(https_app, caplog):
    def bad():
        raise ValueError("page text: the secret")

    caplog.set_level("ERROR", logger="keepfold_business.server")
    https_app([], [server.Job("bad", bad)])
    deadline = time.time() + 5
    while "bad failed" not in caplog.text and time.time() < deadline:
        time.sleep(0.02)
    assert "bad failed: ValueError" in caplog.text and "secret" not in caplog.text


# ---- TLS -----------------------------------------------------------------------------------------


def test_generated_certificate_names_and_fingerprint(team_root):
    cfg = TeamConfig(hosts=("team.example", "10.1.2.3", "localhost"))
    m = tls.ensure(team_root, cfg)
    assert tls.names(tls.load_cert(m.cert)) == {"team.example", "10.1.2.3", "localhost"}
    assert re.fullmatch(r"([0-9A-F]{2}:){31}[0-9A-F]{2}", tls.fingerprint(m.ca))
    assert tls.ensure(team_root, cfg).cert.read_bytes() == m.cert.read_bytes()  # kept
    ca_before = m.ca.read_bytes()
    m2 = tls.ensure(team_root, TeamConfig(hosts=("other.example",)))  # new names: new server cert
    assert tls.names(tls.load_cert(m2.cert)) == {"other.example"}
    assert m2.ca.read_bytes() == ca_before  # the CA members pinned stays


def test_firms_own_pem_files(team_root, tmp_path):
    cfg = TeamConfig(tls="files", tls_cert=str(tmp_path / "c.pem"), tls_key=str(tmp_path / "k.pem"))
    with pytest.raises(ConfigError):
        tls.ensure(team_root, cfg)
    (tmp_path / "c.pem").write_text("x")
    (tmp_path / "k.pem").write_text("x")
    m = tls.ensure(team_root, cfg)
    assert m.ca is None and m.cert.name == "c.pem"
    with pytest.raises(ConfigError):  # tls: files needs both paths
        config.from_dict({"tls": "files"})


@pytest.fixture
def live(team_root):
    """The real server on 127.0.0.1 (an ephemeral port) with the generated certificate."""
    import uvicorn

    cfg = TeamConfig(hosts=("localhost", "127.0.0.1"))
    m = tls.ensure(team_root, cfg)
    app = server.build_app(team_root, cfg, [Route("/p", lambda r: PlainTextResponse("ok"))], [])
    srv = uvicorn.Server(server.uvicorn_config(app, cfg, m, host="127.0.0.1", port=0))
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    deadline = time.time() + 10
    while not srv.started and time.time() < deadline:
        time.sleep(0.02)
    assert srv.started
    port = srv.servers[0].sockets[0].getsockname()[1]
    yield port, m.ca
    srv.should_exit = True
    t.join(10)


def _client_ctx(ca, version):
    ctx = ssl.create_default_context(cafile=str(ca))
    ctx.minimum_version = ctx.maximum_version = version
    return ctx


def _get(port, ctx):
    with (
        socket.create_connection(("127.0.0.1", port), timeout=5) as raw,
        ctx.wrap_socket(raw, server_hostname="localhost") as s,
    ):
        s.sendall(b"GET /p HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n")
        data = b""
        while chunk := s.recv(4096):
            data += chunk
        return s.version(), data


def test_tls13_works_tls12_is_refused_hsts_set(live):
    port, ca = live
    version, data = _get(port, _client_ctx(ca, ssl.TLSVersion.TLSv1_3))
    assert version == "TLSv1.3" and data.startswith(b"HTTP/1.1 200")
    assert b"strict-transport-security" in data.lower()
    with pytest.raises(ssl.SSLError):
        _get(port, _client_ctx(ca, ssl.TLSVersion.TLSv1_2))


def test_a_certificate_for_other_names_fails_verification(live):
    port, ca = live
    ctx = _client_ctx(ca, ssl.TLSVersion.TLSv1_3)
    with (
        pytest.raises(ssl.SSLCertVerificationError),
        socket.create_connection(("127.0.0.1", port), timeout=5) as raw,
    ):
        ctx.wrap_socket(raw, server_hostname="not-in-the-cert.example")


# ---- serve's refusals ----------------------------------------------------------------------------


def _fde(on: bool):
    """A Windows probe: BitLocker 1 (on) or 0 (off) for any drive."""
    return lambda args: (0, "1\n" if on else "0\n") if args[0] == "powershell" else (1, "")


@pytest.fixture
def made(tmp_path):
    root = tmp_path / "t"
    assert rootmod.init_root(root, hosts=["localhost"]) == 0
    return root


def test_serve_refuses_an_unencrypted_disk_without_the_flag(made, capsys):
    assert server.serve(made, runner=_fde(False), system="Windows", run=False) == 3
    err = capsys.readouterr().err
    assert "Refusing to start" in err and "BitLocker" in err
    unknown = lambda a: (127, "")  # noqa: E731
    assert server.serve(made, runner=unknown, system="Windows", run=False) == 3


def test_serve_starts_encrypted_and_with_the_flag_shows_a_banner(made, capsys):
    assert server.serve(made, runner=_fde(True), system="Windows", run=False) == 0
    assert "UNENCRYPTED" not in capsys.readouterr().err
    assert (
        server.serve(
            made, runner=_fde(False), system="Windows", run=False, accept_unencrypted_disk=True
        )
        == 0
    )
    assert "UNENCRYPTED" in capsys.readouterr().err


def test_a_refused_disk_makes_no_private_key(tmp_path):
    root = tmp_path / "t"
    for d in rootmod.DIRS:
        (root / d).mkdir(parents=True)
    assert server.serve(root, runner=_fde(False), system="Windows", run=False) == 3
    assert not (root / "server" / "tls" / "ca.key").exists()


def test_serve_audits_the_accepted_flag(made, monkeypatch):
    calls = []
    monkeypatch.setattr(rootmod, "audit", lambda root, action, **meta: calls.append((action, meta)))

    class Fake:  # no socket: only that serve would run the server
        def __init__(self, config): ...
        def run(self): ...

    monkeypatch.setattr("uvicorn.Server", Fake)
    assert (
        server.serve(made, runner=_fde(False), system="Windows", accept_unencrypted_disk=True) == 0
    )
    assert calls == [("server.start", {"unencrypted_disk": True}), ("server.stop", {})]


def test_zero_egress_refuses_a_cloud_model_and_an_outside_issuer(made):
    cfg = config.load(made)

    def put(**kw):
        d = {
            k: (list(v) if isinstance(v, tuple) else v)
            for k, v in vars(cfg).items()
            if k != "extra"
        }
        config.save(made, config.from_dict({**d, **kw}))

    ok = {"runner": _fde(True), "system": "Windows", "run": False}
    put(cloud_model="gpt-x")
    assert server.serve(made, **ok) == 3
    put(cloud_model="", oidc=[{"issuer": "https://8.8.8.8/"}])
    assert server.serve(made, **ok) == 3
    put(oidc=[{"issuer": "https://10.1.2.3/"}])
    assert server.serve(made, **ok) == 0
    put(oidc=[{"issuer": "https://8.8.8.8/"}], zero_egress=False)
    assert server.serve(made, **ok) == 0  # the firm chose to allow it


def test_serve_releases_the_guard(made):
    before = egress._depth
    assert server.serve(made, runner=_fde(True), system="Windows", run=False) == 0
    assert egress._depth == before


def test_serve_needs_an_initialised_root(tmp_path, capsys):
    assert server.serve(tmp_path, run=False) == 2
    assert "business init" in capsys.readouterr().err


# ---- init, service, doctor, CLI ------------------------------------------------------------------


def test_init_makes_the_root_and_a_single_use_link(tmp_path, capsys):
    root = tmp_path / "firm"
    assert rootmod.init_root(root, hosts=["files.firm.test"], port=9443) == 0
    out = capsys.readouterr().out
    for d in rootmod.DIRS:
        assert (root / d).is_dir()
    team = rootmod.setting(root, "team_id")
    assert re.fullmatch(r"t-[0-9a-z]{26}", team)
    assert re.fullmatch(r"\d{4}-\d\d-\d\d", rootmod.setting(root, "eval_started"))
    m = re.search(r"https://files\.firm\.test:9443/auth/bootstrap#(\S+)", out)
    assert m and "CA fingerprint:" in out
    assert rootmod.setting(root, "bootstrap_hash") == hashlib.sha256(m[1].encode()).hexdigest()
    started = rootmod.setting(root, "eval_started")
    assert rootmod.init_root(root) == 0  # again: same team and evaluation, a fresh link
    m2 = re.search(r"#(\S+)", capsys.readouterr().out)
    assert (
        rootmod.setting(root, "team_id") == team
        and rootmod.setting(root, "eval_started") == started
        and m2[1] != m[1]
    )
    assert rootmod.setting(root, "bootstrap_hash") == hashlib.sha256(m2[1].encode()).hexdigest()


def runs_serve(text: str) -> bool:
    """The unit runs `business serve`: a launchd plist (macOS) lists the arguments as separate
    <string> entries, systemd and schtasks write them as one command line."""
    return "business serve" in text.replace("</string><string>", " ")


@pytest.mark.parametrize("system", ["Linux", "Darwin", "Windows"])
def test_service_unit_names_the_root(tmp_path, monkeypatch, system):
    monkeypatch.setattr("platform.system", lambda: system)
    text = rootmod.service_unit(tmp_path)
    assert runs_serve(text) and str(tmp_path.resolve()) in text
    assert ("<plist" in text) == (system == "Darwin")


def test_doctor_rows(made):
    rows = rootmod.doctor_rows(made, runner=_fde(False), system="Windows")
    assert [r[0] for r in rows if r[1] == "Disk encryption"] == ["FAIL"]
    rows = rootmod.doctor_rows(made, runner=_fde(True), system="Windows")
    assert not [r for r in rows if r[0] == "FAIL"]


def test_cli_init_and_doctor(tmp_path):
    r = CliRunner().invoke(cli.app, ["init", str(tmp_path / "x"), "--host", "h.test"])
    assert r.exit_code == 0 and "/auth/bootstrap#" in r.output
    r = CliRunner().invoke(cli.app, ["service", str(tmp_path / "x")])
    assert r.exit_code == 2  # only --print is built
    r = CliRunner().invoke(cli.app, ["service", str(tmp_path / "x"), "--print"])
    assert r.exit_code == 0 and runs_serve(r.output)
