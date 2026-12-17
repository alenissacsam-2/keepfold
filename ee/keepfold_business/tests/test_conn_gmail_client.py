"""The Gmail connector (`conn_gmail`), on hand-written fixtures
(`tests/fixtures/gmail/*.json`, shapes taken from Google's docs, no recorded data). No network, no
real credential store, no sleep: `FakeGmail` is `egress.fetch_raw` for the token endpoint, the Gmail
API and the Directory, and the connector runs under the real `conn_sync._Http` (status typing, the
X2 hook, `auth=False`) with an injected clock. The unit tests drive the connector through `Unit`;
the end-to-end tests run `conn_sync.sync_all` and the member surfaces (the store search, and
`federate.find` and `federate.read` for paired askers)."""

# ruff: noqa: F811  (pytest fixtures arrive as parameters that shadow their imports)
from __future__ import annotations

import base64
import json

import pytest
from _gmail_fakes import (
    A_THREADS,
    ACCOUNT,
    B_THREADS,
    BOX_A,
    BOX_B,
    CFG,
    DELEGATES_PATH,
    HOSTS,
    ID_A,
    ID_B,
    READ,
    SETTINGS,
    THREADS_PATH,
    F,
    Unit,
    b64,
    keys,
    make,
    raw_fx,
    tkey,
    u,
)
from keepfold_business import conn, conn_google
from keepfold_business.conn_sync import Denied, NotFound, RateLimited, SyncError, Transient

# isort: split
from _gmail_fakes import _clean, un  # noqa: F401  (fixtures)

# ---- config and registration --------------------------------------------------------------------


def test_config_is_cleaned_and_defaults():
    got = conn.check_config(
        "gmail", {**CFG, "mailboxes": ["B@Firm.Test", "a@firm.test", "b@firm.test"]}
    )
    assert got == {
        "client_email": ACCOUNT["client_email"],
        "key_id": ACCOUNT["key_id"],
        "admin": "manager@firm.test",
        "customer": "my_customer",
        "mailboxes": [BOX_A, BOX_B],
        "max_threads": 2000,
    }
    assert conn.check_config("gmail", {**CFG, "max_threads": 7})["max_threads"] == 7
    k = conn.find_kind("gmail")
    assert k is not None and k.email_verified and not k.defaults


@pytest.mark.parametrize(
    "over",
    [
        {"mailboxes": []},
        {"mailboxes": "a@firm.test"},
        {"mailboxes": [5]},
        {"mailboxes": ["nobody"]},
        {"mailboxes": [f"u{i}@firm.test" for i in range(51)]},
        {"mailboxes": ["a@firm.test", None]},
        {"max_threads": 0},
        {"max_threads": 20_001},
        {"max_threads": True},
        {"max_threads": "9"},
        {"client_email": "x@gmail.com"},
        {"admin": ""},
        {"key_id": "bad"},
        {"typo": 1},
        {"host": "x"},
        {"drives": ["x"]},
    ],
)
def test_config_refuses_every_bad_value(over):
    with pytest.raises(ValueError):
        conn.check_config("gmail", {**CFG, **over})


@pytest.mark.parametrize("missing", ["mailboxes", "client_email", "key_id", "admin"])
def test_config_needs_the_required_keys(missing):
    with pytest.raises(ValueError):
        conn.check_config("gmail", {k: v for k, v in CFG.items() if k != missing})


def test_the_kind_names_its_three_hosts_and_nothing_else():
    assert set(make().hosts()) == HOSTS and all(h.endswith(".googleapis.com") for h in HOSTS)
    assert "conn_gmail" in conn.KIND_MODULES


def test_the_kind_has_no_group_hook_since_a_mailbox_has_no_group_reader():
    assert not hasattr(make(), "members")


# ---- scopes and keys ----------------------------------------------------------------------------


def test_scopes_are_the_listed_mailboxes_the_directory_knows_and_never_public(un):
    assert un.c.scopes(un.http) == [(f"mbox:{ID_A}", False), (f"mbox:{ID_B}", False)]
    # an address the Directory does not list, a suspended user and an address in no listed domain
    # are not mirrored: no scope, so no item
    c = un.fresh(mailboxes=["a@firm.test", "ghost@firm.test", "c@firm.test"])
    assert c.scopes(un.http) == [(f"mbox:{ID_A}", False)]


