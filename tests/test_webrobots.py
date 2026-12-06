"""W3: robots.txt for clips. The matcher cases follow RFC 9309; the fetch cases reuse
test_webfetch's fake resolver and loopback server (no network). webrobots' clock is replaced, so a
day passes at once."""

import json
import time
from pathlib import Path

import pytest
from test_webfetch import PUBLIC, Net, refused, send  # noqa: F401

from keepfold import webfetch, webrobots
from keepfold.webfetch import fetch
from keepfold.webrobots import Rules, parse

pytestmark = pytest.mark.usefixtures("home")


def ok(text, path):
    return parse(text).allows(path)


# ---- the matcher (RFC 9309) --------------------------------------------------------------------

def test_a_file_that_says_nothing_allows_everything():
    for t in ("", "# only a comment\n", "Disallow: /x\n"):  # a rule with no User-agent is nobody's
        assert ok(t, "/anything")


def test_disallow_matches_by_prefix_and_allow_wins_by_length():
    t = "User-agent: *\nDisallow: /private\nAllow: /private/open\n"
    assert not ok(t, "/private") and not ok(t, "/private/x") and ok(t, "/private/open/a")
    assert ok(t, "/public") and not ok(t, "/privatefoo")  # a prefix, not a directory


def test_allow_wins_a_tie():
    assert ok("User-agent: *\nDisallow: /a\nAllow: /a\n", "/a")
    assert ok("User-agent: *\nAllow: /a\nDisallow: /a\n", "/a")


def test_the_longer_pattern_wins_even_when_it_is_a_disallow():
    assert not ok("User-agent: *\nAllow: /a\nDisallow: /a/b\n", "/a/b/c")


def test_an_empty_disallow_allows_all_and_an_empty_allow_is_ignored():
    assert ok("User-agent: *\nDisallow:\n", "/x")
    assert not ok("User-agent: *\nDisallow: /\nAllow:\n", "/x")


def test_star_matches_any_run_and_dollar_anchors_the_end():
    t = "User-agent: *\nDisallow: /*.pdf$\nDisallow: /tmp*/draft\n"
    assert not ok(t, "/a/b.pdf") and ok(t, "/a/b.pdf?x=1") and ok(t, "/a/b.pdfx")
    assert not ok(t, "/tmp/draft") and not ok(t, "/tmp-1/x/draft/y") and ok(t, "/tm/draft")
    assert not ok("User-agent: *\nDisallow: /fish$\n", "/fish") and ok(
        "User-agent: *\nDisallow: /fish$\n", "/fish/salmon")


def test_a_pattern_of_only_star_and_dollar():
    assert not ok("User-agent: *\nDisallow: /*$\n", "/x")
    assert not ok("User-agent: *\nDisallow: *\n", "/x") and ok(
        "User-agent: *\nDisallow: x\n", "/x")  # a pattern must start with / or *


def test_the_query_string_is_part_of_what_is_matched():
    t = "User-agent: *\nDisallow: /*?session=\n"
    assert not ok(t, "/a?session=1") and ok(t, "/a?s=1")


def test_our_own_group_beats_the_star_group_and_the_name_is_case_blind():
    t = "User-agent: *\nDisallow: /\n\nUser-agent: KEEPFOLD\nDisallow: /secret\n"
    assert ok(t, "/page") and not ok(t, "/secret/x")
    assert not ok("User-agent: *\nDisallow: /\n\nUser-agent: keepfoldx\nAllow: /\n", "/x")


def test_user_agent_lines_in_a_row_share_a_group_and_a_later_line_starts_a_new_one():
    t = "User-agent: bot\nUser-agent: keepfold\nDisallow: /a\nUser-agent: other\nDisallow: /b\n"
    assert not ok(t, "/a") and ok(t, "/b")


def test_two_groups_for_our_token_are_merged_and_the_star_group_is_then_ignored():
    t = ("User-agent: keepfold\nDisallow: /a\nUser-agent: *\nDisallow: /star\n"
         "User-agent: keepfold\nDisallow: /b\n")
    assert not ok(t, "/a") and not ok(t, "/b") and ok(t, "/star")


def test_percent_encoding_is_normalised_on_both_sides():
    assert not ok("User-agent: *\nDisallow: /~user\n", "/%7Euser")
    assert not ok("User-agent: *\nDisallow: /%7euser\n", "/~user")
    assert not ok("User-agent: *\nDisallow: /a%2fb\n", "/a%2Fb")
    assert ok("User-agent: *\nDisallow: /a%2fb\n", "/a/b")  # %2F is not a slash
    assert not ok("User-agent: *\nDisallow: /café\n", "/caf%C3%A9")
    assert not ok("User-agent: *\nDisallow: /caf%c3%a9\n", "/café")


def test_comments_crlf_a_bom_and_odd_spacing():
    t = "﻿USER-AGENT : * # all\r\nDisallow :/x # no\rAllow: /x/y\r\n#Disallow: /z\n"
    assert not ok(t, "/x") and ok(t, "/x/y") and ok(t, "/z")


