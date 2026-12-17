"""R49 C5: the Gmail connector (`conn_gmail`), on hand-written fixtures
(`tests/fixtures/gmail/*.json`, shapes taken from Google's docs, no recorded data). No network, no
real credential store, no sleep: `FakeGmail` is `egress.fetch_raw` for the token endpoint, the Gmail
API and the Directory, and the connector runs under the real `conn_sync._Http` (status typing, the
X2 hook, `auth=False`) with an injected clock. The unit tests drive the connector through `Unit`;
the end-to-end tests run `conn_sync.sync_all` and the member surfaces (the store search, and
`federate.find` and `federate.read` for paired askers)."""

# ruff: noqa: F401, F811  (fixtures are taken as parameters: gate)
# ruff: noqa: F401, F811  (fixtures are taken as parameters: gate)
from __future__ import annotations

import json

import pytest
from _gmail_fakes import (
    BOX_A,
    CID,
    DELEGATES_PATH,
    ID_A,
    F,
    _clean,
    gate,
    ref_of,
    run,
    titles,
    tkey,
    world,
)
from keepfold_business import conn, federate

from keepfold.vault import VaultError


def test_a_thread_is_found_and_read_by_the_owner_and_the_delegate_and_nobody_else(gate):
    w, world = gate
    # the pair that differ in one thing: b is a delegate of A's mailbox, root is not
    assert titles(w, "a", "planword") == {"Quarterly plan"} == titles(w, "b", "planword")
    assert titles(w, "admin", "planword") == set()
    # the other pair: b owns B's mailbox, a is no delegate of it
    assert titles(w, "b", "bobword") == {"Bob first"}
    assert titles(w, "a", "bobword") == set() == titles(w, "admin", "bobword")
    ref = ref_of(world, tkey(ID_A, F))
    for who in ("a", "b"):
        out = run(w, who, federate.read, ref)
        assert out["space"] == "conn-gm" and "planword" in out["text"]
        assert out["origin"] == "external"
        assert out["url"] == f"https://mail.google.com/mail/u/0/#all/{F}"
    ghost = conn.make_ref(CID, "i-" + "0" * 26)
    for r in (ref, ghost):  # not a reader, and a missing id: one and the same error
        with pytest.raises(VaultError) as e:
            run(w, "admin", federate.read, r)
        assert e.value.code == "unknown_id" and str(e.value) == federate._missing(r).args[0]
    for q in ("planword", "quarterly plan", "team"):
        assert "planword" not in json.dumps(run(w, "admin", federate.find, q))
        assert "planword" not in json.dumps(run(w, "admin", federate.recall, q))
    # not mirrored, so nobody finds it: a spam thread, a trashed one and a draft
    for word in ("spamword", "trashword", "draftword", "chatword", "mixedword"):
        assert all(titles(w, who, word) == set() for who in ("a", "b", "admin"))


def test_a_revoked_delegate_no_longer_finds_or_reads_the_thread(gate):
    w, world = gate
    ref = ref_of(world, tkey(ID_A, F))
    assert run(w, "b", federate.read, ref)["text"]
    world.fake.delegates[BOX_A] = {"delegates": []}
    world.advance(minutes=11)
    world.sync()
    assert titles(w, "b", "planword") == set() and titles(w, "a", "planword")
    with pytest.raises(VaultError) as e:
        run(w, "b", federate.read, ref)
    assert e.value.code == "unknown_id"
    assert titles(w, "b", "bobword") == {"Bob first"}  # her own mailbox is untouched


def test_a_stale_scope_hides_for_members_too(gate):
    w, world = gate
    assert titles(w, "a", "planword")
    world.fake.force[DELEGATES_PATH] = (500, b"{}")
    for _ in range(6):
        world.advance(minutes=11)
        world.sync()
    assert titles(w, "a", "planword") == set()  # past stale_after: hidden, not open
