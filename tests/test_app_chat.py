"""`keepfold app` Chat: auth, the NDJSON stream, one stream at a time, a closed page keeping the
partial answer, settings, the audience control and the cloud settings."""

import json
import threading
import time
from pathlib import Path
from urllib.parse import quote

import pytest
from _app_helpers import EXPORTS, call, chat_stream, wait_job
from _app_helpers import app as app
from _app_helpers import embed as embed
from _app_helpers import fakes as fakes
from _app_helpers import llm as llm
from _app_helpers import unlocked as unlocked
from _app_helpers import vault as vault

from keepfold.app import actions

pytestmark = pytest.mark.usefixtures("home")

# ---- chat, the audience control, cloud settings, setup order --------------------------------


def test_chat_test_runs_as_a_job_on_a_click(app, monkeypatch):
    from keepfold import chat_eval

    asked = []
    q = {
        "id": "Q01",
        "question": "How many?",
        "status": "fail",
        "why": ["missing '23'"],
        "answer": "<b>22</b>",
    }
    rep = {
        "passed": 13,
        "ran": 14,
        "blocked": 26,
        "total": 40,
        "pass_bar": 35,
        "model": None,
        "model_note": "no local model",
        "stopped": False,
        "result": "BLOCKED",
        "manifest": "ab" * 32,
        "queries": {"lexical": {"rate": "9/9 (100%)"}},
        "misses": {"pool": ["Q16"], "ordering": []},
        "blockers": [{"name": "Private leak", "ids": ["Q35"], "state": "ok", "failed": []}],
        "questions": [q, {**q, "id": "Q02", "status": "pass", "why": []}],
        "retrieval": {"recall": {"@1": "no data"}},
        "latency": {"median": 0.1},
    }

    def run(**k):
        asked.append(k)
        k["progress"](1, 40, "Q01")
        return rep

    monkeypatch.setattr(chat_eval, "run", run)
    assert call(app, "POST", "/api/chat/eval", {}, token=False)[0] == 401
    assert call(app, "POST", "/api/chat/eval", {})[0] == 200
    job = wait_job(app)
    assert (job["section"], job["error"]) == ("chat", None)
    assert asked and set(asked[0]) == {"cancel", "progress"}  # with whatever model is loaded
    r = job["result"]
    assert (r["kind"], r["passed"], r["ran"], r["model_note"]) == (
        "chat_eval",
        13,
        14,
        "no local model",
    )
    assert r["failures"] == [
        {"id": "Q01", "question": "How many?", "why": "missing '23'", "answer": "<b>22</b>"}
    ]  # app.js shows it as text
    assert r["blockers"] == [{"name": "Private leak", "state": "ok"}]
    assert (r["result"], r["manifest"], r["queries"], r["misses"]) == (
        "BLOCKED",
        "ab" * 6,
        {"lexical": "9/9 (100%)"},
        {"pool": 1, "ordering": 0},
    )


def test_chat_needs_the_key_and_the_origin(app):
    assert chat_stream(app, {"text": "x"}, token=False)[0] == 401
    assert chat_stream(app, {"text": "x"}, origin="http://evil.example")[0] == 403
    for path in ("/api/chat", "/api/chat/list", "/api/chat/settings"):
        assert call(app, "GET", path, token=False)[0] == 401
    for bad in (
        {},
        {"text": "  "},
        {"text": 3},
        {"text": "x" * 4001},
        {"text": "hi", "id": "../../config"},
        {"text": "hi", "id": 5},
    ):
        assert chat_stream(app, bad)[0] == 400, bad
    assert call(app, "GET", "/api/chat/get?id=..%2F..%2Fx")[0] == 400
    assert call(app, "POST", "/api/chat/delete", {"id": "../x"})[0] == 400


def test_chat_state_names_every_missing_piece(app, monkeypatch):
    from keepfold import localllm

    monkeypatch.setattr(localllm, "find", lambda config=None, **_: None)
    code, js, _, _ = call(app, "GET", "/api/chat")
    assert code == 200 and js["missing"] == ["embed", "llm"] and js["chats"] == []
    assert js["settings"]["length"] == "normal"

    def refused(config=None):
        raise ValueError("localllm: a cloud model is refused")

    monkeypatch.setattr(localllm, "find", refused)
    js = call(app, "GET", "/api/chat")[1]
    assert "llm" in js["missing"] and "cloud model" in js["llm_error"]


