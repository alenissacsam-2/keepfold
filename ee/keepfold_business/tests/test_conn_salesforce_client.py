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
    CFG,
    CN1,
    CN2,
    CN3,
    EMAIL1,
    GONE,
    HOST,
    LOGIN,
    NOTE1,
    NOTE_ACCOUNT,
    NOTE_CASE,
    NOTE_PRIVATE,
    OPP1,
    OPP2,
    OPP3,
    PORTAL,
    PS_A,
    PS_C,
    SCOPES,
    Unit,
    asked_users,
    der,
    i,
    make,
    principals,
)
from cryptography.hazmat.primitives.asymmetric import rsa
from keepfold_business import conn
from keepfold_business.conn_sync import Denied, NotFound, SyncError

# isort: split
from _salesforce_fakes import _clean, un  # noqa: F401  (fixtures)

# ---- config and registration --------------------------------------------------------------------


def test_config_is_cleaned_and_the_kind_defaults_are_the_plan_s():
    got = conn.check_config(
        "salesforce",
        {**CFG, "host": "Acme.My.Salesforce.com", "objects": ["case", "opportunity", "case"]},
    )
    assert got == {
        "host": HOST,
        "login_host": LOGIN,
        "client_id": CFG["client_id"],
        "username": CFG["username"],
        "objects": ["case", "opportunity"],
        "notes": True,
        "emails": False,
        "max_records": 5000,
        "acl_every_minutes": 30,
        "reconcile_every_minutes": 60,
    }
    k = conn.find_kind("salesforce")
    assert "conn_salesforce" in conn.KIND_MODULES and k is not None and not k.email_verified
    assert dict(k.defaults) == {"acl_every_minutes": 30, "reconcile_every_minutes": 60}
    assert conn.settings(got).stale_after == timedelta(minutes=60)  # the stale bound stays 60
    assert (
        conn.check_config(
            "salesforce",
            {
                **CFG,
                "login_host": "test.salesforce.com",
                "host": "acme--sbx.sandbox.my.salesforce.com",
                "emails": True,
                "max_records": 7,
            },
        )["emails"]
        is True
    )


@pytest.mark.parametrize(
    "over",
    [
        {"host": "acme.salesforce.com"},
        {"host": "evil.example"},
        {"host": ".my.salesforce.com"},
        {"host": "acme.my.salesforce.com.evil.example"},
        {"host": "acme.my.salesforce.com:443"},
        {"host": 5},
        {"login_host": "evil.example"},
        {"login_host": "login.salesforce.com.evil.test"},
        {"client_id": "short"},
        {"client_id": "bad id with spaces"},
        {"username": "no-at-sign"},
        {"username": "a'b@x.example"},
        {"objects": []},
        {"objects": ["account"]},
        {"objects": "case"},
        {"notes": "yes"},
        {"emails": 1},
        {"max_records": 0},
        {"max_records": 50_001},
        {"max_records": True},
        {"typo": 1},
        {"acl_every_minutes": 60},
    ],
)
def test_config_refuses_every_bad_value(over):
    with pytest.raises(ValueError):
        conn.check_config("salesforce", {**CFG, **over})


@pytest.mark.parametrize("missing", ["host", "client_id", "username"])
def test_config_needs_the_required_keys(missing):
    with pytest.raises(ValueError):
        conn.check_config("salesforce", {k: v for k, v in CFG.items() if k != missing})


def test_the_kind_names_its_two_hosts_and_nothing_else():
    assert set(make().hosts()) == {LOGIN, HOST}
    assert set(make(login_host="test.salesforce.com").hosts()) == {"test.salesforce.com", HOST}


# ---- auth ---------------------------------------------------------------------------------------


def test_the_token_comes_from_a_signed_assertion_and_only_from_the_login_host(un):
    assert [(h, m, p) for _, h, m, p, _ in un.fake.calls] == [
        (LOGIN, "POST", "/services/oauth2/token")
    ]
    assert un.http.auth["Authorization"].startswith("Bearer 00DFixtureSalesforceToken")


