"""Starter packs (keepfold.starters): the preview writes nothing, add goes through the vault and
never overwrites, remove deletes only what the owner left as packaged. Tmp vaults only."""

import re

import pytest
from conftest import FakeEmbed

from keepfold import semantic, starters
from keepfold.app import server
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")


@pytest.fixture
def app(root, monkeypatch):
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    (root / ".keepfold").mkdir(exist_ok=True)
    a = server.App(root)
    yield a
    a.stop.set()


def files(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def test_three_packs_each_with_a_plan_and_a_note():
    got = starters.packs()
    assert list(got) == ["college-semester", "entrance-exam-plan", "placement-prep"]
    for pid, p in got.items():
        assert p["title"] and p["summary"]
        assert [pg["kind"] for pg in p["pages"]].count("track") == 1
        assert all(pg["id"].startswith(pid) and pg["title"] and pg["summary"] for pg in p["pages"])


def test_pack_text_has_no_link_image_or_markup():
    for p in starters.packs().values():
        for pg in p["pages"]:
            assert not re.search(r"https?:|www\.|\]\(|!\[|\[\[|<", pg["body"] + pg["summary"])
            assert "- [x]" not in pg["body"]  # a plan starts with nothing ticked


def test_the_preview_writes_nothing(app, root):
    before = files(root)
    rows = app.get["/api/about"]()["starters"]
    assert files(root) == before
    row = next(r for r in rows if r["id"] == "placement-prep")
    assert row["added"] is False and len(row["pages"]) == 2
    assert row["pages"][0]["outline"][0] == "Aptitude and reasoning"
    assert row["pages"][1]["outline"] == ["Checks"]


def test_add_makes_the_pages_through_the_vault(app, root):
    out = app.post["/api/starters/add"]({"id": "placement-prep"})
    assert out["added"] == ["placement-prep-plan", "placement-prep-resume"] and not out["skipped"]
    v = Vault(root)
    plan = v.read("track", "placement-prep-plan")
    assert plan.fields["starter"] == "placement-prep" and plan.fields["status"] == "active"
    assert plan.body.startswith("# Placement prep plan\n") and "- [ ] " in plan.body
    assert v.read("note", "placement-prep-resume").fields["starter"] == "placement-prep"
    assert next(r for r in out["starters"] if r["id"] == "placement-prep")["added"] is True


def test_add_never_overwrites_a_page_that_is_there(app, root):
    app.post["/api/starters/add"]({"id": "college-semester"})
    path = Vault(root).path_for("note", "college-semester-setup")
    path.write_text(path.read_text(encoding="utf-8") + "\nmy own line\n", encoding="utf-8")
    again = app.post["/api/starters/add"]({"id": "college-semester"})
    assert again["added"] == [] and len(again["skipped"]) == 2
    assert "my own line" in path.read_text(encoding="utf-8")


def test_add_leaves_a_page_of_the_same_id_that_is_not_the_packs(app, root):
    v = Vault(root)
    v.create_note("note", "placement-prep-resume", {"title": "Mine", "kind": "note"}, "# Mine\n")
    out = app.post["/api/starters/add"]({"id": "placement-prep"})
    assert out["added"] == ["placement-prep-plan"] and out["skipped"] == ["placement-prep-resume"]
    assert app.post["/api/starters/remove"]({"id": "placement-prep"})["removed"] == [
        "placement-prep-plan"
    ]
    assert v.read("note", "placement-prep-resume").body == "# Mine\n"  # not stamped: never touched


def test_remove_deletes_the_unchanged_pages_and_keeps_an_edited_one(app, root):
    app.post["/api/starters/add"]({"id": "entrance-exam-plan"})
    v = Vault(root)
    plan = v.path_for("track", "entrance-exam-plan-plan")
    plan.write_text(
        plan.read_text(encoding="utf-8").replace("- [ ] Copy", "- [x] Copy", 1), encoding="utf-8"
    )
    out = app.post["/api/starters/remove"]({"id": "entrance-exam-plan"})
    assert out["removed"] == ["entrance-exam-plan-errors"]
    assert out["kept"] == ["entrance-exam-plan-plan"]
    assert plan.is_file() and not v.path_for("note", "entrance-exam-plan-errors").exists()
    row = next(r for r in out["starters"] if r["id"] == "entrance-exam-plan")
    assert row["added"] is True  # the kept plan still carries the stamp


def test_remove_after_a_clean_add_leaves_the_vault_as_it_was(app, root):
    before = {k for k in files(root) if not k.startswith(".git/")}
    app.post["/api/starters/add"]({"id": "college-semester"})
    out = app.post["/api/starters/remove"]({"id": "college-semester"})
    assert len(out["removed"]) == 2 and out["kept"] == []
    after = {k for k in files(root) if not k.startswith(".git/")}
    assert {k for k in after - before if k.endswith(".md")} == set()


@pytest.mark.parametrize("bad", ["nope", "../x", "", None, 3, ["placement-prep"]])
def test_an_unknown_pack_is_refused_and_writes_nothing(app, root, bad):
    before = files(root)
    for route in ("/api/starters/add", "/api/starters/remove"):
        with pytest.raises(ValueError):
            app.post[route]({"id": bad})
    assert files(root) == before