def test_the_directory_failing_gives_no_scopes_never_a_part(un):
    un.fake.force["/admin/directory/v1/users"] = (500, b"{}")
    with pytest.raises(Transient):
        un.c.scopes(un.http)


def test_keys_are_the_newest_threads_of_a_mailbox_without_spam_trash_drafts_and_chats(un):
    assert set(un.c.keys(un.http, f"mbox:{ID_A}")) == A_THREADS
    assert set(un.fresh().keys(un.http, f"mbox:{ID_B}")) == B_THREADS
    assert un.c.keys(un.http, f"mbox:{ID_A}")[0] == tkey(ID_A, F)  # newest first


def test_keys_follow_pages_are_cut_at_max_threads_and_a_failing_page_returns_nothing(un):
    un.fake.page = 1
    assert set(un.c.keys(un.http, f"mbox:{ID_A}")) == A_THREADS
    assert un.fresh(max_threads=1).keys(un.http, f"mbox:{ID_A}") == [tkey(ID_A, F)]
    un.fake.force[THREADS_PATH] = (500, b"{}")
    with pytest.raises(Transient):
        un.fresh().keys(un.http, f"mbox:{ID_A}")


@pytest.mark.parametrize(
    "scope",
    ["", "x", "mbox:", "mbox:9999", "mbox:1003", "box:1001", "mbox:1001:x", f"mbox:{ID_A}/x"],
)
def test_keys_and_acl_of_an_unlisted_or_odd_mailbox_say_gone(un, scope):
    with pytest.raises(NotFound):
        un.c.keys(un.http, scope)
    with pytest.raises(NotFound):
        un.c.acl(un.http, scope, None)


# ---- the ACL: who reads a mailbox ---------------------------------------------------------------


def test_the_owner_and_an_accepted_delegate_read_and_nobody_else_does(un):
    a = un.c.acl(un.http, f"mbox:{ID_A}", None)
    # b accepted; d pending; the outsider is no Directory user; c is suspended; nobody is unknown
    assert a.readers == {u(ID_A), u(ID_B)} and a.public is False and a.scope == f"mbox:{ID_A}"
    assert un.c.acl(un.http, f"mbox:{ID_B}", None).readers == {u(ID_B)}  # no delegates at all
    assert "*" not in a.readers


@pytest.mark.parametrize(
    "status",
    ["pending", "rejected", "expired", "verificationStatusUnspecified", "ACCEPTED", "", None, 5],
)
def test_only_the_exact_word_accepted_makes_a_delegate(un, status):
    un.fake.delegates[BOX_A] = {
        "delegates": [{"delegateEmail": "d@firm.test", "verificationStatus": status}]
    }
    assert un.c.acl(un.http, f"mbox:{ID_A}", None).readers == {u(ID_A)}


def test_a_delegate_is_found_by_primary_email_in_any_case_and_an_odd_row_grants_nothing(un):
    un.fake.delegates[BOX_A] = {
        "delegates": [
            {"delegateEmail": "D@Firm.Test", "verificationStatus": "accepted"},
            {"verificationStatus": "accepted"},
            {"delegateEmail": 5, "verificationStatus": "accepted"},
            {"delegateEmail": "e@pending.example", "verificationStatus": "accepted"},
        ]
    }
    got = un.c.acl(un.http, f"mbox:{ID_A}", None).readers
    assert got == {u(ID_A), u("1004"), u("1005")}  # e is a Directory user; only mapping gates her


def test_a_delegate_list_that_is_not_whole_raises_and_never_returns_a_part(un):
    for bad in ({"delegates": "x"}, {"delegates": [5]}, {"delegates": {"a": 1}}, [], "x"):
        un.fake.force[DELEGATES_PATH] = (200, json.dumps(bad).encode())
        with pytest.raises(SyncError):
            un.c.acl(un.http, f"mbox:{ID_A}", None)
    un.fake.force[DELEGATES_PATH] = (200, b"not json")
    with pytest.raises(SyncError):
        un.c.acl(un.http, f"mbox:{ID_A}", None)
    rows = [
        {"delegateEmail": f"u{i}@firm.test", "verificationStatus": "accepted"} for i in range(1001)
    ]  # Gmail's cap is 1000 (raised from 25 in 2021): more is odd
    un.fake.force[DELEGATES_PATH] = (200, json.dumps({"delegates": rows}).encode())
    with pytest.raises(SyncError, match="too_many_delegates"):
        un.c.acl(un.http, f"mbox:{ID_A}", None)
    un.fake.force[DELEGATES_PATH] = (200, json.dumps({"delegates": rows[:26]}).encode())
    assert un.c.acl(un.http, f"mbox:{ID_A}", None).readers  # 26 is a list Gmail allows
    un.fake.force[DELEGATES_PATH] = (500, b"{}")
    with pytest.raises(Transient):
        un.c.acl(un.http, f"mbox:{ID_A}", None)


