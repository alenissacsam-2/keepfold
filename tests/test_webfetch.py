"""The guarded web fetcher. No test reaches a network. DNS is `egress.resolve`, replaced; the
connect is `socket.create_connection`, replaced by a recorder that opens a loopback server in this
process whatever address passed the check (the private test seam: nothing in src or config can do
that). So each case sees where a request would really go (`net.connected`) and what was
looked up."""

import gzip
import socket
import ssl
import threading
import time
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from keepfold import egress, taint, webfetch
from keepfold.webfetch import WebFetchError, check_url, fetch

pytestmark = pytest.mark.usefixtures("home")
PUBLIC = "93.184.216.34"
_REAL_CONNECT = socket.create_connection


def send(h, body=b"", ctype="text/html", status=200, **headers):
    h.send_response(status)
    if ctype:
        h.send_header("Content-Type", ctype)
    if body is not None:
        h.send_header("Content-Length", str(len(body)))
    for k, v in headers.items():
        h.send_header(k.replace("_", "-"), v)
    h.end_headers()
    if body:
        h.wfile.write(body)


class Net:
    """DNS answers per name (one list per lookup, the last repeats), the recorded connects, and
    the loopback server's routes: a path to `fn(handler)`. `hits` lists the requests served."""

    def __init__(self, monkeypatch):
        self.answers: dict[str, list] = {}
        self.looked_up: list[str] = []
        self.connected: list[tuple] = []
        self.sni: list = []
        self.sleeps: list[float] = []
        self.hits: list[tuple[str, dict]] = []
        self.routes: dict = {"*": lambda h: send(h, b"<html>hi</html>")}
        net = self

        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                net.hits.append((self.path, dict(self.headers)))
                net.routes.get(self.path.split("?")[0], net.routes["*"])(self)

            def log_message(self, *a):
                pass

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.srv.daemon_threads = True
        threading.Thread(
            target=self.srv.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
        ).start()
        monkeypatch.setattr(egress, "resolve", self.resolve)
        monkeypatch.setattr(socket, "create_connection", self.connect)
        monkeypatch.setattr(
            ssl.SSLContext, "wrap_socket", lambda ctx, sock, **kw: self.wrap(sock, **kw)
        )
        monkeypatch.setattr(webfetch, "_sleep", self.sleeps.append)
        monkeypatch.setattr(webfetch, "_ROBOTS", False)  # robots.txt has tests/test_webrobots.py
        webfetch._last.clear()

    def resolve(self, host, port):
        self.looked_up.append(host)
        a = self.answers.get(host, [[PUBLIC]])
        return a.pop(0) if len(a) > 1 else a[0]

    def connect(self, address, timeout=None, source_address=None):
        if address[0] == "127.0.0.1":
            # a stray thread's probe (the app's Ollama check, :11434; a fetch is never sent to a
            # loopback address) must not reach this test's server: its path would show in `hits`
            return _REAL_CONNECT(address, timeout, source_address)
        self.connected.append(address)
        return _REAL_CONNECT(self.srv.server_address, timeout)

    def wrap(self, sock, **kw):  # "TLS": the loopback server speaks plain http
        self.sni.append(kw.get("server_hostname"))
        return sock

    def page(self, path, body=b"<html>hi</html>", ctype="text/html", status=200, **headers):
        self.routes[path] = lambda h: send(h, body, ctype, status, **headers)

    def paths(self):
        return [p for p, _ in self.hits]


@pytest.fixture
def net(monkeypatch):
    n = Net(monkeypatch)
    yield n
    n.srv.shutdown()
    n.srv.server_close()


def refused(url, *, match=None):
    with pytest.raises(WebFetchError, match=match) as e:
        fetch(url)
    return str(e.value)


# ---- a plain fetch -----------------------------------------------------------------------------