def test_chat_state_a_set_up_model_that_loads_when_asked_is_not_missing(app, home, monkeypatch):
    from keepfold import localllm

    monkeypatch.setattr(localllm, "find", lambda config=None, **_: None)  # not loaded now
    monkeypatch.setattr(
        localllm, "lmstudio_state", lambda config=None: {"port": None, "loaded": []}
    )
    cfg = home / ".keepfold" / "config.yaml"
    cfg.parent.mkdir(exist_ok=True)
    keep = cfg.read_text(encoding="utf-8") if cfg.exists() else ""
    cfg.write_text(
        keep + "localllm:\n  enabled: true\n  runner: lmstudio\n  model: qwen3.5-2b\n",
        encoding="utf-8",
    )
    js = call(app, "GET", "/api/chat")[1]
    assert "llm" not in js["missing"] and js["loads"] == js["model"] == "qwen3.5-2b"
    cfg.write_text(
        keep + "localllm:\n  enabled: false\n  runner: lmstudio\n  model: qwen3.5-2b\n",
        encoding="utf-8",
    )
    js = call(app, "GET", "/api/chat")[1]  # off: not set up, as before
    assert "llm" in js["missing"] and js["loads"] is None


def test_chat_streams_ndjson_and_keeps_the_chat(app, unlocked, embed, llm, vault):
    code, r, ev = chat_stream(app, {"text": "two pointers"})
    assert code == 200 and r.getheader("Content-Type") == "application/x-ndjson"
    assert (
        r.getheader("Content-Length") is None
        and "default-src" in r.getheader("Content-Security-Policy")
        and r.getheader("X-Content-Type-Options") == "nosniff"
    )
    assert [e["t"] for e in ev][0] == "start" and ev[-1]["t"] == "done"
    assert "".join(e["s"] for e in ev if e["t"] == "tok").endswith("[1].")
    src = next(e for e in ev if e["t"] == "src")["sources"]
    assert src[0]["n"] == 1 and src[0]["path"].endswith(".md")
    cid = ev[-1]["id"]
    assert (vault / ".keepfold" / "browse" / "chat" / f"{cid}.jsonl").is_file()
    assert call(app, "GET", "/api/chat/list")[1]["chats"][0]["id"] == cid
    got = call(app, "GET", f"/api/chat/get?id={cid}")[1]
    assert [m["role"] for m in got["messages"]] == ["user", "assistant"]
    assert got["remembers"] == 0 == ev[-1]["remembers"]  # the model still gets every message
    # a follow-up in the same chat; then the answer's source opens in Obsidian
    ev = chat_stream(app, {"id": cid, "text": "and why?"})[2]
    assert ev[-1]["id"] == cid and len(llm.bodies[-1]["messages"]) == 4
    assert call(app, "POST", "/api/open", {"what": "page", "path": src[0]["path"]})[0] == 200
    # the cited passage itself, under the switches of now; never with no key or a bad path
    q = f"path={quote(src[0]['path'])}&at={src[0]['at']}&len={src[0]['len']}"
    code, got, _, _ = call(app, "GET", "/api/chat/passage?" + q)
    assert code == 200 and got["text"] and got["kind"] == src[0]["kind"]
    assert call(app, "GET", "/api/chat/passage?" + q, token=False)[0] == 401
    assert call(app, "GET", "/api/chat/passage?path=..%2F..%2Fx.md")[0] == 400
    off = dict.fromkeys(("notes", "chats", "browsing", "private"), False)
    assert call(app, "POST", "/api/chat/settings", {"sources": off})[0] == 200
    assert call(app, "GET", "/api/chat/passage?" + q)[0] == 400
    assert call(app, "POST", "/api/chat/delete", {"id": cid})[1] == {"deleted": 1}
    assert call(app, "POST", "/api/chat/delete", {"all": True})[1] == {"deleted": 0}


def test_a_second_chat_stream_is_409_and_a_job_does_not_block_chat(app, unlocked, embed, llm):
    llm.pieces = [f"w{i} " for i in range(40)]
    llm.delay = 0.05
    first = threading.Thread(target=chat_stream, args=(app, {"text": "two pointers"}))
    first.start()
    for _ in range(100):
        if app.chatting.locked():
            break
        time.sleep(0.02)
    code, _, js = chat_stream(app, {"text": "again"})
    assert code == 409 and "still being written" in js["error"]
    # deleting now would be undone by the answer's final save
    assert call(app, "POST", "/api/chat/delete", {"all": True})[0] == 409
    first.join(10)
    assert not app.chatting.locked()
    hold = threading.Event()
    app.jobs.start("A long import", "setup", lambda job: hold.wait(10))
    llm.delay, llm.pieces = 0, ["ok [1]"]
    try:
        assert chat_stream(app, {"text": "two pointers"})[2][-1]["t"] == "done"
    finally:
        hold.set()