def test_t43_an_instance_url_on_another_host_fails_the_run_with_no_request_to_it(un):
    un.fake.wrong_instance = True
    with pytest.raises(SyncError) as e:
        un.fresh()
    assert e.value.reason == "instance_mismatch"
    assert {h for _, h, _, _, _ in un.fake.calls} == {LOGIN}  # nothing went to the org or another


def test_an_unusable_key_and_a_token_that_is_not_ascii_are_refused_by_reason_word(un):
    with pytest.raises(Denied) as e:
        un.c.auth(b"not a key", un.http)
    assert e.value.reason == "bad_credential" and "key" not in str(e.value)
    weak = der(rsa.generate_private_key(65537, 1024))
    with pytest.raises(Denied):
        un.c.auth(weak, un.http)


# ---- scopes: which records are mirrored ---------------------------------------------------------


def test_the_scopes_are_the_mirrorable_records_and_never_public(un):
    got = un.c.scopes(un.http)
    assert {s for s, _ in got} == SCOPES and not any(p for _, p in got)
    # not mirrored: the private note, a note on an account, a ContentNote linked only to an account
    assert not SCOPES & {f"note:{NOTE_PRIVATE}", f"note:{NOTE_ACCOUNT}", f"cnote:{CN3}"}


def test_objects_notes_and_emails_switches_decide_what_is_listed():
    un = Unit(objects=["opportunity"], emails=False)
    assert {s.split(":")[0] for s, _ in un.c.scopes(un.http)} == {"opp", "note", "cnote"}
    assert {s for s, _ in un.c.scopes(un.http) if s.startswith("note:")} == {f"note:{NOTE1}"}
    un = Unit(notes=False, emails=True)
    assert {s.split(":")[0] for s, _ in un.c.scopes(un.http)} == {"opp", "case", "email"}


def test_max_records_keeps_the_newest_records_of_each_object():
    un = Unit(max_records=1)
    got = {s for s, _ in un.c.scopes(un.http)}
    assert {s for s in got if s[:3] in ("opp", "cas")} == {f"opp:{OPP3}", f"case:{CASE2}"}


def test_query_more_is_followed_and_a_failing_page_gives_no_listing():
    un = Unit()
    un.fake.batch = 2
    assert {s for s, _ in un.c.scopes(un.http)} == SCOPES
    assert any("/query/01gFixture" in p for p in un.fake.paths())
    un.fake.force["/query/01gFixture"] = (500, b"{}")
    with pytest.raises(SyncError):
        un.fresh().scopes(un.http)  # nothing of a part is returned


def test_a_next_records_url_that_is_not_a_query_locator_is_refused(un):
    un.fake.batch = 2
    page = un.fake._query(
        "SELECT Id, SystemModstamp FROM Opportunity ORDER BY SystemModstamp "
        "DESC, Id DESC LIMIT 5000"
    )[1]
    for bad in (
        "https://evil.example/services/data/v62.0/query/01gAAAAAAAAAAAA-2",
        "/services/data/v62.0/sobjects/Account",
        "//evil.example/query/01gAAAAAAAAAAAA",
    ):
        page["nextRecordsUrl"] = bad
        un.fake.force["FROM Opportunity"] = (200, json.dumps(page).encode())
        with pytest.raises(SyncError):
            un.fresh().scopes(un.http)
    assert {h for _, h, _, _, _ in un.fake.calls} <= {LOGIN, HOST}


def test_keys_lists_the_scope_s_own_key_and_a_vanished_scope_is_not_found(un):
    assert un.c.keys(un.http, f"opp:{OPP1}") == [f"opp:{OPP1}"]
    with pytest.raises(NotFound):
        un.c.keys(un.http, f"opp:{i('006', 99)}")


def test_a_mapped_user_with_read_access_reads_the_record_and_one_without_does_not(un):
    assert un.acl(f"opp:{OPP1}") == principals(ALICE, BOB)
    assert un.acl(f"opp:{OPP2}") == principals(ALICE)  # Bob has no HasReadAccess
    assert un.acl(f"opp:{OPP3}") == principals()  # only an unmapped user reads it
    assert un.acl(f"case:{CASE1}") == principals(BOB)


