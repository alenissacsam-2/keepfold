"""kb/cascade.py (B8): forget everywhere (G4), offboarding, retention and the //forget sweep."""

from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

import kit
import pytest
from keepfold_business import access, audit, cascade, exports, policy, queue, rootbackup, spaces
from keepfold_business import config as cfgmod
from keepfold_business import root as rootmod
from test_cli_ops import ENC
from test_cli_ops import World as SealedWorld

from keepfold import backupkeys as bk
from keepfold import credstore, seal, seams
from keepfold.events import EventLog
from keepfold.seal import SealedReader
from keepfold.vault import Vault, VaultError

C = "g4canary7x"
PID = "merger-plan"
TITLE = f"Merger plan {C}"


def plant(vault, pid=PID, title=TITLE, body=f"Headcount cut {C}", field=f"{C} field"):
    (vault / "notes").mkdir(parents=True, exist_ok=True)
    (vault / "notes" / f"{pid}.md").write_text(
        f'---\nid: "{pid}"\ntitle: "{title}"\nkind: "note"\nsummary: "{field}"\n---\n'
        f"# {title}\n\n## Notes\n{body}\n",
        "utf-8",
    )
    with seams.acting_as(access.SYSTEM):  # an event that quotes the title, as a save log does
        EventLog(Vault(vault)).append(
            session="cli", kind="log", source="self", fields={"payload": {"text": f"saved {title}"}}
        )


def _holds(p) -> bool:
    try:
        return C.encode() in p.read_bytes()
    except FileNotFoundError:  # a SQLite -wal or -shm file goes when its last connection closes
        return False  # (one a collector or another thread closed between the listing and here)


def holders(root, skip=("server/exports",)):
    """The files under `root` (but the exports) that hold the canary, as bytes."""
    return [
        p.relative_to(root).as_posix()
        for p in sorted(root.rglob("*"))
        if p.is_file() and not p.relative_to(root).as_posix().startswith(skip) and _holds(p)
    ]


class World:
    def __init__(self, root):
        rootmod.set_setting(root, "team_id", "t-test")
        self.root, self.st = root.resolve(), kit.store(root)
        self.admin = kit.user(self.st, "root", "admin")
        self.stew = kit.user(self.st, "sam")
        self.m = kit.user(self.st, "mia")
        self.gone = kit.user(self.st, "gus", status="disabled")
        for sid in ("s1", "s2", "s3", "s4"):
            spaces.create(root, self.st, sid, sid.upper(), by=self.admin)
        self.st.grants_add("s1", self.stew, "steward", self.admin)
        self.st.grants_add("s1", self.m, "write", self.admin)
        self.pa = spaces.ensure_personal(root, self.admin)
        self.pm = spaces.ensure_personal(root, self.m)
        self.pg = spaces.ensure_personal(root, self.gone)

    def vault(self, key):
        return self.root / ("users" if key.startswith("u-") else "spaces") / key

    def view(self, uid):
        return policy.view_for(self.root, kit.principal(uid))


@pytest.fixture
def w(team_root):
    return World(team_root)


def test_g4_a_page_in_three_spaces_and_a_personal_vault_leaves_no_byte(w):
    for key in ("s1", "s2", "s3", w.admin):
        plant(w.vault(key))
    plant(w.vault("s4"), "other-page", "Unrelated page", "nothing to see", "plain")
    v = w.view(w.m)  # a queued proposal in s1 that quotes the title: swept, not just skipped
    with seams.acting_as(policy.Caller(kit.principal(w.m), v)):
        queue.propose(
            w.root,
            v,
            "s1",
            "keepfold_add",
            {"kind": "note", "title": "See other", "fields": {"summary": TITLE}},
            "app",
        )
    z = exports.space(w.root, w.view(w.admin), "s1", w.admin)  # an export made before: `left`
    assert holders(w.root)

    got = cascade.forget(w.root, w.view(w.admin), "all", PID)

    assert sorted(got["vaults"]) == sorted(["s1", "s2", "s3", w.admin])
    assert got["removed"]["page"] == 4 and got["skipped"] and "s4" in got["skipped"]
    assert holders(w.root) == []  # nothing under the team root, but the exports
    assert any("Exports: 1 zip" in x for x in got["left"])
    assert any("Backups" in x for x in got["left"])
    assert z.exists()  # the export is listed, not deleted behind anyone's back
    assert (w.vault("s4") / "notes" / "other-page.md").exists()  # nothing else was touched


