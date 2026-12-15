"""R24: legal hold on a shared space. Held: retention, the //forget sweep and forget do not delete;
remove_user keeps its proposals there (Art. 17(3)(e)); only an admin sets or lifts it."""

from __future__ import annotations

import base64
import json
import logging
import os
from datetime import date

import kit
import pytest
from gate_kit import HR_REF, build_world, sign_in_both
from keepfold_business import audit, cascade, policy, queue, rootbackup, spaces
from keepfold_business.store import Store
from test_cascade import (
    PID,
    PW,
    C,
    World,
    age,
    back_date,
    backup,
    keyring,
    plant,
    sealed_world,
)
from test_cli_ops import ENC
from webkit import call

from keepfold import credstore, seams

A = "/api/team/admin/"
REFUSAL = "This space is on legal hold; an admin must lift the hold first."


@pytest.fixture
def w(team_root):
    return World(team_root)


@pytest.fixture
def web(team_root, team_cfg, https_app):
    return sign_in_both(build_world(team_root, team_cfg, https_app))


def snap(path):
    """Every file under `path`, as raw bytes."""
    return {
        p.relative_to(path).as_posix(): p.read_bytes()
        for p in sorted(path.rglob("*"))
        if p.is_file()
    }


def records(root, action):
    audit.flush(root)
    return [r for r in audit.rows(root, {}, 0, 200) if r["action"] == action]


def hold(w, sid="s1", reason="Dispute with a supplier"):
    out = cascade.set_hold(w.root, w.st, sid, True, reason, w.admin)
    assert out["ok"]


def propose(w, uid, sid="s1"):
    v = w.view(uid)
    with seams.acting_as(policy.Caller(kit.principal(uid), v)):
        return queue.propose(
            w.root, v, sid, "keepfold_add", {"kind": "note", "title": f"Queued {C}"}, "app"
        )["id"]


def test_hold_blocks_retention_and_lifting_restores_it(w):
    plant(w.vault("s1"), "old-page", f"Old page {C}")
    age(w.vault("s1") / "notes" / "old-page.md", 40)
    w.st.spaces_set("s1", retention_days=30)
    hold(w)
    before = snap(w.vault("s1"))
    assert cascade.retention_pass(w.root, w.st) == []
    assert snap(w.vault("s1")) == before
    rec = [r for r in records(w.root, "retention.pass") if r["space"] == "s1"]
    assert len(rec) == 1 and rec[0]["meta"]["held"] is True
    assert rec[0]["meta"]["pages"] == 0 and rec[0]["meta"]["proposals"] == 0
    cascade.set_hold(w.root, w.st, "s1", False, None, w.admin)
    assert cascade.retention_pass(w.root, w.st) == [{"space": "s1", "pages": 1, "proposals": 0}]
    assert not (w.vault("s1") / "notes" / "old-page.md").exists()


def test_hold_blocks_the_due_sweep_and_lifting_restores_it(w, monkeypatch):
    from keepfold import forget as core

    seen = []
    monkeypatch.setattr(core, "run_due", lambda v: seen.append(v.root.name) or [{}])
    hold(w, "s2")
    cascade.forget_due_pass(w.root, w.st)
    assert "s2" not in seen and "s1" in seen
    seen.clear()
    cascade.set_hold(w.root, w.st, "s2", False, None, w.admin)
    cascade.forget_due_pass(w.root, w.st)
    assert "s2" in seen


def test_hold_refuses_forget_and_lifting_restores_it(w):
    plant(w.vault("s1"))
    plant(w.vault("s2"))  # the same page in an unheld space: untouched too
    hold(w)
    before = {k: snap(w.vault(k)) for k in ("s1", "s2")}
    view = w.view(w.admin)
    for scope in ("all", ["s1"], ["s1", "s2"]):
        out = cascade.forget(w.root, view, scope, PID, "asked")
        assert out["error"] == "on_hold" and out["message"] == REFUSAL
    assert {k: snap(w.vault(k)) for k in ("s1", "s2")} == before
    refused = [r for r in records(w.root, "forget.page") if r["result"] == "refused"]
    assert len(refused) == 3 and refused[0]["space"] == "s1"
    assert not [r for r in records(w.root, "forget.page") if r["result"] == "ok"]
    cascade.set_hold(w.root, w.st, "s1", False, None, w.admin)
    out = cascade.forget(w.root, view, "all", PID, "asked")
    assert out["vaults"] == ["s1", "s2"]
    assert not (w.vault("s1") / "notes" / f"{PID}.md").exists()


