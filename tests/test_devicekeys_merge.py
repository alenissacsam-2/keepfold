"""The device list's merge (`devicekeys.merge_lists`, `reconcile`, `adopt_list`): two devices that
each added or revoked before seeing the other's record end with one list, the same on every device.
Records are built here with throwaway Ed25519 keys: no credstore, no real ~/.keepfold."""

import itertools
import json

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from keepfold import devicekeys as dk
from keepfold.vault import Vault, VaultError


class Dev:
    def __init__(self):
        self.key = Ed25519PrivateKey.generate()
        self.pub = self.key.public_key().public_bytes_raw().hex()
        self.kid = dk.kid_of(self.pub)
        self.entry = {"kid": self.kid, "sign_pub": self.pub, "seal_pub": "ab" * 32, "name": "x"}


def add(by: Dev, new: Dev, at="2026-12-28T10:00:00Z") -> dict:
    return dk._signed(by.key, {**new.entry, "added_by": by.kid, "added_at": at, "revoked_at": None})


def revoke(by: Dev, old: dict, at="2026-12-28T11:00:00Z") -> dict:
    return dk._signed(
        by.key, {**{k: old[k] for k in dk.FIELDS}, "added_by": by.kid, "revoked_at": at}
    )


def live(recs: list[dict]) -> set[str]:
    return {d["kid"] for d in dk.verify_list(recs) if d["revoked_at"] is None}


@pytest.fixture(scope="module")
def devs():
    return [Dev() for _ in range(6)]


@pytest.fixture
def base(devs):
    """A first, B and D approved by A: the history both sides share."""
    a, b, _, d = devs[:4]
    return [add(a, a), add(a, b), add(a, d)]


def test_a_approves_a_laptop_while_b_revokes_a_phone_and_the_race_heals(devs, base):
    a, b, c, d = devs[:4]
    on_a = [*base, add(a, c)]
    on_b = [*base, revoke(b, base[2])]
    m1, m2 = dk.merge_lists(on_a, on_b), dk.merge_lists(on_b, on_a)
    assert m1 == m2 and m1[:3] == base and len(m1) == 5
    assert live(m1) == {a.kid, b.kid, c.kid}
    assert dk.reconcile(on_a, on_b)[1] == dk.reconcile(on_b, on_a)[1] == m1


def test_both_approving_the_same_device_keeps_one_record(devs, base):
    a, b, c = devs[:3]
    on_a, on_b = [*base, add(a, c)], [*base, add(b, c, "2026-12-28T10:00:05Z")]
    m = dk.merge_lists(on_a, on_b)
    assert m == dk.merge_lists(on_b, on_a) and len(m) == 4 and live(m) >= {c.kid}


def test_both_approving_different_devices_keeps_both(devs, base):
    a, b, c, _, e = devs[:5]
    m = dk.merge_lists([*base, add(a, c)], [*base, add(b, e)])
    assert live(m) == {d.kid for d in (a, b, devs[3], c, e)}


def test_a_revocation_wins_over_an_approval_by_the_revoked_device(devs, base):
    a, b, c, d = devs[:4]
    on_a = [*base, revoke(a, base[1])]  # A revokes B ...
    on_b = [*base, add(b, c), add(c, devs[4])]  # ... while B approves C and C approves E
    m = dk.merge_lists(on_a, on_b)
    assert m == dk.merge_lists(on_b, on_a) and len(m) == 4
    assert live(m) == {a.kid, d.kid}  # nothing B signed after the fork, nor what hangs on it


def test_a_device_added_and_revoked_by_one_side_keeps_both_records(devs, base):
    a, b, c = devs[:3]
    added = add(a, c)
    m = dk.merge_lists([*base, added, revoke(a, added)], [*base, revoke(b, base[2])])
    assert len(m) == 6 and live(m) == {a.kid, b.kid}


def test_two_devices_revoking_each_other_leave_one(devs, base):
    a, b = devs[:2]
    m = dk.merge_lists([*base, revoke(a, base[1])], [*base, revoke(b, base[0])])
    assert len(live(m)) >= 1 and m == dk.merge_lists(
        [*base, revoke(b, base[0])], [*base, revoke(a, base[1])]
    )


def test_a_revocation_that_would_leave_no_device_is_dropped(devs):
    a, b = devs[:2]
    one = [add(a, a), add(a, b)]
    m = dk.merge_lists([*one, revoke(a, one[0])], [*one, revoke(b, one[1])])
    assert len(live(m)) == 1