def test_find_everywhere_names_vaults_not_text(w):
    for key in ("s2", "s3", w.admin, w.m):
        plant(w.vault(key))
    found = cascade.find_everywhere(w.root, w.view(w.admin), PID)
    assert sorted(f["vault"] for f in found) == sorted(["s2", "s3", w.admin])  # not mia's
    assert C not in json.dumps(found)
    assert {f["kind"] for f in found} == {"space", "personal"}


def test_who_may_forget_where(w):
    for key in ("s1", "s2", w.m, w.gone):
        plant(w.vault(key))
    # a steward: their space, and their own personal space, never another space
    assert cascade.forget(w.root, w.view(w.stew), "all", PID)["vaults"] == ["s1"]
    plant(w.vault("s1"))
    for scope in (["s2"], ["s1", "s2"], [w.m], "s1", [], ["nospace"], ["../users"]):
        with pytest.raises(policy.Denied):
            cascade.forget(w.root, w.view(w.stew), scope, PID)
    assert (w.vault("s2") / "notes" / f"{PID}.md").exists()
    # an admin: all spaces and a disabled user's space, but not an active user's
    got = cascade.forget(w.root, w.view(w.admin), "all", PID)
    assert sorted(got["vaults"]) == sorted(["s1", "s2", w.gone])
    assert (w.vault(w.m) / "notes" / f"{PID}.md").exists()
    with pytest.raises(policy.Denied):
        cascade.forget(w.root, w.view(w.admin), [w.m], PID)
    # a member forgets from their own personal space
    assert cascade.forget(w.root, w.view(w.m), "all", PID)["vaults"] == [w.m]
    assert cascade.forget(w.root, w.view(w.m), "all", PID)["error"] == "unknown_id"


def test_a_space_ref_names_one_space_and_text_is_not_shown_for_another_users_space(w):
    for key in ("s1", "s2", w.gone):
        plant(w.vault(key))
    got = cascade.forget(w.root, w.view(w.admin), "all", f"@s2/{PID}")
    assert got["vaults"] == ["s2"] and (w.vault("s1") / "notes" / f"{PID}.md").exists()
    got = cascade.forget(w.root, w.view(w.admin), "all", PID)
    assert sorted(got["vaults"]) == sorted(["s1", w.gone])
    assert not any(x.startswith(cascade.QUOTES) for x in got["left"])  # no text quoted back


def test_forgetting_leaves_one_audit_record_per_vault_and_no_text(w):
    for key in ("s1", "s2"):
        plant(w.vault(key))
    cascade.forget(w.root, w.view(w.admin), "all", PID)
    audit.flush(w.root)
    rows = [r for r in audit.rows(w.root, {}, 0, 50) if r["action"] == "forget.page"]
    assert sorted(r["space"] for r in rows) == ["s1", "s2"]
    assert all(r["actor"] == w.admin and len(r["ids"]) == 1 for r in rows)
    assert C not in json.dumps(rows) and audit.hid(w.root, "s1", PID) in str(rows)
    assert audit.verify(w.root)["ok"]


def test_forget_reason_is_a_code_in_each_audit_record(w):
    plant(w.vault("s1"))
    cascade.forget(w.root, w.view(w.admin), "all", PID, "legal")
    audit.flush(w.root)
    rows = [r for r in audit.rows(w.root, {}, 0, 50) if r["action"] == "forget.page"]
    assert [r["meta"]["reason"] for r in rows] == ["legal"]
    assert cascade.FORGET_REASONS == ("asked", "legal", "mistake", "retention", "other")


def test_forget_refuses_a_reason_that_is_not_a_code_and_forgets_nothing(w):
    plant(w.vault("s1"))
    with pytest.raises(ValueError):
        cascade.forget(w.root, w.view(w.admin), "all", PID, "my own words")
    audit.flush(w.root)
    assert not [r for r in audit.rows(w.root, {}, 0, 50) if r["action"] == "forget.page"]
    assert holders(w.root)  # the page is still there