def test_crawl_delay_is_ours_capped_at_30_and_a_junk_value_is_ignored():
    assert parse("User-agent: keepfold\nCrawl-delay: 5\n").delay == 5
    assert parse("User-agent: *\nCrawl-delay: 99\n").delay == 30
    assert parse("User-agent: *\nCrawl-delay: 9\nUser-agent: keepfold\nCrawl-delay: 2\n").delay == 2
    for bad in ("soon", "-3", "nan", "inf"):
        assert parse(f"User-agent: *\nCrawl-delay: {bad}\n").delay == 0


def test_sitemap_lines_are_kept_wherever_they_stand():
    r = parse("Sitemap: https://a.example/s.xml\nUser-agent: *\nDisallow: /\n"
              "Sitemap: ftp://bad/s\nsitemap: http://a.example/t.xml\n")
    assert r.sitemaps == ("https://a.example/s.xml", "http://a.example/t.xml")


def test_a_hostile_pattern_costs_linear_time_not_exponential():
    t0 = time.perf_counter()
    r = parse("User-agent: *\nDisallow: /" + "*a" * 1500 + "$\n")
    assert r.allows("/" + "a" * 4000 + "b")
    assert time.perf_counter() - t0 < 2


def test_the_rule_count_is_capped():
    big = "User-agent: *\n" + "".join(f"Disallow: /{i}\n" for i in range(webrobots.MAX_RULES + 50))
    assert len(parse(big).rules) == webrobots.MAX_RULES


def test_the_parser_never_crashes_on_any_text():
    hyp = pytest.importorskip("hypothesis")
    st = pytest.importorskip("hypothesis.strategies")
    word = st.sampled_from(["user-agent", "allow", "disallow", "crawl-delay", "sitemap", "x", ""])
    line = st.builds(lambda a, b, c: f"{a}{b}{c}", word, st.sampled_from([":", ": ", " :", ""]),
                     st.text(alphabet="/*$?%a-fA-F0-9é#. ", max_size=30))

    @hyp.settings(max_examples=200, deadline=None)
    @hyp.given(st.one_of(st.text(max_size=300), st.lists(line, max_size=30).map("\n".join)),
               st.text(max_size=60))
    def run(text, path):
        r = parse(text)
        assert isinstance(r.allows(path), bool) and 0 <= r.delay <= 30
        assert Rules(r.rules[:1]).allows(path) in (True, False)
    run()


# ---- fetching robots.txt, the cache, the wiring ------------------------------------------------

@pytest.fixture
def rnet(monkeypatch):
    n = Net(monkeypatch)
    monkeypatch.setattr(webfetch, "_ROBOTS", True)
    now = [1_800_000_000.0]
    monkeypatch.setattr(webrobots, "_clock", lambda: now[0])
    n.now = now
    webrobots.forget()
    n.page("/robots.txt", b"User-agent: *\nDisallow: /private\n", "text/plain")
    n.page("/ok", b"fine")
    yield n
    webrobots.forget()
    n.srv.shutdown()
    n.srv.server_close()


def cache_file():
    return Path.home() / ".keepfold" / "webrobots.json"


def test_robots_is_asked_first_and_a_disallowed_page_is_not_requested(rnet):
    assert fetch("http://pub.example/ok").text == "fine"
    assert rnet.paths() == ["/robots.txt", "/ok"]
    assert rnet.hits[0][1]["User-Agent"].startswith("Keepfold/")  # the same honest agent
    msg = refused("http://pub.example/private/x?token=abc")
    assert "robots.txt asks automated tools not to fetch this page" in msg
    assert "pub.example" not in msg and "token" not in msg
    assert rnet.paths() == ["/robots.txt", "/ok"]  # never sent, robots came from the cache


def test_a_4xx_robots_allows_everything_and_is_cached(rnet):
    rnet.page("/robots.txt", b"nope", status=404)
    fetch("http://pub.example/ok")
    fetch("http://pub.example/private")
    assert rnet.paths().count("/robots.txt") == 1
    assert json.loads(cache_file().read_text())["http://pub.example:80"]["rules"] == []


@pytest.mark.parametrize("status", [500, 503])
def test_a_5xx_robots_means_disallow_all_for_now_and_is_not_written_to_disk(rnet, status):
    rnet.page("/robots.txt", b"down", status=status)
    msg = refused("http://pub.example/ok")
    assert "could not read this site's robots.txt" in msg and "pub.example" not in msg
    assert "/ok" not in rnet.paths() and not cache_file().exists()
    assert "could not read" in refused("http://pub.example/ok")  # remembered a few minutes
    assert rnet.paths().count("/robots.txt") == 1
    rnet.now[0] += webrobots.FAIL_TTL + 1  # the site is back
    rnet.page("/robots.txt", b"User-agent: *\n", "text/plain")
    assert fetch("http://pub.example/ok").text == "fine"


def test_a_robots_request_that_loops_means_disallow_all(rnet):
    rnet.routes["/robots.txt"] = lambda h: send(h, b"", status=302, Location="/robots.txt")
    assert "could not read" in refused("http://pub.example/ok")
    assert "/ok" not in rnet.paths()


