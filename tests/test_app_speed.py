"""What keeps the first open of Chat (and back to Home) fast, and that none of it goes stale: the
local-model probe `chat_state` waits on is kept and warmed, `chat.list` reads a chat file only when
it changed, and the built files are cached by the browser under a validator, never forever."""

import http.client
import json
import time

import pytest
from _app_helpers import app as app
from _app_helpers import call
from _app_helpers import fakes as fakes
from _app_helpers import vault as vault

from keepfold import chat, localllm
from keepfold.app import server, status
from keepfold.chat import storage

pytestmark = pytest.mark.usefixtures("home")

REAL_KEPT = status.kept  # before conftest's fixture makes every probe fresh


# ---- the local-model probe of GET /api/chat ----


@pytest.fixture
def probes(monkeypatch):
    """`localllm.status` counted (it is the 0.5 s probe), with the real `status.kept` back."""
    monkeypatch.setattr(status, "kept", REAL_KEPT)
    status.forget()
    asked = []

    def counted(config=None, lms=False):
        asked.append(1)
        return {"lmstudio": None, "runner": None, "error": None}

    monkeypatch.setattr(localllm, "status", counted)
    yield asked
    status.forget()


def test_chat_state_asks_the_local_model_once_then_keeps_it(app, probes):
    first = call(app, "GET", "/api/chat")[1]
    assert probes == [1] and first["missing"] == ["embed", "llm"]
    assert call(app, "GET", "/api/chat")[1] == first and probes == [1]  # kept, same answer


def test_chat_state_asks_again_after_an_action_or_a_settings_change(app, probes, home):
    call(app, "GET", "/api/chat")
    call(app, "POST", "/api/whats_new/seen", {})  # any action drops the kept probes
    call(app, "GET", "/api/chat")
    assert probes == [1, 1]
    cfg = home / ".keepfold" / "config.yaml"
    cfg.parent.mkdir(exist_ok=True)
    cfg.write_text(
        (cfg.read_text(encoding="utf-8") if cfg.exists() else "")
        + "localllm:\n  enabled: false\n  model: qwen3.5-2b\n",
        encoding="utf-8",
    )
    call(app, "GET", "/api/chat")  # the settings are in the key: no stale answer for new ones
    assert probes == [1, 1, 1]


def test_the_warm_up_asks_the_chat_probe_so_the_first_open_does_not_wait(app, probes):
    app.warm_status()
    app.warming.join()
    n = len(probes)
    assert n >= 1
    call(app, "GET", "/api/chat")
    assert len(probes) == n  # kept from the warm-up


def test_a_stale_probe_answers_now_and_refreshes_behind_it(app, probes, monkeypatch):
    call(app, "GET", "/api/chat")
    monkeypatch.setattr(status, "KEEP_S", 0.0)
    assert call(app, "GET", "/api/chat")[0] == 200  # the kept answer, at once
    for _ in range(50):
        if len(probes) == 2:
            break
        time.sleep(0.05)
    assert len(probes) == 2  # the refresh ran on its own thread


# ---- chat.list keeps a file's summary while the file is the same ----


def _write(v, cid, lines):
    p = v.root / storage.DIR / f"{cid}.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("".join(json.dumps(m) + "\n" for m in lines), encoding="utf-8")
    return p


def _msgs(*texts):
    return [
        {"role": "user", "text": t, "ts": f"2026-12-0{i + 1}T10:00:00Z"}
        for i, t in enumerate(texts)
    ]


@pytest.fixture
def loads(monkeypatch):
    """`storage.load` counted: each call is a chat file read and parsed."""
    seen = []
    real = storage.load
    monkeypatch.setattr(storage, "load", lambda v, i: (seen.append(i), real(v, i))[1])
    storage._SUMMARIES.clear()
    return seen


