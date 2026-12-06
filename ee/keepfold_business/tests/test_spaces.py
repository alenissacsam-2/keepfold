"""kb/spaces.py (B6): making and removing spaces, `@space/page` refs, one index per space, and the
SYSTEM snapshot job. Built on B2's real Store, View, Caller and access filter (kit.py)."""

from __future__ import annotations

import json
import sqlite3
import threading

import kit
import numpy as np
import pytest
from gate_kit import plant
from keepfold_business import policy, spaces
from keepfold_business import root as rootmod

from keepfold import forget, seams, semantic
from keepfold.vault import Vault, VaultError


@pytest.fixture
def team(team_root):
    rootmod.set_setting(team_root, "team_id", "t-test")
    return team_root


def marker(path):
    return json.loads((path / seams.MARKER).read_text("utf-8"))


def view(team, uid):
    return policy.view_for(team, kit.principal(uid))


# ---- making ----------------------------------------------------------------------------------

def test_create_makes_a_marked_vault_without_me_pages(team):
    st = kit.store(team)
    p = spaces.create(team, st, "hr", "HR", by=kit.user(st))
    assert p == team.resolve() / "spaces" / "hr"
    assert marker(p) == {"team": "t-test", "kind": "space"}
    assert st.spaces_get("hr")["name"] == "HR"
    assert (p / "notes").is_dir() and (p / ".keepfold" / "config.yaml").is_file()
    assert not (p / "me").exists()  # a shared space has no me/ pages
    assert seams.business_mode(p)


def test_create_refuses_bad_taken_and_orphan_ids(team):
    st = kit.store(team)
    for bad in ("users", "server", "u-x", "../x", "a/b", "A", "", "x\n", "-x"):
        with pytest.raises(ValueError):
            spaces.create(team, st, bad, "x", by="a")
    spaces.create(team, st, "hr", "HR", by="a")
    with pytest.raises(ValueError):
        spaces.create(team, st, "hr", "again", by="a")
    (team / "spaces" / "old").mkdir()
    (team / "spaces" / "old" / "x.md").write_text("an orphan", "utf-8")
    with pytest.raises(ValueError):  # an orphan folder's pages are never adopted
        spaces.create(team, st, "old", "Old", by="a")
    assert [s["id"] for s in st.spaces_list(include_deleted=True)] == ["hr"]


def test_a_failed_make_burns_the_id(team, monkeypatch):
    st = kit.store(team)

    def boom(*a, **k):
        raise RuntimeError("disk full")

    monkeypatch.setattr(spaces, "_make", boom)
    with pytest.raises(RuntimeError):
        spaces.create(team, st, "hr", "HR", by="a")
    assert st.spaces_get("hr")["deleted_at"] is not None
    with pytest.raises(ValueError):  # an id is never reused
        st.spaces_add("hr", "HR")


def test_ensure_personal_marks_once_and_keeps_the_owners_pointer(team, _no_real_home):
    u = kit.user(kit.store(team))
    p = spaces.ensure_personal(team, u)
    assert p == spaces.personal_root(team, u) == view(team, u).personal
    assert marker(p) == {"team": "t-test", "kind": "personal"}
    assert (p / "me" / "profile.md").is_file()  # a personal space is a whole vault
    stamp = (p / seams.MARKER).stat().st_mtime_ns
    assert spaces.ensure_personal(team, u) == p
    assert (p / seams.MARKER).stat().st_mtime_ns == stamp
    spaces.create(team, kit.store(team), "hr", "HR", by=u)
    # the pinned config names the team root, so cli._init never wrote ~/.keepfold/config.yaml
    assert not (_no_real_home / ".keepfold" / "config.yaml").exists()
    assert not list(_no_real_home.rglob("*"))  # nothing at all went to the service account's home


def test_personal_and_space_roots_reject_path_tricks(team):
    for bad in ("", "alice", "u-A", "u-a/b", "u-a/../x", "../u-a", None, 5):
        with pytest.raises(ValueError):
            spaces.personal_root(team, bad)
    for bad in ("", "users", "server", "u-a", "a/b", "..", None):
        with pytest.raises(ValueError):
            spaces.space_root(team, bad)


@pytest.mark.parametrize("ref,want", [
    ("@hr/page-1", ("hr", "page-1")), ("@a.b/c-d", ("a.b", "c-d")), ("@x1/1", ("x1", "1")),
    ("page-1", None), ("@hr", None), ("@hr/", None), ("@/x", None), ("@HR/x", None),
    ("@hr/../x", None), ("@hr/a/b", None), ("@hr/a b", None), ("@hr/x\n", None),
    (" @hr/x", None), ("concept:x", None), ("me/core", None), ("", None), (None, None),
    (5, None), ("@hr/x^c-abcde", None), ("@@hr/x", None)])
def test_parse_ref(ref, want):
    assert spaces.parse_ref(ref) == want


