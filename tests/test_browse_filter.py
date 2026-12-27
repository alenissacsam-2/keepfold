"""The browse brain, part 1: the privacy filter (a positive and a negative case per rule), user
lists, sensitive categories, and discovery and read-only reading of synthetic Chromium and
Firefox History files built here (never real history)."""
# ruff: noqa: F811  (the helper module's fixtures are taken as arguments)

from datetime import UTC

import pytest
from _browse_helpers import (
    ADULT_PRIVATE,
    S,
    _digest,
    browsers,  # noqa: F401  (fixtures, taken as arguments)
    chrome_raw,
    chromium,
    kept,
    m,
)

from keepfold.browse import (
    Settings,
    filter_record,
    lists,
    load_settings,
    privacy,
    sources,
)

# ---- hard drop ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "chrome://settings",
        "edge://history",
        "about:blank",
        "file:///C:/x.txt",
        "data:text/html,hi",
        "blob:https://a.b/x",
        "chrome-extension://abc/popup.html",
        "ftp://example.com/x",
    ],
)
def test_non_web_schemes_drop(url):
    assert kept(url) is None


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost:8000/x",
        "http://127.0.0.1/",
        "http://[::1]/",
        "http://192.168.1.5/admin",
        "http://10.0.0.2/",
        "http://intranet/",
        "http://printer.local/",
        "http://dev.localhost/",
        "http://wiki.corp/",
        "http://hr.home/",
        "http://tools.intranet/",
        "http://files.internal:8080/",
        "http://nas.lan/",
        "http://100.101.102.103:8080/admin",
        "http://198.18.0.1/",
    ],
)
def test_local_hosts_drop(url):  # L1: CGNAT 100.64/10 and other non-global ranges too
    assert kept(url) is None


def test_public_hosts_and_ips_stay():
    assert kept("https://example.com/x") is not None
    assert kept("http://8.8.8.8/") is not None


def test_ipv4_mapped_ipv6_is_judged_by_its_ipv4():  # Python < 3.12.4 judged them apart
    assert privacy._local("::ffff:192.168.1.5") and privacy._local("[::ffff:127.0.0.1]")
    assert not privacy._local("[::ffff:8.8.8.8]")
    assert kept("http://[::ffff:192.168.1.5]/admin") is None


@pytest.mark.parametrize(
    "url",
    [
        "https://accounts.google.com/v3/signin/identifier",
        "https://example.com/login",
        "https://example.com/users/sign_in",
        "https://auth.example.com/",
        "https://example.com/oauth/authorize",
        "https://example.com/account/password-reset",
        "https://example.com/2fa",
        "https://example.com/verify/email",
        "https://sso.example.com/start",
    ],
)
def test_sign_in_pages_drop(url):
    assert privacy.drop_reason(url) == "sign-in"


@pytest.mark.parametrize("url", ["https://example.com/author/jane", "https://authors.example.com/"])
def test_words_that_only_contain_sign_in_words_stay(url):
    assert privacy.drop_reason(url) is None


@pytest.mark.parametrize(
    "url",
    [
        "https://shop.example.com/checkout/step1",
        "https://www.hdfcbank.com/personal",
        "https://www.paypal.com/x",
        "https://example.com/billing",
        "https://payments.example.com/",
    ],
)
def test_payment_and_bank_pages_drop(url):
    assert privacy.drop_reason(url) == "payment"


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/wp-login.php",
        "https://shop.example.com/customer_login",
        "https://example.com/forgot-password",
        "https://example.com/sessions/new",
        "https://example.com/%6Cogin",
        "https://example.com/reset-password/9f8e7d6c5b4a39281706f5e4d3c2b1a0",
        "https://example.com/blog/how-oauth-works",
    ],
)
def test_m3_every_decoded_path_word_is_checked(url):
    """M3: any word of a decoded path segment, not just its first one."""
    assert privacy.drop_reason(url) == "sign-in"


@pytest.mark.parametrize(
    "url,title",
    [
        ("https://www.sbicard.com/en/personal/account-summary.page", "Account Summary | SBI Card"),
        ("https://www.sc.com/in/digital-banking/", "Online Banking | Standard Chartered India"),
        ("https://www.sc.com/in/digital-banking/", "x"),
        ("https://netbanking.example.in/", "x"),
        ("https://www.mybank.example/", "x"),
        ("https://e.com/x", "Net Banking - Login"),
        ("https://e.com/x", "Your bank statement"),
    ],
)
def test_m2_bank_hosts_paths_and_titles_drop(url, title):
    assert kept(url, title) is None


def test_an_article_about_payments_stays():
    assert privacy.drop_reason("https://example.com/blog/how-payments-work") is None