def test_a_page_comes_back_through_the_pinned_connection(net):
    net.page("/a", b"<html><title>Hi</title></html>")
    p = fetch("http://pub.example/a?q=1#frag")
    assert (p.status, p.content_type) == (200, "text/html")
    assert p.text == "<html><title>Hi</title></html>"
    assert p.url == "http://pub.example/a?q=1"  # no fragment
    assert net.connected == [(PUBLIC, 80)] and net.looked_up == ["pub.example"]
    assert "plain http" in p.notice and p.encrypted is False
    h = net.hits[0][1]
    assert (
        h["User-Agent"].startswith("Keepfold/")
        and "github.com/alenissacsam-2/keepfold" in h["User-Agent"]
    )
    assert h["Accept-Encoding"] == "gzip, deflate"  # never br
    assert not {"Cookie", "Authorization", "Referer"} & set(h)


def test_https_is_pinned_the_same_way_and_says_it_is_encrypted(net):
    net.page("/s", b"secure", "text/plain")
    p = fetch("https://pub.example/s")
    assert net.connected == [(PUBLIC, 443)] and net.sni == ["pub.example"]
    assert p.encrypted is True and p.notice is None and p.text == "secure"


@pytest.mark.parametrize(
    "ctype",
    [
        "text/html",
        "application/xhtml+xml",
        "text/plain",
        "text/markdown",
        "TEXT/HTML; charset=utf-8",
    ],
)
def test_the_allowed_content_types(net, ctype):
    net.page("/t", b"x", ctype)
    assert fetch("http://pub.example/t").text == "x"


@pytest.mark.parametrize(
    "ctype",
    [
        "image/png",
        "application/pdf",
        "application/json",
        "application/octet-stream",
        "text/css",
        "text/htmlx",
    ],
)
def test_any_other_content_type_is_refused(net, ctype):
    net.page("/t", b"x", ctype)
    assert "not a web page" in refused("http://pub.example/t")


def test_a_missing_content_type_is_refused(net):
    net.routes["/t"] = lambda h: send(h, b"x", ctype="")
    assert "not a web page" in refused("http://pub.example/t")


def test_an_error_status_is_a_sentence(net):
    net.page("/gone", b"nope", status=404)
    assert refused("http://pub.example/gone") == "The site answered with an error (404)."


# ---- the address rules, each hop ---------------------------------------------------------------


def test_a_dns_rebind_cannot_slip_an_inside_address_in(net):
    """public on the first lookup, private on the second: one lookup per request, and the second
    request (a redirect to the same name) is looked up again and refused."""
    net.answers["rebind.example"] = [[PUBLIC], ["10.0.0.5"]]
    net.routes["/start"] = lambda h: send(h, b"", status=302, Location="/next")
    assert "private or internal" in refused("http://rebind.example/start")
    assert net.looked_up == ["rebind.example"] * 2
    assert net.connected == [(PUBLIC, 80)]  # never to 10.0.0.5
    assert net.paths() == ["/start"]


def test_a_name_that_answers_one_inside_address_among_public_ones_is_refused(net):
    net.answers["mixed.example"] = [[PUBLIC, "192.168.1.1"]]
    assert "private or internal" in refused("http://mixed.example/")
    assert net.connected == []


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/",
        "http://[::1]/",
        "http://0.0.0.0/",
        "http://169.254.169.254/latest/meta-data/",
        "http://[64:ff9b::a9fe:a9fe]/",
        "http://[::ffff:10.0.0.1]/",
        "https://10.1.2.3/",
        "http://[fd00:ec2::254]/",
        "http://100.100.100.200/",
    ],
)
def test_an_inside_address_literal_is_never_connected_to(net, url):
    assert "private or internal" in refused(url)
    assert net.connected == [] and net.looked_up == []


@pytest.mark.parametrize(
    "name, answer",
    [
        ("localhost", "127.0.0.1"),
        ("2130706433", "127.0.0.1"),
        ("0x7f.1", "127.0.0.1"),
        ("meta.example", "169.254.169.254"),
    ],
)
def test_a_name_or_odd_ip_form_that_resolves_inside_is_refused(net, name, answer):
    net.answers[name] = [[answer]]
    assert "private or internal" in refused(f"http://{name}/")
    assert net.connected == []