def test_marking_the_team_root_closes_read_path(team):
    st = kit.store(team)
    a = kit.user(st)
    secret = team / "users" / a / "BRIEF.md"
    secret.parent.mkdir(parents=True)
    secret.write_text("---\nid: brief\n---\nthe canary\n", "utf-8")
    assert "canary" in Vault(team).read_path(secret).body  # the hole C1 flagged
    spaces.mark_team_root(team)
    spaces.mark_team_root(team)  # idempotent
    assert marker(team) == {"team": "t-test", "kind": "team"}
    for who in (None, kit.caller(team, a)):  # no caller, or a member
        with seams.acting_as(who), pytest.raises(VaultError) as e:
            Vault(team).read_path(secret)
        assert e.value.code == "unknown_id" and "canary" not in str(e.value)


def test_no_filter_means_no_shared_vault_answers(team, monkeypatch):
    p = spaces.create(team, kit.store(team), "hr", "HR", by="a")
    monkeypatch.setattr(seams, "filter", lambda: None)
    assert not seams.allowed(p, "read")


# ---- removing --------------------------------------------------------------------------------

def test_delete_compacts_the_stores_then_removes_the_folder(team, monkeypatch):
    st = kit.store(team)
    p = spaces.create(team, st, "hr", "HR", by="a")
    con = sqlite3.connect(p / ".keepfold" / "vectors.db")
    con.execute("create table t(x)")
    con.execute("insert into t values ('canary')")
    con.commit()
    con.close()
    seen = []
    real = forget._compact
    monkeypatch.setattr(forget, "_compact", lambda f: (seen.append((f.name, p.exists())),
                                                       real(f))[1])
    spaces.delete(team, st, "hr", by="a")
    assert ("vectors.db", True) in seen  # compacted while the folder was still there
    assert not p.exists() and st.spaces_get("hr")["deleted_at"] is not None


def test_delete_personal_removes_the_folder(team):
    u = kit.user(kit.store(team))
    p = spaces.ensure_personal(team, u)
    spaces.delete_personal(team, u)
    assert not p.exists()
    spaces.delete_personal(team, u)  # nothing there: no error


def test_delete_drops_the_cached_index(team):
    st = kit.store(team)
    u = kit.user(st)
    spaces.create(team, st, "hr", "HR", by=u)
    st.grants_add("hr", u, "read", u)
    ix = spaces.Indexes(team)
    v = view(team, u)
    with seams.acting_as(kit.caller(team, u)):
        index, _ = ix.get(v, "hr")
        spaces.delete(team, st, "hr", by=u)
        with pytest.raises(VaultError) as e:
            ix.get(v, "hr")  # even a stale View is not served a folder that is gone
    assert e.value.code == "unknown_id"
    assert ix._slots == {}
    assert view(team, u).read == frozenset()  # and a fresh one no longer lists it
    with pytest.raises(sqlite3.ProgrammingError):
        index.db.execute("select 1")  # its in-memory copy of the pages is gone


# ---- Indexes ---------------------------------------------------------------------------------

@pytest.fixture
def hr(team):
    st = kit.store(team)
    p = spaces.create(team, st, "hr", "HR", by="a")
    plant(p, "plan-a", "Plan A", "alpha body", "first")
    return p


def test_get_checks_the_view_and_returns_one_index_and_lock_per_space(team, hr):
    st = kit.store(team)
    a, b = kit.user(st, "ann"), kit.user(st, "bob")
    st.grants_add("hr", a, "write", a)
    ix = spaces.Indexes(team)
    with seams.acting_as(kit.caller(team, a)):
        va = view(team, a)
        one = ix.get(va, "hr")
        assert ix.get(va, "hr") == one
        assert isinstance(one[1], type(threading.Lock())) and one[0].save is False
        assert [h["id"] for h in one[0].find("alpha")] == ["plan-a"]
        for sid in ("eng", "users", "server", "../hr"):  # not in the View: never a path
            with pytest.raises(VaultError):
                ix.get(va, sid)
    with seams.acting_as(kit.caller(team, b)):
        with pytest.raises(VaultError) as e:
            ix.get(view(team, b), "hr")
        assert e.value.code == "unknown_id" and e.value.did_you_mean is None


def test_get_refreshes_on_use(team, hr):
    st = kit.store(team)
    a = kit.user(st)
    st.grants_add("hr", a, "read", a)
    ix, va = spaces.Indexes(team), view(team, a)
    with seams.acting_as(kit.caller(team, a)):
        assert ix.get(va, "hr")[0].find("beta") == []
        plant(hr, "plan-b", "Plan B", "beta body", "second")
        assert [h["id"] for h in ix.get(va, "hr")[0].find("beta")] == ["plan-b"]


def test_get_never_serves_a_folder_without_the_marker(team, hr):
    st = kit.store(team)
    a = kit.user(st)
    st.grants_add("hr", a, "read", a)
    (hr / seams.MARKER).unlink()  # released, or made by hand: the gate would not guard it
    seams._MARKED.clear()
    with seams.acting_as(kit.caller(team, a)), pytest.raises(VaultError):
        spaces.Indexes(team).get(view(team, a), "hr")