def _vault_with(tmp_path, name, recs):
    v = Vault(tmp_path / name)
    (v.root / ".keepfold").mkdir(parents=True)
    (v.root / ".keepfold" / "devices.json").write_text(
        json.dumps({"v": 1, "records": recs}), encoding="utf-8"
    )
    return v


def test_a_forged_record_or_one_from_a_revoked_signer_is_refused(tmp_path, devs, base):
    a, b, c, d, e = devs[:5]
    mine = _vault_with(tmp_path, "m", [*base, add(a, devs[5])])
    revoked_b = [*base, revoke(a, base[1])]
    bad_lists = (
        [*base, add(e, c)],  # signed by a device that is not on the list
        [*base, {**add(a, c), "sig": "00" * 64}],  # a signature that does not verify
        [*revoked_b, add(b, c)],  # B signs after the list itself says it was revoked
    )
    for bad in bad_lists:
        with pytest.raises(VaultError) as err:
            dk.adopt_list(mine, bad)
        assert err.value.code == "devices_damaged"
    assert len(dk.list_records(mine)) == 4  # nothing of them was taken


def test_lists_without_a_shared_first_record_are_not_merged(devs, base):
    other = [add(devs[4], devs[4])]
    with pytest.raises(VaultError) as err:
        dk.reconcile(base, other)
    assert err.value.code == "devices_diverged" and dk.merge_lists(base, other) is None


def test_adopt_list_merges_and_stores_the_same_list_on_both_sides(tmp_path, devs, base):
    a, b, c, d = devs[:4]
    on_a, on_b = [*base, add(a, c)], [*base, revoke(b, base[2])]
    out = {}
    for name, mine, theirs in (("a", on_a, on_b), ("b", on_b, on_a)):
        v = _vault_with(tmp_path, name, mine)
        state = dk.adopt_list(v, theirs)
        out[name] = (state, dk.list_records(v))
    assert out["a"][0] == "merged" and out["b"][0] == "merged"
    assert out["a"][1] == out["b"][1] and live(out["a"][1]) == {a.kid, b.kid, c.kid}


# ---- convergence -----------------------------------------------------------------------------

POOL = [Dev() for _ in range(5)]
OPS = st.lists(
    st.tuples(
        st.sampled_from(("add", "revoke", "sync")),
        st.integers(0, 2),
        st.integers(0, 4),
    ),
    max_size=14,
)


def _run(ops):
    """Three devices (0, 1, 2) each hold a list; add and revoke append where the holder is live,
    sync makes the first adopt the second's. Then everyone syncs with everyone until none moves."""
    root = [add(POOL[0], POOL[0]), add(POOL[0], POOL[1]), add(POOL[0], POOL[2])]
    lists = [list(root) for _ in range(3)]
    for kind, who, target in ops:
        mine, me, t = lists[who], POOL[who], POOL[target]
        state = {d["kid"]: d for d in dk.verify_list(mine)}
        if me.kid not in state or state[me.kid]["revoked_at"] is not None:
            continue
        if kind == "add" and t.kid not in state:
            lists[who] = [*mine, add(me, t)]
        elif kind == "revoke" and t.kid in state and state[t.kid]["revoked_at"] is None:
            if sum(d["revoked_at"] is None for d in state.values()) > 1:
                lists[who] = [*mine, revoke(me, state[t.kid])]
        elif kind == "sync" and who != target and target < 3:
            lists[who] = dk.reconcile(mine, lists[target])[1]
    for _ in range(10):
        before = [list(x) for x in lists]
        for i, j in itertools.permutations(range(3), 2):
            lists[i] = dk.reconcile(lists[i], lists[j])[1]
        if lists == before:
            break
    return lists


@settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(OPS)
def test_random_add_revoke_and_sync_orders_converge_to_one_list(ops):
    lists = _run(ops)
    assert lists[0] == lists[1] == lists[2]
    assert len(live(lists[0])) >= 1


@settings(max_examples=200, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(OPS, OPS)
def test_the_merge_is_the_same_from_either_side_and_verifies(x, y):
    a, b = _run(x)[0], _run(y)[0]
    if a[:1] != b[:1]:
        return
    m = dk.merge_lists(a, b)
    assert m == dk.merge_lists(b, a)
    dk.verify_list(m)
    assert dk.merge_lists(m, a) == m
