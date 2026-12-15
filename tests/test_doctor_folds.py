"""R72 T6: `keepfold doctor`'s `folds` check: read-only, passes on a good vault and its slots,
warns on a damaged file, fails when a slot resumes to something other than the full fold."""

from __future__ import annotations

import shutil
import zlib

import pytest
from test_fold_disk import (  # noqa: F401  (_clean is an autouse fixture)
    FIXTURES,
    TODAY,
    Lab,
    _clean,
    base,
    ctx,
    plant,
    reset,
    write_slot,
)

from keepfold import doctor, foldcache, levels


@pytest.fixture
def lab(tmp_path, home):
    root = tmp_path / "labvault"
    shutil.copytree(FIXTURES / "vault_mini", root)
    return Lab(root)


def test_no_slots_is_a_pass(lab):
    base(lab)
    assert doctor.check_folds(lab.vault.root)[0] == "PASS"
    assert not (lab.vault.root / ".keepfold" / "folds").exists()  # it makes nothing


def test_good_slots_pass_and_the_check_changes_no_file(lab):
    base(lab)
    write_slot(lab)
    lab.append([base_event()])
    d = lab.vault.root / ".keepfold" / "folds"
    before = {p.name: p.read_bytes() for p in d.iterdir()}
    status, name, detail, fix = doctor.check_folds(lab.vault.root)
    assert (status, name) == ("PASS", "Fold checkpoints") and "1 ok" in detail
    assert {p.name: p.read_bytes() for p in d.iterdir()} == before


def base_event():
    from test_levels_resume import grade_ev

    return grade_ev(70, "2026-01-12T09:00:00Z", object="concept:c0")


def test_a_damaged_file_warns_and_is_left_in_place(lab):
    base(lab)
    write_slot(lab)
    p = foldcache.slots(lab.vault, "levels")[0]
    p.write_bytes(zlib.compress(b"junk"))
    assert doctor.check_folds(lab.vault.root)[0] == "WARN"
    assert p.exists()  # read-only: the next use deletes it


def test_a_slot_that_resumes_to_the_wrong_answer_fails(lab):
    """A planted state with a valid sum: it loads, and feeds on to a result that is not the
    full fold's (a concept's attempts changed)."""
    base(lab)
    write_slot(lab)
    p = foldcache.slots(lab.vault, "levels")[0]
    h, body = foldcache._unpack(p.read_bytes())
    state = foldcache.json.loads(body)
    state["cells"][0][2] += 5  # attempts of the first concept
    new = foldcache.json.dumps(state, separators=(",", ":")).encode()
    plant(
        lab, lambda h: h.update(sum=foldcache.hashlib.blake2b(new, digest_size=16).hexdigest()), new
    )
    status, _, detail, fix = doctor.check_folds(lab.vault.root)
    assert status == "FAIL" and "differs" in detail and fix


def test_a_stale_slot_is_not_a_failure(lab):
    base(lab)
    write_slot(lab)
    lab.forget()  # the ledger changed: the slot is stale, not wrong
    status, _, detail, _ = doctor.check_folds(lab.vault.root)
    assert status == "PASS" and "stale" in detail


def test_a_big_log_is_not_refolded_by_the_check(lab, monkeypatch):
    base(lab)
    write_slot(lab)
    reset()
    view = lab.view()
    got = foldcache.audit(lab.vault, levels.SPEC, ctx(lab, view), TODAY, limit=3)
    assert [r[1] for r in got] == ["skipped"]