def test_a_redirect_to_the_metadata_address_is_refused_and_not_connected(net):
    net.routes["/go"] = lambda h: send(
        h, b"", status=301, Location="http://169.254.169.254/latest/meta-data/"
    )
    assert "private or internal" in refused("http://pub.example/go")
    assert net.connected == [(PUBLIC, 80)] and net.paths() == ["/go"]


def test_a_redirect_to_a_name_on_a_private_address_is_refused(net):
    net.answers["inside.example"] = [["192.168.0.7"]]
    net.routes["/go"] = lambda h: send(h, b"", status=307, Location="http://inside.example/x")
    assert "private or internal" in refused("http://pub.example/go")
    assert net.connected == [(PUBLIC, 80)]


def test_every_hop_is_checked_again_for_scheme_user_info_and_port(net):
    for loc in (
        "ftp://pub.example/x",
        "http://user:pw@pub.example/x",
        "http://pub.example:8080/x",
        "file:///etc/passwd",
        "javascript:alert(1)",
        "//evil@pub.example/x",
    ):
        net.hits.clear()
        net.routes["/go"] = lambda h, loc=loc: send(h, b"", status=302, Location=loc)
        msg = refused("http://pub.example/go")
        assert "pw" not in msg and "evil" not in msg
        assert net.paths() == ["/go"], loc  # the second request was never sent


def test_a_redirect_without_a_location_is_a_sentence(net):
    net.routes["/go"] = lambda h: send(h, b"", status=302)
    assert "no address" in refused("http://pub.example/go")


def test_a_secure_page_may_not_send_us_to_plain_http(net):
    net.routes["/go"] = lambda h: send(h, b"", status=302, Location="http://pub.example/plain")
    assert "plain http" in refused("https://pub.example/go")
    assert net.paths() == ["/go"]


def test_a_relative_redirect_is_followed_and_the_result_is_the_last_page(net):
    net.routes["/old"] = lambda h: send(h, b"", status=301, Location="/new?x=1")
    net.page("/new", b"moved")
    p = fetch("http://pub.example/old")
    assert p.text == "moved" and p.url == "http://pub.example/new?x=1"
    assert net.paths() == ["/old", "/new?x=1"]


# ---- hops ----------------------------------------------------------------------------------------


def _chain(net, n):
    """/h0 redirects to /h1 ... /h<n-1> redirects to /end: n redirects before the page."""
    for i in range(n):
        net.routes[f"/h{i}"] = lambda h, i=i: send(
            h, b"", status=302, Location=f"/h{i + 1}" if i + 1 < n else "/end"
        )
    net.page("/end", b"done")


def test_five_redirects_are_followed(net):
    _chain(net, 5)
    assert fetch("http://pub.example/h0").text == "done"
    assert len(net.paths()) == 6


def test_a_sixth_redirect_stops_it(net):
    _chain(net, 6)
    assert "more than 5 times" in refused("http://pub.example/h0")
    assert len(net.paths()) == 6 and "/end" not in net.paths()


def test_a_redirect_loop_stops_at_the_repeat(net):
    net.routes["/a"] = lambda h: send(h, b"", status=302, Location="/b")
    net.routes["/b"] = lambda h: send(h, b"", status=302, Location="/a")
    assert "circle" in refused("http://pub.example/a")
    assert net.paths() == ["/a", "/b"]


def test_a_redirect_to_itself_is_a_loop(net):
    net.routes["/a"] = lambda h: send(h, b"", status=302, Location="http://pub.example/a#top")
    assert "circle" in refused("http://pub.example/a")
    assert net.paths() == ["/a"]