def test_chat_list_reads_a_file_once_and_again_only_when_it_changed(vault, loads):
    from keepfold.vault import Vault

    v = Vault(vault)
    a, b = "0" * 25 + "A", "0" * 25 + "B"
    pa = _write(v, a, _msgs("first question"))
    _write(v, b, _msgs("other question"))
    out = chat.list(v)
    assert sorted(s["title"] for s in out) == ["first question", "other question"]
    assert sorted(loads) == [a, b]
    assert [s["id"] for s in chat.list(v)] == [s["id"] for s in out] and len(loads) == 2  # kept
    _write(v, a, _msgs("first question", "and a second"))  # the file changed (size, time)
    again = {s["id"]: s for s in chat.list(v)}
    assert again[a]["count"] == 2 and loads.count(a) == 2 and loads.count(b) == 1
    pa.unlink()  # a deleted chat is gone from the list
    assert [s["id"] for s in chat.list(v)] == [b]


def test_chat_list_summaries_are_copies_and_a_live_chat_is_never_kept(vault, loads):
    from keepfold.vault import Vault

    v = Vault(vault)
    a, live = "0" * 25 + "A", "0" * 25 + "Z"
    _write(v, a, _msgs("kept question"))
    chat.list(v)[0]["title"] = "changed by a caller"  # a caller changing its list
    assert chat.list(v)[0]["title"] == "kept question"
    storage._save(
        v, live, [{"role": "user", "text": "memory only", "ts": "2026-12-09T00:00:00Z"}], keep=False
    )
    try:
        assert {s["id"] for s in chat.list(v)} == {a, live}
        storage._save(
            v,
            live,
            [
                *storage._live[live],
                {"role": "assistant", "text": "x", "ts": "2026-12-09T00:01:00Z"},
            ],
            keep=False,
        )
        assert (
            next(s for s in chat.list(v) if s["id"] == live)["count"] == 2
        )  # read fresh each time
    finally:
        storage._live.clear()


# ---- the built files: the browser may keep them under a validator ----


def get(app, path, **headers):
    c = http.client.HTTPConnection("127.0.0.1", app.port, timeout=30)
    c.request("GET", path, headers={"Host": f"127.0.0.1:{app.port}", **headers})
    r = c.getresponse()
    body = r.read()
    c.close()
    return r, body


def test_a_built_script_is_kept_under_an_etag_and_answers_304_while_it_is_the_same(app):
    r, body = get(app, "/next.js")
    etag = r.getheader("ETag")
    assert r.status == 200 and etag and r.getheader("Cache-Control") == "no-cache"
    assert r.getheader("Content-Security-Policy") == server.CSP
    r2, body2 = get(app, "/next.js", **{"If-None-Match": etag})
    assert r2.status == 304 and body2 == b"" and r2.getheader("ETag") == etag
    assert r2.getheader("Cache-Control") == "no-cache"
    assert get(app, "/next.js", **{"If-None-Match": '"other"'})[0].status == 200


def test_a_changed_file_gets_a_new_etag_so_an_update_is_never_stale(app, tmp_path, monkeypatch):
    f = tmp_path / "next.js"
    f.write_text("a", encoding="utf-8")
    monkeypatch.setitem(server.STATIC, "/next.js", (f, server._JS))
    first = get(app, "/next.js")[0].getheader("ETag")
    f.write_text("a longer script", encoding="utf-8")
    r, body = get(app, "/next.js", **{"If-None-Match": first})
    assert r.status == 200 and body == b"a longer script" and r.getheader("ETag") != first


def test_a_hashed_font_is_kept_for_good_and_the_pages_and_api_never_are(app):
    font = next(p for p in server.STATIC if p.startswith("/fonts/"))
    r, _ = get(app, font)
    assert r.status == 200 and "immutable" in r.getheader("Cache-Control")
    assert get(app, f"/manage?t={app.token}")[0].getheader("Cache-Control") == "no-store"
    assert get(app, f"/?t={app.token}")[0].getheader("Cache-Control") == "no-store"
    assert call(app, "GET", "/api/chat")[3].getheader("Cache-Control") == "no-store"