def test_forget_of_a_page_not_in_the_held_space_still_works(w):
    plant(w.vault("s2"))
    hold(w)
    out = cascade.forget(w.root, w.view(w.admin), "all", PID)
    assert out["vaults"] == ["s2"]


def test_remove_user_keeps_held_lines_and_erases_the_rest(w):
    plant(w.pg)
    for sid in ("s1", "s2"):
        w.st.grants_add(sid, w.gone, "write", w.admin)
    w.st.users_set(w.gone, status="active")
    held_q, open_q = propose(w, w.gone, "s1"), propose(w, w.gone, "s2")
    w.st.users_set(w.gone, status="disabled")
    hold(w, "s1")
    out = cascade.remove_user(w.root, w.st, w.gone, w.admin, export=False)
    assert out["ok"] and out["proposals"] == 1 and out["kept_under_hold"] == 1
    assert (w.vault("s1") / ".keepfold" / "queue" / f"{held_q}.json").exists()
    assert not (w.vault("s2") / ".keepfold" / "queue" / f"{open_q}.json").exists()
    assert not w.pg.exists()
    assert w.st.users_get(w.gone)["status"] == "deleted"
    assert not [g for g in w.st.grants_list() if g["principal"] == w.gone]
    (rec,) = records(w.root, "forget.user")
    assert rec["meta"]["kept_under_hold"] == 1 and rec["meta"]["proposals"] == 1


def test_a_personal_space_cannot_be_held(w):
    for sid in (w.admin, w.m, "u-" + "0" * 26):
        out = cascade.set_hold(w.root, w.st, sid, True, "why", w.admin)
        assert out["error"] == "personal_space"
    assert cascade.set_hold(w.root, w.st, "nope", True, "why", w.admin)["error"] == "unknown_id"
    assert cascade.set_hold(w.root, w.st, "s1", True, "  ", w.admin)["error"] == "invalid_argument"
    assert not any(s["held_at"] for s in w.st.spaces_list())
    assert not records(w.root, "hold.set")


def test_set_and_clear_write_one_audit_record_each(w):
    hold(w, reason="x" * 300)
    assert w.st.spaces_get("s1")["hold_reason"] == "x" * 200
    cascade.set_hold(w.root, w.st, "s1", False, None, w.admin)
    (s,), (c,) = records(w.root, "hold.set"), records(w.root, "hold.clear")
    assert s["space"] == c["space"] == "s1" and s["actor"] == w.admin
    assert w.st.spaces_get("s1")["held_at"] is None and w.st.spaces_get("s1")["hold_reason"] is None