def test_personal_index_is_the_owners_and_private_me_pages_stay_out(team):
    u = kit.user(kit.store(team))
    p = spaces.ensure_personal(team, u)
    plant(p, "mine", "Mine", "zebra quartz", "own")
    (p / "me" / "secret.md").write_text(
        '---\nid: "me/secret"\ntitle: "Secret"\nprivate: true\n---\nzebra private\n', "utf-8")
    with seams.acting_as(kit.caller(team, u)):
        index, lock = spaces.Indexes(team).get(view(team, u), spaces.PERSONAL)
        assert [h["id"] for h in index.find("zebra")] == ["mine"]


def test_request_paths_never_save_but_the_system_job_does(team, hr):
    st = kit.store(team)
    a = kit.user(st)
    st.grants_add("hr", a, "read", a)
    for i in range(60):  # past SNAPSHOT_MIN: an index that saves would write it on its build
        plant(hr, f"page-{i}", f"Page {i}", f"filler words {i}", "f")
    snap = hr / ".keepfold" / "index-snapshot.json"
    with seams.acting_as(kit.caller(team, a)):
        index, lock = spaces.Indexes(team).get(view(team, a), "hr")
        index.save_snapshot()  # even asked to, a request-path index writes nothing
    assert not snap.exists()
    assert spaces.save_snapshots(team) == 1
    assert snap.is_file() and spaces.save_snapshots(team) == 0  # unchanged: not written again


def test_snapshot_job_reuses_live_index(team, hr, monkeypatch):
    """R71a (M5): with a live `Indexes` for the space, the 300 s job refreshes that index and
    writes its snapshot; it builds no new `Index`. The request index still saves nothing."""
    st = kit.store(team)
    a = kit.user(st)
    st.grants_add("hr", a, "read", a)
    ix = spaces.Indexes(team)
    snap = hr / ".keepfold" / "index-snapshot.json"
    with seams.acting_as(kit.caller(team, a)):
        index, _ = ix.get(view(team, a), "hr")
    plant(hr, "plan-b", "Plan B", "beta body", "second")  # changed after the live index was built

    def no_build(*args, **kw):
        raise AssertionError("the job built a new Index")

    monkeypatch.setattr(spaces, "Index", no_build)
    assert spaces.save_snapshots(team) == 1
    assert index.save is False and not index.dirty  # still a request index; its file is written
    files = json.loads(snap.read_text("utf-8"))["files"]
    assert any("plan-b" in rel for rel in files) and any("plan-a" in rel for rel in files)
    assert spaces.save_snapshots(team) == 0  # nothing changed: not written again


def test_the_job_skips_unmarked_folders_and_survives_a_bad_space(team, hr, monkeypatch):
    (team / "spaces" / "loose").mkdir()
    plant(team / "spaces" / "loose", "x", "X", "x", "x")
    spaces.create(team, kit.store(team), "eng", "Eng", by="a")
    real = spaces._save_one

    def flaky(path):
        if path.name == "eng":
            raise RuntimeError("canary text must not be logged")
        return real(path)

    monkeypatch.setattr(spaces, "_save_one", flaky)
    assert spaces.save_snapshots(team) == 1  # hr saved; eng failed; loose was skipped
    assert not (team / "spaces" / "loose" / ".keepfold").exists()


def test_team_parts_offers_the_snapshot_job(team, hr):
    routes, jobs = spaces.team_parts(team, None)
    assert routes == [] and [j.name for j in jobs] == ["spaces.snapshots"]
    assert jobs[0].every == spaces.SNAPSHOT_EVERY_S and jobs[0].on_start is False
    assert jobs[0].fn() == 1 and (hr / ".keepfold" / "index-snapshot.json").is_file()


class FakeEmbed:
    """Words on one axis mean the same; the core's tests do the same."""
    AXES = {"vehicle": 0, "automobile": 0, "car": 0, "recipe": 1, "kitchen": 1, "pasta": 1}

    def __init__(self):
        self.texts = []

    def __call__(self, texts):
        self.texts += texts
        out = np.zeros((len(texts), 4), dtype=np.float32)
        for k, t in enumerate(texts):
            for w in t.lower().split():
                if w in self.AXES:
                    out[k, self.AXES[w]] += 1
        return out


def test_the_job_builds_vectors_only_when_a_model_is_installed(team, hr, monkeypatch):
    plant(hr, "cars", "Cars", "automobile garage", "a")
    spaces.save_snapshots(team)
    assert not list((hr / ".keepfold").glob("vectors*.db"))  # no model: nothing to embed
    fake = FakeEmbed()
    monkeypatch.setattr(semantic, "_embedder", fake)
    spaces.save_snapshots(team)
    assert list((hr / ".keepfold").glob("vectors*.db")) and fake.texts