# ---- the URL itself ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "http://user@pub.example/",
        "http://user:pw@pub.example/",
        "https://:pw@pub.example/",
        "http://@pub.example/",
        "http://pub.example\\@evil.example/",
        "http://a@b@pub.example/",
        "http://pub.example:8080/",
        "https://pub.example:8443/",
        "http://pub.example:0/",
        "http://pub.example:99999/",
        "http://pub.example:abc/",
        "ftp://pub.example/",
        "file:///etc/passwd",
        "gopher://pub.example/",
        "data:text/html,x",
        "javascript:alert(1)",
        "//pub.example/x",
        "pub.example/x",
        "",
        "   ",
        "http://",
        "http://pub.example/a b",
        "http://pub.example/a\r\nHost: evil",
        "http://pub.example/\x00",
        "http://pub.example/" + "a" * 3000,
        "http://-bad-.example/‮",
        None,
        5,
        ["http://x"],
    ],
)
def test_a_bad_url_is_refused_before_anything_is_looked_up(net, url):
    msg = refused(url)
    assert msg.endswith(".") and "pw" not in msg
    assert net.looked_up == [] and net.connected == []


@pytest.mark.parametrize(
    "url, out",
    [
        ("HTTP://Pub.Example:80/a%20b?x=y&z#f", "http://pub.example:80/a%20b?x=y&z"),
        ("https://pub.example", "https://pub.example/"),
        ("https://pub.example:443/p", "https://pub.example:443/p"),
        ("http://[2606:4700::1111]/x", "http://[2606:4700::1111]/x"),
        ("https://bücher.example/ü?q=ü", "https://xn--bcher-kva.example/%C3%BC?q=%C3%BC"),
        ("  https://pub.example/x  ", "https://pub.example/x"),
    ],
)
def test_a_good_url_is_cleaned(url, out):
    assert check_url(url) == out


def test_user_info_never_appears_in_any_error(net):
    net.routes["/go"] = lambda h: send(
        h, b"", status=302, Location="http://bob:hunter2@pub.example/"
    )
    for url in (
        "http://bob:hunter2@pub.example/",
        "https://bob:hunter2@10.0.0.1/",
        "http://pub.example/go",
    ):
        assert "hunter2" not in refused(url) and "bob" not in refused(url)


# ---- caps ----------------------------------------------------------------------------------------


def test_a_body_over_10_mb_is_refused_by_its_declared_size(net):
    net.routes["/big"] = lambda h: send(h, None, Content_Length=str(11 * 2**20))
    assert "larger than 10 MB" in refused("http://pub.example/big")


def test_a_body_over_10_mb_is_refused_when_it_never_says_how_big(net):
    def stream(h):  # no Content-Length: read until the server stops
        send(h, None)
        try:
            for _ in range(11 * 16):
                h.wfile.write(b"x" * 65536)
        except OSError:
            pass

    net.routes["/big"] = stream
    assert "larger than 10 MB" in refused("http://pub.example/big")


def test_a_body_of_exactly_10_mb_is_accepted(net):
    net.page("/ok", b"x" * webfetch.MAX_BYTES, "text/plain")
    assert len(fetch("http://pub.example/ok").text) == webfetch.MAX_BYTES


def test_a_gzip_bomb_fails_on_the_unpacked_size(net):
    bomb = gzip.compress(b"\0" * (30 * 2**20), 9)
    assert len(bomb) < 100_000
    net.page("/bomb", bomb, Content_Encoding="gzip")
    assert "once unpacked" in refused("http://pub.example/bomb")


def test_a_deflate_bomb_fails_the_same_way(net):
    net.page("/bomb", zlib.compress(b"\0" * (30 * 2**20), 9), Content_Encoding="deflate")
    assert "once unpacked" in refused("http://pub.example/bomb")