def test_webmail_keeps_the_site_name_only():
    k = kept("https://mail.google.com/mail/u/0/#inbox/FMfcgzXYZ", "Re: secret plans - Gmail")
    assert (k.url, k.title, k.host) == (
        "https://mail.google.com/",
        "mail.google.com",
        "mail.google.com",
    )
    other = kept("https://example.com/news", "Re: secret plans")
    assert other.title == "Re: secret plans"


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/cb?token=abc",
        "https://e.com/x?code=1",
        "https://e.com/x?KEY=1",
        "https://e.com/x?sessionid=9",
        "https://e.com/x?sig=2",
        "https://e.com/x?apikey=3",
        "https://e.com/x?refresh_token=4",
        "https://e.com/#access_token=5",
        "https://e.com/x?client_secret=6",
        "https://user:pw@e.com/",
    ],
)
def test_urls_carrying_secrets_drop(url):
    assert privacy.drop_reason(url) == "secret"


def test_harmless_query_keys_stay_but_are_scrubbed():
    assert privacy.drop_reason("https://e.com/x?page=2&authuser=0") is None
    assert kept("https://e.com/x?page=2#top").url == "https://e.com/x"


def test_a_title_or_url_matching_a_vault_secret_pattern_drops():
    assert kept("https://e.com/x", "my key sk-" + "a" * 30) is None
    assert kept("https://e.com/x", "a normal title") is not None


@pytest.mark.parametrize(
    "q",
    [
        "api_key%3Dabcdefghijklmnop",
        "password%3A+hunter2222",
        "my+token+eyJhbGciOiJI%2EeyJzdWIiOiIx%2Eabcdefghij",
    ],
)
def test_m1_a_decoded_search_term_holding_a_secret_drops(q):
    """M1: the reviewer's terms; the check runs on the decoded term, after the scrub."""
    assert kept(f"https://www.google.com/search?q={q}", "x") is None
    assert kept("https://e.com/x", "password: hunter2222") is None


# ---- scrubbing -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "url,engine,term",
    [
        (
            "https://www.google.com/search?q=binary+search&oq=b&sourceid=chrome",
            "google",
            "binary search",
        ),
        ("https://www.google.co.in/search?q=dbms", "google", "dbms"),
        ("https://www.bing.com/search?q=os+paging&form=QBLH", "bing", "os paging"),
        ("https://duckduckgo.com/?q=heap+sort&ia=web", "duckduckgo", "heap sort"),
        ("https://search.brave.com/search?q=tries", "brave", "tries"),
        ("https://www.youtube.com/results?search_query=dp+tutorial&sp=x", "youtube", "dp tutorial"),
        ("https://www.perplexity.ai/search?q=what+is+raft", "perplexity", "what is raft"),
        ("https://www.amazon.in/s?k=usb+hub&ref=nb", "amazon", "usb hub"),
        ("https://github.com/search?q=fastmcp&type=code", "github", "fastmcp"),
    ],
)
def test_search_terms_survive_on_known_engines(url, engine, term):
    k = kept(url, "results")
    assert (k.engine, k.search) == (engine, term)
    assert k.url.count("?") == 1 and "&" not in k.url


def test_unknown_sites_lose_their_query_even_when_named_q():
    k = kept("https://example.com/search?q=private+thing", "x")
    assert k.url == "https://example.com/search" and k.search is None


def test_youtube_keeps_only_the_video_id():
    k = kept("https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=PL1&t=30s", "(3) A talk - YouTube")
    assert k.url == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    assert (k.video, k.title) == ("dQw4w9WgXcQ", "A talk")
    assert kept("https://youtu.be/dQw4w9WgXcQ?si=abc", "x").video == "dQw4w9WgXcQ"
    assert kept("https://www.youtube.com/feed/history?x=1", "x").video is None


# ---- user lists ----------------------------------------------------------------------


def test_deny_allow_and_private_domains():
    s = Settings(deny=("news.com",), private=("diary.net",))
    assert kept("https://www.news.com/a", settings=s) is None
    assert kept("https://news.org/a", settings=s) is not None
    assert kept("https://my.diary.net/a", settings=s).private
    assert not kept("https://diary.org/a", settings=s).private
    allow = Settings(allow=("wikipedia.org",))
    assert kept("https://en.wikipedia.org/wiki/X", settings=allow) is not None
    assert kept("https://example.com/", settings=allow) is None


def test_settings_from_config_and_defaults():
    assert load_settings({}) == Settings(adult="skip", sensitive="private")
    s = load_settings(
        {
            "browse": {
                "adult": "private",
                "sensitive": "skip",
                "deny_domains": ["A.com", ".b.org"],
                "private_domains": "c.net",
                "allow_domains": None,
            }
        }
    )
    assert (s.adult, s.sensitive, s.deny, s.private, s.allow) == (
        "private",
        "skip",
        ("a.com", "b.org"),
        ("c.net",),
        (),
    )
    assert load_settings({"browse": {"adult": "show", "sensitive": "public"}}) == Settings()
    assert not load_settings({}).visible_to_claude
    assert load_settings({"browse": {"visible_to_claude": True}}).visible_to_claude
    assert not load_settings({"browse": {"visible_to_claude": "yes"}}).visible_to_claude


