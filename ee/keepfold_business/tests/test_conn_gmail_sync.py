"""R49 C5: the Gmail connector (`conn_gmail`), on hand-written fixtures
(`tests/fixtures/gmail/*.json`, shapes taken from Google's docs, no recorded data). No network, no
real credential store, no sleep: `FakeGmail` is `egress.fetch_raw` for the token endpoint, the Gmail
API and the Directory, and the connector runs under the real `conn_sync._Http` (status typing, the
X2 hook, `auth=False`) with an injected clock. The unit tests drive the connector through `Unit`;
the end-to-end tests run `conn_sync.sync_all` and the member surfaces (the store search, and
`federate.find` and `federate.read` for paired askers)."""

# ruff: noqa: F401, F811  (fixtures are taken as parameters: un, world)
# ruff: noqa: F401, F811  (fixtures are taken as parameters: un, world)
from __future__ import annotations

import logging
import time
from pathlib import Path

import pytest
from _gmail_fakes import (
    A_THREADS,
    B_THREADS,
    BOX_A,
    BOX_B,
    CFG,
    CID,
    DELEGATES_PATH,
    ID_A,
    ID_B,
    READ,
    SECRET,
    SETTINGS,
    THREADS_PATH,
    F,
    _clean,
    make,
    raw_fx,
    run,
    tkey,
    u,
    un,
    world,
)
from keepfold_business import conn, conn_google, conn_sync
from keepfold_business.conn_store import ConnStore
from keepfold_business.conn_sync import Denied, SyncError, Transient


def test_the_first_sync_shows_the_owner_the_delegate_and_nobody_else_their_mail(world):
    r = world.sync()
    assert r["error"] == "none" and r["scopes_failed"] == 0 and r["items"] == 4
    assert world.stored() == A_THREADS | B_THREADS
    assert world.visible("a") == A_THREADS  # the owner
    assert world.visible("b") == A_THREADS | B_THREADS  # an accepted delegate, and her own box
    assert world.visible("d") == set()  # a pending delegate
    assert world.visible("nobody") == set()
    s = world.reader()
    readers = {r[0] for r in s._q("SELECT principal FROM readers")}
    s.close()
    assert "*" not in readers and all(conn.reader_ok(CID, p, False) for p in readers)
    assert not world.fake.violations
    assert {c[5] for c in world.fake.calls} <= {
        frozenset({READ}),
        frozenset(conn_google.DIRECTORY_SCOPES),
        frozenset(),
    }  # settings.basic was never needed or asked
    assert {c[1] for c in world.fake.calls} == {"GET", "POST"}
    assert {c[2] for c in world.fake.calls if c[1] == "POST"} == {"/token"}


def test_a_delegate_removed_upstream_loses_the_mail_at_the_next_acl_pass(world):
    world.sync()
    assert world.visible("b") >= A_THREADS
    world.fake.delegates[BOX_A] = {
        "delegates": [
            x
            for x in world.fake.delegates[BOX_A]["delegates"]
            if x["delegateEmail"] != "b@firm.test"
        ]
    }
    world.advance(minutes=5)  # a changes pass, not yet an ACL pass: the last verified ACL stands
    world.sync()
    assert world.visible("b") >= A_THREADS
    world.advance(minutes=6)  # 11 minutes: one ACL pass
    world.sync()
    assert world.visible("b") == B_THREADS  # the delegation is gone, her own mailbox is not
    assert world.visible("a") == A_THREADS  # the owner never loses her mail
    assert world.stored() == A_THREADS | B_THREADS  # the mail itself did not change


def test_a_delegate_who_accepts_gains_the_mail_at_the_next_acl_pass(world):
    world.sync()
    assert world.visible("d") == set()
    world.fake.delegates[BOX_A]["delegates"][1]["verificationStatus"] = "accepted"
    world.advance(minutes=11)
    world.sync()
    assert world.visible("d") == A_THREADS


def test_an_acl_that_cannot_be_read_keeps_the_last_one_and_then_hides_the_mailbox(world):
    world.sync()
    world.fake.delegates[BOX_A] = {}  # the revoke happens while the read fails
    world.fake.fail_delegates = {BOX_A}
    world.advance(minutes=11)
    r = world.sync()
    assert r["scopes_failed"] == 1 and world.visible("b") >= A_THREADS  # the last good ACL stands
    for _ in range(5):
        world.advance(minutes=11)
        world.sync()
    assert world.visible("b") == B_THREADS and world.visible("a") == set()  # stale: nobody, not all
    world.fake.fail_delegates.clear()
    world.advance(minutes=11)
    world.sync()
    assert world.visible("a") == A_THREADS and world.visible("b") == B_THREADS  # healed; b revoked