def test_an_unchanged_digest_is_unchanged_and_a_new_delegate_changes_it(un):
    a = un.c.acl(un.http, f"mbox:{ID_A}", None)
    with pytest.raises(conn.Unchanged):
        un.c.acl(un.http, f"mbox:{ID_A}", a.etag)
    un.fake.delegates[BOX_A]["delegates"][1]["verificationStatus"] = "accepted"  # d accepts
    b = un.c.acl(un.http, f"mbox:{ID_A}", a.etag)
    assert b.readers == a.readers | {u("1004")} and b.etag != a.etag


def test_readonly_is_asked_first_and_settings_basic_only_when_gmail_refuses_it(un):
    un.c.acl(un.http, f"mbox:{ID_A}", None)
    tokens = [c[5] for c in un.fake.calls if c[2] == DELEGATES_PATH]
    assert tokens == [frozenset({READ})]
    un.fake.need_settings = True
    got = un.fresh().acl(un.http, f"mbox:{ID_A}", None)
    assert got.readers == {u(ID_A), u(ID_B)}
    tokens = [c[5] for c in un.fake.calls if c[2] == DELEGATES_PATH][1:]
    assert tokens == [frozenset({READ}), frozenset({SETTINGS})]
    assert not un.fake.violations  # the settings token read the delegate list and nothing else


def test_if_both_scopes_are_refused_the_acl_raises(un):
    un.fake.need_settings = True
    un.fake.delegated.discard(SETTINGS)  # the token endpoint will not issue the settings scope
    with pytest.raises(Denied):
        un.c.acl(un.http, f"mbox:{ID_A}", None)
    un.fake.delegated.add(SETTINGS)
    un.fake.force[DELEGATES_PATH] = (403, raw_fx("error_scope"))
    with pytest.raises(Denied):
        un.fresh().acl(un.http, f"mbox:{ID_A}", None)


def test_no_other_write_scope_can_ever_be_asked_for(un):
    for bad in (
        "https://www.googleapis.com/auth/gmail.modify",
        "https://www.googleapis.com/auth/gmail.send",
        "https://www.googleapis.com/auth/gmail.settings.sharing",
        "https://mail.google.com/",
    ):
        with pytest.raises(Denied, match="bad_scope"):
            un.c.g.token(un.http, BOX_A, bad)
    assert conn_google.GMAIL_SETTINGS in conn_google.ALLOWED_SCOPES
    assert conn_google.ALLOWED_SCOPES - {conn_google.GMAIL_SETTINGS} <= {
        s for s in conn_google.ALLOWED_SCOPES if s.endswith(".readonly")
    }


# ---- changes: first listing, history, restarts ---------------------------------------------------


def test_the_first_sweep_lists_the_threads_each_mailbox_mirrors_and_no_other(un):
    got, cur = un.sweep()
    assert keys(got) == A_THREADS | B_THREADS and not keys(got, deleted=True)
    assert all(c.scope == f"mbox:{c.key.split(':')[1]}" for c in got)
    # spam, trash, drafts, chats and a thread holding a draft were never named
    assert not any(w in c.key for c in got for w in ("spam", "trash", "draft", "chat", "mixed"))
    st = json.loads(cur)
    assert set(st["m"]) == {ID_A, ID_B} and all("h" in v for v in st["m"].values())