def test_forgetting_works_with_the_license_expired(w, monkeypatch):
    plant(w.vault("s1"))
    monkeypatch.setattr(policy, "_shared_allowed", lambda root: False)
    assert cascade.forget(w.root, w.view(w.stew), "all", PID)["vaults"] == ["s1"]


# ---- offboarding -----------------------------------------------------------------------------


def test_remove_user_exports_then_removes_everything_of_theirs(w):
    plant(w.pg)
    w.st.grants_add("s1", w.gone, "write", w.admin)
    w.st.users_set(w.gone, status="active")  # they were active when they proposed
    kit.token(w.st, w.gone)
    pv = w.view(w.gone)
    with seams.acting_as(policy.Caller(kit.principal(w.gone), pv)):
        sent = queue.propose(
            w.root, pv, "s1", "keepfold_add", {"kind": "note", "title": f"Queued {C}"}, "app"
        )
    w.st.identities_bind("https://idp.firm.test", "sub-gone", w.gone, "gone@firm.test")
    w.st.creds_set(w.gone, pw="scrypt$x")
    w.st.users_set(w.gone, status="disabled")
    out = cascade.remove_user(w.root, w.st, w.gone, w.admin, export=True)
    assert out["ok"] and out["proposals"] == 1 and out["grants"] == 1
    assert (
        not w.pg.exists()
        and not (w.root / "spaces" / "s1" / ".keepfold" / "queue" / f"{sent['id']}.json").exists()
    )
    row = w.st.users_get(w.gone)
    assert row["status"] == "deleted" and row["name"] == "" and row["email"].endswith("@invalid")
    assert w.st.identities_for(w.gone) == [] and w.st.creds_get(w.gone) is None
    assert w.st.tokens_list(w.gone, live=True) == []
    assert not [g for g in w.st.grants_list() if g["principal"] == w.gone]
    assert C in zipfile_text(out["export"])  # the export has their data; the server has none
    assert holders(w.root) == []
    audit.flush(w.root)
    assert [r["action"] for r in audit.rows(w.root, {}, 0, 50)].count("forget.user") == 1


def zipfile_text(path):
    import zipfile

    with zipfile.ZipFile(path) as z:
        return "\n".join(z.read(n).decode("utf-8", "replace") for n in z.namelist())


def test_remove_user_without_export_and_the_refusals(w):
    plant(w.pg)
    assert cascade.remove_user(w.root, w.st, w.m, w.admin)["error"] == "invalid_argument"
    assert w.pm.exists()  # an active user is never removed
    assert cascade.remove_user(w.root, w.st, "u-" + "0" * 26, w.admin)["error"] == "unknown_id"
    assert cascade.remove_user(w.root, w.st, "../x", w.admin)["error"] == "unknown_id"
    out = cascade.remove_user(w.root, w.st, w.gone, w.admin, export=False)
    assert out["export"] is None and not w.pg.exists() and not exports.listing(w.root)


# ---- retention and the //forget sweep --------------------------------------------------------


def age(path, days):
    t = time.time() - days * 86400
    os.utime(path, (t, t))


def test_retention_removes_old_pages_and_proposals_in_spaces_that_set_it(w):
    for sid in ("s1", "s2"):
        plant(w.vault(sid), "old-page", f"Old page {C}")
        plant(w.vault(sid), "new-page", "New page", "fresh", "plain")
        age(w.vault(sid) / "notes" / "old-page.md", 40)
    v = w.view(w.m)
    with seams.acting_as(policy.Caller(kit.principal(w.m), v)):
        q = queue.propose(
            w.root, v, "s1", "keepfold_add", {"kind": "note", "title": f"Stale {C}"}, "app"
        )["id"]
    f = w.vault("s1") / ".keepfold" / "queue" / f"{q}.json"
    assert cascade.retention_pass(w.root, w.st) == []  # no space sets retention yet
    w.st.spaces_set("s1", retention_days=30)
    out = cascade.retention_pass(w.root, w.st)
    assert out == [{"space": "s1", "pages": 1, "proposals": 0}]
    assert not (w.vault("s1") / "notes" / "old-page.md").exists()
    assert (w.vault("s1") / "notes" / "new-page.md").exists()
    assert (w.vault("s2") / "notes" / "old-page.md").exists()  # s2 keeps forever
    age(f, 40)
    os.utime(f, None)  # the file's time is not the proposal's: its own `ts` decides
    rec = json.loads(f.read_text("utf-8"))
    rec["ts"] = "2000-01-01T00:00:00Z"
    f.write_text(json.dumps(rec), "utf-8")
    assert cascade.retention_pass(w.root, w.st) == [{"space": "s1", "pages": 0, "proposals": 1}]
    assert not f.exists()
    assert holders(w.vault("s1")) == []  # forgotten, not only unlinked
    audit.flush(w.root)
    assert [r["action"] for r in audit.rows(w.root, {}, 0, 50)].count("retention.pass") == 2


