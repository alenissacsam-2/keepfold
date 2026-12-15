"""A real team server on 127.0.0.1 (TLS 1.3 with its generated CA) for the SDK tests. Run from the
ee package so keepfold_business imports: `uv run --directory ee/keepfold_business pytest
../../sdk/python/tests`. No network beyond 127.0.0.1, and never the real home."""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@pytest.fixture(autouse=True)
def _no_real_home(tmp_path_factory, monkeypatch):
    h = tmp_path_factory.mktemp("home")
    for var in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(var, str(h))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: h))
    for var in ("APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME"):
        monkeypatch.setenv(var, str(h / var))
    monkeypatch.delenv("KEEPFOLD_VAULT", raising=False)
    monkeypatch.setattr("keepfold.doctor.lock_down", lambda root: None)


@pytest.fixture
def team(tmp_path):
    """Two members: `a` reads and writes the space `hr`, `b` reads nothing shared."""
    import uvicorn
    from keepfold_business import server, spaces, tls, tokens
    from keepfold_business import store as storemod
    from keepfold_business.config import TeamConfig

    root = tmp_path / "team"
    for d in ("server", "users", "spaces"):
        (root / d).mkdir(parents=True)
    cfg = TeamConfig(hosts=("localhost", "127.0.0.1"))
    st = storemod.Store(root)
    ids = {
        "a": st.users_add("a@firm.test", "Alice", "member"),
        "b": st.users_add("b@firm.test", "Bob", "member"),
    }
    spaces.create(root, st, "hr", "HR", by=ids["a"])
    st.grants_add("hr", ids["a"], "steward", by=ids["a"])
    for who in ids:
        spaces.ensure_personal(root, ids[who])
    raw = {who: tokens.issue(st, ids[who], f"sdk-{who}", 90)[1] for who in ids}
    m = tls.ensure(root, cfg)
    routes, jobs = server.collect(root, cfg)
    app = server.build_app(root, cfg, routes, jobs)
    srv = uvicorn.Server(server.uvicorn_config(app, cfg, m, host="127.0.0.1", port=0))
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    deadline = time.time() + 20
    while not srv.started and time.time() < deadline:
        time.sleep(0.02)
    assert srv.started
    port = srv.servers[0].sockets[0].getsockname()[1]
    yield SimpleNamespace(url=f"https://127.0.0.1:{port}", ca=str(m.ca), ids=ids, tokens=raw)
    srv.should_exit = True
    t.join(20)