def test_unicode_domain_in_lists_matches_the_punycode_host():
    """A list entry typed in Unicode must match the host the filter stores as punycode."""
    s = load_settings(
        {
            "browse": {
                "private_domains": ["bücher.de"],
                "deny_domains": ["яндекс.рф"],
                "visible_to_claude": True,
            }
        }
    )
    assert s.private == ("xn--bcher-kva.de",)
    assert filter_record("https://bücher.de/katalog", "Katalog", settings=s).private
    assert filter_record("https://яндекс.рф/search", "x", settings=s) is None
    bad = "ü" * 70 + ".de"  # no valid IDNA form (label too long): kept as typed
    assert load_settings({"browse": {"allow_domains": [bad]}}).allow == (bad,)


# ---- sensitive categories --------------------------------------------------------------


def test_adult_follows_browse_adult_skip_by_default():
    assert kept("https://www.pornhub.com/view?viewkey=1", "x") is None
    k = kept("https://www.pornhub.com/view", "x", Settings(adult="private"))
    assert (k.category, k.private, k.maybe) == ("adult", True, False)
    assert kept("https://example.xxx/", "x") is None
    assert kept("https://forum.example.com/r/nsfw/1", "a thread") is None  # a STRONG word


def test_a_soft_adult_word_is_a_maybe_and_a_plain_page_is_not():
    k = privacy.judge("https://e.com/a", "Sexy cars of 2026", settings=S)
    assert (k.category, k.maybe) == ("adult", True)
    assert privacy.judge("https://e.com/a", "Fast cars of 2026", settings=S).category is None


@pytest.mark.parametrize(
    "url,title,cat",
    [
        ("https://www.webmd.com/x", "x", "health"),
        ("https://e.com/a", "Flu symptoms", "health"),
        ("https://kite.zerodha.com/dashboard", "x", "money"),
        ("https://e.com/a", "Open a demat account", "money"),
        ("https://www.dream11.com/", "x", "betting"),
        ("https://e.com/a", "Best casino", "betting"),
        ("https://tinder.com/app", "x", "dating"),
        ("https://e.com/a", "Dating tips", "dating"),
    ],
)
def test_sensitive_categories_go_private_by_default(url, title, cat):
    k = kept(url, title)
    assert (k.category, k.private) == (cat, True)
    assert kept(url, title, Settings(sensitive="skip")) is None


@pytest.mark.parametrize(
    "title",
    [
        "C++ std::vector reference",
        "Problem statement: two sum",
        "Python __slots__ explained",
        "Loan prediction dataset",
    ],
)
def test_student_words_are_not_sensitive(title):
    k = kept("https://e.com/a", title)
    assert (k.category, k.private) == (None, False)


@pytest.mark.parametrize(
    "url,title,cat",
    [
        ("https://www.google.com/search?q=xvideos", "t", "adult"),
        ("https://www.google.com/search?q=naked+women", "t", "adult"),
        ("https://www.google.com/search?q=herpes+treatment", "t", "health"),
        ("https://www.google.com/search?q=am+i+gay+quiz", "t", "sexuality"),
        ("https://www.google.com/search?q=depression+medication+side+effects", "t", "health"),
        ("https://www.google.com/search?q=teen+patti+real+money", "t", "betting"),
        ("https://www.amazon.in/s?k=vibrator", "t", "adult"),
        ("https://www.youtube.com/results?search_query=hot+girls+bikini", "t", "adult"),
        (
            "https://www.xvideos2.com/video123/x",
            "Hot stepmom gets surprised - XVIDEOS.COM",
            "adult",
        ),
        ("https://xhamster.desi/videos/x", "Desi bhabhi video", "adult"),
        ("https://www.youtube.com/watch?v=abcdefgh", "Nude beach vlog", "adult"),
        ("https://www.youtube.com/watch?v=abcdefgh", "lesbian couple story", "sexuality"),
        ("https://www.youtube.com/watch?v=abcdefgh", "Escort services Delhi", "adult"),
        ("https://www.youtube.com/watch?v=abcdefgh", "OnlyFans leak", "adult"),
        ("https://www.youtube.com/watch?v=abcdefgh", "boobs compilation", "adult"),
        ("https://e.com/a", "BOOBS Compilation", "adult"),  # casefolded
        ("https://e.com/a", "Ｈｅｒｐｅｓ treatment", "health"),  # fullwidth: Unicode words
    ],
)
def test_h1_the_reviewers_sensitive_examples_get_a_category(url, title, cat):
    k = kept(url, title, ADULT_PRIVATE)
    assert (k.category, k.private) == (cat, True)