def test_a_closed_page_cancels_and_keeps_the_partial_answer(app, unlocked, embed, llm, vault):
    import socket as sock

    llm.pieces = [f"w{i} " for i in range(200)]
    llm.delay = 0.02
    body = json.dumps({"text": "two pointers"}).encode()
    s = sock.create_connection(("127.0.0.1", app.port))
    s.sendall(
        b"POST /api/chat HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nX-Keepfold-Token: %s\r\n"
        b"Content-Type: application/json\r\nContent-Length: %d\r\n\r\n"
        % (app.port, app.token.encode(), len(body))
        + body
    )
    got = b""
    while b'"tok"' not in got:
        got += s.recv(4096)
    s.close()
    for _ in range(300):
        if not app.chatting.locked():
            break
        time.sleep(0.05)
    assert not app.chatting.locked() and llm.sent < 200
    from keepfold import chat
    from keepfold.vault import Vault

    last = chat.load(Vault(vault), chat.list(Vault(vault))[0]["id"])[-1]
    assert last["role"] == "assistant" and last["stopped"] is True


def test_a_page_closed_while_the_model_reasons_frees_the_slot_early(
    app, unlocked, embed, llm, monkeypatch
):
    # reasoning chunks write nothing to the page; the keepalive notices the closed page
    import socket as sock

    from keepfold.app import server as srv

    monkeypatch.setattr(srv, "KEEPALIVE_S", 0.05)
    llm.kind, llm.think, llm.delay, llm.pieces = "openai", 400, 0.01, ["late"]
    body = json.dumps({"text": "two pointers"}).encode()
    s = sock.create_connection(("127.0.0.1", app.port))
    s.sendall(
        b"POST /api/chat HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nX-Keepfold-Token: %s\r\n"
        b"Content-Type: application/json\r\nContent-Length: %d\r\n\r\n"
        % (app.port, app.token.encode(), len(body))
        + body
    )
    got = b""
    while b'"think"' not in got:
        got += s.recv(4096)
    s.close()
    for _ in range(300):
        if not app.chatting.locked():
            break
        time.sleep(0.02)
    assert not app.chatting.locked() and llm.sent < 300  # stopped well before the answer


def test_chat_settings_round_trip(app, home):
    code, js, _, _ = call(
        app, "POST", "/api/chat/settings", {"length": "short", "sources": {"private": False}}
    )
    assert code == 200 and js["length"] == "short" and js["sources"]["private"] is False
    assert call(app, "GET", "/api/chat/settings")[1]["length"] == "short"
    for bad in (
        {"length": "x"},
        {"temperature": -1},
        {"passages": 2},
        {"history": 1},
        {"sources": {"cloud": True}},
        {"api_key": "x"},
    ):
        assert call(app, "POST", "/api/chat/settings", bad)[0] == 400, bad


def test_open_page_only_inside_the_vault(app, fakes, vault):
    assert call(app, "POST", "/api/open", {"what": "page", "path": "notes/x.md"})[0] == 400
    for bad in (
        "../outside.md",
        str(vault / "concepts" / "two-pointers.md"),
        "concepts/none.md",
        ".keepfold/config.md",
        5,
    ):
        assert call(app, "POST", "/api/open", {"what": "page", "path": bad})[0] == 400, bad


def _browse_body(**extra):
    return {
        "visible_to_claude": True,
        "private_mcp": False,
        "deny": [],
        "allow": [],
        "private": [],
        **extra,
    }


def test_audience_control_round_trip(app, home):
    from keepfold import taint
    from keepfold.browse import lists, load_settings, privacy

    (home / ".keepfold").mkdir(exist_ok=True)
    (home / ".keepfold" / "config.yaml").write_text(
        "vault: V\nbrowse:\n  browsers: [chrome]\n  cloud_processing: true\n", encoding="utf-8"
    )
    want = dict.fromkeys(lists.CATEGORIES, "local") | {
        "adult": "skip",
        "betting": "skip",
        "money": "cloud",
    }
    assert call(app, "POST", "/api/browse/settings", _browse_body(audience=want))[0] == 200
    c = taint.config()
    b = c["browse"]
    assert c["vault"] == "V" and b["browsers"] == ["chrome"] and b["cloud_processing"] is True
    assert b["skip_categories"] == ["adult", "betting"]
    assert b["cloud_categories"] == [
        x
        for x in lists.CATEGORIES  # skip still wins
        if x in ("adult", "betting", "money")
    ]
    assert "hidden_from_claude" not in b
    s = load_settings()
    assert {x: privacy.audience(x, s) for x in lists.CATEGORIES} == want
    got = call(app, "GET", "/api/browse")[1]["settings"]["audience"]
    assert got == want
    for bad in ({**want, "money": "everyone"}, {"adult": "skip"}, {**want, "cats": "skip"}, []):
        assert call(app, "POST", "/api/browse/settings", _browse_body(audience=bad))[0] == 400