def test_the_history_id_is_taken_before_the_listing_so_a_change_in_between_is_replayed(un):
    got, cur = un.sweep(limit=1)  # one thread per call: the listing spans many calls
    assert keys(got) == A_THREADS | B_THREADS
    first = json.loads(cur)["m"][ID_A]["h"]
    assert first == "1000"  # the id from before the listing, not from after it
    un.fake.add(BOX_A, "t-late", text="Late corpus lateword")  # arrives after the sweep
    got, cur = un.sweep(cur)
    assert keys(got) == {tkey(ID_A, "t-late")}
    assert json.loads(cur)["m"][ID_A]["h"] == "1001"


def test_history_names_new_label_changed_and_deleted_threads_and_a_page_may_span_calls(un):
    _, cur = un.sweep()
    un.fake.page = 2
    un.fake.add(BOX_A, "t-n1", text="n1 corpus")
    un.fake.add(BOX_A, "t-n2", text="n2 corpus")
    un.fake.reply(BOX_A, "t-html", "reply corpus")
    un.fake.trash(BOX_A, "t-n1")
    un.fake.delete(BOX_B, "t-b1")
    got, cur = un.sweep(cur, limit=2)
    assert keys(got) == {tkey(ID_A, t) for t in ("t-n1", "t-n2", "t-html")} | {tkey(ID_B, "t-b1")}
    assert not keys(got, deleted=True)  # a change names a thread; `text` says what became of it
    assert un.sweep(cur)[0] == []  # and the cursor moved past all of it


def test_a_trashed_or_labelled_thread_has_no_text_and_a_deleted_one_is_gone(un):
    assert un.c.text(un.http, tkey(ID_A, "t-html")) is not None
    un.fake.trash(BOX_A, "t-html")
    assert un.c.text(un.http, tkey(ID_A, "t-html")) is None
    un.fake.label(BOX_B, "t-b1", add=("SPAM",))
    assert un.c.text(un.http, tkey(ID_B, "t-b1")) is None
    un.fake.delete(BOX_B, "t-b2")
    with pytest.raises(NotFound):
        un.c.text(un.http, tkey(ID_B, "t-b2"))


def test_an_outdated_history_id_lists_the_mailbox_again_and_never_means_it_is_gone(un):
    _, cur = un.sweep()
    un.fake.hid[BOX_A] += 5
    un.fake.oldest[BOX_A] = un.fake.hid[BOX_A]  # Gmail has dropped everything before now
    n_threads = len(un.fake.paths(THREADS_PATH))
    got, cur2 = un.sweep(cur)
    assert keys(got) == A_THREADS  # listed again (B was not touched), nothing deleted, no error
    assert not keys(got, deleted=True)
    assert len(un.fake.paths(THREADS_PATH)) > n_threads
    st = json.loads(cur2)["m"][ID_A]
    assert st["h"] == str(un.fake.hid[BOX_A])
    assert un.c.scopes(un.http)[0] == (f"mbox:{ID_A}", False)  # the scope is still there


def test_a_history_page_naming_more_threads_than_a_page_holds_lists_the_mailbox_again(un):
    _, cur = un.sweep()
    un.fake.bulk(BOX_A, [f"bulk{i:03d}" for i in range(60)])
    got, _ = un.sweep(cur, limit=50)
    assert {f"thread:{ID_A}:bulk{i:03d}" for i in range(60)} <= keys(got)
    assert keys(got) >= A_THREADS  # the whole mailbox was listed again


def test_max_threads_keeps_the_newest_threads_of_each_mailbox(monkeypatch):
    un = Unit(monkeypatch, max_threads=1)
    got, _ = un.sweep()
    assert keys(got) == {tkey(ID_A, F), tkey(ID_B, "t-b2")}  # the newest of each


def test_a_listing_page_that_fails_raises_and_the_cursor_does_not_move(un):
    un.fake.page = 1
    got, cur = un.c.changes(un.http, None, 50)[0:2]  # the profile call
    un.fake.force[THREADS_PATH] = (500, b"{}")
    with pytest.raises(Transient):
        un.c.changes(un.http, cur, 50)
    un.fake.force.clear()
    got, cur2 = un.sweep(cur)
    assert keys(got) == A_THREADS | B_THREADS