def test_the_forget_sweep_runs_due_lines_in_every_vault(w, monkeypatch):
    from keepfold import forget as core

    seen = []
    monkeypatch.setattr(
        core, "run_due", lambda v: seen.append(v.root.name) or ([{}] if v.root.name == "s2" else [])
    )
    assert cascade.forget_due_pass(w.root, w.st) == 1
    assert {"s1", "s2", "s3", "s4", w.admin, w.m, w.gone} <= set(seen)  # personal ones too
    audit.flush(w.root)
    rec = [r for r in audit.rows(w.root, {}, 0, 50) if r["action"] == "forget.due"]
    assert [r["space"] for r in rec] == ["s2"]


def test_the_jobs_are_offered_and_none_runs_at_start(w, team_cfg):
    routes, jobs = cascade.team_parts(w.root, team_cfg)
    assert routes == [] and {j.name for j in jobs} == {
        "cascade.forget_due",
        "cascade.retention",
        "cascade.exports",
    }
    assert not any(j.on_start for j in jobs)
    from keepfold_business import server

    assert "cascade" in server.PARTS
    assert {j.name for j in server.collect(w.root, team_cfg)[1]} >= {j.name for j in jobs}


# ---- backup keys: shred, remove_user, what a forget leaves (R37 T7) ---------------------------

PW = "correct horse battery staple"
OFF = {
    "runner": lambda args: (0, "0\n") if args[0] == "powershell" else (1, ""),
    "system": "Windows",
}


def sealed_world(tmp_path, monkeypatch):
    """A team root with a recovery key (so backups are sealed) and a page in hr, mia's and gus's
    (gus is disabled). Scrypt at log2 N = 10."""
    monkeypatch.setattr(seal, "SCRYPT_LOG2N", 10)
    credstore.use(None)
    sw = SealedWorld(tmp_path / "w")
    for key in ("hr", sw.mia, sw.gus):
        plant(sw.vault(key))
    audit.record(sw.root, "token.create", actor="t", via="web")
    sw.public, sw.recovery = rootbackup.setup_recovery(sw.root, PW)
    sw.out = tmp_path / "out"
    cfg = cfgmod.load(sw.root)
    cfgmod.save(sw.root, replace(cfg, backup_dir=str(sw.out)))
    sw.admin_view = policy.view_for(sw.root, kit.principal(sw.admin))
    return sw


@pytest.fixture
def sw(tmp_path, monkeypatch):
    yield sealed_world(tmp_path, monkeypatch)
    credstore.use(None)


def backup(sw, name="bk") -> Path:
    d = sw.out / name
    rootbackup.backup_root(sw.root, d, **OFF)
    return d


def back_date(d: Path, day="2020-01-01") -> None:
    """Make backup `d` look made on `day` (the manifest's date is only read, not signed)."""
    m = json.loads((d / rootbackup.MANIFEST).read_text("utf-8"))
    m["made"] = f"{day}T00:00:00.000Z"
    (d / rootbackup.MANIFEST).write_text(json.dumps(m), "utf-8")


def tomorrow() -> date:
    return date.today() + timedelta(days=1)


def keyring(sw, which: str) -> bk.Keyring:
    """The keyring copy `which` ("live" or an escrow file's path), alone."""
    ids = rootbackup.sealing(sw.root, True).identities()
    live = rootbackup.keys_dir(sw.root) / rootbackup.KEYRING_FILE
    if which == "live":
        return bk.Keyring.load(live, None, identities=ids, recipients=[])
    return bk.Keyring.load(live.with_name("nope.age"), Path(which), identities=ids, recipients=[])


def records(root, action):
    audit.flush(root)
    return [r for r in audit.rows(root, {}, 0, 300) if r["action"] == action]


