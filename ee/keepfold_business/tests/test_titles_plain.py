"""F1 and F3 (7 Dec leak review): page titles on Home and in search/who are plain one-line text, and
Home names a non-user client stamp "a member", not "a former member"."""

from __future__ import annotations

from keepfold_business import web_home
from test_web_home import H, approve, propose
from test_web_home import w as w  # noqa: F401
from webkit import call

MARKUP = ("<script>alert(1)</script> [click](http://evil.test/x) ![i](http://x/y.png) "
          "<img src=x onerror=1> " + "x" * 90)


def _clean(title: str):
    for bad in ("<", "](", "http", "!["):
        assert bad not in title
    assert "alert(1)" in title and "click" in title


def test_a_home_title_is_plain_text_capped_at_120(w):
    approve(w, propose(w, MARKUP))
    title = call(w, "a", "GET", H).json()["changed"][0]["title"]
    _clean(title)
    assert len(title) <= 120


def test_search_and_who_titles_are_plain_text(w):
    approve(w, propose(w, MARKUP))
    for path in ("/api/team/search?q=alert", "/api/team/who?q=alert"):
        body = call(w, "a", "GET", path).json()
        hits = body.get("results") or body["pages"]
        assert any("alert(1)" in h["title"] for h in hits)
        for h in hits:
            for bad in ("<", "](", "http", "!["):
                assert bad not in h["title"]
            assert len(h["title"]) <= 200
        _clean(next(h["title"] for h in hits if "alert(1)" in h["title"]))


def test_a_client_label_is_a_member_and_a_gone_user_a_former_member(w):
    assert web_home._name(w.store, "claude-ai") == "a member"
    assert web_home._name(w.store, "") == "a member"
    assert web_home._name(w.store, w.ids["a"]) == "Alice"
    uid = w.store.users_add("gone@firm.test", "Gone", "member")
    w.store.users_delete(uid)
    assert web_home._name(w.store, uid) == "a former member"
