"""keepfold_client against a real local team server (conftest.py): each method, the error
mapping, the https rule, and that the token never shows."""

from __future__ import annotations

import pickle

import pytest
from keepfold_client import Client, KeepfoldError


def client(team, who="a", **kw) -> Client:
    return Client(team.url, team.tokens[who], ca_file=team.ca, client_name="claude-ai", **kw)


def test_me_and_call_and_add_read_find(team):
    c = client(team)
    me = c.me()
    assert me["user_id"] == team.ids["a"] and me["read"] == ["hr"] and me["write"] == ["hr"]
    assert client(team, "b").me()["read"] == []
    made = c.add("resource", "Sdk zebra page", raw_text="x")
    assert made["id"]
    assert "Sdk zebra page" in c.read(made["id"])["text"]
    hits = c.find("zebra", limit=5)["hits"]
    assert made["id"] in [h["id"] for h in hits]
    assert c.call("keepfold_find", query="zebra", limit=5) == c.find("zebra", limit=5)
    c.log("journal", {"text": "sdk wrote a line"})


def test_shared_write_queues_and_ref_read(team):
    c = client(team)
    got = c.add("note", "Hr proposal", space="hr")
    assert got["status"] == "queued"
    with pytest.raises(KeepfoldError) as e:  # a space ref with a slash that is not a page
        c.read("@hr/not-there")
    assert e.value.status == 404


@pytest.mark.parametrize("status,code,run", [
    (400, "invalid_argument", lambda c: c.find("x", where="")),
    (400, "invalid_argument", lambda c: c.call("keepfold_find", nope=1)),
    (403, "not_allowed", lambda c: c.add("note", "x", space="hr")),  # `b` may not write hr
    (404, "not_found", lambda c: c.read("no-such-page")),
    (404, "not_found", lambda c: c.call("no_such_tool")),
    (413, None, lambda c: c.add("resource", "big", raw_text="x" * 1_000_010)),  # may read as 0
])
def test_error_mapping(team, status, code, run):
    with pytest.raises(KeepfoldError) as e:
        run(client(team, "b"))
    # the reset after a 413 can hide it (see client.py)
    assert e.value.status == status or (status == 413 and e.value.status == 0)
    if code:
        assert e.value.code == code


def test_401_for_a_bad_token(team):
    with pytest.raises(KeepfoldError) as e:
        Client(team.url, "kft_wrong", ca_file=team.ca).me()
    assert (e.value.status, e.value.code) == (401, "unauthorized")


def test_429_after_the_rate_limit(team):
    c = client(team)
    with pytest.raises(KeepfoldError) as e:
        for _ in range(130):
            c.me()
    assert e.value.status == 429 and e.value.code == "rate_limited"


def test_untrusted_ca_is_a_connection_error_and_has_no_token(team):
    with pytest.raises(KeepfoldError) as e:
        Client(team.url, team.tokens["a"]).me()  # the system CAs do not know this server
    assert e.value.status == 0 and e.value.code == "connection_failed"
    assert team.tokens["a"] not in str(e.value) and team.tokens["a"] not in repr(e.value)


def test_no_connection_at_all(team):
    with pytest.raises(KeepfoldError) as e:
        Client("https://127.0.0.1:1", team.tokens["a"], timeout=2).me()
    assert e.value.status == 0 and team.tokens["a"] not in str(e.value)


@pytest.mark.parametrize("url", ["http://team.example.com", "http://10.0.0.5:8443", "ftp://x",
                                 "team.example.com", "https://"])
def test_non_https_base_url_is_refused(url):
    with pytest.raises(ValueError) as e:
        Client(url, "kft_secret")
    assert "kft_secret" not in str(e.value)


@pytest.mark.parametrize("url", ["http://localhost:8443", "http://127.0.0.1", "http://[::1]:9",
                                 "https://team.example.com"])
def test_https_or_loopback_is_accepted(url):
    Client(url, "kft_secret")


def test_a_bad_token_value_is_refused_without_quoting_it():
    for bad in ("", "a b", "tok\r\nX: y", "tök"):
        with pytest.raises(ValueError) as e:
            Client("https://x.example", bad)
        assert bad not in str(e.value) or bad == ""


def test_token_never_in_repr_str_or_pickle(team):
    c = client(team)
    tok = team.tokens["a"]
    assert tok not in repr(c) and tok not in str(c)
    assert tok not in repr(vars(c).get("_opener", ""))
    with pytest.raises(TypeError) as e:
        pickle.dumps(c)
    assert tok not in str(e.value)
    with pytest.raises(KeepfoldError) as e2:
        c.read("no-such-page")
    assert tok not in str(e2.value) and tok not in repr(e2.value)


def test_a_redirect_is_not_followed():
    import http.server
    import threading
    seen = []

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(self.path)
            self.send_response(302)
            self.send_header("Location", "http://127.0.0.1:1/steal")
            self.end_headers()

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        with pytest.raises(KeepfoldError) as e:
            Client(f"http://127.0.0.1:{srv.server_port}", "kft_x").me()
        assert e.value.status == 302 and seen == ["/api/v1/me"]
    finally:
        srv.shutdown()