def test_a_site_on_an_inside_address_keeps_its_own_refusal_sentence(rnet):
    rnet.answers["priv.example"] = [["10.0.0.5"]]
    assert "private or internal" in refused("http://priv.example/ok")
    assert ("10.0.0.5", 80) not in rnet.connected


def test_robots_is_followed_through_redirects_and_read_whatever_its_content_type(rnet):
    rnet.routes["/robots.txt"] = lambda h: send(h, b"", status=301, Location="/r2")
    rnet.page("/r2", b"User-agent: *\nDisallow: /private\n", "text/html")
    assert fetch("http://pub.example/ok").text == "fine"
    assert "robots.txt asks" in refused("http://pub.example/private")


def test_only_the_first_500_kib_of_robots_is_read(rnet):
    body = b"# filler\n" * 60000 + b"User-agent: *\nDisallow: /ok\n"
    assert len(body) > webrobots.MAX_BYTES
    rnet.page("/robots.txt", body, "text/plain")
    assert fetch("http://pub.example/ok").text == "fine"


def test_the_second_fetch_makes_no_second_robots_request(rnet):
    fetch("http://pub.example/ok")
    fetch("http://pub.example/ok?again=1")
    assert rnet.paths().count("/robots.txt") == 1


def test_the_rules_survive_in_a_file_and_hold_no_page_text(rnet):
    rnet.page("/robots.txt", b"# private note SECRETWORD\nSitemap: https://pub.example/s.xml\n"
              b"User-agent: *\nCrawl-delay: 3\nDisallow: /private\n", "text/plain")
    fetch("http://pub.example/ok")
    data = json.loads(cache_file().read_text())
    assert "SECRETWORD" not in cache_file().read_text()
    assert data["http://pub.example:80"]["rules"] == [[False, "/private"]]
    assert data["http://pub.example:80"]["delay"] == 3
    webrobots.forget()  # a new process: memory is empty, the file answers
    assert "robots.txt asks" in refused("http://pub.example/private")
    assert rnet.paths().count("/robots.txt") == 1


def test_a_damaged_cache_file_is_a_cold_cache(rnet):
    cache_file().parent.mkdir(parents=True)
    cache_file().write_text("{not json")
    assert fetch("http://pub.example/ok").text == "fine"
    cache_file().write_text(json.dumps({"http://pub.example:80": {"at": "x", "rules": 5}}))
    webrobots.forget()
    assert fetch("http://pub.example/ok").text == "fine"


def test_the_cache_expires_after_a_day(rnet):
    fetch("http://pub.example/ok")
    rnet.now[0] += webrobots.TTL - 5
    fetch("http://pub.example/ok")
    assert rnet.paths().count("/robots.txt") == 1
    rnet.now[0] += 10
    fetch("http://pub.example/ok")
    assert rnet.paths().count("/robots.txt") == 2


def test_each_scheme_host_and_port_has_its_own_rules(rnet):
    rnet.routes["/robots.txt"] = lambda h: send(h, b"User-agent: *\nDisallow: /\n", "text/plain")
    assert "robots.txt asks" in refused("http://a.example/ok")
    rnet.routes["/robots.txt"] = lambda h: send(h, b"", status=404)
    assert fetch("https://a.example/ok").text == "fine"  # https is another origin
    assert fetch("http://b.example/ok").text == "fine"


def test_a_redirect_into_a_disallowed_path_is_refused_before_it_is_requested(rnet):
    rnet.routes["/go"] = lambda h: send(h, b"", status=302, Location="/private/x")
    assert "robots.txt asks" in refused("http://pub.example/go")
    assert rnet.paths() == ["/robots.txt", "/go"]


def test_a_redirect_to_another_site_asks_that_sites_robots_too(rnet):
    rnet.routes["/go"] = lambda h: send(h, b"", status=302, Location="http://other.example/ok")
    assert fetch("http://pub.example/go").text == "fine"
    assert rnet.looked_up.count("other.example") == 2  # its robots.txt, then the page
    assert rnet.paths() == ["/robots.txt", "/go", "/robots.txt", "/ok"]


def test_crawl_delay_sets_the_wait_between_requests_to_a_host_and_is_capped_at_30(rnet):
    rnet.page("/robots.txt", b"User-agent: keepfold\nCrawl-delay: 100\n", "text/plain")
    fetch("http://pub.example/ok")
    assert rnet.sleeps == []  # robots.txt took no slot, so the first page waits for nothing
    fetch("http://pub.example/ok?2")
    assert len(rnet.sleeps) == 1 and 25 < rnet.sleeps[0] <= 30


def test_no_crawl_delay_keeps_the_one_second_wait(rnet):
    fetch("http://pub.example/ok")
    fetch("http://pub.example/ok?2")
    assert len(rnet.sleeps) == 1 and 0.5 < rnet.sleeps[0] <= 1.0


def test_robots_itself_is_not_checked_against_robots(rnet):
    rnet.page("/robots.txt", b"User-agent: *\nDisallow: /robots.txt\n", "text/plain")
    assert fetch("http://pub.example/ok").text == "fine"  # no recursion, no deadlock
    assert rnet.paths() == ["/robots.txt", "/ok"]
