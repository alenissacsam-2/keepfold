"""An ID number never reaches a shared space. A proposal's text, a steward's edit and a
steward's reason are masked (keepfold.idmask, label "shared space") before anything is stored, so
the space's pages, events, queue files and the audit say no number. A personal space keeps its
text, and a team turns the rule off with `privacy: {hide_ids: false}` in team.yaml.
Every number here is invented: built in the test so it passes its checksum."""

from __future__ import annotations

import contextvars
import json

import kit
import pytest
from keepfold_business import audit, policy, queue, spaces
from keepfold_business import config as cfgmod
from test_queue import World, tree_text

from keepfold import idmask, seams, taint
from keepfold.vault import Vault


def _with_check(prefix: str, ok) -> str:
    return next(prefix + str(d) for d in range(10) if ok(prefix + str(d)))


AADHAAR = _with_check("23456789012", idmask.verhoeff)  # 12 digits, Verhoeff-valid
CARD = _with_check("453201511283036", idmask.luhn)  # 16 digits, Visa prefix, Luhn-valid
PAN, PAN2 = "ABCPE1234F", "QWEPR9876Z"
PASSPORT = "K1234567"
GROUPED = f"{AADHAAR[:4]} {AADHAAR[4:8]} {AADHAAR[8:]}"
SECRETS = (AADHAAR, GROUPED, CARD, PAN, PASSPORT)


def _swap_last(n: str) -> str:
    return n[:-1] + str((int(n[-1]) + 1) % 10)


def _add(**more):
    return {
        "kind": "resource",
        "title": "Vendor onboarding",
        "raw_text": f"Aadhaar {GROUPED}\nCard {CARD}",
        "fields": {"summary": f"PAN {PAN}. Passport: {PASSPORT}"},
        **more,
    }


def _meta(w, action):
    audit.flush(w.root)
    return [r["meta"] for r in audit.rows(w.root, {}, 0, 100) if r["action"] == action]


def _clear(text: str, *numbers: str) -> bool:
    return not any(n in text for n in numbers)


@pytest.fixture
def w(team_root):
    return World(team_root)


def test_a_proposal_holds_no_id_number_before_or_after_approval(w):
    got = w.propose(args=_add())
    assert got["status"] == "queued"
    assert got["ids_masked"] == 4 and got["ids_masked_types"] == [
        "aadhaar",
        "card",
        "pan",
        "passport",
    ]
    assert _clear(json.dumps(got), *SECRETS)
    assert _clear(tree_text(w.ops), *SECRETS) and "removed: shared space" in tree_text(w.ops)
    out = queue.approve(w.root, w.view(w.a), "ops", got["id"])
    assert out["ok"] and "ids_masked" not in out  # nothing left to hide at approval
    page = tree_text(kit.kind_dir(w.ops, "resource")) + tree_text(
        w.ops / "raw"
    )  # the page and its raw text
    assert "[Aadhaar number removed: shared space]" in page
    assert "[PAN removed: shared space]" in page
    assert _clear(tree_text(w.ops), *SECRETS)
    assert _clear(json.dumps(audit.rows(w.root, {}, 0, 100)), *SECRETS)
    assert _meta(w, "queue.propose") == [
        {"tool": "keepfold_add", "ids_masked": 4, "ids_masked_types": "aadhaar,card,pan,passport"}
    ]


def test_a_patch_is_masked_too(w):
    page = queue.approve(w.root, w.view(w.a), "ops", w.propose()["id"])["result"]["id"]
    got = w.propose(
        tool="keepfold_patch",
        args={"id": page, "op": "append_to_section", "target": "Notes", "text": f"PAN {PAN2}"},
    )
    assert got["ids_masked"] == 1 and got["ids_masked_types"] == ["pan"]
    assert queue.approve(w.root, w.view(w.a), "ops", got["id"])["ok"]
    assert _clear(tree_text(w.ops), PAN2)


def test_a_steward_edit_that_adds_a_pan_is_masked(w):
    qid = w.propose()["id"]
    out = queue.approve(
        w.root, w.view(w.a), "ops", qid, edits={"fields": {"summary": f"PAN {PAN2}"}}
    )
    assert out["ok"] and out["ids_masked"] == 1 and out["ids_masked_types"] == ["pan"]
    assert "[PAN removed: shared space]" in (
        kit.page_path(w.ops, "note", out["result"]["id"])
    ).read_text("utf-8")
    assert _clear(tree_text(w.ops), PAN2)
    assert _clear(json.dumps(audit.rows(w.root, {}, 0, 100)), PAN2)
    assert _meta(w, "queue.approve")[0]["ids_masked_types"] == "pan"


