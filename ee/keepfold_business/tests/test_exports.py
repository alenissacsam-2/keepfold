"""kb/exports.py (B8): one-vault exports after a role check, in every license state."""

from __future__ import annotations

import os
import time
import zipfile

import kit
import pytest
from keepfold_business import audit, exports, policy, spaces
from keepfold_business import root as rootmod

from keepfold import seams

CANARY = "exportcanary9q"


def plant(vault, pid, text):
    (vault / "notes").mkdir(parents=True, exist_ok=True)
    (vault / "notes" / f"{pid}.md").write_text(
        f'---\nid: "{pid}"\ntitle: "{text}"\nkind: "note"\n---\n# {text}\n', "utf-8")


class World:
    def __init__(self, root):
        rootmod.set_setting(root, "team_id", "t-test")
        self.root, self.st = root, kit.store(root)
        self.admin = kit.user(self.st, "root", "admin")
        self.stew = kit.user(self.st, "sam")
        self.w = kit.user(self.st, "wes")  # write only
        self.gone = kit.user(self.st, "gus", status="disabled")
        hr = spaces.create(root, self.st, "hr", "HR", by=self.admin)
        spaces.create(root, self.st, "ops", "Ops", by=self.admin)
        self.st.grants_add("hr", self.stew, "steward", self.admin)
        self.st.grants_add("hr", self.w, "write", self.admin)
        plant(hr, "hr-page", f"HR page {CANARY}")
        plant(spaces.ensure_personal(root, self.w), "mine", "Wes private note wesprivate")
        plant(spaces.ensure_personal(root, self.gone), "gus-note", "Gus note gusprivate")
        plant(root / "spaces" / "ops", "ops-page", "Ops page opsonly")

    def view(self, uid):
        return policy.view_for(self.root, kit.principal(uid))


@pytest.fixture
def w(team_root):
    return World(team_root)


def text(z):
    with zipfile.ZipFile(z) as f:
        return "\n".join(f.read(n).decode("utf-8", "replace") for n in f.namelist()), f.namelist()


def test_a_steward_exports_their_space_and_only_that_one(w):
    z = exports.space(w.root, w.view(w.stew), "hr", w.stew)
    body, names = text(z)
    assert CANARY in body and "opsonly" not in body and "wesprivate" not in body
    assert z.parent.parent == w.root.resolve() / "server" / "exports"
    assert not any(n.startswith(("users/", "server/")) for n in names)


def test_an_admin_exports_any_space_and_the_record_says_so(w):
    exports.space(w.root, w.view(w.admin), "ops", w.admin)
    audit.flush(w.root)
    rec = [r for r in audit.rows(w.root, {}, 0, 50) if r["action"] == "export.space"][0]
    assert rec["actor"] == w.admin and rec["space"] == "ops" and rec["meta"] == {"admin": True}


@pytest.mark.parametrize("who,sid", [("w", "hr"), ("w", "ops"), ("stew", "ops"), ("stew", "nope"),
                                     ("stew", "../users"), ("stew", "")])
def test_everyone_else_is_refused_the_same_way(w, who, sid):
    with pytest.raises(policy.Denied) as e:
        exports.space(w.root, w.view(getattr(w, who)), sid, "x")
    assert str(e.value) == "policy"
    assert not exports.listing(w.root)


def test_a_viewer_with_a_steward_grant_is_not_a_steward(w):
    v = kit.user(w.st, "vic", "viewer")
    w.st.grants_add("hr", v, "steward", w.admin)
    with pytest.raises(policy.Denied):
        exports.space(w.root, w.view(v), "hr", v)


def test_a_user_exports_their_own_personal_space_and_no_one_elses(w):
    z = exports.personal(w.root, w.view(w.w), w.w, "")
    body, names = text(z)
    assert "wesprivate" in body and CANARY not in body and "gusprivate" not in body
    with pytest.raises(policy.Denied):
        exports.personal(w.root, w.view(w.stew), w.w, "because")
    with pytest.raises(policy.Denied):  # an admin never exports an active user's space ...
        exports.personal(w.root, w.view(w.admin), w.w, "because")
    with pytest.raises(policy.Denied):  # ... needs a typed reason ...
        exports.personal(w.root, w.view(w.admin), w.gone, " ")
    z = exports.personal(w.root, w.view(w.admin), w.gone, "offboarding")  # ... but a disabled one
    assert "gusprivate" in text(z)[0]
    with pytest.raises(policy.Denied):
        exports.personal(w.root, w.view(w.admin), "u-" + "0" * 26, "x")


def test_exports_work_with_the_license_expired(w, monkeypatch):
    monkeypatch.setattr(policy, "_shared_allowed", lambda root: False)
    v = w.view(w.stew)
    assert not v.read and not v.steward  # the View serves no shared space ...
    assert CANARY in text(exports.space(w.root, v, "hr", w.stew))[0]  # ... the export still works
    assert CANARY in text(exports.space(w.root, w.view(w.admin), "hr", w.admin))[0]
    assert "wesprivate" in text(exports.personal(w.root, w.view(w.w), w.w, ""))[0]
    with pytest.raises(policy.Denied):  # but an expired license does not make anyone a steward
        exports.space(w.root, w.view(w.w), "hr", w.w)


def test_the_gate_still_closes_the_vault_to_a_plain_view(w):
    # the export reads under the maintenance caller only: outside it the same vault is closed
    v = w.view(w.w)
    with seams.acting_as(policy.Caller(kit.principal(w.w), v)):
        with pytest.raises(Exception, match="not open to this caller"):
            from keepfold.vault import Vault
            Vault(w.root / "spaces" / "ops").note_paths("note")
            from keepfold import backup
            backup.backup(w.root / "spaces" / "ops", w.root / "x")


def test_exports_expire_after_seven_days(w):
    old = exports.space(w.root, w.view(w.stew), "hr", w.stew)
    new = exports.space(w.root, w.view(w.admin), "ops", w.admin)
    t = time.time() - 8 * 86400
    os.utime(old.parent, (t, t))
    assert exports.expire(w.root) == 1
    assert exports.listing(w.root) == [new] and not old.exists()