def test_a_mailbox_added_or_removed_from_the_config_starts_or_drops_its_state(un):
    _, cur = un.sweep()
    c = un.fresh(mailboxes=[BOX_A])
    got, cur2, _ = c.changes(un.http, cur, 50)
    assert set(json.loads(cur2)["m"]) == {ID_A} and keys(got) == set()
    c = un.fresh()  # B is back: new, so it starts over (A is first in the round)
    _, cur3, _ = c.changes(un.http, cur2, 50)
    _, cur3, _ = c.changes(un.http, cur3, 50)
    assert set(json.loads(cur3)["m"]) == {ID_A, ID_B} and "i" in json.loads(cur3)["m"][ID_B]


@pytest.mark.parametrize(
    "cur",
    [
        "garbage",
        "[]",
        '{"p": "x", "m": 5}',
        '{"m": {"1001": {"h": 5}}}',
        '{"m": {"1001": {"i": "x"}}}',
        '{"p": 99, "m": {}}',
        "",
    ],
)
def test_a_damaged_cursor_only_restarts_the_listing(un, cur):
    got, _ = un.sweep(cur)
    assert keys(got) == A_THREADS | B_THREADS


def test_a_history_answer_that_is_not_whole_raises(un):
    _, cur = un.sweep()
    for bad in (
        {"history": [5], "historyId": "9"},
        {"history": "x", "historyId": "9"},
        {"history": [{"messages": [{"threadId": "a b"}]}], "historyId": "9"},
        {"history": [], "historyId": "x"},
        {"history": [], "nextPageToken": 5},
    ):
        un.fake.force["/gmail/v1/users/me/history"] = (200, json.dumps(bad).encode())
        with pytest.raises(SyncError):
            un.c.changes(un.http, cur, 50)


# ---- one thread's text --------------------------------------------------------------------------


def test_text_of_a_multipart_thread_takes_the_plain_part_and_skips_the_attachment(un):
    t = un.c.text(un.http, tkey(ID_A, F))
    assert (t.key, t.scope, t.kind, t.title) == (
        tkey(ID_A, F),
        f"mbox:{ID_A}",
        "thread",
        "Quarterly plan",
    )
    assert "planword" in t.body and "htmlword" not in t.body  # plain wins over the html twin
    assert "plan.pdf" not in t.body and "ANGjdJ" not in t.body
    assert t.body.startswith("From: pat@firm.test\n")
    assert t.url == f"https://mail.google.com/mail/u/0/#all/{F}" and t.author == ""
    assert t.origin == "external"  # a From header can be forged: mail is never "member"
    assert t.updated == "2026-11-30T00:53:20Z"


def test_text_of_an_html_only_message_is_reduced_to_its_text(un):
    t = un.c.text(un.http, tkey(ID_A, "t-html"))
    assert t.title == "Html report" and "htmlonlyword" in t.body
    assert "evil" not in t.body and "<" not in t.body and ".x{}" not in t.body


def test_a_reply_adds_to_the_thread_text_in_order(un):
    un.fake.reply(BOX_B, "t-b1", "answer corpus answerword")
    body = un.c.text(un.http, tkey(ID_B, "t-b1")).body
    assert body.index("bobword") < body.index("answerword") and body.count("From:") == 2


@pytest.mark.parametrize("label", ["SPAM", "TRASH", "DRAFT", "CHAT"])
def test_any_message_with_an_excluded_label_keeps_the_whole_thread_out(un, label):
    un.fake.reply(BOX_B, "t-b1", "second", labels=("INBOX", label))
    assert un.c.text(un.http, tkey(ID_B, "t-b1")) is None


@pytest.mark.parametrize(
    "key",
    [
        "",
        "x",
        "thread:",
        "thread:1001",
        "thread:1001:",
        "thread:1001:a b",
        "thread:9999:t-b1",
        f"thread:1003:{F}",
        f"thread:{ID_A}:{F}:x",
        f"mbox:{ID_A}",
        f"thread:../x:{F}",
        None,
        5,
    ],
)
def test_text_of_a_key_that_is_not_a_listed_mailboxs_thread_is_none(un, key):
    assert un.c.text(un.http, key) is None
    assert not un.fake.paths(THREADS_PATH)  # and nothing was asked of Gmail