def test_a_record_queued_before_the_rule_is_masked_at_approval(w, monkeypatch):
    with monkeypatch.context() as m:
        m.setattr(queue, "_hide", lambda root: ())
        qid = w.propose(args=_add())["id"]
    assert PAN in tree_text(w.ops)  # the old record holds it
    out = queue.approve(w.root, w.view(w.a), "ops", qid)
    assert out["ok"] and out["ids_masked"] == 4
    page = (kit.page_path(w.ops, "resource", out["result"]["id"])).read_text("utf-8")
    assert _clear(page, *SECRETS) and _clear(tree_text(kit.kind_dir(w.ops, "resource")), *SECRETS)


def test_a_steward_reason_is_masked(w):
    qid = w.propose()["id"]
    out = queue.reject(w.root, w.view(w.a), "ops", qid, reason=f"wrong, see PAN {PAN}")
    assert out["ok"] and out["ids_masked"] == 1
    assert _clear(tree_text(w.ops), PAN)


def test_the_members_personal_space_keeps_the_number(w):
    from keepfold.mcp_server import Keepfold

    v = w.view(w.b)
    spaces.ensure_personal(w.root, w.b)
    path = v.personal
    with (
        seams.acting_as(policy.Caller(kit.principal(w.b), v)),
        taint.pinned(spaces._pinned(w.root)),
    ):
        core = Keepfold(Vault(path), "owner", build=None)
        core._ctx = contextvars.copy_context()  # the index thread acts as the same caller
        out = core._call("keepfold_add", core.keepfold_add, _add())
    assert "error" not in out
    assert all(n in tree_text(path) for n in (GROUPED, CARD, PAN, PASSPORT))


def test_a_team_can_turn_the_masking_off(w):
    cfgmod.save(w.root, cfgmod.TeamConfig(extra={"privacy": {"hide_ids": False}}))
    got = w.propose(args=_add())
    assert got["status"] == "queued" and "ids_masked" not in got
    assert PAN in tree_text(w.ops) and CARD in tree_text(w.ops)
    assert _meta(w, "queue.propose") == [{"tool": "keepfold_add"}]


def test_a_team_can_choose_the_types(w):
    cfgmod.save(w.root, cfgmod.TeamConfig(extra={"privacy": {"hide_id_types": ["pan"]}}))
    got = w.propose(args=_add())
    assert got["ids_masked_types"] == ["pan"]
    assert _clear(tree_text(w.ops), PAN) and CARD in tree_text(w.ops)


def test_a_number_that_fails_its_checksum_is_left_alone(w):
    bad_aadhaar, bad_card = _swap_last(AADHAAR), _swap_last(CARD)
    assert not idmask.verhoeff(bad_aadhaar) and not idmask.luhn(bad_card)
    got = w.propose(
        args={
            "kind": "note",
            "title": "Ticket ref",
            "raw_text": f"ref {bad_aadhaar} and {bad_card}",
        }
    )
    assert got["status"] == "queued" and "ids_masked" not in got
    assert bad_aadhaar in tree_text(w.ops) and bad_card in tree_text(w.ops)


def test_an_unreadable_team_yaml_still_masks(w):
    (w.root / cfgmod.FILE).write_text(": : [", encoding="utf-8")
    assert w.propose(args=_add())["ids_masked"] == 4


def test_idmask_label_found_and_keys_leave_the_default_output_alone():
    text = f"Aadhaar {AADHAAR}, card {CARD}, PAN {PAN}, passport {PASSPORT}"
    assert idmask.mask(text).count("hidden from cloud apps") == 4  # the serve notes, as before
    found: list[str] = []
    out = idmask.mask(text, idmask.TYPES, "shared space", found)
    assert sorted(found) == ["aadhaar", "card", "pan", "passport"]
    assert _clear(out, AADHAAR, CARD, PAN, PASSPORT) and "ending" not in out
    assert idmask.mask_obj({PAN: "x"}) == {PAN: "x"}
    assert idmask.mask_obj({PAN: "x"}, keys=True, label="shared space") == {
        "[PAN removed: shared space]": "x"
    }
