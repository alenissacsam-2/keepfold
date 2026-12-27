"""`keepfold forget --dry-run`: lists what a forget would change and writes nothing. The dry run
walks the same stores as the forget, so the places it lists are the places the forget changes."""

import shutil

import pytest
from conftest import note
from typer.testing import CliRunner

from keepfold import forget
from keepfold.cli import app
from keepfold.events import EventLog
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

# two words or more: a lone word is never swept (matching._texts), a phrase is
CANARY = "Zq canary page"
PAGE = "zq-1"


@pytest.fixture(autouse=True)
def _no_grace(monkeypatch):
    monkeypatch.setattr("keepfold.forget.entry.GRACE_H", 0)


def _seed(root):
    """A page holding the canary, and the canary in Keepfold's own log, a cache and the event
    log, so the walk has something to find in each store."""
    note(
        root,
        f"problems/{PAGE}.md",
        f'id: "{PAGE}"\ntitle: "{CANARY}"\nstatus: "attempted"\n',
        f"# Zq\n\n{CANARY} was the answer.",
    )
    with (root / "log.md").open("a", encoding="utf-8", newline="\n") as f:
        f.write(f"\n- asked about {CANARY}\n")
    (root / ".keepfold").mkdir(exist_ok=True)
    (root / ".keepfold" / "zq-cache.json").write_text(f'{{"q": "{CANARY}"}}', encoding="utf-8")
    EventLog(Vault(root)).append(
        session="cli",
        kind="log",
        source="self",
        fields={"payload": {"kind": "note", "text": f"asked {CANARY}"}},
    )


def _tree(root):
    """Every file under the vault (not git's own), as bytes."""
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in root.rglob("*")
        if p.is_file() and ".git" not in p.relative_to(root).parts
    }


def test_dry_run_changes_nothing(root):
    _seed(root)
    before = _tree(root)

    plan = forget.dry_run(Vault(root), PAGE)

    assert _tree(root) == before
    assert plan["rows"], "the canary is in several stores; the dry run must list them"


def test_dry_run_lists_what_the_forget_changes(root, tmp_path):
    """Same walk: each place the dry run counts is changed by the real forget, and every file the
    real forget leaves holding the canary is in the dry run's list (`may change` rows included:
    the stores that are named but not opened are listed, so none is missed)."""
    _seed(root)
    twin = tmp_path / "twin"
    shutil.copytree(root, twin)
    plan = forget.dry_run(Vault(root), PAGE)
    counted = {r["where"] for r in plan["rows"] if r["n"] is not None and r["where"]}
    listed = {r["where"] for r in plan["rows"] if r["where"]}

    forget.page(Vault(twin), PAGE)
    after, before = _tree(twin), _tree(root)
    changed = {rel for rel in before if rel not in after or after[rel] != before[rel]}

    assert {f"problems/{PAGE}.md", "log.md", ".keepfold/zq-cache.json"} <= counted
    assert counted <= changed, "a counted place the forget keeps"
    holding = {rel for rel in changed if CANARY.encode() in before[rel]}
    assert holding <= listed, holding - listed


def test_cli_dry_run_prints_and_keeps_the_page(root):
    _seed(root)

    result = CliRunner().invoke(app, ["forget", PAGE, "--dry-run", "--vault", str(root)])

    assert result.exit_code == 0, result.output
    assert "Dry run, nothing changed" in result.output
    assert (root / "problems" / f"{PAGE}.md").exists()


def test_dry_run_lists_unreadable_files_and_old_dashboard_backups(root):
    """Files the walk cannot read show in `left`, an old dashboard backup holding the text is
    a planned change, and nothing is written."""
    _seed(root)
    (root / ".keepfold" / "bad.json").write_bytes(b"\xff\xfe{not json")
    back = root / ".keepfold" / "backups"
    back.mkdir(parents=True, exist_ok=True)
    (back / "dashboard-old.html").write_text(f"<p>{CANARY}</p>", encoding="utf-8")
    before = _tree(root)
    out = forget.dry_run(Vault(root), PAGE)
    assert _tree(root) == before
    assert any("could not be read" in ln for ln in out["left"])
    assert any(r["where"].endswith("dashboard-old.html") for r in out["rows"])
