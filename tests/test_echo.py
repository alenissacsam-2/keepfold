"""Echo cancellation: a line an AI app repeats after Keepfold served it to that app is not a
sighting (`reinforced`'s `served`, from the X-ray ring), so Keepfold never learns its own voice."""

import pytest

from keepfold import review, xray
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

CID = "c-aaaa1111"


def _again(session, client, ts, claim=CID):
    """A `reinforce` change event of `session` (app `client`) at `ts`."""
    return {
        "id": f"e-{session}-{ts}",
        "kind": "change",
        "session": session,
        "day": ts[:10],
        "ts": ts,
        "payload": {
            "note": review.REINFORCE,
            "page": "preferences",
            "claim": claim,
            "client": client,
        },
    }


EVS = [_again("s1", "cursor", "2026-12-10T10:00:00Z")]


def test_served_then_echoed_is_not_counted():
    served = {("cursor", CID): {"": "2026-12-10T09:00:00Z"}}
    assert review.reinforced(EVS, None, served) == {}


def test_not_served_is_counted():
    assert set(review.reinforced(EVS, None, {})) == {CID}
    assert set(review.reinforced(EVS)) == {CID}  # no ring given: as before


def test_served_to_another_app_still_counts():
    served = {("claude-code", CID): {"": "2026-12-10T09:00:00Z"}}
    assert set(review.reinforced(EVS, None, served)) == {CID}


def test_served_after_the_sighting_still_counts():
    served = {("cursor", CID): {"": "2026-12-10T11:00:00Z"}}
    assert set(review.reinforced(EVS, None, served)) == {CID}


def test_the_app_comes_from_the_session_open_event():
    evs = [
        {
            "id": "o",
            "kind": "open",
            "session": "s1",
            "day": "2026-12-10",
            "payload": {"client": "cursor"},
        },
        {
            **_again("s1", "cursor", "2026-12-10T10:00:00Z"),
            "payload": {"note": review.REINFORCE, "claim": CID},
        },
    ]
    assert review.reinforced(evs, None, {("cursor", CID): {"": "2026-12-10T09:00:00Z"}}) == {}


def test_served_first_reads_the_xray_ring(root):
    v = Vault(root)
    xray.record(v, "keepfold_prime", "cursor", {"claims": [f"^{CID}"]}, {}, 10)
    xray.record(v, "keepfold_find", "cursor", {"found": ["page-x"]}, {}, 10)
    got = review.served_first(v)
    assert got == {("cursor", CID): {"": got[("cursor", CID)][""]}}


def test_an_echo_is_cancelled_only_in_the_chat_it_was_served_in():
    served = {("cursor", CID): {"chat-a": "2026-12-10T09:00:00Z"}}
    in_a = [_again("s1", "cursor", "2026-12-10T10:00:00Z")]
    in_a[0]["payload"]["chat"] = "chat-a"
    in_b = [_again("s2", "cursor", "2026-12-10T10:00:00Z")]
    in_b[0]["payload"]["chat"] = "chat-b"
    assert review.reinforced(in_a, None, served) == {}
    assert set(review.reinforced(in_b, None, served)) == {CID}
    # a serve to no chat in particular covers every chat; a sighting with no chat keeps app-wide
    assert review.reinforced(in_b, None, {("cursor", CID): {"": "2026-12-10T09:00:00Z"}}) == {}
    assert review.reinforced(EVS, None, served) == {}


def test_served_first_keeps_the_chat_of_a_prime_row(root):
    v = Vault(root)
    xray.record(v, "keepfold_prime", "cursor", {"claims": [f"^{CID}"]}, {}, 10, extra={"chat": "A"})
    assert set(review.served_first(v)[("cursor", CID)]) == {"A"}