def test_remove_user_shreds_the_subject_key_in_both_keyring_copies(sw, tmp_path):
    d = backup(sw)
    kid = rootbackup.subject_kid(sw.gus)
    assert kid in keyring(sw, "live").kids() and kid in keyring(sw, d.parent / "keyring.age").kids()
    out = cascade.remove_user(sw.root, sw.st, sw.gus, sw.admin, export=False)
    assert out["ok"] and out["backup_key"] == "shredded" and "unreadable" in out["left"][0]
    for ring in (keyring(sw, "live"), keyring(sw, d.parent / "keyring.age")):
        assert kid not in ring.kids() and kid in ring.shredded
    # the old backup: their personal space is shredded, everything else opens
    n = rootbackup.restore_root(d, tmp_path / "back", **ENC)
    assert n["shredded"] == [sw.gus] and n["vaults"] == 3
    assert not (tmp_path / "back" / "users" / sw.gus).exists()
    assert (tmp_path / "back" / "users" / sw.mia).is_dir()
    with pytest.raises(VaultError) as e:
        SealedReader(d / "users" / f"{sw.gus}.zip.age", bk.keyring_identities(keyring(sw, "live")))
    assert e.value.code == "sealed_shredded"
    (rec,) = records(sw.root, "backup.shred")
    assert rec["meta"]["keys"] == 1 and rec["meta"]["kids"] == kid and rec["meta"]["subject"]
    (fu,) = records(sw.root, "forget.user")
    assert fu["meta"]["backup_key"] == "shredded"
    # a later backup leaves them out (T6): a new key would undo the shred
    rootbackup.backup_root(sw.root, sw.out / "bk2", **OFF)
    assert not (sw.out / "bk2" / "users" / f"{sw.gus}.zip.age").exists()


def test_remove_user_with_no_recovery_key_changes_no_key(w):
    out = cascade.remove_user(w.root, w.st, w.gone, w.admin, export=False)
    assert out["ok"] and out["backup_key"] == "none" and not records(w.root, "backup.shred")
    assert "Plain backups" in out["left"][0]


def test_remove_user_when_no_backup_ever_held_their_key_changes_no_key(sw):
    out = cascade.remove_user(sw.root, sw.st, sw.gus, sw.admin, export=False)
    assert out["backup_key"] == "none" and not records(sw.root, "backup.shred")


def test_keep_backup_key_leaves_the_old_backup_readable_and_the_audit_names_it(sw, tmp_path):
    d = backup(sw)
    kid = rootbackup.subject_kid(sw.gus)
    before = [keyring(sw, "live").gen, keyring(sw, d.parent / "keyring.age").gen]
    out = cascade.remove_user(
        sw.root,
        sw.st,
        sw.gus,
        sw.admin,
        export=False,
        keep_backup_key=True,
        reason="Claim 4417 against Acme",
    )
    assert out["ok"] and out["backup_key"] == "kept" and "on purpose" in out["left"][0]
    assert [keyring(sw, "live").gen, keyring(sw, d.parent / "keyring.age").gen] == before
    assert kid in keyring(sw, "live").kids()
    n = rootbackup.restore_root(d, tmp_path / "back", **ENC)  # their space still opens
    assert n["shredded"] == [] and (tmp_path / "back" / "users" / sw.gus).is_dir()
    (rec,) = records(sw.root, "backup.shred")
    assert rec["result"] == "kept" and rec["meta"]["kids"] == kid
    assert rec["meta"]["reason_len"] == len("Claim 4417 against Acme")
    (fu,) = records(sw.root, "forget.user")
    assert fu["meta"]["backup_key"] == "kept" and fu["meta"]["reason_len"] == 23
    blob = json.dumps(rec) + json.dumps(fu)  # the length, never the text (a bare 4417 fits a hash)
    assert "Claim 4417" not in blob and "Acme" not in blob
    assert sw.st.users_get(sw.gus)["status"] == "deleted"  # the live data went all the same


def test_keep_backup_key_needs_a_reason_and_refuses_before_anything_changes(sw):
    backup(sw)
    for reason in (None, "", "   "):
        out = cascade.remove_user(
            sw.root, sw.st, sw.gus, sw.admin, keep_backup_key=True, reason=reason
        )
        assert out["error"] == "invalid_argument"
    assert sw.pg.exists() and sw.st.users_get(sw.gus)["status"] == "disabled"
    assert not records(sw.root, "forget.user")


