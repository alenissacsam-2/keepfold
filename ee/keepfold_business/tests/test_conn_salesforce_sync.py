"""The Salesforce connector (`conn_salesforce`), on hand-written fixtures
(`tests/fixtures/salesforce/*.json`, shapes taken from Salesforce's docs, no recorded data). No
network, no real credential store, no sleep: `FakeSF` is `egress.fetch_raw` for the login host and
the org's My Domain host. It answers the SOQL the connector sends (a small evaluator over the
fixture tables), `queryMore` paging, Composite batches, `/limits`, the Tooling query, `getDeleted`
and the ContentNote body. The connector runs under the real `conn_sync._Http` with an injected
clock. The unit tests drive it through `Unit`; the end-to-end tests run `conn_sync.sync_all` and the
member surfaces (the store search, and `federate.find` / `federate.read` for paired askers)."""

# ruff: noqa: F811  (pytest fixtures arrive as parameters that shadow their imports)
from __future__ import annotations

import json
from datetime import timedelta

import pytest
from _salesforce_fakes import (
    ALICE,
    BOB,
    CAROL,
    CASE1,
    CASE2,
    CN1,
    CN2,
    EMAIL1,
    FIX,
    HOST,
    NOTE1,
    OPP1,
    OPP2,
    OPP3,
    SCOPES,
    Unit,
    fx,
    i,
    keys,
)
from keepfold_business.conn_sync import Denied, RateLimited, SyncError

# isort: split
from _salesforce_fakes import _clean, un  # noqa: F401  (fixtures)


def test_one_pass_asks_in_one_composite_for_every_due_record_for_every_mapped_user():
    un = Unit()
    un.c.due = tuple(sorted(s for s, _ in un.c.scopes(un.http)))
    n = len(un.fake.paths("/services/data/v62.0/composite"))
    for s in un.c.due:
        un.c.acl(un.http, s, None)
    # 5 records x 2 users: 2 queries in 1 Composite request, however many scopes the pass walks
    assert len(un.fake.paths("/services/data/v62.0/composite")) - n == 1


def test_records_beyond_one_chunk_take_one_query_per_user_per_200_records():
    un = Unit()
    many = [i("006", 1000 + n) for n in range(450)]
    un.fake.t["opps"] += [
        {"Id": x, "Name": "n", "SystemModstamp": "2026-11-01T00:00:00.000+0000"} for x in many
    ]
    for x in many:
        un.fake.access[ALICE, x] = un.fake.access[BOB, x] = True
    un.c.due = tuple(sorted(s for s, _ in un.c.scopes(un.http)))
    n = len(un.fake.paths("/services/data/v62.0/composite"))
    for s in un.c.due:
        un.c.acl(un.http, s, None)
    # 455 records: three misses, each filling a chunk of 200 for 2 users: 6 queries, 3 requests
    assert len(un.fake.queries("UserRecordAccess")) == 6
    assert len(un.fake.paths("/services/data/v62.0/composite")) - n == 3


def test_t45_a_partial_composite_answer_writes_no_acl_for_its_records_and_is_not_retried(un):
    un.fake.fail_composite_for = {BOB}
    un.c.due = tuple(sorted(s for s, _ in un.c.scopes(un.http)))
    n = len(un.fake.queries("UserRecordAccess"))
    for s in un.c.due:
        if s.startswith(("opp:", "case:")):
            with pytest.raises(SyncError) as e:
                un.c.acl(un.http, s, None)
            assert e.value.reason == "partial_composite"
    assert len(un.fake.queries("UserRecordAccess")) - n == 2  # one failed try, then no retry


# ---- restriction rules, quota -------------------------------------------------------------------


def test_t44_a_restriction_rule_on_case_stops_every_case_kind_and_only_those():
    un = Unit()
    un.fake.rules = fx("restriction_rules_on_case")
    got = {s.split(":")[0] for s, _ in un.c.scopes(un.http)}
    assert got == {"opp", "note", "cnote"}  # no case, no case note, no case email
    assert un.c.text(un.http, f"case:{CASE1}") is None
    assert un.c.text(un.http, f"email:{EMAIL1}") is None
    assert un.c.text(un.http, f"opp:{OPP1}") is not None


def test_t44_a_restriction_rule_query_that_is_denied_stops_the_sync_with_a_reason_word(un):
    un.fake.force["/tooling/query"] = (403, b"[]")
    with pytest.raises(Denied) as e:
        un.c.scopes(un.http)
    assert e.value.reason == "rules_unreadable"
    assert list(un.fake.paths("/services/data/v62.0/query")) == []  # nothing mirrored read


def test_t45_less_than_a_fifth_of_the_daily_requests_left_pauses_for_an_hour_before_any_read(un):
    un.fake.limits = fx("limits_low")  # 15% left
    with pytest.raises(RateLimited) as e:
        un.c.scopes(un.http)
    assert e.value.until == un.clock() + timedelta(hours=1)
    assert un.fake.paths("/services/data/v62.0/query") == []
    un.fake.limits = {"DailyApiRequests": {"Max": 100000, "Remaining": 20000}}  # exactly 20%
    assert un.fresh().scopes(un.http)


def test_a_request_limit_answer_pauses_for_an_hour_not_a_minute(un):
    un.fake.force["FROM Opportunity"] = (403, (FIX / "error_request_limit.json").read_bytes())
    with pytest.raises(RateLimited) as e:
        un.c.scopes(un.http)
    assert e.value.until == un.clock() + timedelta(hours=1)