def test_text_of_an_unreadable_thread_is_none_or_raises_never_half_a_thread(un):
    k = tkey(ID_B, "t-b1")
    un.fake.threads[BOX_B]["t-b1"][0]["labelIds"] = "INBOX"
    assert un.c.text(un.http, k) is None  # labels that cannot be read: not mirrored
    un.fake.threads[BOX_B]["t-b1"] = []
    assert un.c.text(un.http, k) is None  # no messages left
    un.fake.force[f"{THREADS_PATH}/t-b2"] = (200, b'{"id": "other", "messages": [{}]}')
    assert un.c.text(un.http, tkey(ID_B, "t-b2")) is None  # an answer for another thread
    un.fake.force[f"{THREADS_PATH}/t-b2"] = (200, b"not json")
    with pytest.raises(SyncError):
        un.c.text(un.http, tkey(ID_B, "t-b2"))
    un.fake.force[f"{THREADS_PATH}/t-b2"] = (500, b"{}")
    with pytest.raises(Transient):
        un.c.text(un.http, tkey(ID_B, "t-b2"))


def test_a_charset_a_bad_charset_and_bad_base64_never_crash_the_text(un):
    m = un.fake.threads[BOX_B]["t-b1"][0]
    m["payload"]["headers"].append(
        {"name": "Content-Type", "value": 'text/plain; charset="x-nope"'}
    )
    assert "bobword" in un.c.text(un.http, tkey(ID_B, "t-b1")).body
    m["payload"]["headers"][-1]["value"] = "text/plain; charset=iso-8859-1"
    m["payload"]["body"]["data"] = base64.urlsafe_b64encode(
        "caf\xe9 corpus".encode("latin-1")
    ).decode()
    assert "caf\xe9" in un.c.text(un.http, tkey(ID_B, "t-b1")).body
    m["payload"]["body"]["data"] = "a"  # one character is no base64
    assert un.c.text(un.http, tkey(ID_B, "t-b1")).body == "From: pat@firm.test\n"


def test_a_huge_mime_tree_and_a_deep_one_are_cut_not_followed(un):
    deep: dict = {"mimeType": "text/plain", "body": {"data": b64("deepword")}}
    for _ in range(40):
        deep = {"mimeType": "multipart/mixed", "parts": [deep]}
    un.fake.threads[BOX_B]["t-b1"][0]["payload"] = {**deep, "headers": []}
    assert "deepword" not in un.c.text(un.http, tkey(ID_B, "t-b1")).body
    wide = {
        "mimeType": "multipart/mixed",
        "headers": [],
        "parts": [{"mimeType": "text/plain", "body": {"data": b64(f"w{i}")}} for i in range(500)],
    }
    un.fake.threads[BOX_B]["t-b1"][0]["payload"] = wide
    body = un.c.text(un.http, tkey(ID_B, "t-b1")).body
    assert "w1" in body and "w499" not in body


# ---- rate limits and refusals through the real framework ----------------------------------------


def test_a_403_that_names_a_rate_reason_is_a_pause_and_any_other_403_is_a_refusal(un):
    un.fake.force[f"{THREADS_PATH}/t-b1"] = (403, raw_fx("error_rate_limit"))
    with pytest.raises(RateLimited):
        un.c.text(un.http, tkey(ID_B, "t-b1"))
    un.fake.force[f"{THREADS_PATH}/t-b1"] = (429, b"{}")
    with pytest.raises(RateLimited):
        un.fresh().text(un.http, tkey(ID_B, "t-b1"))
    un.fake.force[f"{THREADS_PATH}/t-b1"] = (403, raw_fx("error_scope"))
    with pytest.raises(Denied):
        un.fresh().text(un.http, tkey(ID_B, "t-b1"))


def test_a_denied_answer_drops_the_token_so_the_next_call_buys_a_new_one(un):
    n = len(un.fake.issued)
    un.fake.force[f"{THREADS_PATH}/t-b1"] = (403, raw_fx("error_scope"))
    with pytest.raises(Denied):
        un.c.text(un.http, tkey(ID_B, "t-b1"))
    un.fake.force.clear()
    un.c.text(un.http, tkey(ID_B, "t-b1"))
    assert len(un.fake.issued) == n + 3  # the directory's, the mailbox's, then a new one


def test_each_mailbox_gets_its_own_token_for_its_owner(un):
    un.c.text(un.http, tkey(ID_A, "t-html"))
    un.c.text(un.http, tkey(ID_B, "t-b1"))
    subs = {c[4] for c in un.fake.calls if c[2].startswith(THREADS_PATH)}
    assert subs == {BOX_A, BOX_B}