def test_a_key_that_cannot_be_shredded_does_not_stop_the_removal_and_a_rerun_retries(sw, caplog):
    d = backup(sw)
    credstore.delete(rootbackup.TEAM_CRED)  # the keyring cannot be opened on this computer now
    with caplog.at_level(logging.DEBUG):
        out = cascade.remove_user(sw.root, sw.st, sw.gus, sw.admin, export=False)
    assert out["ok"] and out["backup_key"] == "failed"
    assert out["backup_key_code"] == "backup_key_missing" and "again" in out["left"][0]
    assert not sw.pg.exists() and sw.st.users_get(sw.gus)["status"] == "deleted"
    (fu,) = records(sw.root, "forget.user")
    assert fu["meta"]["backup_key"] == "failed"
    credstore.put(rootbackup.TEAM_CRED, sw.recovery.encode("ascii"))
    out = cascade.remove_user(sw.root, sw.st, sw.gus, sw.admin, export=False)
    assert out["backup_key"] == "shredded"
    assert rootbackup.subject_kid(sw.gus) in keyring(sw, d.parent / "keyring.age").shredded


def test_every_shred_runs_under_the_backup_lock(sw, monkeypatch):
    backup(sw)
    seen = []
    real = rootbackup.keylock
    monkeypatch.setattr(
        rootbackup, "keylock", lambda root, name: seen.append(name) or real(root, name)
    )
    cascade.remove_user(sw.root, sw.st, sw.gus, sw.admin, export=False)
    cascade.shred_backups(sw.root, tomorrow())
    assert seen == ["backup", "backup"]


def test_shred_before_makes_old_backups_unreadable_and_keeps_newer_and_personal_ones(sw, tmp_path):
    old, new = backup(sw, "old"), backup(sw, "new")
    back_date(old)
    out = cascade.shred_backups(sw.root, date(2021, 1, 1))
    # root, hr and ops: one key each; the two personal files share their people's subject keys
    assert out["backups"] == ["old"] and len(out["shredded"]) == 3
    assert out["subject_files"] == 2 and out["skipped"] == 0 and out["escrows"] == 1
    for name in ("root.zip.age", "spaces/hr.zip.age", "spaces/ops.zip.age"):
        with pytest.raises(VaultError) as e:
            SealedReader(old / name, bk.keyring_identities(keyring(sw, "live")))
        assert e.value.code == "sealed_shredded"
        with SealedReader(new / name, bk.keyring_identities(keyring(sw, "live"))):
            pass
    with pytest.raises(rootbackup.BackupError) as e:
        rootbackup.restore_root(old, tmp_path / "r1", **ENC)
    assert e.value.code == "sealed_shredded"
    assert rootbackup.restore_root(new, tmp_path / "r2", **ENC)["vaults"] == 4
    esc = keyring(sw, old.parent / "keyring.age")
    assert set(esc.shredded) == set(out["shredded"]) and esc.gen == keyring(sw, "live").gen
    (rec,) = records(sw.root, "backup.shred")
    assert rec["result"] == "ok" and rec["meta"]["keys"] == 3 and rec["meta"]["held"] == 0
    assert rec["meta"]["kids"].split(",") == out["shredded"][:3]
    assert cascade.shred_backups(sw.root, date(2021, 1, 1))["shredded"] == []  # nothing left


def test_shred_reaches_every_escrow_copy_it_knows(sw, tmp_path):
    a = backup(sw, "a")
    rootbackup.backup_root(sw.root, tmp_path / "usb" / "b", **OFF)
    back_date(a)
    back_date(tmp_path / "usb" / "b")
    out = cascade.shred_backups(sw.root, date(2021, 1, 1), [tmp_path / "usb"])
    assert sorted(out["backups"]) == ["a", "b"] and out["escrows"] == 2
    live = keyring(sw, "live")
    for esc in (a.parent / "keyring.age", tmp_path / "usb" / "keyring.age"):
        ring = keyring(sw, str(esc))
        assert ring.kids() == live.kids() and ring.shredded == live.shredded