def test_the_settings_scope_fallback_works_end_to_end(world):
    world.fake.need_settings = True
    r = world.sync()
    assert r["error"] == "none" and world.visible("b") == A_THREADS | B_THREADS
    assert not world.fake.violations
    used = {c[2] for c in world.fake.calls if SETTINGS in c[5]}
    assert used == {DELEGATES_PATH}


def test_a_trashed_thread_and_a_deleted_one_leave_at_the_next_changes_pass(world):
    world.sync()
    world.fake.trash(BOX_A, "t-html")
    world.fake.delete(BOX_B, "t-b1")
    world.advance(minutes=6)  # one changes pass, no ACL pass
    r = world.sync()
    assert r["deleted"] == 2
    assert world.stored() == {tkey(ID_A, F), tkey(ID_B, "t-b2")}


def test_a_new_message_in_a_thread_and_a_new_label_are_followed(world):
    world.sync()
    world.fake.reply(BOX_B, "t-b1", "answer corpus answerword")
    world.fake.add(BOX_A, "t-new", text="New corpus newword")
    world.fake.add(BOX_A, "t-new-spam", text="spam corpus", labels=("SPAM",))
    world.advance(minutes=6)
    world.sync()
    assert tkey(ID_A, "t-new") in world.stored() and tkey(ID_A, "t-new-spam") not in world.stored()
    s = world.reader()
    body = dict(s._q("SELECT ext, body FROM items"))[tkey(ID_B, "t-b1")]
    s.close()
    assert "answerword" in body
    world.fake.label(BOX_A, "t-new", add=("SPAM",))  # it turns out to be spam
    world.advance(minutes=6)
    world.sync()
    assert tkey(ID_A, "t-new") not in world.stored()


def test_a_thread_that_vanished_without_a_history_record_goes_at_the_reconcile(world):
    world.sync()
    world.fake.delete(BOX_A, "t-html", log=False)
    world.advance(minutes=6)
    world.sync()
    assert tkey(ID_A, "t-html") in world.stored()  # nothing told us, and it is not due yet
    world.advance(hours=25)
    world.sync()
    assert world.stored() == {tkey(ID_A, F)} | B_THREADS


def test_reconcile_deletes_what_a_scope_no_longer_lists_and_heals_what_it_lost(world):
    world.sync()
    store = ConnStore.writer(world.root, CID, "gmail", world.clock)
    try:
        run = conn_sync._Run(
            world.root,
            CID,
            store,
            conn.settings({}),
            clock=world.clock,
            mono=time.monotonic,
            turn_s=20.0,
            suppressed=set(),
        )
        run.http = conn_sync._Http(run, make().hosts(), world.fake, True, lambda url: True)
        c = make()
        run.http.auth = c.auth(SECRET, run.http)
        world.fake.delete(BOX_A, "t-html", log=False)
        world.clock.advance(minutes=1)
        store.delete_item(tkey(ID_A, F))  # lost by a cut page
        conn_sync._reconcile_pass(run, c, 1, [f"mbox:{ID_A}"])
        assert store.keys_in(f"mbox:{ID_A}") == {tkey(ID_A, F)}
    finally:
        store.close()


def test_an_outdated_history_id_in_a_real_turn_deletes_nothing_and_keeps_the_scope(world):
    world.sync()
    world.fake.hid[BOX_A] += 3
    world.fake.oldest[BOX_A] = world.fake.hid[BOX_A]
    world.fake.add(BOX_A, "t-after", text="After corpus afterword")
    world.advance(minutes=6)
    r = world.sync()
    assert r["error"] == "none" and r["deleted"] == 0 and r["scopes_gone"] == 0
    assert world.stored() == A_THREADS | B_THREADS | {tkey(ID_A, "t-after")}
    assert world.visible("a") >= A_THREADS


def test_a_mailbox_removed_from_the_config_is_gone_and_its_items_are_deleted(world):
    world.sync()
    world.team.connectors_set(CID, config=conn.check_config("gmail", {**CFG, "mailboxes": [BOX_A]}))
    world.advance(minutes=11)
    r = world.sync()
    assert r["scopes_gone"] == 1 and world.stored() == A_THREADS
    assert world.visible("b") == A_THREADS  # b still reads A's mail; B's own are gone