# ---- changes, text, identities ------------------------------------------------------------------


def test_the_first_sweep_lists_every_mirrored_record_with_its_text_and_then_nothing(un):
    got, cursor = un.sweep()
    assert keys(got) == SCOPES - {f"cnote:{CN2}"} | {f"cnote:{CN2}"}  # every one, once
    assert not keys(got, deleted=True) and len({c.key for c in got}) == len(got)
    again, _ = Unit(un.fake).sweep(cursor)
    assert again == []


def test_a_change_to_one_record_is_the_only_change_the_next_sweep_returns(un):
    _, cursor = un.sweep()
    un.clock.advance(minutes=6)
    un.fake.stamp("Opportunity", OPP2, "2026-12-10T12:03:00.000+0000", NextStep="Sign")
    got, _ = Unit(un.fake).sweep(cursor)
    assert keys(got) == {f"opp:{OPP2}"}
    assert "Sign" in Unit(un.fake).c.text(Unit(un.fake).http, f"opp:{OPP2}").body


def test_a_comment_added_to_a_case_refreshes_the_case_item(un):
    _, cursor = un.sweep()
    un.fake.t["case_comments"].append(
        {
            "Id": i("00a", 9),
            "ParentId": CASE2,
            "CommentBody": "latecommentword",
            "IsPublished": True,
            "CreatedDate": "2026-12-10T12:05:00.000+0000",
            "SystemModstamp": "2026-12-10T12:05:00.000+0000",
        }
    )
    un.clock.advance(minutes=6)
    other = Unit(un.fake)
    got, _ = other.sweep(cursor)
    assert keys(got) == {f"case:{CASE2}"}
    assert "latecommentword" in other.c.text(other.http, f"case:{CASE2}").body


def test_a_record_deleted_in_the_org_is_a_deletion_change_at_once(un):
    _, cursor = un.sweep()
    un.clock.advance(minutes=6)
    un.fake.deleted = {
        "Opportunity": [(OPP3, "2026-12-10T12:04:00.000Z")],
        "Note": [(NOTE1, "2026-12-10T12:04:00.000Z")],
    }
    got, _ = Unit(un.fake).sweep(cursor)
    assert keys(got, deleted=True) == {f"opp:{OPP3}", f"note:{NOTE1}"}


def test_a_long_deleted_list_is_read_in_slices_of_one_window_and_nothing_is_lost_or_doubled(un):
    _, cursor = un.sweep()
    un.clock.advance(minutes=6)
    ids = [i("006", 2000 + n) for n in range(130)]
    un.fake.deleted = {"Opportunity": [(x, "2026-12-10T12:04:00.000Z") for x in ids]}
    other, seen = Unit(un.fake), []
    for _ in range(10):
        got, cursor, more = other.c.changes(other.http, cursor, 50)
        assert len(got) <= 50
        seen += [c.key for c in got]
        if not more:
            break
    assert sorted(seen) == sorted(f"opp:{x}" for x in ids)


def test_text_of_each_kind_is_built_from_the_fixed_fields_and_marked_by_origin(un):
    opp = un.c.text(un.http, f"opp:{OPP1}")
    assert opp.title == "Alpha renewal" and opp.origin == "member" and opp.kind == "opp"
    assert "Stage: Negotiation" in opp.body and "alphaoppword" in opp.body
    assert opp.url == f"https://{HOST}/{OPP1}" and "Amount" not in opp.body
    assert un.c.text(un.http, f"case:{CASE1}").origin == "external"
    mail = un.c.text(un.http, f"email:{EMAIL1}")
    assert mail.origin == "external" and mail.author == "A. Customer"
    cn = un.c.text(un.http, f"cnote:{CN1}")
    assert "boardnoteword" in cn.body and "Second line" in cn.body
    assert "alert" not in cn.body and "<p>" not in cn.body  # tags and scripts are gone


def test_text_of_a_missing_record_a_bad_key_and_a_stopped_kind_is_none(un):
    assert un.c.text(un.http, f"opp:{i('006', 99)}") is None
    assert un.c.text(un.http, "opp:short") is None and un.c.text(un.http, "junk") is None
    assert Unit(emails=False).c.text(Unit(emails=False).http, f"email:{EMAIL1}") is None


def test_identities_are_the_active_standard_users_by_login_email_and_federation_id(un):
    got = un.c.identities(un.http)
    assert {x[0] for x in got} == {ALICE, BOB, CAROL}  # not the portal user, not the inactive one
    assert (ALICE, "idp", "a@firm.test") in got and (BOB, "login", "bob.sf@firm.example") in got
    assert not [x for x in got if x[0] == BOB and x[1] == "idp"]  # Bob has no federation id


def test_a_soql_cursor_in_the_store_that_is_not_a_literal_is_never_sent(un):
    bad = json.dumps({"p": 0, "s": {"opp": {"t": "x' OR Name != '", "i": "y' OR Id != 'z"}}})
    got, _, _ = un.c.changes(un.http, bad, 50)
    assert keys(got) == {f"opp:{OPP1}", f"opp:{OPP2}", f"opp:{OPP3}"}  # restarted from the oldest
    sent = " ".join(un.fake.queries("Opportunity"))
    assert "x'" not in sent and "OR Name" not in sent