def test_shred_refuses_a_foreign_escrow_before_changing_anything(sw, tmp_path):
    a = backup(sw, "a")
    back_date(a)
    (tmp_path / "usb").mkdir()
    (tmp_path / "usb" / "keyring.age").write_bytes(b"not our keyring")
    snap = (rootbackup.keys_dir(sw.root) / rootbackup.KEYRING_FILE).read_bytes()
    with pytest.raises(rootbackup.BackupError) as e:
        cascade.shred_backups(sw.root, date(2021, 1, 1), [tmp_path / "usb"])
    assert e.value.code == "backup_escrow_differs"
    assert (rootbackup.keys_dir(sw.root) / rootbackup.KEYRING_FILE).read_bytes() == snap
    assert not records(sw.root, "backup.shred")


def test_shred_refusals_without_a_key_or_a_backup_folder(tmp_path, sw):
    cfg = cfgmod.load(sw.root)
    cfgmod.save(sw.root, replace(cfg, backup_dir=""))
    with pytest.raises(rootbackup.BackupError) as e:
        cascade.shred_backups(sw.root, tomorrow())
    assert e.value.code == "backup_dir_unknown"
    cfgmod.save(sw.root, replace(cfgmod.load(sw.root), extra={}))  # no backup_recovery key
    with pytest.raises(rootbackup.BackupError) as e:
        cascade.shred_backups(sw.root, tomorrow(), [tmp_path])
    assert e.value.code == "backup_no_recovery"


def test_shred_skips_a_forged_file_and_a_plain_backup_and_says_so(sw, tmp_path):
    old = backup(sw, "old")
    back_date(old)
    rootbackup.backup_root(sw.root, tmp_path / "usb" / "plain", seal=False, **ENC)
    back_date(tmp_path / "usb" / "plain")
    other = old / "spaces" / "hr.zip.age"
    other.write_bytes(other.read_bytes()[:60])  # a header cut short: nothing opens
    out = cascade.shred_backups(sw.root, date(2021, 1, 1), [tmp_path / "usb"])
    assert out["plain"] == ["plain"] and out["skipped"] == 1 and len(out["shredded"]) == 2


def test_forget_names_the_backups_shredded_and_those_that_still_hold_the_page(sw, tmp_path):
    old = backup(sw, "old")
    backup(sw, "new")
    back_date(old)
    cascade.shred_backups(sw.root, date(2021, 1, 1))
    got = cascade.forget(sw.root, sw.admin_view, ["hr"], PID)
    text = "\n".join(got["left"])
    assert "unreadable by a shredded key" in text and "old" in text.split("still hold")[0]
    assert "still hold the page as it was: new" in text and "backup-shred" in text
    assert "Backups" in text  # the line the page and CLI show


def test_forget_without_a_backup_folder_keeps_the_general_line(w):
    plant(w.vault("s1"))
    got = cascade.forget(w.root, w.view(w.admin), "all", PID)
    assert any(x.startswith("Backups of the team root") for x in got["left"])


def test_a_personal_space_forget_reads_its_subject_file(sw):
    backup(sw)
    got = cascade.forget(sw.root, sw.admin_view, [sw.gus], PID)
    assert any("still hold the page as it was: bk" in x for x in got["left"])
    cascade.remove_user(sw.root, sw.st, sw.gus, sw.admin, export=False)
    left = cascade._backups_left(sw.root, [sw.gus])  # noqa: SLF001
    assert any("unreadable by a shredded key" in x for x in left)


def test_the_cli_shreds_and_says_what_it_did(sw, capsys):
    old = backup(sw)
    back_date(old)
    root = str(sw.root)
    assert cascade.cli_backup_shred(["--before", "20 Jan", "--root", root]) == 2
    assert "YYYY-MM-DD" in capsys.readouterr().err
    assert cascade.cli_backup_shred(["--before", "2021-01-01", "--root", root]) == 0
    got = capsys.readouterr().out
    assert "Shredded 3 backup keys" in got and "2 personal-space file(s) in them still open" in got
    assert cascade.cli_backup_shred(["--before", "2021-01-01", "--root", root]) == 0
    assert "Shredded 0 backup keys" in capsys.readouterr().out
    cfgmod.save(sw.root, replace(cfgmod.load(sw.root), backup_dir=""))
    assert cascade.cli_backup_shred(["--before", "2021-01-01", "--root", root]) == 1
    assert "backup_dir_unknown" in capsys.readouterr().err
