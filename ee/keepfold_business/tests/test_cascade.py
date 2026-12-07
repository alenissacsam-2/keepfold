"""kb/cascade.py (B8): forget everywhere (G4), offboarding, retention and the //forget sweep."""

from __future__ import annotations

import json
import os
import time

import kit
import pytest
from keepfold_business import access, audit, cascade, exports, policy, queue, spaces
from keepfold_business import root as rootmod

from keepfold import seams
from keepfold.events import EventLog
from keepfold.vault import Vault

C = "g4canary7x"
PID = "merger-plan"
TITLE = f"Merger plan {C}"


def plant(vault, pid=PID, title=TITLE, body=f"Headcount cut {C}", field=f"{C} field"):
    (vault / "notes").mkdir(parents=True, exist_ok=True)
    (vault / "notes" / f"{pid}.md").write_text(
        f'---\nid: "{pid}"\ntitle: "{title}"\nkind: "note"\nsummary: "{field}"\n---\n'
        f"# {title}\n\n## Notes\n{body}\n", "utf-8")
    with seams.acting_as(access.SYSTEM):  # an event that quotes the title, as a save log does
        EventLog(Vault(vault)).append(session="cli", kind="log", source="self",
                                      fields={"payload": {"text": f"saved {title}"}})


def holders(root, skip=("server/exports",)):
    """The files under `root` (but the exports) that hold the canary, as bytes."""
    return [p.relative_to(root).as_posix() for p in sorted(root.rglob("*"))
            if p.is_file() and not p.relative_to(root).as_posix().startswith(skip)
            and C.encode() in p.read_bytes()]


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
        queue.propose(w.root, v, "s1", "keepfold_add",
                      {"kind": "note", "title": "See other", "fields": {"summary": TITLE}}, "app")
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
        sent = queue.propose(w.root, pv, "s1", "keepfold_add",
                             {"kind": "note", "title": f"Queued {C}"}, "app")
    w.st.identities_bind("https://idp.firm.test", "sub-gone", w.gone, "gone@firm.test")
    w.st.creds_set(w.gone, pw="scrypt$x")
    w.st.users_set(w.gone, status="disabled")
    out = cascade.remove_user(w.root, w.st, w.gone, w.admin, export=True)
    assert out["ok"] and out["proposals"] == 1 and out["grants"] == 1
    assert not w.pg.exists() and not (w.root / "spaces" / "s1" / ".keepfold" / "queue"
                                      / f"{sent['id']}.json").exists()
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
        q = queue.propose(w.root, v, "s1", "keepfold_add",
                          {"kind": "note", "title": f"Stale {C}"}, "app")["id"]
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
    monkeypatch.setattr(core, "run_due", lambda v: seen.append(v.root.name) or (
        [{}] if v.root.name == "s2" else []))
    assert cascade.forget_due_pass(w.root, w.st) == 1
    assert {"s1", "s2", "s3", "s4", w.admin, w.m, w.gone} <= set(seen)  # personal ones too
    audit.flush(w.root)
    rec = [r for r in audit.rows(w.root, {}, 0, 50) if r["action"] == "forget.due"]
    assert [r["space"] for r in rec] == ["s2"]


def test_the_jobs_are_offered_and_none_runs_at_start(w, team_cfg):
    routes, jobs = cascade.team_parts(w.root, team_cfg)
    assert routes == [] and {j.name for j in jobs} == {
        "cascade.forget_due", "cascade.retention", "cascade.exports"}
    assert not any(j.on_start for j in jobs)
    from keepfold_business import server
    assert "cascade" in server.PARTS
    assert {j.name for j in server.collect(w.root, team_cfg)[1]} >= {j.name for j in jobs}