def test_cloud_settings_off_by_default_https_and_no_key_field(app, home, vault, monkeypatch):
    from keepfold import cloudllm, taint

    cloud = call(app, "GET", "/api/browse")[1]["cloud"]
    assert cloud["cloud_processing"] is False and cloud["provider"] is None
    assert cloud["key_set"] is False and cloud["runs"] == []
    assert set(cloud["presets"]) == set(cloudllm.PRESETS)
    (home / ".keepfold").mkdir(exist_ok=True)
    (home / ".keepfold" / "config.yaml").write_text(
        "vault: V\ncloudllm:\n  max_items: 50\nbrowse:\n  visible_to_claude: true\n",
        encoding="utf-8",
    )
    body = {
        "cloud_processing": True,
        "provider": "custom",
        "model": "gpt-x",
        "base_url": "https://llm.example/v1",
        "api_key_env": "MY_CLOUD_KEY",
    }
    for bad in (
        {"base_url": "http://llm.example/v1"},
        {"base_url": "https://u@llm.example"},
        {"api_key_env": "sk-abcdef0123456789"},
        {"api_key_env": "A B"},
        {"api_key_env": "AIzaSyA1234567890abcdefghijklmnopqrstu"},
        {"provider": "acme"},
        {"model": "x y"},
        {"cloud_processing": "yes"},
        {"api_key": "sk-abcdef0123456789"},
        {"key": "x"},
        {"token": "x"},
        {"secret": "x"},
    ):
        code, js, _, _ = call(app, "POST", "/api/browse/cloud", {**body, **bad})
        assert code == 400, bad
    assert "cloudllm" not in taint.config() or taint.config()["cloudllm"] == {"max_items": 50}
    assert call(app, "POST", "/api/browse/cloud", body)[0] == 200
    c = taint.config()
    assert c["cloudllm"] == {
        "max_items": 50,
        "provider": "custom",
        "model": "gpt-x",
        "base_url": "https://llm.example/v1",
        "api_key_env": "MY_CLOUD_KEY",
    }
    assert c["browse"] == {"visible_to_claude": True, "cloud_processing": True}
    assert call(app, "POST", "/api/browse/cloud", {**body, "provider": "openai"})[0] == 200
    assert "base_url" not in taint.config()["cloudllm"]  # a preset's base is its own

    monkeypatch.setenv("MY_CLOUD_KEY", "sk-VALUEMARKER0123456789")
    (vault / ".keepfold" / "cloud-log.jsonl").write_text(
        '{"ts": "2026-11-18T10:00:00Z", "provider": "openai", "model": "gpt-x", "items": 3, '
        '"chars": 900, "skipped": 1}\nnot json\n',
        encoding="utf-8",
    )
    _, js, raw, _ = call(app, "GET", "/api/browse")
    assert js["cloud"]["key_set"] is True and b"VALUEMARKER" not in raw
    assert js["cloud"]["runs"] == [
        {
            "ts": "2026-11-18T10:00:00Z",
            "provider": "openai",
            "model": "gpt-x",
            "items": 3,
            "chars": 900,
            "skipped": 1,
        }
    ]
    assert call(app, "POST", "/api/browse/cloud", {**body, "cloud_processing": False})[0] == 200
    assert taint.config()["browse"]["cloud_processing"] is False


def test_setup_order_connects_apps_before_the_local_model(app):
    _, s, _, _ = call(app, "GET", "/api/setup")
    assert s["order"] == ["vault", "connect", "embed", "history", "llm"]


def test_import_preview_writes_nothing(app, home):
    from keepfold import chats

    call(
        app,
        "POST",
        "/api/import/preview",
        {"source": "chatgpt", "path": str(EXPORTS / "chatgpt_conversations.json")},
    )
    r = wait_job(app)["result"]
    assert r["found"] >= 1 and r["already"] == 0 and not list(chats.export_root().rglob("*"))
    assert "KEEPFOLD_CHAT_EXPORT_DIR" not in (Path(actions.__file__)).read_text(encoding="utf-8")