def test_t41_no_userrecordaccess_question_is_ever_sent_for_an_unmapped_user(un):
    for s, _ in un.c.scopes(un.http):
        un.acl(s)
    asked = asked_users(un)
    assert asked == {ALICE, BOB} and un.fake.probes == []


def test_t41_a_mapped_user_who_is_inactive_or_not_standard_is_never_asked_or_granted():
    un = Unit(mapped=(ALICE, BOB, PORTAL, GONE))
    assert un.acl(f"opp:{OPP1}") == principals(ALICE, BOB)
    asked = asked_users(un)
    assert asked == {ALICE, BOB}  # the portal and the inactive user stay out of every query


def test_t41_a_connector_that_was_never_given_the_hints_grants_nobody_and_asks_nobody():
    un = Unit()
    un.c.mapped = frozenset()
    assert un.acl(f"opp:{OPP1}") == principals()
    assert un.fake.queries("UserRecordAccess") == []


def test_t42_a_user_who_reads_the_record_but_not_its_description_sees_nothing_of_it(un):
    un.fake.t["permset_assignments"] = [
        a for a in un.fake.t["permset_assignments"] if a["PermissionSetId"] != PS_C
    ]  # Bob loses Description
    assert un.acl(f"opp:{OPP1}") == principals(ALICE)  # Bob has HasReadAccess, but no FLS
    assert un.acl(f"case:{CASE1}") == principals(BOB)  # Case fields are all readable by Bob


def test_t42_field_access_granted_only_through_a_permission_set_group_grants_nothing(un):
    for a in un.fake.t["permset_assignments"]:
        if a["PermissionSetId"] == PS_C:
            a["PermissionSetGroupId"] = "0PG000000000001AAA"
    assert un.acl(f"opp:{OPP1}") == principals(ALICE)


def test_t42_object_read_is_needed_as_well_as_the_fields(un):
    un.fake.t["object_permissions"] = [
        p
        for p in un.fake.t["object_permissions"]
        if (p["ParentId"], p["SobjectType"]) != (PS_A, "Case")
    ]
    assert un.acl(f"case:{CASE2}") == principals(BOB)  # Alice lost Case read


def test_a_case_comment_a_case_email_and_a_case_note_follow_the_case_readers(un):
    assert un.acl(f"email:{EMAIL1}") == un.acl(f"case:{CASE1}") == principals(BOB)
    assert un.acl(f"note:{NOTE_CASE}") == principals(BOB)
    body = un.c.text(un.http, f"case:{CASE1}").body
    assert "commentoneword" in body and "Status: Open" in body  # the comment is in the Case item
    assert "commenttwoword" not in body


def test_a_note_follows_its_opportunity_and_a_private_note_never_reaches_the_store(un):
    assert un.acl(f"note:{NOTE1}") == principals(ALICE, BOB)
    assert un.c.text(un.http, f"note:{NOTE_PRIVATE}") is None
    assert un.c.text(un.http, f"note:{NOTE_ACCOUNT}") is not None  # readable: but never listed


def test_t40_a_content_note_is_visible_to_the_union_of_its_mirrored_parents_readers(un):
    assert un.acl(f"cnote:{CN1}") == principals(ALICE, BOB)  # opp1 (Alice, Bob) + opp2 (Alice)
    assert un.acl(f"cnote:{CN2}") == principals()  # opp3 only: nobody mapped reads it
    assert f"cnote:{CN3}" not in {s for s, _ in un.c.scopes(un.http)}  # linked to an account only
    # the link to a user (Carol) and the library grant nobody: Carol is not even asked about
    assert CAROL not in " ".join(un.fake.queries("UserRecordAccess"))


def test_the_acl_is_unchanged_when_the_readers_are_and_a_vanished_scope_is_not_found(un):
    first = un.c.acl(un.http, f"opp:{OPP1}", None)
    with pytest.raises(conn.Unchanged):
        un.fresh().acl(un.http, f"opp:{OPP1}", first.etag)
    with pytest.raises(NotFound):
        un.c.acl(un.http, f"opp:{i('006', 99)}", None)
    with pytest.raises(NotFound):
        un.c.acl(un.http, "junk", None)