def test_the_route_is_admin_only_and_works(web):
    body = {"id": "hr", "hold": True, "reason": "Dispute"}
    assert call(web, None, "POST", A + "spaces/hold", body).status_code == 401
    refused = call(web, "b", "POST", A + "spaces/hold", body)  # a member
    steward = call(web, "a", "POST", A + "spaces/hold", body)  # a steward of hr
    assert refused.status_code == steward.status_code == 403
    assert (
        refused.text
        == steward.text
        == call(web, "b", "POST", A + "spaces/retention", {"id": "hr", "days": 5}).text
    )
    assert Store(web.root).spaces_get("hr")["held_at"] is None
    admin = lambda b: call(web, "admin", "POST", A + "spaces/hold", b)  # noqa: E731
    assert admin({"id": "hr", "hold": True}).status_code == 400
    assert call(web, "admin", "POST", A + "spaces/hold", body).status_code == 200
    assert Store(web.root).spaces_get("hr")["held_at"]
    assert call(
        web,
        "admin",
        "POST",
        A + "spaces/hold",
        {"id": "u-" + "0" * 26, "hold": True, "reason": "x"},
    ).json()["error"] == ("personal_space")
    assert (
        call(
            web, "admin", "POST", A + "spaces/hold", {"id": "zz", "hold": True, "reason": "x"}
        ).status_code
        == 404
    )
    forgot = call(web, "admin", "POST", A + "forget", {"ref": HR_REF, "reason": "asked"})
    assert forgot.status_code == 400 and forgot.json()["error"] == "on_hold"
    for who in ("b", "a"):
        assert (
            call(web, who, "POST", A + "spaces/hold", {"id": "hr", "hold": False}).status_code
            == 403
        )
    assert Store(web.root).spaces_get("hr")["held_at"]
    assert admin({"id": "hr", "hold": False}).status_code == 200
    assert Store(web.root).spaces_get("hr")["held_at"] is None
    assert len(records(web.root, "hold.set")) == len(records(web.root, "hold.clear")) == 1


def test_a_dry_or_refused_call_changes_no_file(web):
    root = web.root
    before = snap(root / "spaces" / "hr")
    call(web, "b", "POST", A + "spaces/hold", {"id": "hr", "hold": True, "reason": "x"})
    call(web, "admin", "POST", A + "spaces/hold", {"id": "hr", "hold": True})  # no reason
    call(web, "admin", "POST", A + "spaces/hold", {"id": "hr", "hold": "yes", "reason": "x"})
    assert snap(root / "spaces" / "hr") == before
    assert Store(root).spaces_get("hr")["held_at"] is None
    assert os.path.isdir(root / "spaces" / "hr")


# ---- legal hold blocks a backup shred (R37 T7, plan D5) --------------------------------------


@pytest.fixture
def sw(tmp_path, monkeypatch):
    yield sealed_world(tmp_path, monkeypatch)
    credstore.use(None)


def keyring_files(sw, escrow) -> dict[str, bytes]:
    return {
        "live": (rootbackup.keys_dir(sw.root) / rootbackup.KEYRING_FILE).read_bytes(),
        "escrow": escrow.read_bytes(),
    }


def test_a_hold_refuses_the_shred_and_changes_neither_keyring_copy(sw, tmp_path, caplog):
    old = backup(sw)
    back_date(old)
    escrow = old.parent / "keyring.age"
    before = keyring_files(sw, escrow)
    gens = (keyring(sw, "live").gen, keyring(sw, str(escrow)).gen)
    cascade.set_hold(sw.root, sw.st, "hr", True, "Dispute with a supplier", sw.admin)
    with caplog.at_level(logging.DEBUG):
        out = cascade.shred_backups(sw.root, date(2021, 1, 1))
    assert out["error"] == "on_hold" and out["message"] == REFUSAL
    assert out["held"] == 1 and out["held_spaces"] == ["hr"]
    assert keyring_files(sw, escrow) == before  # the bytes: neither copy was rewritten
    assert (keyring(sw, "live").gen, keyring(sw, str(escrow)).gen) == gens
    assert keyring(sw, "live").shredded == {}
    assert rootbackup.restore_root(old, tmp_path / "r1", **ENC)["vaults"] == 4  # still opens
    (rec,) = records(sw.root, "backup.shred")
    assert rec["result"] == "refused" and rec["meta"]["keys"] == 0 and rec["meta"]["held"] == 1
    assert rec["meta"]["blocked"] == 3 and len(rec["meta"]["kids"].split(",")) == 3
    # lifted, the same call shreds
    cascade.set_hold(sw.root, sw.st, "hr", False, None, sw.admin)
    assert len(cascade.shred_backups(sw.root, date(2021, 1, 1))["shredded"]) == 3
    with pytest.raises(rootbackup.BackupError) as e:
        rootbackup.restore_root(old, tmp_path / "r2", **ENC)
    assert e.value.code == "sealed_shredded"
    assert [r["result"] for r in records(sw.root, "backup.shred")] == ["ok", "refused"]