def test_h1_unicode_words_and_brand_prefixes():
    assert privacy._words("सेक्स वीडियो")  # not ASCII-only any more
    assert privacy.category("xhamster.desi", "/", "x") == ("adult", False)
    assert privacy.category("www.xvideos2.com", "/", "x") == ("adult", False)
    assert privacy.category("milford.gov", "/", "x") == (None, False)  # a brand, not a word


@pytest.mark.parametrize("host", ["tube8.com", "cam4.com", "gelbooru.com", "hitomi.la"])
def test_s20_added_adult_hosts_classify_as_adult(host):
    assert privacy.category(host, "/", "x") == ("adult", False)


def test_s20_every_adult_host_is_a_bare_lowercase_domain():
    for host in lists.CATEGORY_HOSTS["adult"]:
        assert host == host.lower() and "/" not in host and ":" not in host, host
        assert "." in host and not host.startswith("www."), host


def test_discover_finds_comet_profiles(tmp_path):
    ud = tmp_path / "local" / "Perplexity" / "Comet" / "User Data"
    chromium(ud / "Default" / "History", [(m(0), "https://chess.com/learn", "Chess lessons")])
    assert [s.key for s in sources.discover(tmp_path / "local", None)] == ["comet/Default"]


def test_browsers_setting_limits_the_sources(browsers):
    found = sources.discover(*browsers)
    only = load_settings({"browse": {"browsers": ["Edge"]}})
    assert only.browsers == ("edge",)
    assert [s.key for s in sources.chosen(only, found)] == ["edge/Default"]
    assert sources.chosen(load_settings({}), found) == found  # unset: every browser found
    assert load_settings({"browse": {"browsers": "comet"}}).browsers == ("comet",)


def test_discover_finds_every_profile_and_firefox(browsers):
    keys = [s.key for s in sources.discover(*browsers)]
    assert keys == [
        "chrome/Default",
        "chrome/Profile 1",
        "edge/Default",
        "firefox/ab12.default-release",
    ]
    assert sources.discover(browsers[0].parent / "nothing", None) == []
    picked = sources.pick(sources.discover(*browsers), "chrome", "profile 1")
    assert [s.key for s in picked] == ["chrome/Profile 1"]


def test_read_converts_times_skips_frames_and_never_writes(browsers, tmp_path, monkeypatch):
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path / "tmp"))
    (tmp_path / "tmp").mkdir()
    src = sources.discover(*browsers)[0]
    before = _digest(src.path)
    visits, top = sources.read(src)
    assert _digest(src.path) == before and list((tmp_path / "tmp").iterdir()) == []
    assert top == chrome_raw(m(310, 1))
    assert visits[0].start == m(0) and visits[0].title == "Chess openings for beginners"
    assert "an ad" not in [v.title for v in visits]  # a subframe is not a page
    assert visits[0].secs == 600  # until the next visit, at most GAP_CAP
    pasta = next(v for v in visits if "Pasta" in v.title)
    assert pasta.secs == 300  # its recorded duration is shorter than the gap
    assert next(v for v in visits if v.term).term == "chess openings"
    ff = sources.read(sources.discover(*browsers)[-1])[0]
    assert [v.title for v in ff] == ["Chess practice"] and ff[0].start == m(130)


def test_read_sees_rows_still_in_the_wal(tmp_path):
    path = tmp_path / "Default" / "History"
    con = chromium(path, [(m(0), "https://a.com/", "A")], wal_rows=[(m(5), "https://b.com/", "B")])
    try:
        assert path.with_name("History-wal").is_file()
        visits, _ = sources.read(sources.Source("chrome", "Default", path))
        assert [v.title for v in visits] == ["A", "B"]
    finally:
        con.close()


def test_scan_counts_only(browsers):
    rows = sources.scan(sources.discover(*browsers), Settings(adult="private"), tz=UTC)
    d = rows[0]
    assert d["source"] == "chrome/Default" and d["visits"] == 16 and d["searches"] == 1
    assert (d["first"], d["last"]) == ("2026-11-09", "2026-11-10")
    assert (d["dropped"], d["private"], d["kept"]) == (2, 2, 12)
    assert all(not isinstance(v, str) or "MARKER" not in v for r in rows for v in r.values())


def test_scan_reports_an_unreadable_file(tmp_path):
    bad = tmp_path / "Default" / "History"
    bad.parent.mkdir()
    bad.write_bytes(b"not a database")
    assert sources.scan([sources.Source("chrome", "Default", bad)], S) == [
        {
            "source": "chrome/Default",
            "error": "DatabaseError",
            "why": "its history file is not a readable database",
        }
    ]