def test_a_mailbox_whose_owner_leaves_the_directory_is_gone_at_the_next_pass(world):
    world.sync()
    world.fake.users["users"][1]["suspended"] = True  # b is suspended
    world.advance(hours=1)  # past the 10-minute snapshot
    r = world.sync()
    assert r["scopes_gone"] >= 1 and world.stored() == A_THREADS
    assert world.visible("b") == set()  # a suspended user maps to nothing


def test_a_rate_limit_pauses_the_connector_and_does_not_fail_the_scope(world):
    world.sync()
    world.fake.force[DELEGATES_PATH] = (403, raw_fx("error_rate_limit"))
    world.advance(minutes=11)
    r = world.sync()
    assert r["error"] == "rate_limited" and r["scopes_failed"] == 0
    assert world.sync() is None  # held until the pause is over
    world.fake.force.clear()
    world.advance(seconds=61)
    r = world.sync()
    assert r["error"] == "none" and r["scopes_failed"] == 0


def test_a_real_403_fails_that_mailbox_only_and_its_last_acl_stands(world):
    world.sync()
    world.fake.force[DELEGATES_PATH] = (403, raw_fx("error_scope"))
    world.advance(minutes=11)
    r = world.sync()
    assert r["scopes_failed"] == 2 and r["error"] == "none"  # both mailboxes: same refusal
    assert world.visible("b") >= A_THREADS  # the last good ACL stands
    for _ in range(5):
        world.advance(minutes=11)
        world.sync()
    assert world.visible("b") == set()  # past stale_after: hidden, never open


def test_a_stale_scope_is_invisible_for_everyone(world):
    world.sync()
    assert world.visible("a")
    world.advance(minutes=61)  # the job is dead: nothing verifies the scopes any more
    assert world.visible("a") == set() == world.visible("b")


def test_no_group_domain_or_star_principal_is_ever_written(world):
    world.sync()
    s = world.reader()
    rows = {r[0] for r in s._q("SELECT principal FROM readers")}
    s.close()
    assert rows == {u(ID_A), u(ID_B)}  # no group, no domain, no `*`
    assert world.visible("nobody") == set()


def test_no_secret_token_or_upstream_text_reaches_a_file_a_log_or_the_audit_chain(world, caplog):
    caplog.set_level(logging.DEBUG)
    r = world.sync()
    leak = f"upstream said {sorted(world.fake.issued)[0]} and {SECRET[:12]!r}".encode()
    world.fake.force[DELEGATES_PATH] = (403, leak)
    world.fake.force[f"{THREADS_PATH}/t-b1"] = (500, leak)
    world.fake.add(BOX_B, "t-b3", text="b3 corpus")
    world.fake.force[f"{THREADS_PATH}/t-b3"] = (403, leak)
    world.advance(minutes=11)
    r2 = world.sync()
    s = world.reader()
    errs = {x["ext"]: x["err"] for x in s.scopes()}
    s.close()
    assert set(errs.values()) == {"denied"}
    world.fake.force.clear()
    world.advance(minutes=11)
    r3 = world.sync()
    blobs = b"".join(
        p.read_bytes()
        for p in Path(world.root).rglob("*")
        if p.is_file()
        and p.suffix in (".db", ".jsonl", ".yaml", ".log", "")
        and "-wal" not in p.name
        and "-shm" not in p.name
    )
    logs = caplog.text + repr(r) + repr(r2) + repr(r3)
    for tok in world.fake.issued:
        assert tok not in logs and tok.encode() not in blobs
    assert SECRET not in blobs and b"upstream said" not in blobs and "upstream said" not in logs
    assert "googleapis.com" not in logs and "PRIVATE KEY" not in logs
    assert "Bearer" not in logs and "assertion" not in logs and "mail.google.com" not in logs
    for w in ("planword", "bobword", "htmlonlyword", "pat@firm.test", "outsider@other.example"):
        assert w not in logs  # no mail text and no delegate address in a log or a result


def test_errors_are_reason_words_that_carry_no_address_token_or_url(un):
    leak = b"secret-token-text ya29.x https://gmail.googleapis.com/q?access_token=abc a@firm.test"
    for status, exc in ((403, Denied), (500, Transient), (200, SyncError)):
        un.fake.force[DELEGATES_PATH] = (status, leak)
        with pytest.raises(exc) as e:
            un.fresh().acl(un.http, f"mbox:{ID_A}", None)
        text = str(e.value) + repr(e.value) + repr(e.value.__dict__)
        assert e.value.reason in text and "secret-token" not in text and "ya29" not in text
        assert "http" not in text and "firm.test" not in text and "access_token" not in text
