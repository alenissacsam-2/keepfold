"""The catalog repair commands (`keepfold concept move|retitle|retire|remap-inbox`): each has a
dry run that changes nothing, and a real run after which `catalog sync` is clean and the
levels are what they were. vault_mini, no model."""

import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from keepfold import catalog, levels
from keepfold.cli import app
from keepfold.events import EventLog
from keepfold.vault import Vault, read_notes

pytestmark = pytest.mark.usefixtures("home")

FIXTURES = Path(__file__).parent / "fixtures"
runner = CliRunner()


@pytest.fixture
def vault(tmp_path):
    root = tmp_path / "vault"
    shutil.copytree(FIXTURES / "vault_mini", root)
    v = Vault(root)
    c = catalog.Catalog.load(v)
    c.add("domain", "APIs")
    c.add("area", "HTTP REST", "apis")
    run("log", "taught", "two-pointers", "--vault", root)
    return v


def run(*args, ok=True):
    r = runner.invoke(app, [str(a) for a in args])
    if ok:
        assert r.exit_code == 0, r.output
    return r


def snapshot(v: Vault) -> dict:
    return {
        p: p.read_bytes() for p in v.root.rglob("*") if p.is_file() and ".keepfold" not in p.parts
    }


def states(v: Vault) -> dict:
    folded, _ = levels.fold(EventLog(v).iter_events(), "2026-12-22", levels.problem_concepts(v))
    return {c: (s.state, s.stability) for c, s in folded.items()}


def clean(v: Vault) -> None:
    assert catalog.sync(v) == {k: [] for k in catalog.SYNC_KEYS}


def changes(v: Vault) -> list[dict]:
    return [e for e in EventLog(v).iter_events() if e["kind"] == "change"]


def test_move_rewrites_catalog_and_note_and_logs_a_change(vault):
    before = states(vault)
    run("concept", "move", "two-pointers", "apis.http-rest", "--vault", vault.root)
    e = catalog.Catalog.load(vault).entries["two-pointers"]
    assert (e.parent, e.domain) == ("apis.http-rest", "apis")
    f = vault.read("concept", "two-pointers").fields
    assert (f["parent"], f["domain"]) == ("[[apis.http-rest]]", "apis")
    [ev] = changes(vault)
    assert ev["payload"]["change"] == {
        "tool": "concept",
        "id": "two-pointers",
        "kind": "concept",
        "op": "move",
        "target": "apis.http-rest",
        "from": "dsa.arrays",
    }
    clean(vault)
    assert states(vault) == before


def test_move_dry_run_and_refusals_change_nothing(vault):
    before = snapshot(vault)
    out = run(
        "concept", "move", "two-pointers", "apis.http-rest", "--dry-run", "--vault", vault.root
    )
    assert "would move two-pointers from dsa.arrays to apis.http-rest" in out.output
    assert run(
        "concept", "move", "two-pointers", "dsa.arrays", "--vault", vault.root, ok=False
    ).exit_code
    assert run("concept", "move", "two-pointers", "dsa", "--vault", vault.root, ok=False).exit_code
    assert snapshot(vault) == before


def test_move_drops_the_new_parent_from_the_extra_areas(vault):
    vault._edit_fields("concept", "arrays-basics", {"areas": ["[[apis.http-rest]]"]})
    catalog.sync(vault)
    assert catalog.Catalog.load(vault).entries["arrays-basics"].areas == ["apis.http-rest"]
    run("concept", "move", "arrays-basics", "apis.http-rest", "--vault", vault.root)
    e = catalog.Catalog.load(vault).entries["arrays-basics"]
    assert (e.parent, e.areas) == ("apis.http-rest", [])
    assert "areas" not in vault.read("concept", "arrays-basics").fields
    clean(vault)


def test_retitle_keeps_the_old_title_as_an_alias(vault):
    before = states(vault)
    run("concept", "retitle", "two-pointers", "Two pointers technique", "--vault", vault.root)
    e = catalog.Catalog.load(vault).entries["two-pointers"]
    assert e.title == "Two pointers technique" and "Two pointers" in e.aliases
    assert catalog.Catalog.load(vault).resolve("Two pointers") == "two-pointers"
    assert vault.read("concept", "two-pointers").fields["title"] == "Two pointers technique"
    clean(vault)
    assert states(vault) == before and changes(vault)[-1]["payload"]["change"]["op"] == "retitle"


def test_retitle_dry_run_and_a_taken_title(vault):
    before = snapshot(vault)
    out = run("concept", "retitle", "two-pointers", "New name", "--dry-run", "--vault", vault.root)
    assert "would retitle two-pointers: 'Two pointers' -> 'New name'" in out.output
    assert run(
        "concept", "retitle", "two-pointers", "Array basics", "--vault", vault.root, ok=False
    ).exit_code
    assert snapshot(vault) == before


def test_retire_takes_the_concept_out_of_the_catalog_and_keeps_the_page(vault):
    before = states(vault)
    run("concept", "retire", "arrays-basics", "--vault", vault.root)
    cat = catalog.Catalog.load(vault)
    assert "arrays-basics" not in cat.entries
    assert cat.entries["two-pointers"].requires == []  # nothing requires a retired concept
    assert vault.read("concept", "arrays-basics").fields["status"] == "retired"
    clean(vault)  # sync does not bring it back
    assert "arrays-basics" not in catalog.Catalog.load(vault).entries
    assert states(vault) == before
    assert any(n.id == "arrays-basics" for n in read_notes(vault, "concept"))


def test_retire_dry_run(vault):
    before = snapshot(vault)
    out = run("concept", "retire", "arrays-basics", "--dry-run", "--vault", vault.root)
    assert "would retire arrays-basics" in out.output and snapshot(vault) == before


def test_remap_inbox_points_the_slug_at_a_concept(vault):
    run(
        "log", "taught", "Segment trees", "--vault", vault.root
    )  # unknown: filed as inbox:segment-trees
    before = snapshot(vault)
    run(
        "concept",
        "remap-inbox",
        "segment-trees",
        "two-pointers",
        "--dry-run",
        "--vault",
        vault.root,
    )
    assert snapshot(vault) == before
    assert run(
        "concept", "remap-inbox", "no-such-slug", "two-pointers", "--vault", vault.root, ok=False
    ).exit_code
    run("concept", "remap-inbox", "inbox:segment-trees", "two-pointers", "--vault", vault.root)
    ev = [e for e in EventLog(vault).iter_events() if e["kind"] == "remap"][-1]
    assert (ev["object"], ev["ref"]) == ("concept:two-pointers", "inbox:segment-trees")
    clean(vault)
    assert states(vault)["two-pointers"][0] != "not_started"