def test_gzip_and_both_deflate_forms_are_read(net):
    text = "café " * 5000
    raw = text.encode("utf-8")
    net.page("/g", gzip.compress(raw), Content_Encoding="gzip")
    net.page("/z", zlib.compress(raw), Content_Encoding="deflate")
    c = zlib.compressobj(wbits=-15)
    net.page("/r", c.compress(raw) + c.flush(), Content_Encoding="deflate")
    for path in ("/g", "/z", "/r"):
        assert fetch(f"http://pub.example{path}").text == text, path


@pytest.mark.parametrize("enc", ["br", "zstd", "compress", "gzip, gzip"])
def test_an_encoding_we_did_not_ask_for_is_refused(net, enc):
    net.page("/e", b"x", Content_Encoding=enc)
    assert "form Keepfold cannot read" in refused("http://pub.example/e")


def test_a_corrupt_gzip_is_a_sentence_not_a_traceback(net):
    net.page("/e", b"not gzip at all", Content_Encoding="gzip")
    assert "could not read" in refused("http://pub.example/e")


@pytest.mark.parametrize("enc", ["gzip", "deflate"])
def test_a_truncated_compressed_body_is_refused(net, enc):
    raw = gzip.compress(b"hello " * 5000) if enc == "gzip" else zlib.compress(b"hello " * 5000)
    net.page("/t", raw[: len(raw) // 2], Content_Encoding=enc)
    assert "could not read" in refused("http://pub.example/t")


def test_a_slow_drip_in_the_body_runs_into_the_time_cap(net, monkeypatch):
    monkeypatch.setattr(webfetch, "TOTAL_SECONDS", 1.0)

    def drip(h):
        send(h, None)
        try:
            for _ in range(200):
                h.wfile.write(b"x")
                h.wfile.flush()
                time.sleep(0.1)
        except OSError:
            pass

    net.routes["/slow"] = drip
    t = time.monotonic()
    assert "took too long" in refused("http://pub.example/slow")
    assert time.monotonic() - t < 8


def test_a_server_that_never_finishes_its_headers_runs_into_the_time_cap(net, monkeypatch):
    monkeypatch.setattr(webfetch, "TOTAL_SECONDS", 1.0)

    def drip(h):
        try:
            h.wfile.write(b"HTTP/1.0 200 OK\r\n")
            for _ in range(200):
                h.wfile.write(b"X-A: 1\r\n")
                h.wfile.flush()
                time.sleep(0.1)
        except OSError:
            pass

    net.routes["/slow"] = drip
    t = time.monotonic()
    assert "took too long" in refused("http://pub.example/slow")
    assert time.monotonic() - t < 8


@pytest.mark.parametrize("cut_reads_as", ["no type", "a whole page"])
def test_a_reply_the_watchdog_cut_is_too_long_whatever_it_looks_like(monkeypatch, cut_reads_as):
    # on POSIX the watchdog's shutdown reads as a clean EOF: a reply cut in its headers looks
    # like one with no Content-Type, and one cut in its body can look whole
    def follow(url, deadline, socks, expired, pdf=False):
        expired.set()
        if cut_reads_as == "no type":
            raise WebFetchError(
                "That is not a web page or text file, so Keepfold did not fetch it."
            )
        return object()

    monkeypatch.setattr(webfetch, "_follow", follow)
    with pytest.raises(WebFetchError, match="took too long"):
        fetch("http://pub.example/x")


def test_a_server_that_goes_silent_runs_into_the_time_cap(net, monkeypatch):
    monkeypatch.setattr(webfetch, "TOTAL_SECONDS", 1.0)
    done = threading.Event()
    net.routes["/mute"] = lambda h: done.wait(6)
    t = time.monotonic()
    try:
        assert "took too long" in refused("http://pub.example/mute")
    finally:
        done.set()
    assert time.monotonic() - t < 5


def test_the_connect_gets_ten_seconds(net, monkeypatch):
    seen = []

    def connect(address, timeout=None, source_address=None):
        seen.append(timeout)
        return _REAL_CONNECT(net.srv.server_address, timeout)

    monkeypatch.setattr(socket, "create_connection", connect)
    fetch("http://pub.example/")
    assert seen == [webfetch.CONNECT_SECONDS]


def test_the_total_time_also_cuts_a_connect(net, monkeypatch):
    monkeypatch.setattr(webfetch, "TOTAL_SECONDS", 0.0)
    assert "took too long" in refused("http://pub.example/")
    assert net.connected == []


# ---- rate limit ----------------------------------------------------------------------------------


def test_one_request_a_second_per_host(net, monkeypatch):
    # a frozen clock: the slot is a second after the first request's start, so a slow first
    # request on a loaded runner (0.8 s seen) must not shorten the wait this test reads
    now = time.monotonic()  # the real clock's value: egress checks the deadline against it
    monkeypatch.setattr(webfetch, "_clock", lambda: now)
    fetch("http://one.example/")
    assert net.sleeps == []
    fetch("http://one.example/")  # the same host straight away: wait about a second
    assert len(net.sleeps) == 1 and 0.5 < net.sleeps[0] <= 1.0
    fetch("http://two.example/")  # another host: no wait
    assert len(net.sleeps) == 1


def test_a_redirect_to_the_same_host_waits_too(net):
    net.routes["/a"] = lambda h: send(h, b"", status=302, Location="/b")
    net.page("/b", b"b")
    fetch("http://one.example/a")
    assert len(net.sleeps) == 1


def test_the_rate_table_stays_small(net, monkeypatch):
    t = [1000.0]
    monkeypatch.setattr(webfetch, "_clock", lambda: t[0])
    for i in range(300):
        webfetch._wait(f"h{i}.example", 1e9)
    t[0] += 5
    webfetch._wait("last.example", 1e9)
    assert len(webfetch._last) < 300


# ---- the text ------------------------------------------------------------------------------------


def test_the_charset_comes_from_the_header_then_the_meta_tag_then_utf8(net):
    text = "naïve café"
    net.page("/h", text.encode("latin-1"), "text/html; charset=iso-8859-1")
    assert fetch("http://pub.example/h").text == text
    meta = b'<html><head><meta http-equiv="Content-Type" content="text/html; charset=windows-1252">'
    net.page("/m", meta + text.encode("cp1252"))
    assert fetch("http://pub.example/m").text.endswith(text)
    net.page("/m2", b'<meta charset="ISO-8859-1">' + text.encode("latin-1"))
    assert fetch("http://pub.example/m2").text.endswith(text)
    net.page("/u", ("﻿" + text).encode("utf-8"))
    assert fetch("http://pub.example/u").text == text  # no BOM left
    net.page("/bad", b"ok \xff\xfe bytes")  # not utf-8, no charset: replaced, never an error
    assert fetch("http://pub.example/bad").text == "ok �� bytes"


def test_the_header_wins_over_the_meta_tag_and_a_bad_name_falls_through(net):
    net.page("/a", b'<meta charset="utf-8">caf\xe9', "text/html; charset=latin-1")
    assert fetch("http://pub.example/a").text.endswith("café")
    net.page("/b", b"caf\xc3\xa9", "text/html; charset=no-such-charset")
    assert fetch("http://pub.example/b").text == "café"
    net.page("/c", b"x", "text/html; charset=rot13")  # not a text encoding
    assert fetch("http://pub.example/c").text == "x"
    net.page("/d", b"+ADw-script+AD4-", "text/html; charset=utf-7")  # utf-7 smuggles markup
    assert fetch("http://pub.example/d").text == "+ADw-script+AD4-"


def test_a_meta_tag_inside_plain_text_is_not_a_charset(net):
    net.page("/p", b'<meta charset="utf-16">caf\xc3\xa9', "text/plain")
    assert fetch("http://pub.example/p").text.endswith("café")


# ---- the switch, the registry, the messages ------------------------------------------------------


def test_agent_fetch_is_off_by_default_and_only_true_turns_it_on(home):
    def config(text):
        p = home / ".keepfold" / "config.yaml"
        p.parent.mkdir(exist_ok=True)
        p.write_text(text, encoding="utf-8")

    assert webfetch.agent_fetch_on() is False
    for off in (
        "web:\n  agent_fetch: false\n",
        "web:\n  agent_fetch: yes please\n",
        "web: 1\n",
        "web: [unclosed\n",
    ):
        config(off)
        assert webfetch.agent_fetch_on() is False, off
    config("web:\n  agent_fetch: true\n")
    assert webfetch.agent_fetch_on() is True
    assert "web" not in taint.unknown_keys()  # a real key, not a typo


def test_the_registry_entry_names_the_switch_and_the_site_you_ask_for():
    e = next(e for e in egress.REGISTRY if e.module == "webfetch.py")
    assert e.dest == "the site you ask for" and e.switch == "web.agent_fetch" and not e.loopback
    assert not egress.allowed("webfetch.py")  # off by default, and not a click entry
    assert not any(c in e.what + e.when for c in "–—")
    assert any(s.startswith("the site you ask for:") for s in egress.summary())


def test_the_module_never_reaches_past_the_pinned_opener():
    import ast
    from pathlib import Path

    src = ast.parse(Path(webfetch.__file__).read_text(encoding="utf-8"))
    calls = {
        n.func.attr
        for n in ast.walk(src)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
    }
    assert not {"urlopen", "create_connection", "HTTPConnection", "HTTPSConnection"} & calls
    assert webfetch._OPENER.handlers and any(
        isinstance(h, egress._PinnedHTTPHandler) for h in webfetch._OPENER.handlers
    )


# ---- property tests for the URL check (skipped when hypothesis is not installed) -----------------


def test_property_check_url_only_returns_a_safe_address_or_a_sentence():
    pytest.importorskip("hypothesis")
    from urllib.parse import urlsplit

    from hypothesis import given, settings
    from hypothesis import strategies as st

    pieces = st.sampled_from(
        [
            "http://",
            "https://",
            "ftp://",
            "@",
            ":",
            "/",
            "\\",
            "#",
            "?",
            "%",
            "[",
            "]",
            "..",
            ".",
            "user",
            "pw",
            "a.example",
            "8080",
            "80",
            "443",
            "169.254.169.254",
            "::1",
            " ",
            "\t",
            "\n",
            "é",
            "‮",
        ]
    )

    @settings(max_examples=400, deadline=None)
    @given(st.one_of(st.text(max_size=80), st.lists(pieces, max_size=10).map("".join)))
    def prop(s):
        try:
            out = check_url(s)
        except WebFetchError as e:
            assert str(e).endswith(".")
            return
        parts = urlsplit(out)
        assert parts.scheme in ("http", "https") and parts.hostname
        assert "@" not in parts.netloc and parts.port in (None, 80, 443)
        assert not parts.fragment and out.isascii()
        assert not any(c <= " " or c == "\x7f" or c == "\\" for c in out)

    prop()


def test_property_userinfo_or_a_bad_port_is_always_refused():
    pytest.importorskip("hypothesis")
    from hypothesis import given, settings
    from hypothesis import strategies as st

    name = st.text("abcdefghijklmnopqrstuvwxyz0123456789", min_size=1, max_size=12)
    path = st.text("abc/xyz-_.~", max_size=20)

    @settings(max_examples=300, deadline=None)
    @given(st.sampled_from(["http", "https"]), name, st.one_of(st.just(""), name), name, path)
    def prop(scheme, user, pw, host, p):
        info = user + (":" + pw if pw else "")
        with pytest.raises(WebFetchError):
            check_url(f"{scheme}://{info}@{host}.example/{p}")
        for port in (1, 8080, 65535, 81, 442):
            with pytest.raises(WebFetchError):
                check_url(f"{scheme}://{host}.example:{port}/{p}")
        assert check_url(f"{scheme}://{host}.example/{p}").startswith(f"{scheme}://")

    prop()


# ---- a PDF ----------------------------------------------------------------------------------


def refused_pdf(url):
    with pytest.raises(WebFetchError) as e:
        fetch(url, pdf=True)
    return str(e.value)


def test_a_pdf_is_refused_unless_it_is_asked_for(net):
    net.page("/a.pdf", b"%PDF-1.4 x", "application/pdf")
    assert "not a web page" in refused("http://pub.example/a.pdf")


def test_a_pdf_comes_back_as_raw_bytes_when_asked(net):
    raw = b"%PDF-1.4\xff\xfe\x00binary"
    net.page("/a.pdf", raw, "application/pdf")
    p = fetch("http://pub.example/a.pdf", pdf=True)
    assert p.data == raw and p.text == "" and p.content_type == "application/pdf"
    assert "application/pdf" in net.hits[0][1]["Accept"]
    net.page("/h", b"<html>hi</html>")
    q = fetch("http://pub.example/h", pdf=True)  # a page still comes back as text
    assert q.text == "<html>hi</html>" and q.data == b""


def test_any_other_type_is_refused_with_pdf_asked_too(net):
    net.page("/i.png", b"x", "image/png")
    assert "PDF" in refused_pdf("http://pub.example/i.png")


def test_a_pdf_may_be_up_to_20_mib_and_a_page_still_only_10(net):
    net.page("/ok.pdf", b"x" * webfetch.PDF_BYTES, "application/pdf")
    assert len(fetch("http://pub.example/ok.pdf", pdf=True).data) == webfetch.PDF_BYTES
    net.page("/big.txt", b"x" * (webfetch.MAX_BYTES + 1), "text/plain")
    assert "larger than 10 MB" in refused_pdf("http://pub.example/big.txt")


def test_a_pdf_over_20_mib_is_refused_by_its_declared_size(net):
    net.routes["/big.pdf"] = lambda h: send(
        h, None, "application/pdf", Content_Length=str(21 * 2**20)
    )
    assert "larger than 20 MB" in refused_pdf("http://pub.example/big.pdf")


def test_a_pdf_over_20_mib_stops_the_read_early(net):
    sent = []

    def stream(h):  # no Content-Length: the server would send 40 MiB
        send(h, None, "application/pdf")
        try:
            for _ in range(40 * 16):
                h.wfile.write(b"x" * 65536)
                sent.append(1)
        except OSError:
            pass

    net.routes["/big.pdf"] = stream
    assert "larger than 20 MB" in refused_pdf("http://pub.example/big.pdf")
    assert len(sent) < 40 * 16


def test_a_pdf_redirect_is_checked_like_a_page(net):
    net.routes["/go"] = lambda h: send(h, b"", status=302, Location="http://169.254.169.254/a.pdf")
    assert "private or internal" in refused_pdf("http://pub.example/go")
    assert net.connected == [(PUBLIC, 80)]


def test_a_pdf_asks_robots_txt_first(net, monkeypatch):
    monkeypatch.setattr(webfetch, "_ROBOTS", True)
    net.routes["/robots.txt"] = lambda h: send(
        h, b"User-agent: *\nDisallow: /private/\n", "text/plain"
    )
    net.page("/private/a.pdf", b"%PDF", "application/pdf")
    assert "robots.txt" in refused_pdf("http://pub.example/private/a.pdf")
    assert "/private/a.pdf" not in net.paths()


def test_a_name_lookup_that_never_answers_is_cut_off_without_the_url(net, monkeypatch):
    monkeypatch.setattr(webfetch, "DNS_SECONDS", 0.2)
    monkeypatch.setattr(egress, "resolve", lambda host, port: time.sleep(3) or [PUBLIC])
    start = time.monotonic()
    msg = refused("http://slow.example/secret-path")
    assert time.monotonic() - start < 2
    assert "look up" in msg and "slow.example" not in msg and "secret-path" not in msg
    assert net.connected == []