def test_a_hold_blocks_only_the_backups_that_hold_that_space(sw, tmp_path):
    old = backup(sw, "old")  # made before the space "later" existed
    back_date(old)
    spaces.create(sw.root, sw.st, "later", "Later", by=sw.admin)
    plant(sw.vault("later"))
    new = backup(sw, "new")
    assert (new / "spaces" / "later.zip.age").exists()
    cascade.set_hold(sw.root, sw.st, "later", True, "Claim", sw.admin)
    out = cascade.shred_backups(sw.root, date(2021, 1, 1))
    assert out["backups"] == ["old"] and len(out["shredded"]) == 3
    assert rootbackup.restore_root(new, tmp_path / "r", **ENC)["vaults"] == 5
    back_date(new)  # now the held space is in a backup the shred would reach
    out = cascade.shred_backups(sw.root, date(2021, 1, 1))
    assert out["error"] == "on_hold" and out["held_spaces"] == ["later"]


def test_a_hold_does_not_stop_the_subject_key_shred_of_a_removed_person(sw, tmp_path):
    old = backup(sw)
    cascade.set_hold(sw.root, sw.st, "hr", True, "Claim", sw.admin)
    out = cascade.remove_user(sw.root, sw.st, sw.gus, sw.admin, export=False)
    assert out["backup_key"] == "shredded"  # a personal space cannot be held
    n = rootbackup.restore_root(old, tmp_path / "r", **ENC)
    assert n["shredded"] == [sw.gus]
    assert (tmp_path / "r" / "spaces" / "hr" / "notes" / f"{PID}.md").exists()  # hr's key stands


def test_the_cli_refuses_a_held_shred_and_says_which_spaces(sw, capsys):
    old = backup(sw)
    back_date(old)
    cascade.set_hold(sw.root, sw.st, "ops", True, "Claim", sw.admin)
    before = keyring_files(sw, old.parent / "keyring.age")
    assert cascade.cli_backup_shred(["--before", "2021-01-01", "--root", str(sw.root)]) == 1
    err = capsys.readouterr().err
    assert REFUSAL in err and "ops" in err and "Nothing was changed" in err
    assert keyring_files(sw, old.parent / "keyring.age") == before


def test_no_key_or_passphrase_in_any_error_log_or_audit_record_of_a_shred(sw, tmp_path, caplog):
    old = backup(sw)
    back_date(old)
    ring = keyring(sw, "live")
    secrets = [PW, sw.recovery, "AGE-SECRET-KEY"]
    for kid in ring.kids():
        secrets += [ring.get(kid).hex(), base64.b64encode(ring.get(kid)).decode()]
    seen = []
    with caplog.at_level(logging.DEBUG):
        cascade.set_hold(sw.root, sw.st, "hr", True, "Claim", sw.admin)
        seen.append(str(cascade.shred_backups(sw.root, date(2021, 1, 1))))  # refused
        cascade.set_hold(sw.root, sw.st, "hr", False, None, sw.admin)
        credstore.delete(rootbackup.TEAM_CRED)
        with pytest.raises(rootbackup.BackupError) as e:
            cascade.shred_backups(sw.root, date(2021, 1, 1))
        seen.append(str(e.value))
        seen.append(str(cascade.remove_user(sw.root, sw.st, sw.gus, sw.admin, export=False)))
        credstore.put(rootbackup.TEAM_CRED, sw.recovery.encode("ascii"))
        seen.append(str(cascade.shred_backups(sw.root, date(2021, 1, 1))))
    audit.flush(sw.root)
    seen.append(json.dumps(audit.rows(sw.root, {}, 0, 500)))
    seen.append(caplog.text)
    blob = "\n".join(seen)
    assert "backup.shred" in blob and "backup_key_missing" in blob
    for s in secrets:
        assert s not in blob
